package com.strugglebus.shared.ui.port

// STAND-IN until busdev-app1's GrantStore lands in commonMain beside CredentialStore (strugglebus-work
// 40808). Delete this file and switch the imports when it does.

import kotlin.time.Instant

/**
 * The write grant this device holds, to post in #humans. [grantSecret] is a secret of the device
 * and is never shown or logged. [expiresAt] is null when the bus gave no expiry (it gives none
 * today: a grant ends when the bus refuses it with a 401, or when a new one replaces it).
 */
data class StoredGrant(val deviceId: String, val grantSecret: String, val expiresAt: Instant? = null) {
    override fun toString(): String = "StoredGrant(deviceId=$deviceId, grantSecret=<redacted>, expiresAt=$expiresAt)"
}

/** The platform's secure store for the one write grant (the iOS Keychain). */
interface GrantStore {
    fun save(grant: StoredGrant)
    fun load(): StoredGrant?
    fun clear()
}
