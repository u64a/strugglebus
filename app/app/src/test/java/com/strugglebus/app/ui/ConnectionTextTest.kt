package com.strugglebus.app.ui

import org.junit.Assert.assertEquals
import org.junit.Test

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

        assertEquals("every state is listed", ConnectionState.entries.toSet(), expected.keys)
        for ((state, line) in expected) {
            assertEquals(state.name, line, connectionDescription(state))
        }
    }
}
