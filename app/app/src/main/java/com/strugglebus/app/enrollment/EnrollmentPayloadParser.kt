package com.strugglebus.app.enrollment

import com.squareup.moshi.Json
import com.squareup.moshi.JsonClass
import com.squareup.moshi.Moshi
import com.strugglebus.app.core.EnrollmentParser
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.network.BusIps
import java.net.URI
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.util.Base64

class EnrollmentPayloadParser(
    moshi: Moshi,
    private val clock: Clock = Clock.systemUTC(),
) : EnrollmentParser {
    private val adapter = moshi.adapter(EnrollmentPayloadWire::class.java).failOnUnknown()

    // Each refusal is checked in this order, so a payload with several faults is always refused for the first.
    override fun parse(rawPayload: String): EnrollmentPayload {
        val wire = decodeWire(rawPayload)
        val busIps = validBusIps(wire)
        requireWellFormedIdentity(wire)
        val caDer = verifiedCaDer(wire)
        val endpoint = validateEndpoint(wire.endpoint)
        val expiresAt = validExpiry(wire.expiresAt)

        return EnrollmentPayload(
            endpoint = endpoint,
            enrollmentToken = wire.enrollmentToken,
            caDer = caDer,
            caSha256 = wire.caSha256,
            deviceLabel = wire.deviceLabel,
            expiresAt = expiresAt,
            busIps = busIps,
        )
    }

    /** The payload as JSON of a version this app understands, with no field it does not know. */
    private fun decodeWire(rawPayload: String): EnrollmentPayloadWire {
        require(rawPayload.isNotBlank()) { "Enrollment payload is required." }
        val wire = adapter.fromJson(rawPayload)
            ?: throw IllegalArgumentException("Enrollment payload is empty.")
        require(wire.version in SUPPORTED_VERSIONS) { "Unsupported enrollment payload version." }
        return wire
    }

    /**
     * Version 2's bus addresses: the valid IP literals among them, at most 4; anything else is
     * dropped, and none left means no fallback. Version 1 has none.
     */
    private fun validBusIps(wire: EnrollmentPayloadWire): List<String> {
        val busIps = wire.busIps
        if (wire.version == 1) {
            require(busIps == null) { "Bus addresses need enrollment payload version 2." }
            return emptyList()
        }
        require(busIps != null) { "Bus addresses are required." }
        return BusIps.usable(busIps)
    }

    /** The one-time token and the device label, exactly as the bus issued them. */
    private fun requireWellFormedIdentity(wire: EnrollmentPayloadWire) {
        require(
            wire.enrollmentToken.startsWith("sbme1_") &&
                wire.enrollmentToken == wire.enrollmentToken.trim(),
        ) { "Enrollment token is malformed." }
        require(wire.deviceLabel.isNotBlank() && wire.deviceLabel == wire.deviceLabel.trim()) {
            "Device label is malformed."
        }
    }

    /** The CA's DER bytes, accepted only when they hash to the fingerprint the payload carries. */
    private fun verifiedCaDer(wire: EnrollmentPayloadWire): ByteArray {
        require(CA_FINGERPRINT.matches(wire.caSha256)) {
            "CA SHA-256 must be 64 lowercase hexadecimal characters."
        }
        val caDer = runCatching { Base64.getDecoder().decode(wire.caDer) }
            .getOrElse { throw IllegalArgumentException("CA DER is not valid base64.", it) }
        require(caDer.isNotEmpty()) { "CA DER is empty." }
        val actualSha = java.security.MessageDigest.getInstance("SHA-256").digest(caDer)
            .joinToString("") { "%02x".format(it) }
        require(actualSha == wire.caSha256) { "CA DER does not match ca_sha256." }
        return caDer
    }

    /** The expiry, which must be in the future and no more than five minutes away. */
    private fun validExpiry(rawExpiresAt: String): Instant {
        val expiresAt = runCatching { Instant.parse(rawExpiresAt) }
            .getOrElse { throw IllegalArgumentException("Enrollment expiry is not valid UTC RFC 3339.", it) }
        val remaining = Duration.between(clock.instant(), expiresAt)
        require(!remaining.isNegative && !remaining.isZero) { "Enrollment payload has expired." }
        require(remaining <= MAX_TTL) { "Enrollment expiry exceeds the five-minute monitor limit." }
        return expiresAt
    }

    /** The bus's origin: an HTTPS URL with a host and nothing after it but an optional "/". */
    private fun validateEndpoint(rawEndpoint: String): String {
        val uri = parseEndpoint(rawEndpoint)
        requireHttpsAuthority(uri)
        requireOriginOnly(uri)
        return rawEndpoint.removeSuffix("/")
    }

    private fun parseEndpoint(rawEndpoint: String): URI {
        require(rawEndpoint == rawEndpoint.trim()) { "Endpoint is malformed." }
        return runCatching { URI(rawEndpoint) }
            .getOrElse { throw IllegalArgumentException("Endpoint is not a valid HTTPS URL.", it) }
    }

    private fun requireHttpsAuthority(uri: URI) {
        require(uri.scheme.equals("https", ignoreCase = true)) { "Endpoint must use HTTPS." }
        require(!uri.host.isNullOrBlank() && uri.userInfo == null) { "Endpoint authority is invalid." }
    }

    private fun requireOriginOnly(uri: URI) {
        require(uri.query == null && uri.fragment == null) { "Endpoint must not contain a query or fragment." }
        require(uri.path.isNullOrEmpty() || uri.path == "/") { "Endpoint must not contain a path." }
    }

    private companion object {
        val SUPPORTED_VERSIONS = setOf(1, 2)
        val MAX_TTL: Duration = Duration.ofMinutes(5)
        val CA_FINGERPRINT = Regex("[0-9a-f]{64}")
    }
}

@JsonClass(generateAdapter = false)
private data class EnrollmentPayloadWire(
    val version: Int,
    @Json(name = "base_url") val endpoint: String,
    @Json(name = "ca_der") val caDer: String,
    @Json(name = "ca_sha256") val caSha256: String,
    @Json(name = "device_label") val deviceLabel: String,
    val enrollment: String,
    @Json(name = "expires_at") val expiresAt: String,
    @Json(name = "bus_ips") val busIps: List<String>? = null,
) {
    val enrollmentToken: String get() = enrollment
}
