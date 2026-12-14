package com.strugglebus.shared.enrollment

import com.strugglebus.shared.network.BusUrl
import io.ktor.http.Url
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
        for (version in listOf(0, 3)) {
            assertRefused("Unsupported enrollment payload version.", payload(version = version))
        }
    }

    @Test
    fun versionTwoWithoutBusIpsIsRefused() {
        assertRefused("Enrollment payload version 2 requires bus_ips.", payload(version = 2))
        assertRefused("Enrollment payload version 2 requires bus_ips.", payload(version = 2, busIps = "null"))
    }

    @Test
    fun versionTwoDropsNamesPortsAndBadAddressesAndKeepsTheRest() {
        val bad = listOf(
            "bus.example.test", "192.0.2.1:8443", "[2001:db8::1]", "192.0.2.256", "192.0.2", "2001:db8::1%en0",
            " 192.0.2.1", "",
        )
        for (ip in bad) {
            assertEquals(
                listOf("192.0.2.1", "2001:db8::1"),
                parser.parse(payload(version = 2, busIps = """["192.0.2.1","$ip",null,"2001:db8::1"]""")).busIps,
                ip,
            )
        }
    }

    @Test
    fun versionTwoLeftWithNoBusIpsIsAccepted() {
        assertEquals(emptyList<String>(), parser.parse(payload(version = 2, busIps = "[]")).busIps)
        assertEquals(emptyList<String>(), parser.parse(payload(version = 2, busIps = """["bus.example.test"]""")).busIps)
    }

    @Test
    fun versionTwoKeepsAtMostFourBusIpsWithoutRepeats() {
        val ips = (1..6).joinToString(",") { "\"192.0.2.$it\"" }
        assertEquals(
            listOf("192.0.2.1", "192.0.2.2", "192.0.2.3", "192.0.2.4"),
            parser.parse(payload(version = 2, busIps = "[$ips]")).busIps,
        )
        assertEquals(
            listOf("192.0.2.1", "192.0.2.2"),
            parser.parse(payload(version = 2, busIps = """["192.0.2.1","192.0.2.1","192.0.2.2"]""")).busIps,
        )
    }

    @Test
    fun busIpsInVersionOneAreRefused() {
        assertRefused("bus_ips is not part of enrollment payload version 1.", payload(busIps = """["192.0.2.1"]"""))
    }

    @Test
    fun busIpsThatAreNotAListOfStringsAreRefused() {
        assertFailsWith<Exception> { parser.parse(payload(version = 2, busIps = "\"192.0.2.1\"")) }
        assertFailsWith<Exception> { parser.parse(payload(version = 2, busIps = "[{}]")) }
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
    fun oddEndpointsThatAreAcceptedGiveOneLowerCaseHostEverywhere() {
        val accepted = mapOf(
            "https://BUS.Test" to ("https://bus.test" to "bus.test"),
            "HTTPS://bus.test" to ("https://bus.test" to "bus.test"),
            "https://bus.test." to ("https://bus.test" to "bus.test"),
            "https://Bus.Test.:8443/" to ("https://bus.test:8443" to "bus.test"),
            "https://bus.test:443" to ("https://bus.test" to "bus.test"),
            "https://10.0.2.2:8443" to ("https://10.0.2.2:8443" to "10.0.2.2"),
            "https://xn--bcher-kva.test" to ("https://xn--bcher-kva.test" to "xn--bcher-kva.test"),
        )
        for ((raw, expected) in accepted) {
            val payload = parser.parse(payload(endpoint = raw))
            assertEquals(expected, payload.endpoint to payload.host, raw)
            assertEquals(payload.host, Url(payload.endpoint).host, raw)
            assertEquals(payload.host, Url(BusUrl.of(payload.endpoint, payload.host, "api/mobile/status").toString()).host, raw)
        }
    }

    @Test
    fun oddEndpointsThatCouldBeReadAsAnotherHostAreRefused() {
        val refused = mapOf(
            "https://bus\\test" to "Endpoint is not a valid HTTPS URL.",
            "https://bus.test\\@evil.test" to "Endpoint is not a valid HTTPS URL.",
            "https://bücher.test" to "Endpoint is not a valid HTTPS URL.",
            "https://bus%2Etest" to "Endpoint host is not supported.",
            "https://bus.test%2F" to "Endpoint host is not supported.",
            "https://%62us.test" to "Endpoint host is not supported.",
            "https://[::1]" to "Endpoint host is not supported.",
            "https://[::1]:8443/" to "Endpoint host is not supported.",
            "https://[::ffff:10.0.2.2]" to "Endpoint host is not supported.",
            "https://bus_test.test" to "Endpoint host is not supported.",
            "https://bus.test.." to "Endpoint host is not supported.",
            "https://-bus.test" to "Endpoint host is not supported.",
            "https://127.1" to "Endpoint host is not supported.",
            "https://2130706433" to "Endpoint host is not supported.",
            "https://010.0.2.2" to "Endpoint host is not supported.",
            "https://0x7f.0.0.1" to "Endpoint host is not supported.",
            "https://10.0.2.256" to "Endpoint host is not supported.",
            "https://bus.9z" to "Endpoint host is not supported.",
            "https://user:secret@bus.test" to "Endpoint authority is invalid.",
            "https://@bus.test" to "Endpoint authority is invalid.",
            "https://bus.test@evil.test" to "Endpoint authority is invalid.",
            "https://bus.test:" to "Endpoint authority is invalid.",
            "https://bus.test:0" to "Endpoint authority is invalid.",
            "https://bus.test:65536" to "Endpoint is not a valid HTTPS URL.",
            "https://bus.test:+443" to "Endpoint authority is invalid.",
            "https://bus.test:8443:1" to "Endpoint is not a valid HTTPS URL.",
            "https:bus.test" to "Endpoint authority is invalid.",
            "https://:8443" to "Endpoint authority is invalid.",
        )
        for ((raw, expected) in refused) {
            val refusal = assertFailsWith<IllegalArgumentException>(raw) { parser.parse(payload(endpoint = raw)) }
            assertEquals(expected, refusal.message, raw)
        }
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
        busIps: String? = null,
    ) = """{"version":$version,"base_url":"${endpoint.replace("\\", "\\\\")}","ca_der":"$caDer","ca_sha256":"$caSha256",""" +
        """"device_label":"$label","enrollment":"$token","expires_at":"$expiresAt"""" +
        (if (busIps == null) "" else ""","bus_ips":$busIps""") + "}"
}
