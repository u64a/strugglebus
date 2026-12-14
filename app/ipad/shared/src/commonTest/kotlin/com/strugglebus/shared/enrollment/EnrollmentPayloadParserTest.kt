package com.strugglebus.shared.enrollment

import com.strugglebus.shared.sha256
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFails
import kotlin.test.assertFailsWith
import kotlin.time.Clock
import kotlin.time.Duration.Companion.seconds
import kotlin.time.Instant

class EnrollmentPayloadParserTest {
    private val now = Instant.parse("2030-01-01T00:00:00Z")
    private val parser = EnrollmentPayloadParser(FixedClock(now))

    @Test
    fun parsesValidPayload() {
        val payload = parser.parse(validPayload())

        assertEquals("https://10.0.2.2:8443", payload.endpoint)
        assertEquals("sbme1_token", payload.enrollmentToken)
        assertEquals("operator-phone", payload.deviceLabel)
        assertEquals(now + 300.seconds, payload.expiresAt)
        assertEquals(emptyList<String>(), payload.busIps)
    }

    @Test
    fun parsesVersionTwoWithItsBusIpsKeptInOrder() {
        val ips = listOf("192.0.2.10", "2001:db8::10", "2001:DB8:0:0:0:0:0:1", "::ffff:192.0.2.11")
        val raw = validPayload().replace("\"version\":1", "\"version\":2")
            .replace("}", ",\"bus_ips\":[${ips.joinToString(",") { "\"$it\"" }}]}")

        val payload = parser.parse(raw)

        assertEquals(ips, payload.busIps)
        assertEquals("https://10.0.2.2:8443", payload.endpoint)
        assertEquals("sbme1_token", payload.enrollmentToken)
    }

    @Test
    fun rejectsUnknownFieldsAndNonHttpsEndpoints() {
        assertFails {
            parser.parse(validPayload().replace("\"version\":1", "\"version\":1,\"extra\":true"))
        }
        assertFailsWith<IllegalArgumentException> {
            parser.parse(validPayload().replace("https://", "http://"))
        }
    }

    @Test
    fun rejectsExpiredOversizedAndUppercaseFingerprintPayloads() {
        assertFailsWith<IllegalArgumentException> {
            parser.parse(validPayload("2029-12-31T23:59:59Z"))
        }
        assertFailsWith<IllegalArgumentException> {
            parser.parse(validPayload("2030-01-01T00:05:01Z"))
        }
        assertFailsWith<IllegalArgumentException> {
            val hash = "ca".sha256()
            parser.parse(validPayload().replace("ca_sha256\":\"$hash", "ca_sha256\":\"${hash.uppercase()}"))
        }
    }

    private fun validPayload(expiresAt: String = "2030-01-01T00:05:00Z") =
        """{"version":1,"base_url":"https://10.0.2.2:8443","ca_der":"Y2E=","ca_sha256":"${"ca".sha256()}","device_label":"operator-phone","enrollment":"sbme1_token","expires_at":"$expiresAt"}"""

    private fun String.sha256(): String = sha256Hex(encodeToByteArray())
}

internal class FixedClock(private val instant: Instant) : Clock {
    override fun now(): Instant = instant
}

/** The fingerprint in the form an enrollment payload carries it: 64 lowercase hex digits. */
internal fun sha256Hex(bytes: ByteArray): String =
    sha256(bytes).joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }
