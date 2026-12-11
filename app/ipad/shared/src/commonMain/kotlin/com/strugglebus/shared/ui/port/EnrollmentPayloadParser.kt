package com.strugglebus.shared.ui.port

// STAND-IN until busdev-app1's EnrollmentPayloadParser lands on app/ipad-shared (B-144-1): the
// same checks, in the same order, with the same words as app/app's. Delete this file when it lands.

import com.strugglebus.shared.enrollment.JavaUri
import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.sha256
import kotlin.io.encoding.Base64
import kotlin.time.Clock
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Instant
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

class EnrollmentPayloadParser(private val clock: Clock = Clock.System) {
    fun parse(rawPayload: String): EnrollmentPayload {
        require(rawPayload.isNotBlank()) { "Enrollment payload is required." }
        val wire = runCatching { WireJson.decode(PayloadWire.serializer(), rawPayload, failOnUnknown = true) }
            .getOrElse { throw IllegalArgumentException("Enrollment payload is not valid.", it) }
            ?: throw IllegalArgumentException("Enrollment payload is empty.")
        require(wire.version == 1) { "Unsupported enrollment payload version." }
        require(wire.enrollment.startsWith("sbme1_") && wire.enrollment == wire.enrollment.trim()) {
            "Enrollment token is malformed."
        }
        require(wire.deviceLabel.isNotBlank() && wire.deviceLabel == wire.deviceLabel.trim()) {
            "Device label is malformed."
        }
        require(Regex("[0-9a-f]{64}").matches(wire.caSha256)) { "CA SHA-256 must be 64 lowercase hexadecimal characters." }
        val caDer = runCatching { Base64.Default.decode(wire.caDer) }
            .getOrElse { throw IllegalArgumentException("CA DER is not valid base64.", it) }
        require(caDer.isNotEmpty()) { "CA DER is empty." }
        require(hex(sha256(caDer)) == wire.caSha256) { "CA DER does not match ca_sha256." }
        val endpoint = validateEndpoint(wire.endpoint)
        val expiresAt = runCatching { Instant.parse(wire.expiresAt) }
            .getOrElse { throw IllegalArgumentException("Enrollment expiry is not valid UTC RFC 3339.", it) }
        val remaining = expiresAt - clock.now()
        require(remaining.isPositive()) { "Enrollment payload has expired." }
        require(remaining <= 5.minutes) { "Enrollment expiry exceeds the five-minute monitor limit." }
        return EnrollmentPayload(endpoint, wire.enrollment, caDer, wire.caSha256, wire.deviceLabel, expiresAt)
    }

    private fun validateEndpoint(rawEndpoint: String): String {
        require(rawEndpoint == rawEndpoint.trim()) { "Endpoint is malformed." }
        val uri = runCatching { JavaUri.parse(rawEndpoint) }
            .getOrElse { throw IllegalArgumentException("Endpoint is not a valid HTTPS URL.", it) }
        require(uri.scheme.equals("https", ignoreCase = true)) { "Endpoint must use HTTPS." }
        require(!uri.host.isNullOrBlank() && uri.userInfo == null) { "Endpoint authority is invalid." }
        require(uri.query == null && uri.fragment == null) { "Endpoint must not contain a query or fragment." }
        require(uri.path.isNullOrEmpty() || uri.path == "/") { "Endpoint must not contain a path." }
        return rawEndpoint.removeSuffix("/")
    }

    @Serializable
    private data class PayloadWire(
        val version: Int,
        @SerialName("base_url") val endpoint: String,
        @SerialName("ca_der") val caDer: String,
        @SerialName("ca_sha256") val caSha256: String,
        @SerialName("device_label") val deviceLabel: String,
        val enrollment: String,
        @SerialName("expires_at") val expiresAt: String,
    )
}

fun hex(bytes: ByteArray): String = bytes.joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }
