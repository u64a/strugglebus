package com.strugglebus.app.enrollment

import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import java.util.Base64

/** Every refusal the parser makes, with the words the operator sees, and the order they are checked in. */
class EnrollmentPayloadRefusalTest {
    private val now = Instant.parse("2030-01-01T00:00:00Z")
    private val parser = EnrollmentPayloadParser(
        Moshi.Builder().add(KotlinJsonAdapterFactory()).build(),
        Clock.fixed(now, ZoneOffset.UTC),
    )
    private val caBytes = "made-up test ca".toByteArray()

    @Test
    fun aBlankPayloadIsRefusedAsRequired() {
        assertRefused("Enrollment payload is required.", "   ")
    }

    @Test
    fun aJsonNullPayloadIsRefusedAsEmpty() {
        assertRefused("Enrollment payload is empty.", "null")
    }

    @Test
    fun anotherPayloadVersionIsRefused() {
        assertRefused("Unsupported enrollment payload version.", payload(version = 3))
    }

    @Test
    fun versionTwoWithoutBusAddressesIsRefused() {
        assertRefused("Bus addresses are required.", payload(version = 2))
    }

    @Test
    fun versionOneWithBusAddressesIsRefused() {
        assertRefused("Bus addresses need enrollment payload version 2.", payload(busIps = """["192.0.2.10"]"""))
    }

    @Test
    fun badBusAddressesAreDroppedAndAtMostFourKeptNeverRefused() {
        listOf(
            "bus.example.test", "192.0.2.256", "192.0.2", "192.0.2.10:443", "[2001:db8::1]", "2001:db8::1%1",
            "2001:db8:::1", " 192.0.2.10", "", "01.0.2.10", "::g",
        ).forEach { bad ->
            val parsed = parser.parse(payload(version = 2, busIps = """["192.0.2.10","$bad"]"""))
            assertEquals(bad, listOf("192.0.2.10"), parsed.busIps)
        }
        val six = (10..15).joinToString(",", "[", "]") { "\"192.0.2.$it\"" }
        assertEquals(
            listOf("192.0.2.10", "192.0.2.11", "192.0.2.12", "192.0.2.13"),
            parser.parse(payload(version = 2, busIps = six)).busIps,
        )
    }

    @Test
    fun versionTwoLeftWithNoUsableAddressIsAcceptedWithoutFallback() {
        assertEquals(emptyList<String>(), parser.parse(payload(version = 2, busIps = "[]")).busIps)
        assertEquals(emptyList<String>(), parser.parse(payload(version = 2, busIps = """["bus.example.test"]""")).busIps)
    }

    @Test
    fun aTokenWithoutTheMobilePrefixOrWithSpacesIsRefused() {
        assertRefused("Enrollment token is malformed.", payload(token = "token"))
        assertRefused("Enrollment token is malformed.", payload(token = "sbme1_token "))
    }

    @Test
    fun aBlankOrPaddedDeviceLabelIsRefused() {
        assertRefused("Device label is malformed.", payload(label = " "))
        assertRefused("Device label is malformed.", payload(label = " phone"))
    }

    @Test
    fun aFingerprintThatIsNotSixtyFourLowercaseHexIsRefused() {
        assertRefused(
            "CA SHA-256 must be 64 lowercase hexadecimal characters.",
            payload(caSha256 = sha256(caBytes).uppercase()),
        )
    }

    @Test
    fun aCaThatIsNotBase64IsRefused() {
        assertRefused("CA DER is not valid base64.", payload(caDer = "not base64!"))
    }

    @Test
    fun anEmptyCaIsRefusedEvenWhenItsFingerprintMatches() {
        assertRefused("CA DER is empty.", payload(caDer = "", caSha256 = sha256(ByteArray(0))))
    }

    @Test
    fun aCaThatDoesNotHashToItsFingerprintIsRefused() {
        assertRefused(
            "CA DER does not match ca_sha256.",
            payload(caDer = Base64.getEncoder().encodeToString("another ca".toByteArray())),
        )
    }

    @Test
    fun anEndpointWithSurroundingSpaceIsRefused() {
        assertRefused("Endpoint is malformed.", payload(endpoint = "https://bus.test "))
    }

    @Test
    fun anEndpointThatIsNotAUrlIsRefused() {
        assertRefused("Endpoint is not a valid HTTPS URL.", payload(endpoint = "https://bus test"))
    }

    @Test
    fun anEndpointThatIsNotHttpsIsRefused() {
        assertRefused("Endpoint must use HTTPS.", payload(endpoint = "http://bus.test"))
    }

    @Test
    fun anEndpointWithoutAHostOrWithUserInfoIsRefused() {
        assertRefused("Endpoint authority is invalid.", payload(endpoint = "https:///"))
        assertRefused("Endpoint authority is invalid.", payload(endpoint = "https://user@bus.test"))
    }

    @Test
    fun anEndpointWithAQueryOrFragmentIsRefused() {
        assertRefused("Endpoint must not contain a query or fragment.", payload(endpoint = "https://bus.test?x=1"))
        assertRefused("Endpoint must not contain a query or fragment.", payload(endpoint = "https://bus.test#top"))
    }

    @Test
    fun anEndpointWithAPathIsRefused() {
        assertRefused("Endpoint must not contain a path.", payload(endpoint = "https://bus.test/api"))
    }

    @Test
    fun anEndpointsTrailingSlashIsDropped() {
        assertEquals("https://bus.test", parser.parse(payload(endpoint = "https://bus.test/")).endpoint)
    }

    @Test
    fun anExpiryThatIsNotUtcRfc3339IsRefused() {
        assertRefused("Enrollment expiry is not valid UTC RFC 3339.", payload(expiresAt = "2030-01-01 00:05"))
    }

    @Test
    fun anExpiryOfNowIsRefusedAsExpired() {
        assertRefused("Enrollment payload has expired.", payload(expiresAt = "2030-01-01T00:00:00Z"))
    }

    @Test
    fun anExpiryMoreThanFiveMinutesAwayIsRefused() {
        assertRefused(
            "Enrollment expiry exceeds the five-minute monitor limit.",
            payload(expiresAt = "2030-01-01T00:05:01Z"),
        )
    }

    @Test
    fun aPayloadWithSeveralFaultsIsRefusedForTheFirstInOrder() {
        assertRefused(
            "Enrollment token is malformed.",
            payload(token = "token", label = " ", endpoint = "http://bus.test", expiresAt = "later"),
        )
        assertRefused(
            "CA DER does not match ca_sha256.",
            payload(caDer = "AAAA", endpoint = "http://bus.test", expiresAt = "later"),
        )
        assertRefused("Endpoint must use HTTPS.", payload(endpoint = "http://bus.test", expiresAt = "later"))
    }

    private fun assertRefused(expected: String, raw: String) {
        val refusal = assertThrows(IllegalArgumentException::class.java) { parser.parse(raw) }
        assertEquals(expected, refusal.message)
    }

    private fun payload(
        version: Int = 1,
        endpoint: String = "https://bus.test",
        caDer: String = Base64.getEncoder().encodeToString(caBytes),
        caSha256: String = sha256(caBytes),
        label: String = "operator-phone",
        token: String = "sbme1_token",
        expiresAt: String = "2030-01-01T00:05:00Z",
        busIps: String? = null,
    ) = """{"version":$version,"base_url":"$endpoint","ca_der":"$caDer","ca_sha256":"$caSha256",""" +
        """"device_label":"$label","enrollment":"$token","expires_at":"$expiresAt"""" +
        (busIps?.let { ""","bus_ips":$it""" } ?: "") + "}"

    private fun sha256(bytes: ByteArray): String = java.security.MessageDigest.getInstance("SHA-256")
        .digest(bytes)
        .joinToString("") { "%02x".format(it) }
}
