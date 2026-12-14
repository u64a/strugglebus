package com.strugglebus.app.core.network

import com.squareup.moshi.JsonAdapter
import com.squareup.moshi.Moshi
import com.squareup.moshi.Types
import com.strugglebus.app.core.MobileService
import com.strugglebus.app.core.model.BusAgent
import com.strugglebus.app.core.model.BusChannel
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.BusStatusReport
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.model.HostReports
import com.strugglebus.app.core.model.HostsStatus
import com.strugglebus.app.core.model.MobileDevice
import com.strugglebus.app.core.model.SnapshotResult
import com.strugglebus.app.core.security.StoredMobileSession
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import okhttp3.Call
import okhttp3.HttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import java.io.IOException
import java.time.Clock
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.lang.reflect.Type

data class EnrollmentResult(
    val device: MobileDevice,
    val credential: String,
)

class MobileApiClient(
    moshi: Moshi,
    private val clock: Clock = Clock.systemUTC(),
    private val clientProvider: PinnedHttpClientProvider = PinnedHttpClientProvider(),
) : MobileService {
    private val enrollmentRequestAdapter = moshi.adapter(EnrollmentRequestWire::class.java)
    // Responses are read leniently: a field a newer bus adds must never make this app fail.
    // Above all the enrollment response, whose credential is returned once and is lost if the
    // response is refused. Required fields are still required.
    internal val enrollmentResponseAdapter = moshi.adapter(EnrollmentResponseWire::class.java)
    internal val statusAdapter = moshi.adapter(StatusWire::class.java)
    // The server includes extensible message metadata; the monitor does not need to model it.
    private val messageListAdapter = moshi.adapter<List<MessageWire>>(
        Types.newParameterizedType(List::class.java, MessageWire::class.java),
    )
    internal val channelListAdapter = moshi.adapter<List<ChannelWire>>(
        Types.newParameterizedType(List::class.java, ChannelWire::class.java),
    )
    internal val agentListAdapter = moshi.adapter<List<AgentWire>>(
        Types.newParameterizedType(List::class.java, AgentWire::class.java),
    )
    private val errorDetails = ErrorDetails(moshi)
    // A host's report is the host's own word in any shape, so it is read as a plain tree and
    // picked over field by field (HostReports), never bound to a strict model.
    internal val hostsAdapter: JsonAdapter<Any> = moshi.adapter(Any::class.java)
    private val sseProtocol = SseProtocol(moshi)

    override suspend fun redeem(
        payload: EnrollmentPayload,
        requestId: String,
    ): EnrollmentResult = withContext(Dispatchers.IO) {
        val body = enrollmentRequestAdapter.toJson(EnrollmentRequestWire(requestId = requestId))
        val request = Request.Builder()
            .url(endpointUrl(payload.endpoint, "api/mobile/enrollments/redeem"))
            .header("Authorization", "Bearer ${payload.enrollmentToken}")
            .header("Accept", JSON_MEDIA_TYPE)
            .post(body.toRequestBody(JSON_MEDIA_TYPE.toMediaType()))
            .build()
        val call = clientProvider.writeClient(
            payload.caDer,
            SavedBusIps.forEndpoint(payload.endpoint, payload.busIps),
        ).newCall(request)
        val response = try {
            call.execute()
        } catch (failure: IOException) {
            // The request may have been received and the credential issued before the
            // connection dropped. Enrollment redemption is single-use and the server
            // retains only a one-way hash, so this can never be safely retried.
            throw EnrollmentStrandedException(
                "The connection dropped while enrolling. Enrollment may have succeeded, " +
                    "but the credential was lost. Ask the operator to recover this device; " +
                    "re-enrolling the same name will be refused.",
                failure,
            )
        }
        response.use { completed ->
            requireRedeemCreated(completed)
            val wire = parseBody(completed, enrollmentResponseAdapter::fromJson)
            require(wire.credentialSecret.isNotBlank()) { "Enrollment returned an empty credential." }
            EnrollmentResult(
                device = MobileDevice(
                    id = wire.deviceId,
                    label = wire.deviceLabel,
                    status = "active",
                    createdAt = "",
                ),
                credential = wire.credentialSecret,
            )
        }
    }

    /** Only a 201 carries the one-time credential; every other answer ends the enrollment. */
    private fun requireRedeemCreated(response: Response) {
        when (response.code) {
            201 -> Unit
            200 -> throw ApiException(
                "Enrollment redemption returned a replay response, which cannot carry a credential.",
                200,
            )
            409 -> throw EnrollmentStrandedException(
                "A device with this label is already enrolled, so the bus refused this enrollment. " +
                    "The token was not spent, but it is for this label: ask the operator to make a " +
                    "new enrollment with another label, or to remove the old device first.",
                null,
            )
            401 -> throw EnrollmentStrandedException(
                "The enrollment token has already been used. If a previous attempt reached " +
                    "the server, that device exists without a stored credential and the " +
                    "operator must run recovery.",
                null,
            )
            else -> throw ApiException(errorDetails.of(response), response.code)
        }
    }

    override suspend fun status(session: StoredMobileSession): BusStatus = statusReport(session).status

    override suspend fun statusReport(session: StoredMobileSession): BusStatusReport = withContext(Dispatchers.IO) {
        val wire = getJson(session, "api/mobile/status", statusAdapter)
        BusStatusReport(busStatusOf(wire), wire.busIps)
    }

    override suspend fun snapshot(
        session: StoredMobileSession,
    ): SnapshotResult = withContext(Dispatchers.IO) {
        val messages = getJson(session, snapshotUrl(session.endpoint), messageListAdapter).map { it.toDomain() }
        requireNonNegativeSequences(messages)
        requireAscendingSequences(messages)
        val channels = getJson(session, "api/mobile/channels", channelListAdapter)
        val agents = getJson(session, "api/mobile/agents", agentListAdapter)
        SnapshotResult(
            latestSequence = latestSequenceOf(messages),
            channels = channels.map(ChannelWire::toBusChannel),
            agents = agents.map(AgentWire::toBusAgent),
            messages = messages,
        )
    }

    override suspend fun channels(
        session: StoredMobileSession,
    ): List<BusChannel> = withContext(Dispatchers.IO) {
        getJson(session, "api/mobile/channels", channelListAdapter).map(ChannelWire::toBusChannel)
    }

    override suspend fun agents(
        session: StoredMobileSession,
    ): List<BusAgent> = withContext(Dispatchers.IO) {
        getJson(session, "api/mobile/agents", agentListAdapter).map(AgentWire::toBusAgent)
    }

    override suspend fun history(
        session: StoredMobileSession,
        channel: String?,
        agent: String?,
        before: Long?,
        limit: Int,
    ): List<BusMessage> = withContext(Dispatchers.IO) {
        val target = historyUrl(session.endpoint, channel, agent, before, limit)
        getJson(session, target, messageListAdapter).map { it.toDomain() }.sortedBy(BusMessage::sequence)
    }

    override suspend fun search(
        session: StoredMobileSession,
        query: String,
        limit: Int,
    ): List<BusMessage> = withContext(Dispatchers.IO) {
        getJson(session, searchUrl(session.endpoint, query, limit), messageListAdapter).map { it.toDomain() }
    }

    override suspend fun hostsStatus(
        session: StoredMobileSession,
    ): HostsStatus = withContext(Dispatchers.IO) {
        HostReports.read(getJson(session, "api/mobile/hosts/status", hostsAdapter))
    }

    override suspend fun stream(
        session: StoredMobileSession,
        cursor: Long,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd = withContext(Dispatchers.IO) {
        val request = Request.Builder()
            .url(streamUrl(session.endpoint, cursor, channel))
            .header("Accept", "text/event-stream")
            .header("Authorization", "Bearer ${session.credential}")
            .header("Last-Event-ID", cursor.toString())
            .build()
        val call = clientProvider.client(session.caDer, stream = true, session.savedIps()).newCall(request)
        cancelOnCancellation(call) {
            try {
                call.execute().use { response -> answerStream(response, channel, onOpen, onMessage) }
            } catch (failure: ProtocolException) {
                StreamEnd.ProtocolFailure(failure.message ?: "Malformed SSE stream.")
            } catch (failure: IOException) {
                coroutineContext.ensureActive()
                StreamEnd.RetryableFailure("Connection interrupted.", ConnectionFailure.of(failure))
            }
        }
    }

    /** What the bus's answer to the stream request means: a refusal, or a stream to read. */
    private fun answerStream(
        response: Response,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd = when {
        response.code == 401 -> StreamEnd.Unauthorized(errorDetails.of(response))
        response.code == 429 -> StreamEnd.RateLimited(retryAfterMillis(response.header("Retry-After"), clock))
        !response.isSuccessful -> StreamEnd.RetryableFailure(errorDetails.of(response))
        !isEventStream(response) -> StreamEnd.ProtocolFailure("Stream response is not text/event-stream.")
        else -> readStream(response, channel, onOpen, onMessage)
    }

    private fun isEventStream(response: Response): Boolean =
        response.header("Content-Type").orEmpty().startsWith("text/event-stream")

    private fun readStream(
        response: Response,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd {
        val body = response.body ?: return StreamEnd.ProtocolFailure("Stream response has no body.")
        var terminal: StreamEnd.Terminal? = null
        val parser = SseParser { frame ->
            when (val event = sseProtocol.decode(frame, channel)) {
                is DecodedSseEvent.Message -> onMessage(event.message)
                is DecodedSseEvent.Terminal -> terminal = StreamEnd.Terminal(event.name, event.detail)
            }
        }
        onOpen()
        val input = body.byteStream()
        val buffer = ByteArray(STREAM_BUFFER_BYTES)
        while (terminal == null) {
            val count = input.read(buffer)
            if (count < 0) break
            parser.feed(buffer, count)
        }
        parser.finish()
        return terminal ?: StreamEnd.RoutineClosure
    }

    private fun <T> getJson(
        session: StoredMobileSession,
        path: String,
        adapter: JsonAdapter<T>,
    ): T = getJson(session, endpointUrl(session.endpoint, path), adapter)

    private fun <T> getJson(
        session: StoredMobileSession,
        target: HttpUrl,
        adapter: JsonAdapter<T>,
    ): T {
        val request = Request.Builder()
            .url(target)
            .header("Authorization", "Bearer ${session.credential}")
            .header("Accept", JSON_MEDIA_TYPE)
            .build()
        return clientProvider.client(session.caDer, stream = false, session.savedIps()).newCall(request).execute().use { response ->
            if (!response.isSuccessful) throw errorDetails.failure(response)
            parseBody(response, adapter::fromJson)
        }
    }

    private fun MessageWire.toDomain() = BusMessage(
        sequence = sequence,
        id = id,
        channel = channel,
        agentId = agentId,
        agentName = agentName,
        body = body,
        kind = kind,
        replyTo = replyTo,
        createdAt = createdAt,
    )

    companion object {
        const val SNAPSHOT_LIMIT = 100
        const val JSON_MEDIA_TYPE = "application/json"
        const val STREAM_BUFFER_BYTES = 4_096

        fun retryAfterMillis(value: String?, clock: Clock): Long {
            if (value.isNullOrBlank()) return 1_000L
            value.toLongOrNull()?.let { seconds ->
                return seconds.coerceAtLeast(0L).coerceAtMost(3_600L) * 1_000L
            }
            return runCatching {
                val retryAt = ZonedDateTime.parse(value, DateTimeFormatter.RFC_1123_DATE_TIME)
                    .toInstant()
                (retryAt.toEpochMilli() - clock.millis()).coerceAtLeast(0L)
            }.getOrDefault(1_000L)
        }
    }
}

// What the read client asks for and how it checks the answers, as plain functions that can be
// tested without a server.

/** The cold-start read: the newest [MobileApiClient.SNAPSHOT_LIMIT] messages on the board. */
internal fun snapshotUrl(endpoint: String): HttpUrl =
    endpointUrl(endpoint, "api/mobile/snapshot").newBuilder()
        .addQueryParameter("limit", MobileApiClient.SNAPSHOT_LIMIT.toString())
        .build()

/** Older history for a channel or an agent; a blank filter is left out, and one of the two is required. */
internal fun historyUrl(endpoint: String, channel: String?, agent: String?, before: Long?, limit: Int): HttpUrl {
    require(!channel.isNullOrBlank() || !agent.isNullOrBlank()) { "History needs a channel or an agent." }
    return endpointUrl(endpoint, "api/mobile/snapshot").newBuilder()
        .addQueryParameter("limit", limit.toString())
        .addQueryParameterIfNotBlank("channel", channel)
        .addQueryParameterIfNotBlank("agent", agent)
        .addQueryParameterIfNotBlank("before", before?.toString())
        .build()
}

internal fun searchUrl(endpoint: String, query: String, limit: Int): HttpUrl =
    endpointUrl(endpoint, "api/mobile/search").newBuilder()
        .addQueryParameter("query", query)
        .addQueryParameter("limit", limit.toString())
        .build()

/** The live stream from [cursor]; a channel is sent whenever one is given, even a blank one. */
/**
 * Runs [block], which reads [call] on this thread, and cancels the call the moment the calling
 * coroutine is cancelled, so a blocked read ends and the connection is released at once. (A
 * completion handler would run only after the read had ended by itself.) The watcher starts
 * undispatched, so its handler is in place before [block] starts reading.
 */
internal suspend fun <T> cancelOnCancellation(call: Call, block: suspend () -> T): T = coroutineScope {
    val watcher = launch(start = CoroutineStart.UNDISPATCHED) {
        suspendCancellableCoroutine<Unit> { continuation -> continuation.invokeOnCancellation { call.cancel() } }
    }
    try {
        block()
    } finally {
        watcher.cancel()
    }
}

internal fun streamUrl(endpoint: String, cursor: Long, channel: String?): HttpUrl {
    val builder = endpointUrl(endpoint, "api/mobile/stream").newBuilder()
        .addQueryParameter("since", cursor.toString())
    if (channel != null) builder.addQueryParameter("channel", channel)
    return builder.build()
}

private fun HttpUrl.Builder.addQueryParameterIfNotBlank(name: String, value: String?): HttpUrl.Builder {
    if (!value.isNullOrBlank()) addQueryParameter(name, value)
    return this
}

/** The bus's state, from a status answer of the one API version this app speaks. */
internal fun busStatusOf(wire: StatusWire): BusStatus {
    require(wire.apiVersion == 1) { "Unsupported mobile API version." }
    return when (wire.state) {
        "available" -> BusStatus.READY
        "frozen" -> BusStatus.FROZEN
        else -> error("Unsupported bus status.")
    }
}

internal fun requireNonNegativeSequences(messages: List<BusMessage>) {
    require(messages.all { it.sequence >= 0 }) { "Message sequence is negative." }
}

/** The snapshot must come oldest first, with no sequence repeated. */
internal fun requireAscendingSequences(messages: List<BusMessage>) {
    require(messages.zipWithNext().all { (left, right) -> left.sequence < right.sequence }) {
        "Snapshot messages are not in ascending sequence order."
    }
}

/** The stream's starting cursor: the newest sequence in the snapshot, or 0 for an empty board. */
internal fun latestSequenceOf(messages: List<BusMessage>): Long = messages.maxOfOrNull { it.sequence } ?: 0L

internal fun ChannelWire.toBusChannel() = BusChannel(id, name, purpose)

/** The bus sends no presence or state; an agent it has never seen is told apart from one it has. */
internal fun AgentWire.toBusAgent() = BusAgent(
    id = id,
    name = name,
    description = description,
    host = host,
    state = "registered",
    presence = if (lastSeenAt == null) "never-seen" else "seen",
    lastSeenAt = lastSeenAt.orEmpty(),
)

open class ApiException(message: String, val statusCode: Int) : IllegalStateException(message)

/**
 * The bus has ended this phone's credential: it was revoked, it expired, or the bus no longer
 * knows it. The bus says so with a 401 that carries its `WWW-Authenticate: Bearer` challenge, which
 * only its device-credential check sends. The phone must be enrolled again; the credential is
 * never sent again.
 */
class CredentialEndedException(message: String) : ApiException(message, 401)

/**
 * Enrollment could not be completed and must not be retried. The one-time token may already
 * have been consumed, so only the operator's local recovery path can restore this device.
 */
class EnrollmentStrandedException(
    message: String,
    cause: Throwable?,
) : IllegalStateException(message, cause)
