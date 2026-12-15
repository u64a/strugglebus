package com.strugglebus.shared.network

import com.strugglebus.shared.BusTrust
import com.strugglebus.shared.HumanWriteService
import com.strugglebus.shared.MobileService
import com.strugglebus.shared.PinnedClientFactory
import com.strugglebus.shared.StoredSession
import com.strugglebus.shared.enrollment.IpLiteral
import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.model.BusAgent
import com.strugglebus.shared.model.BusChannel
import com.strugglebus.shared.model.BusDetails
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.BusStatus
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.model.HostHistory
import com.strugglebus.shared.model.HostReports
import com.strugglebus.shared.model.HostsStatus
import com.strugglebus.shared.model.HumanChannel
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.model.MobileDevice
import com.strugglebus.shared.model.SnapshotResult
import com.strugglebus.shared.model.StatusReport
import com.strugglebus.shared.model.WriteGrantResult
import com.strugglebus.shared.text.Utf8
import io.ktor.client.HttpClient
import io.ktor.client.plugins.expectSuccess
import io.ktor.client.plugins.timeout
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.header
import io.ktor.client.request.prepareRequest
import io.ktor.client.request.setBody
import io.ktor.client.request.url
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsChannel
import io.ktor.http.ContentType
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.content.ByteArrayContent
import io.ktor.utils.io.readAvailable
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.datetime.format.DateTimeComponents
import kotlinx.io.IOException
import kotlinx.serialization.KSerializer
import kotlin.concurrent.atomics.AtomicReference
import kotlin.concurrent.atomics.ExperimentalAtomicApi
import kotlin.time.Clock
import kotlin.time.Instant

data class EnrollmentResult(
    val device: MobileDevice,
    val credential: String,
)

/**
 * The bus's mobile API (`app/docs/MOBILE_API.md`), as the Android app's `MobileApiClient` and the
 * #humans post of its `MobileWriteApiClient` speak it: the same requests, the same checks on the
 * answers, and the same errors.
 *
 * The platform supplies the HTTP: [clientFactory] makes a Ktor client that trusts only the bus CA
 * the device enrolled with. One client is kept for the CA and host in use, and closed by [close].
 */
@OptIn(ExperimentalAtomicApi::class)
class MobileApi(
    private val clientFactory: PinnedClientFactory,
    private val clock: Clock = Clock.System,
    private val classify: (Throwable) -> ConnectionFailure = ::classifyConnectionFailure,
) : MobileService, HumanWriteService {
    private class CachedClient(val caDer: ByteArray, val host: String, val client: HttpClient)

    private val cached = AtomicReference<CachedClient?>(null)

    override suspend fun redeem(
        payload: EnrollmentPayload,
        requestId: String,
    ): EnrollmentResult {
        val body = WireJson.encode(EnrollmentRequestWire.serializer(), EnrollmentRequestWire(requestId = requestId))
        return send(
            client = clientFor(payload.caDer, payload.host),
            configure = {
                method = HttpMethod.Post
                url(endpointUrl(payload.endpoint, payload.host, "api/mobile/enrollments/redeem").toString())
                header(HttpHeaders.Authorization, "Bearer ${payload.enrollmentToken}")
                header(HttpHeaders.Accept, JSON_MEDIA_TYPE)
                setBody(jsonBody(body))
            },
            // The request may have been received and the credential issued before the
            // connection dropped. Enrollment redemption is single-use and the server
            // retains only a one-way hash, so this can never be safely retried, unless the
            // failure shows the request never left the device.
            unanswered = { failure, what, neverSent ->
                val detail = what.diagnostic?.let { " ($it)" }.orEmpty()
                if (neverSent) {
                    EnrollmentNotSentException(
                        "${what.text} Nothing reached the bus, so the enrollment is still unused: " +
                            "you can try again.$detail",
                        failure,
                    )
                } else {
                    EnrollmentStrandedException(
                        "The connection dropped while enrolling. Enrollment may have succeeded, " +
                            "but the credential was lost. Ask the operator to recover this device; " +
                            "re-enrolling the same name will be refused.$detail",
                        failure,
                    )
                }
            },
        ) { response ->
            requireRedeemCreated(response)
            val wire = parseBody(response) { WireJson.decode(EnrollmentResponseWire.serializer(), it) }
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
    private suspend fun requireRedeemCreated(response: HttpResponse) {
        when (response.status.value) {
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
            else -> throw ApiException(ErrorDetails.of(response), response.status.value)
        }
    }

    override suspend fun status(session: StoredSession): BusStatus = statusReport(session).status

    override suspend fun statusReport(session: StoredSession): StatusReport =
        getJson(session, endpointUrl(session.endpoint, session.host, "api/mobile/status")) { text ->
            decode(StatusWire.serializer(), text)?.let { StatusReport(busStatusOf(it), busIpsOf(text)) }
        }

    override suspend fun snapshot(session: StoredSession): SnapshotResult {
        val messages = getMessages(session, snapshotUrl(session.endpoint, session.host))
        requireNonNegativeSequences(messages)
        requireAscendingSequences(messages)
        val channels = getList(session, "api/mobile/channels", ChannelWire.serializer())
        val agents = getList(session, "api/mobile/agents", AgentWire.serializer())
        return SnapshotResult(
            latestSequence = latestSequenceOf(messages),
            channels = channels.map(ChannelWire::toBusChannel),
            agents = agents.map(AgentWire::toBusAgent),
            messages = messages,
        )
    }

    override suspend fun channels(session: StoredSession): List<BusChannel> =
        getList(session, "api/mobile/channels", ChannelWire.serializer()).map(ChannelWire::toBusChannel)

    override suspend fun agents(session: StoredSession): List<BusAgent> =
        getList(session, "api/mobile/agents", AgentWire.serializer()).map(AgentWire::toBusAgent)

    override suspend fun history(
        session: StoredSession,
        channel: String?,
        agent: String?,
        before: Long?,
        limit: Int,
    ): List<BusMessage> {
        val target = historyUrl(session.endpoint, session.host, channel, agent, before, limit)
        return getMessages(session, target).sortedBy(BusMessage::sequence)
    }

    override suspend fun search(
        session: StoredSession,
        query: String,
        limit: Int,
    ): List<BusMessage> = getMessages(session, searchUrl(session.endpoint, session.host, query, limit))

    override suspend fun hostsStatus(session: StoredSession): HostsStatus =
        HostReports.read(getJson(session, endpointUrl(session.endpoint, session.host, "api/mobile/hosts/status"), WireJson::decodeTree))

    override suspend fun hostHistory(session: StoredSession, agentId: String, since: Instant?): HostHistory =
        HostReports.history(getJson(session, hostHistoryUrl(session.endpoint, session.host, agentId, since), WireJson::decodeTree))

    override suspend fun busDetails(session: StoredSession): BusDetails =
        getJson(session, endpointUrl(session.endpoint, session.host, BUS_STATUS_PATH)) { BusDetailsReader.read(it) }

    /**
     * Sets up the operator write grant, as Android's `MobileWriteApiClient.establishGrant` does:
     * `POST /api/mobile/grants`, a 201 expected, the answer read leniently and both the device ID
     * and the secret required. The password goes into the request body without becoming a String;
     * the body and [operatorPassword] are zeroed once the request is done, whatever the outcome.
     */
    override suspend fun establishGrant(
        session: StoredSession,
        requestId: String,
        operatorPassword: CharArray,
        reason: String,
    ): WriteGrantResult {
        val body = try {
            GrantRequestBody.encode(requestId, operatorPassword, reason)
        } finally {
            operatorPassword.fill('\u0000')
        }
        val wire = try {
            postBytes(session, GRANT_PATH, body, expectedStatus = 201) {
                WireJson.decode(GrantResponseWire.serializer(), it)
            }
        } finally {
            body.fill(0)
        }
        require(wire.deviceId.isNotBlank() && wire.grantSecret.isNotBlank()) {
            "Grant response was incomplete."
        }
        return WriteGrantResult(wire.deviceId, wire.grantSecret)
    }

    override suspend fun stream(
        session: StoredSession,
        cursor: Long,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd = try {
        clientFor(session.caDer, session.host).prepareRequest {
            method = HttpMethod.Get
            url(streamUrl(session.endpoint, session.host, cursor, channel).toString())
            header(HttpHeaders.Accept, "text/event-stream")
            header(HttpHeaders.Authorization, "Bearer ${session.credential}")
            header(HttpHeaders.LastEventID, cursor.toString())
            // Darwin's timeout is an idle timeout: the longest wait for the next event before
            // ReconnectPolicy opens the stream again.
            timeout { socketTimeoutMillis = STREAM_TIMEOUT_MILLIS }
            expectSuccess = false
        }.execute { response -> answerStream(response, channel, onOpen, onMessage) }
    } catch (failure: ProtocolException) {
        StreamEnd.ProtocolFailure(failure.message ?: "Malformed SSE stream.")
    } catch (failure: IOException) {
        currentCoroutineContext().ensureActive()
        StreamEnd.RetryableFailure("Connection interrupted.")
    }

    /**
     * Posts [body] to #humans: the one write of the iPad app's first version. [grantSecret] is the
     * operator write grant the bus requires for it (see [establishGrant]). A connection that fails
     * before the bus answers throws [WriteOutcomeUnknownException]: the post is never sent again by
     * itself.
     */
    override suspend fun postHumanMessage(
        session: StoredSession,
        requestId: String,
        body: String,
        kind: HumanMessageKind,
        replyTo: Long?,
        grantSecret: String,
    ): BusMessage {
        val wire = post(
            session = session,
            path = HUMAN_POST_PATH,
            json = humanPostRequestJson(requestId, body, kind, replyTo, grantSecret),
            expectedStatus = 201,
        ) { WireJson.decode(MessageWire.serializer(), it) }
        require(wire.channel == HumanChannel.NAME) {
            "The server placed the post outside #${HumanChannel.NAME}."
        }
        return BusMessage(
            sequence = wire.sequence,
            id = wire.id,
            channel = wire.channel,
            agentId = wire.agentId,
            agentName = wire.agentName,
            body = wire.body,
            kind = wire.kind,
            replyTo = wire.replyTo,
            createdAt = wire.createdAt,
        )
    }

    /** Closes the HTTP client this API made, if any. */
    fun close() {
        cached.exchange(null)?.client?.close()
    }

    internal fun humanPostRequestJson(
        requestId: String,
        body: String,
        kind: HumanMessageKind,
        replyTo: Long?,
        grantSecret: String,
    ): String = WireJson.encode(
        HumanPostRequestWire.serializer(),
        HumanPostRequestWire(
            requestId = requestId,
            body = body,
            kind = kind.wireName,
            replyTo = replyTo,
            grantSecret = grantSecret,
        ),
    )

    /** What the bus's answer to the stream request means: a refusal, or a stream to read. */
    private suspend fun answerStream(
        response: HttpResponse,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd {
        val code = response.status.value
        return when {
            code == 401 -> StreamEnd.Unauthorized(ErrorDetails.of(response))
            code == 429 -> StreamEnd.RateLimited(retryAfterMillis(response.lastHeader(HttpHeaders.RetryAfter), clock))
            code !in 200..299 -> StreamEnd.RetryableFailure(ErrorDetails.of(response))
            !response.lastHeader(HttpHeaders.ContentType).orEmpty().startsWith("text/event-stream") ->
                StreamEnd.ProtocolFailure("Stream response is not text/event-stream.")
            else -> readStream(response, channel, onOpen, onMessage)
        }
    }

    private suspend fun readStream(
        response: HttpResponse,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd {
        val protocol = SseProtocol()
        var terminal: StreamEnd.Terminal? = null
        val parser = SseParser { frame ->
            when (val event = protocol.decode(frame, channel)) {
                is DecodedSseEvent.Message -> onMessage(event.message)
                is DecodedSseEvent.Terminal -> terminal = StreamEnd.Terminal(event.name, event.detail)
            }
        }
        onOpen()
        val input = response.bodyAsChannel()
        val buffer = ByteArray(STREAM_BUFFER_BYTES)
        while (terminal == null) {
            val count = input.readAvailable(buffer, 0, buffer.size)
            if (count < 0) break
            parser.feed(buffer, count)
        }
        parser.finish()
        return terminal ?: StreamEnd.RoutineClosure
    }

    private suspend fun getMessages(session: StoredSession, target: BusUrl): List<BusMessage> =
        getJson(session, target) { WireJson.decodeList(MessageWire.serializer(), it) }.map { it!!.toDomain() }

    private suspend fun <T : Any> getList(session: StoredSession, path: String, serializer: KSerializer<T>): List<T> =
        getJson(session, endpointUrl(session.endpoint, session.host, path)) { WireJson.decodeList(serializer, it) }.map { it!! }

    private suspend fun <T> getJson(session: StoredSession, target: BusUrl, parser: (String) -> T?): T = send(
        client = clientFor(session.caDer, session.host),
        configure = {
            method = HttpMethod.Get
            url(target.toString())
            header(HttpHeaders.Authorization, "Bearer ${session.credential}")
            header(HttpHeaders.Accept, JSON_MEDIA_TYPE)
        },
        unanswered = { failure, what, _ -> BusConnectionException(what, failure) },
    ) { response ->
        if (response.status.value !in 200..299) throw ErrorDetails.failure(response)
        parseBody(response, parser)
    }

    private suspend fun <T> post(
        session: StoredSession,
        path: String,
        json: String,
        expectedStatus: Int,
        parser: (String) -> T?,
    ): T = postBytes(session, path, Utf8.encode(json), expectedStatus, parser)

    private suspend fun <T> postBytes(
        session: StoredSession,
        path: String,
        body: ByteArray,
        expectedStatus: Int,
        parser: (String) -> T?,
    ): T = send(
        client = clientFor(session.caDer, session.host),
        configure = {
            method = HttpMethod.Post
            url(endpointUrl(session.endpoint, session.host, path).toString())
            header(HttpHeaders.Authorization, "Bearer ${session.credential}")
            header(HttpHeaders.Accept, JSON_MEDIA_TYPE)
            setBody(ByteArrayContent(body, JSON_CONTENT_TYPE))
        },
        unanswered = { failure, _, _ -> WriteOutcomeUnknownException(failure) },
    ) { response ->
        if (response.status.value != expectedStatus) throw ErrorDetails.failure(response)
        parseBody(response, parser)
    }

    /**
     * Sends a POST once. A connection failure before the bus's answer arrives becomes [unanswered]'s
     * exception, as a failure of OkHttp's `execute()` does on Android, given what the platform says
     * the failure was and whether that shows the request never reached the bus; a failure while
     * reading the answer is thrown as it is.
     */
    private suspend fun <T> send(
        client: HttpClient,
        configure: HttpRequestBuilder.() -> Unit,
        unanswered: (IOException, ConnectionFailure, Boolean) -> Throwable,
        handle: suspend (HttpResponse) -> T,
    ): T {
        var answered = false
        return try {
            client.prepareRequest {
                // Not `build()`: inside this block that is HttpRequestBuilder's own build(), which
                // would leave the request an empty GET.
                configure()
                timeout { socketTimeoutMillis = REQUEST_TIMEOUT_MILLIS }
                expectSuccess = false
            }.execute { response ->
                answered = true
                handle(response)
            }
        } catch (failure: IOException) {
            if (answered) throw failure
            val trust = client.attributes.getOrNull(BusTrust)
            val what = classify(failure).let { found ->
                val refusal = if (found.kind == ConnectionFailureKind.CERTIFICATE_REFUSED) trust?.takeRefusal() else null
                // A refusal is already in the words; otherwise say what the certificate check did.
                found.copy(refusal = refusal, trust = if (refusal == null) trust?.state else null)
            }
            throw unanswered(failure, what, what.neverSent(trust?.everAccepted))
        }
    }

    private fun jsonBody(json: String) = ByteArrayContent(Utf8.encode(json), JSON_CONTENT_TYPE)

    private fun <T : Any> decode(serializer: KSerializer<T>, text: String): T? = WireJson.decode(serializer, text)

    /** The client for the CA and host in use, made once and kept until they change. */
    private fun clientFor(caDer: ByteArray, host: String): HttpClient {
        cached.load()?.takeIf { it.caDer.contentEquals(caDer) && it.host == host }?.let { return it.client }
        val fresh = CachedClient(caDer.copyOf(), host, clientFactory.create(caDer.copyOf(), host))
        val previous = cached.exchange(fresh)
        previous?.client?.close()
        return fresh.client
    }

    companion object {
        const val SNAPSHOT_LIMIT = 100
        const val JSON_MEDIA_TYPE = "application/json"
        const val STREAM_BUFFER_BYTES = 4_096

        /** The longest wait for data on an ordinary request (enrolment, reads, posts). */
        const val REQUEST_TIMEOUT_MILLIS = 30_000L

        /** The longest wait for the stream's next event; finite, never Ktor's "infinite". */
        const val STREAM_TIMEOUT_MILLIS = 3_600_000L
        private const val HUMAN_POST_PATH = "api/mobile/humans/messages"
        private const val GRANT_PATH = "api/mobile/grants"
        private const val BUS_STATUS_PATH = "api/mobile/admin/bus-status"

        // OkHttp's String.toRequestBody("application/json") adds the charset it encodes with.
        private val JSON_CONTENT_TYPE = ContentType.parse("application/json; charset=utf-8")

        fun retryAfterMillis(value: String?, clock: Clock): Long {
            if (value.isNullOrBlank()) return 1_000L
            value.toLongOrNull()?.let { seconds ->
                return seconds.coerceAtLeast(0L).coerceAtMost(3_600L) * 1_000L
            }
            return runCatching {
                val retryAt = DateTimeComponents.Formats.RFC_1123.parse(value).toInstantUsingOffset()
                (retryAt - clock.now()).inWholeMilliseconds.coerceAtLeast(0L)
            }.getOrDefault(1_000L)
        }
    }
}

// What the API asks for and how it checks the answers, as plain functions that can be tested
// without a server.

/** The cold-start read: the newest [MobileApi.SNAPSHOT_LIMIT] messages on the board. */
internal fun snapshotUrl(endpoint: String, host: String): BusUrl =
    endpointUrl(endpoint, host, "api/mobile/snapshot")
        .addQueryParameter("limit", MobileApi.SNAPSHOT_LIMIT.toString())

/** Older history for a channel or an agent; a blank filter is left out, and one of the two is required. */
internal fun historyUrl(endpoint: String, host: String, channel: String?, agent: String?, before: Long?, limit: Int): BusUrl {
    require(!channel.isNullOrBlank() || !agent.isNullOrBlank()) { "History needs a channel or an agent." }
    return endpointUrl(endpoint, host, "api/mobile/snapshot")
        .addQueryParameter("limit", limit.toString())
        .addQueryParameterIfNotBlank("channel", channel)
        .addQueryParameterIfNotBlank("agent", agent)
        .addQueryParameterIfNotBlank("before", before?.toString())
}

internal fun searchUrl(endpoint: String, host: String, query: String, limit: Int): BusUrl =
    endpointUrl(endpoint, host, "api/mobile/search")
        .addQueryParameter("query", query)
        .addQueryParameter("limit", limit.toString())

private val AGENT_ID_FORM = Regex("[A-Za-z0-9_-]{1,64}")

/**
 * One host's history from [since] (the bus's own time, sent with its zone, "Z"). The agent ID goes
 * into the path, so one that is not plain letters, digits, "-" and "_" is refused rather than escaped.
 */
internal fun hostHistoryUrl(endpoint: String, host: String, agentId: String, since: Instant?): BusUrl {
    require(AGENT_ID_FORM.matches(agentId)) { "That host's ID cannot be asked for." }
    return endpointUrl(endpoint, host, "api/mobile/hosts/$agentId/status/history")
        .addQueryParameterIfNotBlank("since", since?.toString())
}

/** The live stream from [cursor]; a channel is sent whenever one is given, even a blank one. */
internal fun streamUrl(endpoint: String, host: String, cursor: Long, channel: String?): BusUrl {
    val url = endpointUrl(endpoint, host, "api/mobile/stream")
        .addQueryParameter("since", cursor.toString())
    if (channel != null) url.addQueryParameter("channel", channel)
    return url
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

/**
 * The optional `bus_ips` of a status answer [text] (B-130): null when the bus sends none, or sends
 * something that isn't a list of strings, so the saved IPs are left as they are and the status read
 * itself never fails on it. A list keeps only its valid literals (at most 4), and may come out empty;
 * whatever it is replaces the saved list whole.
 */
internal fun busIpsOf(text: String): List<String>? = runCatching {
    WireJson.decode(StatusBusIpsWire.serializer(), text)?.busIps?.let(IpLiteral::validBusIps)
}.getOrNull()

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
 * The bus has ended this device's credential: it was revoked, it expired, or the bus no longer
 * knows it. The bus says so with a 401 that carries its `WWW-Authenticate: Bearer` challenge, which
 * only its device-credential check sends. The device must be enrolled again; the credential is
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

/**
 * Enrollment failed before the request could reach the bus (the bus not found, no connection, its
 * certificate refused, ...): the token is unused and the same payload can be tried again.
 */
class EnrollmentNotSentException(message: String, cause: IOException) : IOException(message, cause)

/**
 * A read whose connection failed before the bus answered, in plain words with the platform's
 * [diagnostic][ConnectionFailure.diagnostic], never the platform error's own text (which can carry
 * the URL and its query).
 */
class BusConnectionException(val failure: ConnectionFailure, cause: IOException) : IOException(
    failure.text + failure.diagnostic?.let { " ($it)" }.orEmpty(),
    cause,
)

/**
 * A write whose answer never arrived: the connection failed after the request may have reached
 * the bus, so the app cannot tell whether the bus applied it. It is never sent again by itself.
 */
class WriteOutcomeUnknownException(cause: IOException) : IOException(
    "The connection to the bus failed before it answered, so the app cannot tell whether the bus " +
        "applied this. Refresh and check before trying again.",
    cause,
)
