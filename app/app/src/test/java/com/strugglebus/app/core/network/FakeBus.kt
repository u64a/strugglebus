package com.strugglebus.app.core.network

import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import com.strugglebus.app.core.security.StoredMobileSession
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.QueueDispatcher
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import java.io.Closeable
import java.util.concurrent.TimeUnit

/**
 * A fake bus on plain HTTP for the clients' tests. The clients are handed a
 * [PinnedHttpClientProvider] whose factory makes a plain [OkHttpClient]; in the app the provider's
 * default factory, which pins the bus's CA, is used and nothing here changes it.
 */
internal class FakeBus : Closeable {
    private val server = MockWebServer().apply {
        // A request nothing was queued for (a silent retry, say) is answered with an unmistakable
        // status instead of waiting out the client's read timeout.
        (dispatcher as QueueDispatcher).setFailFast(MockResponse().setResponseCode(UNEXPECTED_REQUEST))
        start()
    }

    val endpoint: String = server.url("/").toString()
    val moshi: Moshi = Moshi.Builder().add(KotlinJsonAdapterFactory()).build()
    val clients = PinnedHttpClientProvider { OkHttpClient() }

    fun session(credential: String = DEVICE_CREDENTIAL) = StoredMobileSession(
        endpoint = endpoint,
        credential = credential,
        caDer = byteArrayOf(1, 2, 3),
        lastAcceptedSequence = 0,
    )

    fun answer(code: Int, json: String) {
        server.enqueue(
            MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(json),
        )
    }

    fun answer(response: MockResponse) = server.enqueue(response)

    /**
     * The bus reads the request and drops the connection without answering. (DISCONNECT_AT_START
     * is not used: MockWebServer honours it only on a new connection, and on a pooled one it
     * answers an empty 200 instead.)
     */
    fun dropConnection() {
        server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST))
    }

    fun request(): RecordedRequest = requireNotNull(server.takeRequest(5, TimeUnit.SECONDS)) {
        "The client sent no request."
    }

    val requestCount: Int get() = server.requestCount

    override fun close() = server.shutdown()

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

/** The credential must be in the Authorization header and nowhere else in the request. */
internal fun RecordedRequest.assertCredentialOnlyInAuthorization(credential: String) {
    org.junit.Assert.assertEquals("Bearer $credential", getHeader("Authorization"))
    org.junit.Assert.assertFalse("credential in the URL", requestUrl.toString().contains(credential))
    org.junit.Assert.assertFalse("credential in the body", body.clone().readUtf8().contains(credential))
    headers.filter { it.first != "Authorization" }.forEach { (name, value) ->
        org.junit.Assert.assertFalse("credential in $name", value.contains(credential))
    }
}

/** A secret that belongs in the body must not be sent in a header or the URL. */
internal fun RecordedRequest.assertOnlyInBody(secret: String) {
    org.junit.Assert.assertFalse("secret in the URL", requestUrl.toString().contains(secret))
    headers.forEach { (name, value) -> org.junit.Assert.assertFalse("secret in $name", value.contains(secret)) }
    org.junit.Assert.assertTrue("secret missing from the body", body.clone().readUtf8().contains(secret))
}

@Suppress("UNCHECKED_CAST")
internal fun RecordedRequest.jsonBody(moshi: Moshi): Map<String, Any?> =
    moshi.adapter(Map::class.java).fromJson(body.clone().readUtf8()) as Map<String, Any?>
