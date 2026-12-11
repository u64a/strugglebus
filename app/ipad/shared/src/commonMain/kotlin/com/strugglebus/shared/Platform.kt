package com.strugglebus.shared

import io.ktor.client.HttpClient

/** The SHA-256 digest of [bytes]. The JVM uses MessageDigest; iOS uses CommonCrypto. */
expect fun sha256(bytes: ByteArray): ByteArray

/**
 * What the device keeps after enrolling: the bus's endpoint, the device credential, the bus CA it
 * enrolled with (DER), and the label it enrolled as. The credential and the CA are secrets of the
 * device and are never logged.
 */
data class StoredSession(
    val endpoint: String,
    val credential: String,
    val caDer: ByteArray,
    val deviceLabel: String,
)

/** The platform's secure store for the one enrolled session (the iOS Keychain). */
interface CredentialStore {
    fun save(session: StoredSession)
    fun load(): StoredSession?
    fun clear()
}

/**
 * The platform's HTTP client that trusts ONLY [caDer][create] as its anchor, for the bus at host.
 *
 * The same client carries the SSE stream, so it must not time out a read that is merely waiting
 * for the next event (Android's stream client has no read timeout), and it must not resend a POST
 * by itself (Android's write client has retry on connection failure turned off).
 */
fun interface PinnedClientFactory {
    fun create(caDer: ByteArray, host: String): HttpClient
}
