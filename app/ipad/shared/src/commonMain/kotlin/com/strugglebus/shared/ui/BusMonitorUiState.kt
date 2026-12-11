package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusAgent
import com.strugglebus.shared.model.BusChannel
import com.strugglebus.shared.model.BusMessage

/** Where the monitor's connection to the bus stands, as Android's BusMonitorViewModel names it. */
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

/** What the monitor screen shows; the same fields and defaults as Android's. */
data class BusMonitorUiState(
    val connectionState: ConnectionState = ConnectionState.NOT_ENROLLED,
    val isFrozen: Boolean = false,
    val channels: List<BusChannel> = emptyList(),
    val selectedChannel: String? = null,
    val messages: List<BusMessage> = emptyList(),
    val detail: String? = null,
    val agents: List<BusAgent> = emptyList(),
    /** What the operator typed in the filter box, for example "from:prox-manager disk". */
    val query: String = "",
    /** Older messages fetched on request; kept apart from the live window so it is never trimmed. */
    val history: List<BusMessage> = emptyList(),
    /** Whole-bus search results, newest first, or null when the live feed is showing. */
    val searchResults: List<BusMessage>? = null,
    val historyBusy: Boolean = false,
    val historyNote: String? = null,
)
