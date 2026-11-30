package com.strugglebus.app.ui

/** The line the monitor shows under the connection badge for each connection state. */
internal fun connectionDescription(state: ConnectionState): String = when (state) {
    ConnectionState.LOADING_SNAPSHOT -> "Loading cold-start snapshot"
    ConnectionState.CONNECTING -> "Opening activity stream"
    ConnectionState.CONNECTED -> "Connected"
    ConnectionState.RECONNECTING -> "Reconnecting from the last accepted sequence"
    ConnectionState.FROZEN -> "Agent access frozen"
    ConnectionState.REVOKED -> "Mobile credential inactive"
    ConnectionState.STOPPED -> "Activity stream stopped"
    else -> state.name.replace('_', ' ').lowercase()
}
