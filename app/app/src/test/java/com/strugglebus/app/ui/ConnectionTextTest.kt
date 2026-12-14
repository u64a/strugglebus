package com.strugglebus.app.ui

import com.strugglebus.app.core.network.ConnectionFailure
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.io.IOException
import java.net.ConnectException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.security.cert.CertificateException
import javax.net.ssl.SSLHandshakeException
import javax.net.ssl.SSLPeerUnverifiedException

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

    @Test
    fun theThreeWaysOfNotReachingTheBusAreToldApart() {
        val cases = mapOf(
            UnknownHostException("bus.example.test") to "Couldn't find the bus by name.",
            ConnectException("refused") to "Found the bus's address but couldn't reach it.",
            SocketTimeoutException("connect timed out") to "Found the bus's address but couldn't reach it.",
            SSLPeerUnverifiedException("Hostname bus.example.test not verified") to "The bus's certificate was refused.",
            SSLHandshakeException("handshake").apply { initCause(CertificateException("untrusted")) } to
                "The bus's certificate was refused.",
        )
        for ((failure, line) in cases) {
            assertEquals(failure.toString(), line, ConnectionFailure.of(failure)?.let(::connectionFailureDescription))
        }
        assertNull(ConnectionFailure.of(IOException("stream reset")))
    }

    @Test
    fun aDropOnOneRouteStaysAPlainInterruptionWhateverTheLaterRoutesDid() {
        // OkHttp's shape: the last route's failure, with the earlier ones suppressed.
        fun lastOf(last: Throwable, vararg earlier: Throwable) = last.apply { earlier.forEach(::addSuppressed) }

        assertNull(ConnectionFailure.of(lastOf(ConnectException("::1 refused"), IOException("unexpected end of stream"))))
        assertEquals(
            ConnectionFailure.UNREACHABLE,
            ConnectionFailure.of(lastOf(ConnectException("::1 refused"), ConnectException("127.0.0.1 refused"))),
        )
        assertEquals(
            ConnectionFailure.CERTIFICATE_REFUSED,
            ConnectionFailure.of(lastOf(ConnectException("refused"), SSLPeerUnverifiedException("other name"))),
        )
    }
}
