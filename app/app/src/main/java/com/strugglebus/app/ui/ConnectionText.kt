package com.strugglebus.app.ui

import com.strugglebus.app.core.network.ConnectionFailure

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

/** What the user is told when the bus can't be reached, for each of the ways that tell apart. */
internal fun connectionFailureDescription(failure: ConnectionFailure): String = when (failure) {
    ConnectionFailure.NAME_NOT_FOUND -> "Couldn't find the bus by name."
    ConnectionFailure.UNREACHABLE -> "Found the bus's address but couldn't reach it."
    ConnectionFailure.CERTIFICATE_REFUSED -> "The bus's certificate was refused."
}
