package com.strugglebus.shared

import io.ktor.client.HttpClient
import io.ktor.util.AttributeKey
import kotlin.concurrent.atomics.AtomicBoolean
import kotlin.concurrent.atomics.AtomicReference
import kotlin.concurrent.atomics.ExperimentalAtomicApi

/** The SHA-256 digest of [bytes]. The JVM uses MessageDigest; iOS uses CommonCrypto. */
expect fun sha256(bytes: ByteArray): ByteArray

/**
 * What the device keeps after enrolling: the bus's endpoint, its host, the device credential, the
 * bus CA it enrolled with (DER), and the label it enrolled as. The credential and the CA are
 * secrets of the device and are never logged.
 *
 * [host] is [EnrollmentPayload.host][com.strugglebus.shared.model.EnrollmentPayload.host]: lower
 * case, no trailing dot, worked out once at enrollment. It is the host the pinned client is made
 * for and every request goes to; nothing parses [endpoint] for a host again.
 *
 * [busIps] are the IP literals an enrolment payload of version 2 gave for [host] (B-130), empty for
 * version 1. They are kept for a later fallback when [host] won't resolve; nothing connects to them yet.
 *
 * [deviceId] is the device ID the bus gave at enrolment; the #humans cache is keyed to it (B-153b). It is
 * empty for a session saved before it was kept.
 */
data class StoredSession(
    val endpoint: String,
    val host: String,
    val credential: String,
    val caDer: ByteArray,
    val deviceLabel: String,
    val busIps: List<String> = emptyList(),
    val deviceId: String = "",
) {
    /** Names the session without its secrets: no credential, no CA bytes. */
    override fun toString(): String =
        "StoredSession(endpoint=$endpoint, host=$host, credential=<redacted>, caDer=<${caDer.size} bytes>, " +
            "deviceLabel=$deviceLabel, busIps=$busIps, deviceId=$deviceId)"
}

/** The platform's secure store for the one enrolled session (the iOS Keychain). */
interface CredentialStore {
    fun save(session: StoredSession)
    fun load(): StoredSession?
    fun clear()
}

/**
 * The operator write grant `POST /api/mobile/grants` gave this device, as Android's
 * `AndroidOperatorGrantStore` keeps it: the device ID and the grant secret. The bus gives a grant
 * no expiry; it lasts until it is replaced or the device is revoked. The secret is never logged.
 */
data class StoredGrant(val deviceId: String, val grantSecret: String) {
    /** Names the grant without its secret. */
    override fun toString(): String = "StoredGrant(deviceId=$deviceId, grantSecret=<redacted>)"
}

/** The platform's secure store for the write grant (the iOS Keychain). */
interface GrantStore {
    fun save(grant: StoredGrant)
    fun load(): StoredGrant?
    fun clear()
}

/**
 * The platform's HTTP client that trusts ONLY [caDer][create] as its anchor, for the bus at host.
 *
 * Each request sets its own finite timeout ([MobileApi][com.strugglebus.shared.network.MobileApi]
 * gives the SSE stream a long one), so the client must honour Ktor's `HttpTimeout` capability and
 * must not override it. It must not resend a POST by itself (Android's write client has retry on
 * connection failure turned off).
 *
 * The client may carry a [BusTrust] record of what its certificate checks decided.
 */
fun interface PinnedClientFactory {
    fun create(caDer: ByteArray, host: String): HttpClient
}

/**
 * What a pinned client's certificate checks decided, kept in its [HttpClient.attributes] under
 * [BusTrust]. The checks run on NSURLSession's delegate queue, so both fields are atomic.
 *
 * A check decides a connection, not a request, and Ktor's Darwin engine doesn't say which request
 * opened which connection, so a refusal is held for the client and taken by the next request that
 * fails with a refused certificate. The enrolment client makes one request at a time.
 */
@OptIn(ExperimentalAtomicApi::class)
class BusTrustRecord {
    private val accepted = AtomicBoolean(false)
    private val refusal = AtomicReference<String?>(null)
    private val latest = AtomicReference<String?>(null)

    /** Whether this client has ever accepted the bus's certificate: until then nothing reached the bus. */
    val everAccepted: Boolean get() = accepted.load()

    /** The latest check's outcome, for diagnostics: "not called", "accepted" or "refused: <reason>". */
    val state: String get() = latest.load() ?: "not called"

    fun accept() {
        accepted.store(true)
        latest.store("accepted")
    }

    /** Why a check refused the bus: host names and the Security framework's words, never a URL or secret. */
    fun refuse(reason: String) {
        refusal.store(reason)
        latest.store("refused: $reason")
    }

    /** The latest refusal's reason, once. */
    fun takeRefusal(): String? = refusal.exchange(null)
}

val BusTrust: AttributeKey<BusTrustRecord> = AttributeKey("StruggleBusTrust")
