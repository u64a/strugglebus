package com.strugglebus.app.core.network

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** When the phone gives up on the bus, and when it keeps trying. */
class ReconnectPolicyStopTest {
    @Test
    fun aRejectedCredentialStopsAsRevokedWithTheBusReason() {
        val decision = ReconnectPolicy.decide(StreamEnd.Unauthorized("credential revoked"), 0)

        assertEquals(ReconnectDecision.Stop(TerminalState.REVOKED, "credential revoked"), decision)
    }

    @Test
    fun aProtocolFailureStopsRatherThanRetrying() {
        val decision = ReconnectPolicy.decide(StreamEnd.ProtocolFailure("bad frame"), 0)

        assertEquals(ReconnectDecision.Stop(TerminalState.STOPPED, "bad frame"), decision)
    }

    @Test
    fun anUnknownTerminalEventStops() {
        val decision = ReconnectPolicy.decide(StreamEnd.Terminal("something_new", "why"), 0)

        assertEquals(ReconnectDecision.Stop(TerminalState.STOPPED, "why"), decision)
    }

    @Test
    fun theFreezeAndRevokedEventsKeepTheirDetail() {
        assertEquals(
            ReconnectDecision.Stop(TerminalState.FROZEN, "frozen by operator"),
            ReconnectPolicy.decide(StreamEnd.Terminal("agent_access_frozen", "frozen by operator"), 0),
        )
        assertEquals(
            ReconnectDecision.Stop(TerminalState.REVOKED, "inactive"),
            ReconnectPolicy.decide(StreamEnd.Terminal("credential_inactive", "inactive"), 0),
        )
    }

    @Test
    fun accessUnavailableIsRetriedWithBackOff() {
        val decision = ReconnectPolicy.decide(StreamEnd.Terminal("agent_access_unavailable", "busy"), 0)
            as ReconnectDecision.Retry

        assertEquals(2_000L, decision.delayMillis)
        assertFalse(decision.quiet)
    }

    @Test
    fun backOffIsCappedAtThirtySeconds() {
        assertEquals(30_000L, (ReconnectPolicy.decide(StreamEnd.RetryableFailure("x"), 4) as ReconnectDecision.Retry).delayMillis)
        assertEquals(30_000L, (ReconnectPolicy.decide(StreamEnd.RetryableFailure("x"), 99) as ReconnectDecision.Retry).delayMillis)
        assertEquals(2_000L, (ReconnectPolicy.decide(StreamEnd.RetryableFailure("x"), -3) as ReconnectDecision.Retry).delayMillis)
    }

    @Test
    fun aNegativeRetryAfterIsRetriedAtOnceAndQuietly() {
        val decision = ReconnectPolicy.decide(StreamEnd.RateLimited(-5_000L), 0) as ReconnectDecision.Retry

        assertEquals(0L, decision.delayMillis)
        assertTrue(decision.quiet)
    }
}
