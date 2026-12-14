package com.strugglebus.app.core.network

sealed interface StreamEnd {
    data object RoutineClosure : StreamEnd
    data class RateLimited(val retryAfterMillis: Long) : StreamEnd
    data class Terminal(val event: String, val detail: String) : StreamEnd
    data class Unauthorized(val detail: String) : StreamEnd
    data class RetryableFailure(val detail: String, val failure: ConnectionFailure? = null) : StreamEnd
    data class ProtocolFailure(val detail: String) : StreamEnd
}

/** True when the bus ended the stream because this phone's credential has ended. */
fun StreamEnd.endsCredential(): Boolean =
    this is StreamEnd.Unauthorized || (this is StreamEnd.Terminal && event == CREDENTIAL_INACTIVE_EVENT)

internal const val CREDENTIAL_INACTIVE_EVENT = "credential_inactive"

sealed interface ReconnectDecision {
    data class Retry(
        val delayMillis: Long,
        val quiet: Boolean,
        val failure: ConnectionFailure? = null,
    ) : ReconnectDecision
    data class Stop(val state: TerminalState, val detail: String) : ReconnectDecision
}

enum class TerminalState {
    FROZEN,
    REVOKED,
    STOPPED,
}

object ReconnectPolicy {
    fun decide(end: StreamEnd, consecutiveFailures: Int): ReconnectDecision = when (end) {
        StreamEnd.RoutineClosure -> ReconnectDecision.Retry(
            delayMillis = ROUTINE_RECONNECT_MILLIS,
            quiet = true,
        )
        is StreamEnd.RateLimited -> ReconnectDecision.Retry(
            delayMillis = end.retryAfterMillis.coerceAtLeast(0L),
            quiet = true,
        )
        is StreamEnd.RetryableFailure -> ReconnectDecision.Retry(
            delayMillis = exponentialDelay(consecutiveFailures),
            quiet = false,
            failure = end.failure,
        )
        is StreamEnd.Unauthorized -> ReconnectDecision.Stop(TerminalState.REVOKED, end.detail)
        is StreamEnd.ProtocolFailure -> ReconnectDecision.Stop(TerminalState.STOPPED, end.detail)
        is StreamEnd.Terminal -> decideTerminal(end, consecutiveFailures)
    }

    /** A terminal event the bus sent by name: frozen and revoked stop; a bus that is away is retried. */
    private fun decideTerminal(end: StreamEnd.Terminal, consecutiveFailures: Int): ReconnectDecision =
        when (end.event) {
            "agent_access_frozen" -> ReconnectDecision.Stop(TerminalState.FROZEN, end.detail)
            CREDENTIAL_INACTIVE_EVENT -> ReconnectDecision.Stop(TerminalState.REVOKED, end.detail)
            "agent_access_unavailable", SseProtocol.SERVER_STOPPING_EVENT -> ReconnectDecision.Retry(
                delayMillis = exponentialDelay(consecutiveFailures),
                quiet = false,
            )
            else -> ReconnectDecision.Stop(TerminalState.STOPPED, end.detail)
        }

    private fun exponentialDelay(consecutiveFailures: Int): Long {
        val exponent = consecutiveFailures.coerceIn(0, 4)
        return (BASE_FAILURE_DELAY_MILLIS shl exponent).coerceAtMost(MAX_FAILURE_DELAY_MILLIS)
    }

    private const val ROUTINE_RECONNECT_MILLIS = 1_000L
    private const val BASE_FAILURE_DELAY_MILLIS = 2_000L
    private const val MAX_FAILURE_DELAY_MILLIS = 30_000L
}
