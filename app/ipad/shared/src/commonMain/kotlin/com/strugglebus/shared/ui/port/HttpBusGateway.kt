package com.strugglebus.shared.ui.port

// STAND-IN until busdev-app1's MobileApi lands on app/ipad-shared (B-144-1, with busStatus() per
// strugglebus-work 40820): the calls the screens make, with the Android app's requests, status
// handling and error words (MobileApiClient, MobileWriteApiClient, BusResponses). Delete this file
// and adapt BusGateway onto MobileApi when it lands.

import com.strugglebus.shared.PinnedClientFactory
import com.strugglebus.shared.StoredSession
import com.strugglebus.shared.enrollment.JavaUri
import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.model.BusAgent
import com.strugglebus.shared.model.BusChannel
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.BusStatus
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.model.HumanChannel
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.model.SnapshotResult
import com.strugglebus.shared.model.WriteGrantResult
import com.strugglebus.shared.network.AgentWire
import com.strugglebus.shared.network.BusUrl
import com.strugglebus.shared.network.ChannelWire
import com.strugglebus.shared.network.DecodedSseEvent
import com.strugglebus.shared.network.EnrollmentRequestWire
import com.strugglebus.shared.network.EnrollmentResponseWire
import com.strugglebus.shared.network.ErrorWire
import com.strugglebus.shared.network.GrantRequestWire
import com.strugglebus.shared.network.GrantResponseWire
import com.strugglebus.shared.network.HumanPostRequestWire
import com.strugglebus.shared.network.MessageWire
import com.strugglebus.shared.network.ProtocolException
import com.strugglebus.shared.network.SseParser
import com.strugglebus.shared.network.SseProtocol
import com.strugglebus.shared.network.StatusWire
import com.strugglebus.shared.network.StreamEnd
import com.strugglebus.shared.network.toDomain
import com.strugglebus.shared.ui.BusGateway
import com.strugglebus.shared.ui.BusSession
import com.strugglebus.shared.ui.BusStatusOperation
import com.strugglebus.shared.ui.BusStatusReport
import com.strugglebus.shared.ui.BusStatusUpdates
import com.strugglebus.shared.ui.BusStatusWindow
import io.ktor.client.HttpClient
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.prepareGet
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsChannel
import io.ktor.client.statement.bodyAsText
import io.ktor.content.TextContent
import io.ktor.http.ContentType
import io.ktor.utils.io.readAvailable
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.uuid.Uuid

open class ApiException(message: String, val statusCode: Int) : IllegalStateException(message)

/** The bus has ended this device's credential (a 401 with its Bearer challenge). */
class CredentialEndedException(message: String) : ApiException(message, 401)

/** Enrolment could not be completed and must not be retried. */
class EnrollmentStrandedException(message: String, cause: Throwable?) : IllegalStateException(message, cause)

/** A write whose answer never arrived: the bus may have applied it. It is never resent by itself. */
class WriteOutcomeUnknownException(cause: Throwable) : IllegalStateException(
    "The connection to the bus failed before it answered, so the app cannot tell whether the bus " +
        "applied this. Refresh and check before trying again.",
    cause,
)

/** [BusGateway] over HTTPS, with each session's client from [clients] (pinned to the enrolled CA). */
class HttpBusGateway(private val clients: PinnedClientFactory) : BusGateway {
    override suspend fun enrol(payload: EnrollmentPayload): StoredSession {
        val client = clients.create(payload.caDer, hostOf(payload.endpoint))
        try {
            val response = try {
                client.post(BusUrl.of(payload.endpoint, "api/mobile/enrollments/redeem").toString()) {
                    header("Authorization", "Bearer ${payload.enrollmentToken}")
                    header("Accept", JSON)
                    setBody(TextContent(WireJson.encode(EnrollmentRequestWire.serializer(), EnrollmentRequestWire(newRequestId())), ContentType.Application.Json))
                }
            } catch (failure: CancellationException) {
                throw failure
            } catch (failure: Throwable) {
                // The credential may have been issued before the connection dropped, and redemption is single-use.
                throw EnrollmentStrandedException(
                    "The connection dropped while enrolling. Enrollment may have succeeded, " +
                        "but the credential was lost. Ask the operator to recover this device; " +
                        "re-enrolling the same name will be refused.",
                    failure,
                )
            }
            when (response.status.value) {
                201 -> Unit
                200 -> throw ApiException("Enrollment redemption returned a replay response, which cannot carry a credential.", 200)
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
                else -> throw ApiException(describe(response), response.status.value)
            }
            val wire = parse(response, EnrollmentResponseWire.serializer())
            require(wire.credentialSecret.isNotBlank()) { "Enrollment returned an empty credential." }
            return StoredSession(payload.endpoint, wire.credentialSecret, payload.caDer, wire.deviceLabel)
        } finally {
            client.close()
        }
    }

    override fun open(session: StoredSession): BusSession =
        HttpBusSession(session, clients.create(session.caDer, hostOf(session.endpoint)))

    private class HttpBusSession(private val session: StoredSession, private val client: HttpClient) : BusSession {
        private val sse = SseProtocol()

        override suspend fun status(): BusStatus {
            val wire = getJson("api/mobile/status", StatusWire.serializer())
            require(wire.apiVersion == 1) { "Unsupported mobile API version." }
            return when (wire.state) {
                "available" -> BusStatus.READY
                "frozen" -> BusStatus.FROZEN
                else -> error("Unsupported bus status.")
            }
        }

        override suspend fun busStatus(): BusStatusReport =
            getJson("api/mobile/admin/bus-status", BusStatusWire.serializer()).toReport()

        override suspend fun snapshot(): SnapshotResult {
            val url = BusUrl.of(session.endpoint, "api/mobile/snapshot").addQueryParameter("limit", SNAPSHOT_LIMIT.toString())
            val messages = getList(url, MessageWire.serializer()).map { it.toDomain() }
            require(messages.all { it.sequence >= 0 }) { "Message sequence is negative." }
            require(messages.zipWithNext().all { (left, right) -> left.sequence < right.sequence }) {
                "Snapshot messages are not in ascending sequence order."
            }
            return SnapshotResult(
                latestSequence = messages.maxOfOrNull { it.sequence } ?: 0L,
                channels = getList(BusUrl.of(session.endpoint, "api/mobile/channels"), ChannelWire.serializer())
                    .map { BusChannel(it.id, it.name, it.purpose) },
                agents = agents(),
                messages = messages,
            )
        }

        private suspend fun agents(): List<BusAgent> =
            getList(BusUrl.of(session.endpoint, "api/mobile/agents"), AgentWire.serializer()).map {
                BusAgent(
                    id = it.id,
                    name = it.name,
                    description = it.description,
                    host = it.host,
                    state = "registered",
                    presence = if (it.lastSeenAt == null) "never-seen" else "seen",
                    lastSeenAt = it.lastSeenAt.orEmpty(),
                )
            }

        override suspend fun hostsStatus(): HostsStatus {
            val response = client.get(BusUrl.of(session.endpoint, "api/mobile/hosts/status").toString()) { authorise() }
            requireSuccess(response)
            return HostReports.read(WireJson.decodeTree(response.bodyAsText()))
        }

        override suspend fun stream(cursor: Long, onOpen: () -> Unit, onMessage: (BusMessage) -> Unit): StreamEnd {
            val url = BusUrl.of(session.endpoint, "api/mobile/stream").addQueryParameter("since", cursor.toString())
            return try {
                client.prepareGet(url.toString()) {
                    header("Accept", "text/event-stream")
                    header("Authorization", "Bearer ${session.credential}")
                    header("Last-Event-ID", cursor.toString())
                }.execute { response -> answerStream(response, onOpen, onMessage) }
            } catch (failure: CancellationException) {
                throw failure
            } catch (failure: ProtocolException) {
                StreamEnd.ProtocolFailure(failure.message ?: "Malformed SSE stream.")
            } catch (_: Throwable) {
                StreamEnd.RetryableFailure("Connection interrupted.")
            }
        }

        private suspend fun answerStream(response: HttpResponse, onOpen: () -> Unit, onMessage: (BusMessage) -> Unit): StreamEnd {
            val code = response.status.value
            return when {
                code == 401 -> StreamEnd.Unauthorized(describe(response))
                code == 429 -> StreamEnd.RateLimited(retryAfterMillis(response.headers["Retry-After"]))
                code !in 200..299 -> StreamEnd.RetryableFailure(describe(response))
                !response.headers["Content-Type"].orEmpty().startsWith("text/event-stream") ->
                    StreamEnd.ProtocolFailure("Stream response is not text/event-stream.")
                else -> readStream(response, onOpen, onMessage)
            }
        }

        private suspend fun readStream(response: HttpResponse, onOpen: () -> Unit, onMessage: (BusMessage) -> Unit): StreamEnd {
            var terminal: StreamEnd.Terminal? = null
            val parser = SseParser { frame ->
                when (val event = sse.decode(frame, null)) {
                    is DecodedSseEvent.Message -> onMessage(event.message)
                    is DecodedSseEvent.Terminal -> terminal = StreamEnd.Terminal(event.name, event.detail)
                }
            }
            onOpen()
            val channel = response.bodyAsChannel()
            val buffer = ByteArray(STREAM_BUFFER_BYTES)
            while (terminal == null) {
                val count = channel.readAvailable(buffer, 0, buffer.size)
                if (count < 0) break
                parser.feed(buffer, count)
            }
            parser.finish()
            return terminal ?: StreamEnd.RoutineClosure
        }

        override suspend fun establishGrant(requestId: String, password: String): WriteGrantResult {
            val json = WireJson.encode(GrantRequestWire.serializer(), GrantRequestWire(requestId, password, GRANT_REASON))
            val wire = postJson("api/mobile/grants", json, GrantResponseWire.serializer())
            require(wire.deviceId.isNotBlank() && wire.grantSecret.isNotBlank()) { "Grant response was incomplete." }
            return WriteGrantResult(wire.deviceId, wire.grantSecret)
        }

        override suspend fun postHumanMessage(
            requestId: String,
            body: String,
            kind: HumanMessageKind,
            replyTo: Long?,
            grantSecret: String,
        ): BusMessage {
            val json = WireJson.encode(
                HumanPostRequestWire.serializer(),
                HumanPostRequestWire(requestId, body, kind.wireName, replyTo, grantSecret),
            )
            val wire = postJson("api/mobile/humans/messages", json, MessageWire.serializer())
            require(wire.channel == HumanChannel.NAME) { "The server placed the post outside #${HumanChannel.NAME}." }
            return wire.toDomain()
        }

        override fun close() = client.close()

        private fun io.ktor.client.request.HttpRequestBuilder.authorise() {
            header("Authorization", "Bearer ${session.credential}")
            header("Accept", JSON)
        }

        private suspend fun <T : Any> getJson(path: String, serializer: KSerializer<T>): T {
            val response = client.get(BusUrl.of(session.endpoint, path).toString()) { authorise() }
            requireSuccess(response)
            return parse(response, serializer)
        }

        private suspend fun <T : Any> getList(url: BusUrl, serializer: KSerializer<T>): List<T> {
            val response = client.get(url.toString()) { authorise() }
            requireSuccess(response)
            return WireJson.decodeList(serializer, response.bodyAsText())?.filterNotNull() ?: error("Response body is empty.")
        }

        /** A POST that is never resent by itself: a lost answer is [WriteOutcomeUnknownException]. */
        private suspend fun <T : Any> postJson(path: String, json: String, serializer: KSerializer<T>): T {
            val response = try {
                client.post(BusUrl.of(session.endpoint, path).toString()) {
                    authorise()
                    setBody(TextContent(json, ContentType.Application.Json))
                }
            } catch (failure: CancellationException) {
                throw failure
            } catch (failure: Throwable) {
                throw WriteOutcomeUnknownException(failure)
            }
            if (response.status.value != 201) throw failureOf(response)
            return parse(response, serializer)
        }

        private suspend fun requireSuccess(response: HttpResponse) {
            if (response.status.value !in 200..299) throw failureOf(response)
        }
    }

    @Serializable
    private data class BusStatusWire(
        val version: String,
        @SerialName("release_id") val releaseId: String = "",
        @SerialName("started_at") val startedAt: String? = null,
        val schema: Int,
        val access: String,
        val updates: UpdatesWire? = null,
        @SerialName("updates_unavailable") val updatesUnavailable: String? = null,
    ) {
        fun toReport() = BusStatusReport(
            version = version,
            releaseId = releaseId,
            startedAt = parseInstant(startedAt),
            schema = schema,
            access = access,
            updates = updates?.let {
                BusStatusUpdates(
                    automatic = it.automatic,
                    state = it.state,
                    lastCheckAt = parseInstant(it.lastCheckAt),
                    lastCheckResult = it.lastCheckResult,
                    availableVersion = it.availableVersion,
                    operation = it.operation?.let { op -> BusStatusOperation(op.action, op.phase, parseInstant(op.finishedAt)) },
                    window = it.window?.let { w -> BusStatusWindow(w.days, w.start, w.timezone) },
                )
            },
            updatesUnavailable = updatesUnavailable,
        )
    }

    @Serializable
    private data class UpdatesWire(
        val automatic: Boolean,
        val state: String = "",
        @SerialName("last_check_at") val lastCheckAt: String? = null,
        @SerialName("last_check_result") val lastCheckResult: String? = null,
        @SerialName("available_version") val availableVersion: String? = null,
        val operation: OperationWire? = null,
        val window: WindowWire? = null,
    )

    @Serializable
    private data class OperationWire(
        val action: String,
        val phase: String,
        @SerialName("finished_at") val finishedAt: String? = null,
    )

    @Serializable
    private data class WindowWire(val days: List<String> = emptyList(), val start: String, val timezone: String)

    companion object {
        const val SNAPSHOT_LIMIT = 100
        const val STREAM_BUFFER_BYTES = 4_096
        const val GRANT_REASON = "Establish iPad operator access to reply in #humans"
        private const val JSON = "application/json"

        fun hostOf(endpoint: String): String =
            JavaUri.parse(endpoint).host?.removePrefix("[")?.removeSuffix("]") ?: error("The endpoint has no host.")

        fun newRequestId(): String = Uuid.random().toString()

        fun retryAfterMillis(value: String?): Long =
            value?.trim()?.toLongOrNull()?.coerceIn(0L, 3_600L)?.times(1_000L) ?: 1_000L

        private suspend fun describe(response: HttpResponse): String {
            val raw = runCatching { response.bodyAsText() }.getOrNull().orEmpty()
            val detail = runCatching { WireJson.decode(ErrorWire.serializer(), raw)?.detail }.getOrNull()
            return detail?.takeIf { it.isNotBlank() } ?: "Request failed with HTTP ${response.status.value}."
        }

        private suspend fun failureOf(response: HttpResponse): ApiException {
            val detail = describe(response)
            val challenge = response.headers["WWW-Authenticate"]?.trim()
            return if (response.status.value == 401 && challenge?.startsWith("Bearer", ignoreCase = true) == true) {
                CredentialEndedException(detail)
            } else {
                ApiException(detail, response.status.value)
            }
        }

        private suspend fun <T : Any> parse(response: HttpResponse, serializer: KSerializer<T>): T =
            WireJson.decode(serializer, response.bodyAsText()) ?: error("Response body is empty.")
    }
}
