package com.strugglebus.shared.network

import com.strugglebus.shared.PinnedClientFactory
import com.strugglebus.shared.StoredSession
import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.text.Utf8
import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.request.HttpResponseData
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.plugins.HttpTimeoutCapability
import io.ktor.client.plugins.HttpTimeoutConfig
import io.ktor.client.request.HttpRequestData
import io.ktor.http.Headers
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.ByteArrayContent
import io.ktor.http.headersOf
import io.ktor.utils.io.ByteReadChannel
import kotlinx.io.IOException
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * A fake bus for the API's tests, the port of Android's MockWebServer-based `FakeBus`. The API is
 * handed a [PinnedClientFactory] whose clients run on a Ktor [MockEngine]; in the app the platform's
 * factory, which pins the bus's CA, is used and nothing here changes it. Every request the API sends
 * is recorded as it arrived (its body copied at once, as the grant's body is zeroed afterwards).
 */
internal class FakeBus : AutoCloseable {
    /** What the bus does with the next request. */
    sealed interface Answer {
        data class Respond(val code: Int, val headers: List<Pair<String, String>>, val body: () -> ByteReadChannel) : Answer

        /** The bus reads the request and drops the connection without answering. */
        data object Drop : Answer
    }

    private val answers = ArrayDeque<Answer>()
    private val requests = ArrayDeque<RecordedRequest>()
    private val made = mutableListOf<HttpClient>()

    val endpoint: String = "https://bus.example.test:8443/"

    /** The hosts and CAs the API asked for clients with, in order. */
    val clientsMade = mutableListOf<Pair<ByteArray, String>>()

    val clients = PinnedClientFactory { caDer, host ->
        clientsMade += caDer.copyOf() to host
        HttpClient(MockEngine { request -> handle(request) }).also { made += it }
    }

    var requestCount: Int = 0
        private set

    fun session(credential: String = DEVICE_CREDENTIAL) = StoredSession(
        endpoint = endpoint,
        host = "bus.example.test",
        credential = credential,
        caDer = byteArrayOf(1, 2, 3),
        deviceLabel = "Test phone",
    )

    fun answer(code: Int, json: String) = answer(code, listOf(HttpHeaders.ContentType to "application/json"), json)

    fun answer(code: Int, headers: List<Pair<String, String>>, body: String) {
        val bytes = Utf8.encode(body)
        answers.addLast(Answer.Respond(code, headers) { ByteReadChannel(bytes) })
    }

    /** An answer whose body is whatever [body] makes when the request arrives (a stream, say). */
    fun answer(code: Int, headers: List<Pair<String, String>>, body: () -> ByteReadChannel) {
        answers.addLast(Answer.Respond(code, headers, body))
    }

    fun dropConnection() {
        answers.addLast(Answer.Drop)
    }

    fun request(): RecordedRequest = requireNotNull(requests.removeFirstOrNull()) { "The client sent no request." }

    override fun close() {
        made.forEach { it.close() }
    }

    private suspend fun MockRequestHandleScope.handle(request: HttpRequestData): HttpResponseData {
        requestCount += 1
        requests.addLast(RecordedRequest.of(request))
        // A request nothing was queued for (a silent retry, say) is answered with an unmistakable status.
        return when (val answer = answers.removeFirstOrNull()) {
            null -> respond(ByteReadChannel(ByteArray(0)), HttpStatusCode.fromValue(UNEXPECTED_REQUEST), Headers.Empty)
            Answer.Drop -> throw IOException("The fake bus dropped the connection.")
            is Answer.Respond -> respond(
                content = answer.body(),
                status = HttpStatusCode.fromValue(answer.code),
                headers = headersOf(*answer.headers.groupBy({ it.first }, { it.second }).toList().toTypedArray()),
            )
        }
    }

    companion object {
        // Made up for the tests; none of these is a real credential.
        const val DEVICE_CREDENTIAL = "test-device-credential"
        const val GRANT = "test-grant"
        const val ENROLLMENT_TOKEN = "test-enrollment-token"
        const val OPERATOR_PASSWORD = "test-operator-password"
        const val UNEXPECTED_REQUEST = 599

        fun message(sequence: Long, channel: String = "announce") =
            """{"seq":$sequence,"id":"m$sequence","channel":"$channel","agent_id":"a1","agent_name":"example-agent",""" +
                """"body":"Example $sequence","kind":"status","reply_to":null,"metadata":{"k":1},""" +
                """"created_at":"2030-01-01T00:00:00Z"}"""
    }
}

/** A request as the fake bus received it, as MockWebServer's `RecordedRequest` shows it. */
internal class RecordedRequest(
    val method: String,
    val url: String,
    /** The encoded path and query, e.g. `/api/mobile/snapshot?limit=100`. */
    val path: String,
    /** Every header sent, the body's Content-Type among them. */
    val headers: List<Pair<String, String>>,
    val body: ByteArray,
    /** The client's own body array when it sent one (not a copy), to see what became of it afterwards. */
    val sentBodyArray: ByteArray?,
    /** The timeouts the request asked its engine for, if any. */
    val timeout: HttpTimeoutConfig? = null,
) {
    val bodyText: String get() = Utf8.decode(body)

    /** The first value sent under [name], as `RecordedRequest.getHeader`. */
    fun getHeader(name: String): String? = headers.firstOrNull { it.first.equals(name, ignoreCase = true) }?.second

    companion object {
        suspend fun of(request: HttpRequestData): RecordedRequest {
            val headers = request.headers.entries().flatMap { (name, values) -> values.map { name to it } }.toMutableList()
            request.body.contentType?.let { headers += HttpHeaders.ContentType to it.toString() }
            request.body.contentLength?.let { headers += HttpHeaders.ContentLength to it.toString() }
            return RecordedRequest(
                method = request.method.value,
                url = request.url.toString(),
                path = request.url.encodedPathAndQuery,
                headers = headers,
                // A copy: for a ByteArrayContent toByteArray() is the sender's own array, which the grant zeroes.
                body = request.body.toByteArray().copyOf(),
                sentBodyArray = (request.body as? ByteArrayContent)?.bytes(),
                timeout = request.getCapabilityOrNull(HttpTimeoutCapability),
            )
        }
    }
}

/** The credential must be in the Authorization header and nowhere else in the request. */
internal fun RecordedRequest.assertCredentialOnlyInAuthorization(credential: String) {
    assertEquals("Bearer $credential", getHeader("Authorization"))
    assertFalse(url.contains(credential), "credential in the URL")
    assertFalse(bodyText.contains(credential), "credential in the body")
    headers.filter { !it.first.equals("Authorization", ignoreCase = true) }.forEach { (name, value) ->
        assertFalse(value.contains(credential), "credential in $name")
    }
}

/** A secret that belongs in the body must not be sent in a header or the URL. */
internal fun RecordedRequest.assertOnlyInBody(secret: String) {
    assertFalse(url.contains(secret), "secret in the URL")
    headers.forEach { (name, value) -> assertFalse(value.contains(secret), "secret in $name") }
    assertTrue(bodyText.contains(secret), "secret missing from the body")
}

/** The body as Moshi reads a `Map`: numbers as doubles. */
@Suppress("UNCHECKED_CAST")
internal fun RecordedRequest.jsonBody(): Map<String, Any?> = WireJson.decodeTree(bodyText) as Map<String, Any?>
