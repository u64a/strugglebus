package com.strugglebus.shared.ui.port

// STAND-IN until busdev-app1's port of MonitorLogic and ConnectionText lands on app/ipad-shared
// (B-144-1). Delete this file and switch the imports when it does.

import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.network.ReconnectDecision
import com.strugglebus.shared.network.ReconnectPolicy
import com.strugglebus.shared.network.StreamEnd

enum class ConnectionState {
    NOT_ENROLLED,
    ENROLLING,
    ENROLLMENT_STRANDED,
    LOADING_SNAPSHOT,
    CONNECTING,
    CONNECTED,
    RECONNECTING,
    FROZEN,
    REVOKED,
    STOPPED,
}

/** The line shown under the connection badge for each connection state (Android's ConnectionText). */
fun connectionDescription(state: ConnectionState): String = when (state) {
    ConnectionState.LOADING_SNAPSHOT -> "Loading cold-start snapshot"
    ConnectionState.CONNECTING -> "Opening activity stream"
    ConnectionState.CONNECTED -> "Connected"
    ConnectionState.RECONNECTING -> "Reconnecting from the last accepted sequence"
    ConnectionState.FROZEN -> "Agent access frozen"
    ConnectionState.REVOKED -> "Mobile credential inactive"
    ConnectionState.STOPPED -> "Activity stream stopped"
    else -> state.name.replace('_', ' ').lowercase()
}

class MonitorRetryState {
    var consecutiveFailures: Int = 0
        private set

    fun onMessage() {
        consecutiveFailures = 0
    }

    fun decide(end: StreamEnd): ReconnectDecision =
        ReconnectPolicy.decide(end, consecutiveFailures).also { decision ->
            if (decision is ReconnectDecision.Retry && !decision.quiet) consecutiveFailures += 1
        }
}

object MonitorLogic {
    fun mergeMessages(current: List<BusMessage>, incoming: BusMessage, limit: Int): List<BusMessage> =
        (listOf(incoming) + current)
            .distinctBy(BusMessage::sequence)
            .sortedByDescending(BusMessage::sequence)
            .take(limit)
}
