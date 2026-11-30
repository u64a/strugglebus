package com.strugglebus.app.core.network

import com.strugglebus.app.core.model.ActionConfirmation
import com.strugglebus.app.core.model.HumanMessageKind
import com.strugglebus.app.core.model.OperatorAction
import com.strugglebus.app.core.network.FakeBus.Companion.GRANT
import com.strugglebus.app.core.network.FakeBus.Companion.OPERATOR_PASSWORD
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * How the clients tell "the bus has ended this phone's credential" from every other refusal. The
 * answers are the bus's own: its device-credential check refuses with 401, `WWW-Authenticate:
 * Bearer` and "invalid mobile credential"; a refused write grant or operator password is a 401
 * with no challenge.
 */
class CredentialEndedAnswersTest {
    private val bus = FakeBus()
    private val reader = MobileApiClient(bus.moshi, clientProvider = bus.clients)
    private val writer = MobileWriteApiClient(bus.moshi, clientProvider = bus.clients)

    @After
    fun stop() = bus.close()

    private fun answerEnded() = bus.answer(
        MockResponse().setResponseCode(401)
            .setHeader("Content-Type", "application/json")
            .setHeader("WWW-Authenticate", "Bearer")
            .setBody("""{"detail":"invalid mobile credential"}"""),
    )

    private fun answerRefused(code: Int, detail: String) = bus.answer(code, """{"detail":"$detail"}""")

    private val confirmation =
        ActionConfirmation("cf1", OperatorAction.ACTIVATE_FREEZE, "system", "global", "agent access", "2030-01-01T00:05:00Z", "e")

    private fun assertEnded(call: suspend () -> Unit) {
        answerEnded()
        val failure = assertThrows(CredentialEndedException::class.java) { runBlocking { call() } }
        assertEquals(401, failure.statusCode)
        assertEquals("invalid mobile credential", failure.message)
    }

    private fun assertNotEnded(code: Int, detail: String, call: suspend () -> Unit) {
        answerRefused(code, detail)
        val failure = assertThrows(ApiException::class.java) { runBlocking { call() } }
        assertFalse("$code $detail read as an ended credential", failure is CredentialEndedException)
        assertEquals(code, failure.statusCode)
    }

    @Test
    fun everyReadSaysSoWhenTheBusHasEndedTheCredential() {
        val session = bus.session()
        assertEnded { reader.status(session) }
        assertEnded { reader.snapshot(session) }
        assertEnded { reader.channels(session) }
        assertEnded { reader.agents(session) }
        assertEnded { reader.history(session, "help", null, null, 10) }
        assertEnded { reader.search(session, "disk", 10) }
        assertEnded { reader.hostsStatus(session) }
    }

    @Test
    fun everyWriteSaysSoWhenTheBusHasEndedTheCredential() {
        val session = bus.session()
        assertEnded { writer.establishGrant(session, "r1", OPERATOR_PASSWORD, "Set up") }
        assertEnded { writer.requestConfirmation(session, "r2", OperatorAction.ACTIVATE_FREEZE, "global") }
        assertEnded { writer.performAction(session, "r3", confirmation, GRANT, "Contain it") }
        assertEnded { writer.postHumanMessage(session, "r4", "hello", HumanMessageKind.CHAT, null, GRANT) }
    }

    @Test
    fun aRefusedGrantOrPasswordIsNotAnEndedCredential() {
        val session = bus.session()
        assertNotEnded(401, "operator password is not valid") {
            writer.establishGrant(session, "r1", OPERATOR_PASSWORD, "Set up")
        }
        assertNotEnded(401, "write grant is not valid for this device") {
            writer.performAction(session, "r3", confirmation, GRANT, "Contain it")
        }
        assertNotEnded(401, "write grant is not valid for this device") {
            writer.postHumanMessage(session, "r4", "hello", HumanMessageKind.CHAT, null, GRANT)
        }
    }

    @Test
    fun aForbiddenAFrozenOrAnUnavailableBusIsNotAnEndedCredential() {
        val session = bus.session()
        assertNotEnded(403, "route declares no capability") { reader.status(session) }
        assertNotEnded(503, "mobile access is unavailable") { reader.status(session) }
        assertNotEnded(503, "agent access is frozen") {
            writer.establishGrant(session, "r1", OPERATOR_PASSWORD, "Set up")
        }
    }

    @Test
    fun onlyA401WithTheBearerChallengeEndsTheCredential() {
        assertTrue(endsCredential(401, "Bearer"))
        assertTrue(endsCredential(401, " bearer realm=\"bus\""))
        assertFalse(endsCredential(401, null))
        assertFalse(endsCredential(401, "Basic"))
        assertFalse(endsCredential(403, "Bearer"))
        assertFalse(endsCredential(503, "Bearer"))
    }

    @Test
    fun aStreamEndsTheCredentialOnlyWhenRefusedOrToldTheCredentialIsInactive() {
        assertTrue(StreamEnd.Unauthorized("invalid mobile credential").endsCredential())
        assertTrue(StreamEnd.Terminal("credential_inactive", "authenticated credential is inactive").endsCredential())
        assertFalse(StreamEnd.Terminal("agent_access_frozen", "frozen").endsCredential())
        assertFalse(StreamEnd.Terminal("agent_access_unavailable", "storage").endsCredential())
        assertFalse(StreamEnd.Terminal("server_stopping", "restart").endsCredential())
        assertFalse(StreamEnd.RetryableFailure("offline").endsCredential())
        assertFalse(StreamEnd.RateLimited(1_000).endsCredential())
        assertFalse(StreamEnd.ProtocolFailure("bad frame").endsCredential())
        assertFalse(StreamEnd.RoutineClosure.endsCredential())
    }
}
