package com.strugglebus.shared.ui

import kotlin.test.Test
import kotlin.test.assertEquals

class ConnectionTextTest {
    @Test
    fun eachStateHasItsLine() {
        val expected = mapOf(
            ConnectionState.NOT_ENROLLED to "not enrolled",
            ConnectionState.ENROLLING to "enrolling",
            ConnectionState.ENROLLMENT_STRANDED to "enrollment stranded",
            ConnectionState.LOADING_SNAPSHOT to "Loading cold-start snapshot",
            ConnectionState.CONNECTING to "Opening activity stream",
            ConnectionState.CONNECTED to "Connected",
            ConnectionState.RECONNECTING to "Reconnecting from the last accepted sequence",
            ConnectionState.FROZEN to "Agent access frozen",
            ConnectionState.REVOKED to "Mobile credential inactive",
            ConnectionState.STOPPED to "Activity stream stopped",
        )

        assertEquals(ConnectionState.entries.toSet(), expected.keys, "every state is listed")
        for ((state, line) in expected) {
            assertEquals(line, connectionDescription(state), state.name)
        }
    }
}
