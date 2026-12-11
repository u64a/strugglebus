package com.strugglebus.shared.enrollment

import kotlin.io.encoding.Base64
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.time.Instant

/** Every refusal the parser makes, with the words the operator sees, and the order they are checked in. */
class EnrollmentPayloadRefusalTest {
    private val now = Instant.parse("2030-01-01T00:00:00Z")
    private val parser = EnrollmentPayloadParser(FixedClock(now))
    private val caBytes = "made-up test ca".encodeToByteArray()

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
        assertRefused("Unsupported enrollment payload version.", payload(version = 2))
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
            payload(caSha256 = sha256Hex(caBytes).uppercase()),
        )
    }

    @Test
    fun aCaThatIsNotBase64IsRefused() {
        assertRefused("CA DER is not valid base64.", payload(caDer = "not base64!"))
    }

    @Test
    fun anEmptyCaIsRefusedEvenWhenItsFingerprintMatches() {
        assertRefused("CA DER is empty.", payload(caDer = "", caSha256 = sha256Hex(ByteArray(0))))
    }

    @Test
    fun aCaThatDoesNotHashToItsFingerprintIsRefused() {
        assertRefused(
            "CA DER does not match ca_sha256.",
            payload(caDer = Base64.encode("another ca".encodeToByteArray())),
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
        val refusal = assertFailsWith<IllegalArgumentException> { parser.parse(raw) }
        assertEquals(expected, refusal.message)
    }

    private fun payload(
        version: Int = 1,
        endpoint: String = "https://bus.test",
        caDer: String = Base64.encode(caBytes),
        caSha256: String = sha256Hex(caBytes),
        label: String = "operator-phone",
        token: String = "sbme1_token",
        expiresAt: String = "2030-01-01T00:05:00Z",
    ) = """{"version":$version,"base_url":"$endpoint","ca_der":"$caDer","ca_sha256":"$caSha256",""" +
        """"device_label":"$label","enrollment":"$token","expires_at":"$expiresAt"}"""
}
