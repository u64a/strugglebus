package com.strugglebus.app.core.network

import com.squareup.moshi.JsonDataException
import com.squareup.moshi.JsonEncodingException
import com.strugglebus.app.core.model.ActionConfirmation
import com.strugglebus.app.core.model.EnrollmentKind
import com.strugglebus.app.core.model.EnrollmentRequest
import com.strugglebus.app.core.model.HumanChannel
import com.strugglebus.app.core.model.HumanMessageKind
import com.strugglebus.app.core.model.OperatorAction
import com.strugglebus.app.core.network.FakeBus.Companion.DEVICE_CREDENTIAL
import com.strugglebus.app.core.network.FakeBus.Companion.GRANT
import com.strugglebus.app.core.network.FakeBus.Companion.OPERATOR_PASSWORD
import com.strugglebus.app.core.network.FakeBus.Companion.message
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Ignore
import org.junit.Test
import java.io.IOException

/** Every write call against a fake bus: what it sends, and what it makes of each answer. */
class MobileWriteApiClientCallsTest {
    private val bus = FakeBus()
    private val client = MobileWriteApiClient(bus.moshi, clientProvider = bus.clients)

    @After
    fun stop() = bus.close()

    /** Every write is a JSON POST with the device credential in Authorization only. */
    private fun RecordedRequest.assertJsonPost(path: String) {
        assertEquals("POST", method)
        assertEquals(path, this.path)
        assertEquals("application/json", getHeader("Accept"))
        assertTrue(getHeader("Content-Type")!!.startsWith("application/json"))
        assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
    }

    private fun assertRefused(code: Int, call: suspend () -> Unit) {
        bus.answer(code, """{"detail":"refused with $code"}""")
        val failure = assertThrows(ApiException::class.java) { runBlocking { call() } }
        assertEquals(code, failure.statusCode)
        assertEquals("refused with $code", failure.message)
    }

    // ---- Grant ----

    private suspend fun grant() = client.establishGrant(bus.session(), "req-1", OPERATOR_PASSWORD, "Set up the phone")

    @Test
    fun aGrantSendsThePasswordOnlyInTheBody() {
        bus.answer(201, """{"device_id":"d1","grant_secret":"$GRANT","guidance":"g"}""")

        val result = runBlocking { grant() }

        val request = bus.request()
        request.assertJsonPost("/api/mobile/grants")
        request.assertOnlyInBody(OPERATOR_PASSWORD)
        assertEquals(
            mapOf("request_id" to "req-1", "operator_password" to OPERATOR_PASSWORD, "reason" to "Set up the phone"),
            request.jsonBody(bus.moshi),
        )
        assertEquals("d1", result.deviceId)
        assertEquals(GRANT, result.grantSecret)
    }

    @Test
    fun grantErrorsCarryTheBusesCodeAndDetail() {
        for (code in listOf(401, 422, 503)) assertRefused(code) { grant() }
    }

    @Test
    fun aGrantAnsweredWithAnythingBut201IsRefused() {
        bus.answer(200, """{"device_id":"d1","grant_secret":"$GRANT","guidance":"g"}""")

        assertEquals(200, assertThrows(ApiException::class.java) { runBlocking { grant() } }.statusCode)
    }

    @Test
    fun anIncompleteGrantIsRefused() {
        bus.answer(201, """{"device_id":"d1","grant_secret":"","guidance":"g"}""")
        assertThrows(IllegalArgumentException::class.java) { runBlocking { grant() } }
        bus.answer(201, """{"device_id":" ","grant_secret":"$GRANT","guidance":"g"}""")
        assertThrows(IllegalArgumentException::class.java) { runBlocking { grant() } }
    }

    @Test
    fun aMalformedGrantAnswerIsRefused() {
        bus.answer(201, "{not json")
        assertThrows(JsonEncodingException::class.java) { runBlocking { grant() } }
        bus.answer(201, """{"device_id":"d1",""")
        assertThrows(java.io.EOFException::class.java) { runBlocking { grant() } }
        bus.answer(201, "null")
        assertEquals(
            "Response body is empty.",
            assertThrows(IllegalStateException::class.java) { runBlocking { grant() } }.message,
        )
    }

    @Test
    fun aDroppedGrantFailsAsAnIoError() {
        bus.dropConnection()
        assertThrows(IOException::class.java) { runBlocking { grant() } }
    }

    // ---- Confirmation ----

    private val confirmed =
        """{"confirmation_id":"cf1","action":"block-agent","target_kind":"agent","target_id":"a1",""" +
            """"target_label":"example-agent","expires_at":"2030-01-01T00:05:00Z","effect":"Blocks it."}"""

    private suspend fun confirm() = client.requestConfirmation(bus.session(), "req-2", OperatorAction.BLOCK_AGENT, "a1")

    @Test
    fun aConfirmationSendsTheExactActionAndTargetAndMapsTheAnswer() {
        bus.answer(201, confirmed)

        val confirmation = runBlocking { confirm() }

        val request = bus.request()
        request.assertJsonPost("/api/mobile/confirmations")
        assertEquals(
            mapOf("request_id" to "req-2", "action" to "block-agent", "target_id" to "a1"),
            request.jsonBody(bus.moshi),
        )
        assertEquals(
            ActionConfirmation("cf1", OperatorAction.BLOCK_AGENT, "agent", "a1", "example-agent", "2030-01-01T00:05:00Z", "Blocks it."),
            confirmation,
        )
    }

    @Test
    fun aConfirmationForAnotherActionOrTargetIsRefused() {
        bus.answer(201, confirmed.replace("\"block-agent\"", "\"revoke-device\""))
        assertThrows(IllegalArgumentException::class.java) { runBlocking { confirm() } }
        bus.answer(201, confirmed.replace("\"target_id\":\"a1\"", "\"target_id\":\"a2\""))
        assertThrows(IllegalArgumentException::class.java) { runBlocking { confirm() } }
    }

    @Test
    fun confirmationErrorsCarryTheBusesCodeAndDetail() {
        for (code in listOf(401, 404, 409, 422)) assertRefused(code) { confirm() }
    }

    @Test
    fun aMalformedConfirmationIsRefused() {
        bus.answer(201, """{"confirmation_id":"cf1"}""")
        assertThrows(JsonDataException::class.java) { runBlocking { confirm() } }
    }

    @Test
    fun aDroppedConfirmationFailsAsAnIoError() {
        bus.dropConnection()
        assertThrows(IOException::class.java) { runBlocking { confirm() } }
    }

    // ---- Action ----

    private val confirmation =
        ActionConfirmation("cf1", OperatorAction.ACTIVATE_FREEZE, "system", "global", "agent access", "2030-01-01T00:05:00Z", "e")

    private val applied =
        """{"action":"activate-freeze","target_id":"global","target_label":"agent access","applied":true,"detail":"Frozen."}"""

    private suspend fun act() = client.performAction(bus.session(), "req-3", confirmation, GRANT, "Contain it")

    @Test
    fun anActionSendsTheConfirmationAndTheGrantOnlyInTheBody() {
        bus.answer(200, applied)

        val result = runBlocking { act() }

        val request = bus.request()
        request.assertJsonPost("/api/mobile/actions")
        request.assertOnlyInBody(GRANT)
        assertEquals(
            mapOf(
                "request_id" to "req-3",
                "confirmation_id" to "cf1",
                "action" to "activate-freeze",
                "target_id" to "global",
                "grant_secret" to GRANT,
                "reason" to "Contain it",
            ),
            request.jsonBody(bus.moshi),
        )
        assertEquals(OperatorAction.ACTIVATE_FREEZE, result.action)
        assertEquals("global", result.targetId)
        assertEquals("agent access", result.targetLabel)
        assertTrue(result.applied)
        assertEquals("Frozen.", result.detail)
    }

    @Test
    fun anActionAnswerForAnotherActionOrTargetIsRefused() {
        bus.answer(200, applied.replace("activate-freeze", "clear-freeze"))
        assertThrows(IllegalArgumentException::class.java) { runBlocking { act() } }
        bus.answer(200, applied.replace("\"target_id\":\"global\"", "\"target_id\":\"other\""))
        assertThrows(IllegalArgumentException::class.java) { runBlocking { act() } }
    }

    @Test
    fun actionErrorsCarryTheBusesCodeAndDetail() {
        for (code in listOf(401, 404, 409, 422)) assertRefused(code) { act() }
    }

    @Test
    fun anActionAnswered201IsRefused() {
        bus.answer(201, applied)

        assertEquals(201, assertThrows(ApiException::class.java) { runBlocking { act() } }.statusCode)
    }

    @Test
    fun aMalformedActionAnswerIsRefused() {
        bus.answer(200, "[]")
        assertThrows(JsonDataException::class.java) { runBlocking { act() } }
    }

    @Test
    fun aDroppedActionFailsAsAnIoError() {
        bus.dropConnection()
        assertThrows(IOException::class.java) { runBlocking { act() } }
    }

    // ---- Post in #humans ----

    private suspend fun postHuman() =
        client.postHumanMessage(bus.session(), "req-4", "Can you rebase?", HumanMessageKind.QUESTION, 42, GRANT)

    @Test
    fun aHumanPostSendsTheMessageAndTheGrantOnlyInTheBody() {
        bus.answer(201, message(43, HumanChannel.NAME))

        val posted = runBlocking { postHuman() }

        val request = bus.request()
        request.assertJsonPost("/api/mobile/humans/messages")
        request.assertOnlyInBody(GRANT)
        assertEquals(
            mapOf("request_id" to "req-4", "body" to "Can you rebase?", "kind" to "question", "reply_to" to 42.0, "grant_secret" to GRANT),
            request.jsonBody(bus.moshi),
        )
        assertEquals(43L, posted.sequence)
        assertEquals(HumanChannel.NAME, posted.channel)
        assertEquals("Example 43", posted.body)
    }

    @Test
    fun aPostPlacedOutsideHumansIsRefused() {
        bus.answer(201, message(43, "announce"))

        assertThrows(IllegalArgumentException::class.java) { runBlocking { postHuman() } }
    }

    @Test
    fun humanPostErrorsCarryTheBusesCodeAndDetail() {
        for (code in listOf(400, 401, 409, 413)) assertRefused(code) { postHuman() }
    }

    @Test
    fun aMalformedHumanPostAnswerIsRefused() {
        bus.answer(201, "<html>")
        assertThrows(JsonEncodingException::class.java) { runBlocking { postHuman() } }
    }

    @Test
    fun aDroppedHumanPostFailsAsAnIoError() {
        bus.dropConnection()
        assertThrows(IOException::class.java) { runBlocking { postHuman() } }
    }

    // ---- Enrollments ----

    private suspend fun enroll(kind: EnrollmentKind) =
        client.createEnrollment(bus.session(), "req-5", EnrollmentRequest(kind, "new-name", "extra", "Onboard it"), GRANT)

    @Test
    fun anAgentEnrollmentSendsNameAndDescriptionAndReturnsThePackage() {
        bus.answer(201, """{"enrollment_id":"e1","agent_name":"new-name","expires_at":"2030-01-02T00:00:00Z","package":"PKG"}""")

        val outcome = runBlocking { enroll(EnrollmentKind.AGENT) }

        val request = bus.request()
        request.assertJsonPost("/api/mobile/enrollments/agents")
        request.assertOnlyInBody(GRANT)
        assertEquals(
            mapOf("request_id" to "req-5", "name" to "new-name", "description" to "extra", "reason" to "Onboard it", "grant_secret" to GRANT),
            request.jsonBody(bus.moshi),
        )
        assertEquals("Onboarding package for new-name", outcome.title)
        assertEquals("Single use. Expires 2030-01-02T00:00:00Z. Hand it to the agent privately.", outcome.detail)
        assertEquals("PKG", outcome.secret)
    }

    @Test
    fun aServicePrincipalEnrollmentSendsItsPrefixAndShowsTheSecretOnce() {
        bus.answer(
            201,
            """{"service_principal_id":"s1","name":"new-name","agent_name_prefix":"extra","secret_issued":true,"credential_secret":"SP"}""",
        )

        val outcome = runBlocking { enroll(EnrollmentKind.SERVICE_PRINCIPAL) }

        val request = bus.request()
        request.assertJsonPost("/api/mobile/enrollments/service-principals")
        assertEquals(
            mapOf("request_id" to "req-5", "name" to "new-name", "agent_name_prefix" to "extra", "reason" to "Onboard it", "grant_secret" to GRANT),
            request.jsonBody(bus.moshi),
        )
        assertEquals("Service principal new-name", outcome.title)
        assertEquals("It can create short-lived worker agents named extra-*. This credential is shown once.", outcome.detail)
        assertEquals("SP", outcome.secret)
    }

    @Test
    fun aRepeatedServicePrincipalSaysTheSecretWillNotBeShownAgain() {
        val repeat = """{"service_principal_id":"s1","name":"new-name","agent_name_prefix":"extra","secret_issued":false,"credential_secret":null}"""
        for (code in listOf(201, 200)) {
            bus.answer(code, repeat)

            val outcome = runBlocking { enroll(EnrollmentKind.SERVICE_PRINCIPAL) }

            assertNull(outcome.secret)
            assertTrue(outcome.detail.startsWith("The bus had already created this one"))
        }
    }

    @Test
    fun aDeviceEnrollmentSendsTheLabelAndReturnsThePayload() {
        bus.answer(201, """{"device_label":"new-name","expires_at":"2030-01-02T00:00:00Z","payload":"QR"}""")

        val outcome = runBlocking { enroll(EnrollmentKind.DEVICE) }

        val request = bus.request()
        request.assertJsonPost("/api/mobile/enrollments/devices")
        assertEquals(
            mapOf("request_id" to "req-5", "label" to "new-name", "reason" to "Onboard it", "grant_secret" to GRANT),
            request.jsonBody(bus.moshi),
        )
        assertEquals("Enrollment for new-name", outcome.title)
        assertEquals("Single use. Expires 2030-01-02T00:00:00Z. Paste it into the app on the new device.", outcome.detail)
        assertEquals("QR", outcome.secret)
    }

    @Test
    fun enrollmentErrorsCarryTheBusesCodeAndDetail() {
        for (kind in EnrollmentKind.entries) {
            for (code in listOf(401, 409, 422, 503)) assertRefused(code) { enroll(kind) }
        }
    }

    @Test
    fun agentAndDeviceEnrollmentsAnswered200AreRefused() {
        for (kind in listOf(EnrollmentKind.AGENT, EnrollmentKind.DEVICE)) {
            bus.answer(200, "{}")
            assertEquals(200, assertThrows(ApiException::class.java) { runBlocking { enroll(kind) } }.statusCode)
        }
    }

    @Test
    fun aMalformedEnrollmentAnswerIsRefused() {
        for (kind in EnrollmentKind.entries) {
            bus.answer(201, "{}")
            assertThrows(JsonDataException::class.java) { runBlocking { enroll(kind) } }
        }
    }

    @Test
    fun aDroppedEnrollmentFailsAsAnIoError() {
        // Each on a connection of its own: a dropped connection is never reused.
        for (kind in EnrollmentKind.entries) {
            bus.dropConnection()
            assertThrows(IOException::class.java) { runBlocking { enroll(kind) } }
        }
    }

    /**
     * MOBILE_API.md: "The client never automatically retries a write." But when a connection the
     * client has used before drops after the bus has read the request, OkHttp (whose
     * retryOnConnectionFailure is on in the pinned client too) sends the same POST again on a new
     * connection. A spent confirmation or a repeated enrollment then turns a write that was
     * applied into an apparent failure, or loses a secret shown once. Enable this when fixed.
     */
    @Ignore("Found by B-78a: OkHttp resends a write when a pooled connection drops. Not fixed here; see the PR.")
    @Test
    fun aWriteIsNeverSentAgainWhenAReusedConnectionDrops() {
        bus.answer(200, applied)
        runBlocking { act() }
        bus.dropConnection()

        val failure = runCatching { runBlocking { act() } }.exceptionOrNull()

        assertEquals("requests the bus received for two calls", 2, bus.requestCount)
        assertTrue(failure is IOException)
    }
}
