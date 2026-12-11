package com.strugglebus.shared.network

import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.network.FakeBus.Companion.GRANT
import com.strugglebus.shared.network.FakeBus.Companion.OPERATOR_PASSWORD
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * How the API tells "the bus has ended this device's credential" from every other refusal. The
 * answers are the bus's own: its device-credential check refuses with 401, `WWW-Authenticate:
 * Bearer` and "invalid mobile credential"; a refused write grant or operator password is a 401
 * with no challenge.
 *
 * Ported from Android. The iPad API has only two writes (the grant and the #humans post), so the
 * confirmation and action calls of Android's cases are left out.
 */
class CredentialEndedAnswersTest {
    private val bus = FakeBus()
    private val reader = MobileApi(bus.clients)
    private val writer = reader

    @AfterTest
    fun stop() {
        reader.close()
        bus.close()
    }

    private fun answerEnded() = bus.answer(
        401,
        listOf("Content-Type" to "application/json", "WWW-Authenticate" to "Bearer"),
        """{"detail":"invalid mobile credential"}""",
    )

    private fun answerRefused(code: Int, detail: String) = bus.answer(code, """{"detail":"$detail"}""")

    private suspend fun assertEnded(call: suspend () -> Unit) {
        answerEnded()
        val failure = assertFailsWith<CredentialEndedException> { call() }
        assertEquals(401, failure.statusCode)
        assertEquals("invalid mobile credential", failure.message)
    }

    private suspend fun assertNotEnded(code: Int, detail: String, call: suspend () -> Unit) {
        answerRefused(code, detail)
        val failure = assertFailsWith<ApiException> { call() }
        assertFalse(failure is CredentialEndedException, "$code $detail read as an ended credential")
        assertEquals(code, failure.statusCode)
    }

    @Test
    fun everyReadSaysSoWhenTheBusHasEndedTheCredential() = runTest {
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
    fun everyWriteSaysSoWhenTheBusHasEndedTheCredential() = runTest {
        val session = bus.session()
        assertEnded { writer.establishGrant(session, "r1", OPERATOR_PASSWORD.toCharArray(), "Set up") }
        assertEnded { writer.postHumanMessage(session, "r4", "hello", HumanMessageKind.CHAT, null, GRANT) }
    }

    @Test
    fun aRefusedGrantOrPasswordIsNotAnEndedCredential() = runTest {
        val session = bus.session()
        assertNotEnded(401, "operator password is not valid") {
            writer.establishGrant(session, "r1", OPERATOR_PASSWORD.toCharArray(), "Set up")
        }
        assertNotEnded(401, "write grant is not valid for this device") {
            writer.postHumanMessage(session, "r4", "hello", HumanMessageKind.CHAT, null, GRANT)
        }
    }

    @Test
    fun aForbiddenAFrozenOrAnUnavailableBusIsNotAnEndedCredential() = runTest {
        val session = bus.session()
        assertNotEnded(403, "route declares no capability") { reader.status(session) }
        assertNotEnded(503, "mobile access is unavailable") { reader.status(session) }
        assertNotEnded(503, "agent access is frozen") {
            writer.establishGrant(session, "r1", OPERATOR_PASSWORD.toCharArray(), "Set up")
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
