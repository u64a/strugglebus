package com.strugglebus.shared.enrollment

import com.strugglebus.shared.EnrollmentParser
import com.strugglebus.shared.json.PropertyName
import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.sha256
import com.strugglebus.shared.time.JavaDuration
import com.strugglebus.shared.time.JavaTime
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.time.Clock
import kotlin.time.Instant

class EnrollmentPayloadParser(
    private val clock: Clock = Clock.System,
) : EnrollmentParser {
    // Each refusal is checked in this order, so a payload with several faults is always refused for the first.
    override fun parse(rawPayload: String): EnrollmentPayload {
        val wire = decodeWire(rawPayload)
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
        )
    }

    /** The payload as JSON of the one version this app understands, with no field it does not know. */
    private fun decodeWire(rawPayload: String): EnrollmentPayloadWire {
        require(rawPayload.isNotBlank()) { "Enrollment payload is required." }
        val wire = WireJson.decode(EnrollmentPayloadWire.serializer(), rawPayload, failOnUnknown = true)
            ?: throw IllegalArgumentException("Enrollment payload is empty.")
        require(wire.version == SUPPORTED_VERSION) { "Unsupported enrollment payload version." }
        return wire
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
        val caDer = runCatching { JavaBase64.decode(wire.caDer) }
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
        val expiresAt = runCatching { JavaTime.parseInstant(rawExpiresAt) }
            .getOrElse { throw IllegalArgumentException("Enrollment expiry is not valid UTC RFC 3339.", it) }
        val remaining = JavaDuration.between(clock.now(), expiresAt)
        require(!remaining.isNegative && remaining != ZERO) { "Enrollment payload has expired." }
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

    private fun parseEndpoint(rawEndpoint: String): JavaUri {
        require(rawEndpoint == rawEndpoint.trim()) { "Endpoint is malformed." }
        return runCatching { JavaUri.parse(rawEndpoint) }
            .getOrElse { throw IllegalArgumentException("Endpoint is not a valid HTTPS URL.", it) }
    }

    private fun requireHttpsAuthority(uri: JavaUri) {
        require(uri.scheme.equals("https", ignoreCase = true)) { "Endpoint must use HTTPS." }
        require(!uri.host.isNullOrBlank() && uri.userInfo == null) { "Endpoint authority is invalid." }
    }

    private fun requireOriginOnly(uri: JavaUri) {
        require(uri.query == null && uri.fragment == null) { "Endpoint must not contain a query or fragment." }
        require(uri.path.isNullOrEmpty() || uri.path == "/") { "Endpoint must not contain a path." }
    }

    private companion object {
        const val SUPPORTED_VERSION = 1
        const val HEX = "0123456789abcdef"
        val ZERO = JavaDuration.ofSeconds(0)
        val MAX_TTL = JavaDuration.ofSeconds(5 * 60)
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
) {
    val enrollmentToken: String get() = enrollment
}
