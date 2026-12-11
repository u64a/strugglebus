package com.strugglebus.shared.network

import com.strugglebus.shared.json.JsonEncodingException
import com.strugglebus.shared.model.HumanChannel
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.network.FakeBus.Companion.DEVICE_CREDENTIAL
import com.strugglebus.shared.network.FakeBus.Companion.GRANT
import com.strugglebus.shared.network.FakeBus.Companion.OPERATOR_PASSWORD
import com.strugglebus.shared.network.FakeBus.Companion.message
import kotlinx.coroutines.test.runTest
import kotlinx.io.EOFException
import kotlinx.io.IOException
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/**
 * Every write call against a fake bus: what it sends, and what it makes of each answer.
 *
 * Ported from Android for the two writes the iPad API has: the grant and the #humans post.
 */
class MobileWriteApiClientCallsTest {
    private val bus = FakeBus()
    private val client = MobileApi(bus.clients)

    @AfterTest
    fun stop() {
        client.close()
        bus.close()
    }

    /** Every write is a JSON POST with the device credential in Authorization only. */
    private fun RecordedRequest.assertJsonPost(path: String) {
        assertEquals("POST", method)
        assertEquals(path, this.path)
        assertEquals("application/json", getHeader("Accept"))
        assertTrue(getHeader("Content-Type")!!.startsWith("application/json"))
        assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
    }

    private suspend fun assertRefused(code: Int, call: suspend () -> Unit) {
        bus.answer(code, """{"detail":"refused with $code"}""")
        val failure = assertFailsWith<ApiException> { call() }
        assertEquals(code, failure.statusCode)
        assertEquals("refused with $code", failure.message)
    }

    // ---- Grant ----

    private suspend fun grant() =
        client.establishGrant(bus.session(), "req-1", OPERATOR_PASSWORD.toCharArray(), "Set up the phone")

    @Test
    fun aGrantSendsThePasswordOnlyInTheBody() = runTest {
        bus.answer(201, """{"device_id":"d1","grant_secret":"$GRANT","guidance":"g"}""")

        val result = grant()

        val request = bus.request()
        request.assertJsonPost("/api/mobile/grants")
        request.assertOnlyInBody(OPERATOR_PASSWORD)
        assertEquals(
            mapOf("request_id" to "req-1", "operator_password" to OPERATOR_PASSWORD, "reason" to "Set up the phone"),
            request.jsonBody(),
        )
        assertEquals("d1", result.deviceId)
        assertEquals(GRANT, result.grantSecret)
    }

    @Test
    fun grantErrorsCarryTheBusesCodeAndDetail() = runTest {
        for (code in listOf(401, 422, 503)) assertRefused(code) { grant() }
    }

    @Test
    fun aGrantAnsweredWithAnythingBut201IsRefused() = runTest {
        bus.answer(200, """{"device_id":"d1","grant_secret":"$GRANT","guidance":"g"}""")

        assertEquals(200, assertFailsWith<ApiException> { grant() }.statusCode)
    }

    @Test
    fun anIncompleteGrantIsRefused() = runTest {
        bus.answer(201, """{"device_id":"d1","grant_secret":"","guidance":"g"}""")
        assertFailsWith<IllegalArgumentException> { grant() }
        bus.answer(201, """{"device_id":" ","grant_secret":"$GRANT","guidance":"g"}""")
        assertFailsWith<IllegalArgumentException> { grant() }
    }

    @Test
    fun aMalformedGrantAnswerIsRefused() = runTest {
        bus.answer(201, "{not json")
        assertFailsWith<JsonEncodingException> { grant() }
        bus.answer(201, """{"device_id":"d1",""")
        assertFailsWith<EOFException> { grant() }
        bus.answer(201, "null")
        assertEquals(
            "Response body is empty.",
            assertFailsWith<IllegalStateException> { grant() }.message,
        )
    }

    @Test
    fun aDroppedGrantFailsAsAnIoError() = runTest {
        bus.dropConnection()
        assertFailsWith<IOException> { grant() }
    }

    // ---- Post in #humans ----

    private suspend fun postHuman() =
        client.postHumanMessage(bus.session(), "req-4", "Can you rebase?", HumanMessageKind.QUESTION, 42, GRANT)

    @Test
    fun aHumanPostSendsTheMessageAndTheGrantOnlyInTheBody() = runTest {
        bus.answer(201, message(43, HumanChannel.NAME))

        val posted = postHuman()

        val request = bus.request()
        request.assertJsonPost("/api/mobile/humans/messages")
        request.assertOnlyInBody(GRANT)
        assertEquals(
            mapOf("request_id" to "req-4", "body" to "Can you rebase?", "kind" to "question", "reply_to" to 42.0, "grant_secret" to GRANT),
            request.jsonBody(),
        )
        assertEquals(43L, posted.sequence)
        assertEquals(HumanChannel.NAME, posted.channel)
        assertEquals("Example 43", posted.body)
    }

    @Test
    fun aPostPlacedOutsideHumansIsRefused() = runTest {
        bus.answer(201, message(43, "announce"))

        assertFailsWith<IllegalArgumentException> { postHuman() }
    }

    @Test
    fun humanPostErrorsCarryTheBusesCodeAndDetail() = runTest {
        for (code in listOf(400, 401, 409, 413)) assertRefused(code) { postHuman() }
    }

    @Test
    fun aMalformedHumanPostAnswerIsRefused() = runTest {
        bus.answer(201, "<html>")
        assertFailsWith<JsonEncodingException> { postHuman() }
    }

    @Test
    fun aDroppedHumanPostFailsAsAnIoError() = runTest {
        bus.dropConnection()
        assertFailsWith<IOException> { postHuman() }
    }

    /**
     * MOBILE_API.md: "The client never automatically retries a write." When a connection the
     * client has used before drops after the bus has read the request, the POST is not sent
     * again, and the failure says the app cannot tell whether the bus applied it.
     * (Android's case uses the operator action, which the iPad API does not have; the #humans
     * post is the same kind of write.)
     */
    @Test
    fun aWriteIsNeverSentAgainWhenAReusedConnectionDrops() = runTest {
        bus.answer(201, message(43, HumanChannel.NAME))
        postHuman()
        bus.dropConnection()

        val failure = runCatching { postHuman() }.exceptionOrNull()

        assertEquals(2, bus.requestCount, "requests the bus received for two calls")
        assertTrue(failure is IOException)
        assertTrue(failure is WriteOutcomeUnknownException)
        assertTrue(failure.message!!.contains("cannot tell whether the bus applied this"))
        assertTrue(failure.message!!.contains("Refresh and check before trying again"))
    }
}
