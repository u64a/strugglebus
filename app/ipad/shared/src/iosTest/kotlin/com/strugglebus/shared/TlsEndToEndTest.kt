@file:OptIn(ExperimentalForeignApi::class)

package com.strugglebus.shared

import com.strugglebus.shared.model.BusStatus
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.network.EnrollmentNotSentException
import com.strugglebus.shared.network.MobileApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.convert
import kotlinx.cinterop.usePinned
import kotlinx.coroutines.runBlocking
import platform.Foundation.NSData
import platform.Foundation.dataWithContentsOfFile
import platform.posix.memcpy
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertTrue
import kotlin.time.Clock
import kotlin.time.Duration.Companion.minutes

/**
 * The real Darwin path end to end: MobileApi and DarwinPinnedClientFactory through NSURLSession to
 * TLS servers the ipad workflow starts on the runner, with bus.example.test mapped to 127.0.0.1.
 * Each presents a live-shaped chain (leaf + issuing CA, never the root; make_test_certs.py --e2e)
 * and the client's only anchor is the root, as an enrolled iPad's is:
 * - 8443: the bus's chain, which must be accepted;
 * - 8444: a leaf for other.example.test from the same CA, which must be refused;
 * - 8445: a bus.example.test leaf from another root, which must be refused;
 * - 8447: the bus's chain over TLS 1.2 only, which must be refused (the client is TLS 1.3 only).
 *
 * Skipped (passes without running) unless the workflow names the certificates' folder.
 */
class TlsEndToEndTest {
    @Test
    fun theLiveShapedChainIsAcceptedWithTheRootAsTheOnlyAnchor() = endToEnd { root ->
        val api = MobileApi(DarwinPinnedClientFactory())
        try {
            // Enrol's own request first, as the iPad sends it; the fake server answers it 201.
            val enrolled = api.redeem(payload(GOOD, root), "tls-e2e-request")
            assertEquals("tls-e2e-device", enrolled.device.id)
            val report = api.statusReport(session(GOOD, root))
            assertEquals(BusStatus.READY, report.status)
        } finally {
            api.close()
        }
    }

    @Test
    fun aLeafForAnotherNameIsRefused() = endToEnd { root ->
        assertRefused(WRONG_NAME, root)
    }

    @Test
    fun aChainFromAnotherCaIsRefused() = endToEnd { root ->
        assertRefused(OTHER_CA, root)
    }

    @Test
    fun aTls12OnlyServerIsRefused() = endToEnd { root ->
        val api = MobileApi(DarwinPinnedClientFactory())
        try {
            val failure = assertFailsWith<EnrollmentNotSentException> { api.redeem(payload(TLS12_ONLY, root), "tls-e2e-request") }
            println("TLS e2e, port $TLS12_ONLY: ${failure.message}")
            // Refused in the handshake, before any certificate reached the handler.
            assertTrue(failure.message!!.contains("trust handler not called"), failure.message)
        } finally {
            api.close()
        }
    }

    private suspend fun assertRefused(port: Int, root: ByteArray) {
        val api = MobileApi(DarwinPinnedClientFactory())
        try {
            val failure = assertFailsWith<EnrollmentNotSentException> { api.redeem(payload(port, root), "tls-e2e-request") }
            println("TLS e2e, port $port: ${failure.message}")
            assertTrue(
                failure.message!!.startsWith("The bus's certificate wasn't accepted: anchor check failed:"),
                failure.message,
            )
        } finally {
            api.close()
        }
    }

    private fun endToEnd(block: suspend (ByteArray) -> Unit) {
        if (TLS_E2E_DIR.isEmpty()) {
            println("TLS e2e: skipped, no -Pstrugglebus.tlsE2eDir")
            return
        }
        val root = assertNotNull(readFile("$TLS_E2E_DIR/root.der"), "no root.der in $TLS_E2E_DIR")
        runBlocking { block(root) }
    }

    private fun payload(port: Int, root: ByteArray) = EnrollmentPayload(
        endpoint = "https://$HOST:$port/",
        host = HOST,
        enrollmentToken = "tls-e2e-token",
        caDer = root,
        caSha256 = "",
        deviceLabel = "TLS e2e",
        expiresAt = Clock.System.now() + 10.minutes,
    )

    private fun session(port: Int, root: ByteArray) = StoredSession(
        endpoint = "https://$HOST:$port/",
        host = HOST,
        credential = "tls-e2e-credential",
        caDer = root,
        deviceLabel = "TLS e2e",
    )

    private fun readFile(path: String): ByteArray? {
        val data = NSData.dataWithContentsOfFile(path) ?: return null
        val bytes = ByteArray(data.length.convert())
        if (bytes.isNotEmpty()) bytes.usePinned { memcpy(it.addressOf(0), data.bytes, data.length) }
        return bytes
    }

    private companion object {
        const val HOST = "bus.example.test"
        const val GOOD = 8443
        const val WRONG_NAME = 8444
        const val OTHER_CA = 8445
        const val TLS12_ONLY = 8447
    }
}
