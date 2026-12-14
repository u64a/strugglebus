package com.strugglebus.shared.enrollment

import com.strugglebus.shared.EnrollmentParser
import com.strugglebus.shared.json.PropertyName
import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.sha256
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.io.encoding.Base64
import kotlin.time.Clock
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Instant

class EnrollmentPayloadParser(
    private val clock: Clock = Clock.System,
) : EnrollmentParser {
    // Each refusal is checked in this order, so a payload with several faults is always refused for the first.
    override fun parse(rawPayload: String): EnrollmentPayload {
        val wire = decodeWire(rawPayload)
        val busIps = busIpsOf(wire)
        requireWellFormedIdentity(wire)
        val caDer = verifiedCaDer(wire)
        val endpoint = BusEndpoint.of(wire.endpoint)
        val expiresAt = validExpiry(wire.expiresAt)

        return EnrollmentPayload(
            endpoint = endpoint.endpoint,
            host = endpoint.host,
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
        val wire = WireJson.decode(EnrollmentPayloadWire.serializer(), rawPayload, failOnUnknown = true)
            ?: throw IllegalArgumentException("Enrollment payload is empty.")
        require(wire.version in SUPPORTED_VERSIONS) { "Unsupported enrollment payload version." }
        return wire
    }

    /**
     * Version 2's `bus_ips`: the field is required, but only its valid IP literals are kept (at most
     * 4) and the rest dropped, so it may leave none. Version 1 has none and may not carry the field.
     */
    private fun busIpsOf(wire: EnrollmentPayloadWire): List<String> {
        if (wire.version == 1) {
            require(wire.busIps == null) { "bus_ips is not part of enrollment payload version 1." }
            return emptyList()
        }
        require(wire.busIps != null) { "Enrollment payload version 2 requires bus_ips." }
        return IpLiteral.validBusIps(wire.busIps)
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
        val caDer = runCatching { Base64.Default.decode(wire.caDer) }
            .getOrElse { throw IllegalArgumentException("CA DER is not valid base64.", it) }
        require(caDer.isNotEmpty()) { "CA DER is empty." }
        val actualSha = sha256(caDer).joinToString("") { byte ->
            val value = byte.toInt() and 0xff
            "${HEX[value shr 4]}${HEX[value and 0xf]}"
        }
        require(actualSha == wire.caSha256) { "CA DER does not match ca_sha256." }
        return caDer
    }

    /** The expiry, which must be in the future and no more than five minutes away. */
    private fun validExpiry(rawExpiresAt: String): Instant {
        val expiresAt = runCatching { Instant.parse(rawExpiresAt) }
            .getOrElse { throw IllegalArgumentException("Enrollment expiry is not valid UTC RFC 3339.", it) }
        val remaining = expiresAt - clock.now()
        require(remaining.isPositive()) { "Enrollment payload has expired." }
        require(remaining <= MAX_TTL) { "Enrollment expiry exceeds the five-minute monitor limit." }
        return expiresAt
    }

    private companion object {
        val SUPPORTED_VERSIONS = setOf(1, 2)
        const val HEX = "0123456789abcdef"
        val MAX_TTL = 5.minutes
        val CA_FINGERPRINT = Regex("[0-9a-f]{64}")
    }
}

@Serializable
private data class EnrollmentPayloadWire(
    val version: Int,
    @PropertyName("endpoint") @SerialName("base_url") val endpoint: String,
    @SerialName("ca_der") val caDer: String,
    @SerialName("ca_sha256") val caSha256: String,
    @SerialName("device_label") val deviceLabel: String,
    val enrollment: String,
    @SerialName("expires_at") val expiresAt: String,
    // Version 2 only (B-130).
    @SerialName("bus_ips") val busIps: List<String?>? = null,
) {
    val enrollmentToken: String get() = enrollment
}
