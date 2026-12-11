package com.strugglebus.shared

/**
 * The operator write grant in the Keychain, as Android's `AndroidOperatorGrantStore` keeps it: the
 * device ID and the grant secret, generic-password items under [service] (`com.strugglebus.ipad`,
 * beside the session's), each kSecAttrAccessibleWhenUnlockedThisDeviceOnly.
 *
 * Never logs or formats a grant: the secret is the device's.
 */
class KeychainGrantStore(service: String = KeychainItems.SERVICE) : GrantStore {
    private val items = KeychainItems(service)

    override fun save(grant: StoredGrant) {
        items.replace(
            ACCOUNTS,
            listOf(
                DEVICE_ID to grant.deviceId.encodeToByteArray(),
                GRANT_SECRET to grant.grantSecret.encodeToByteArray(),
            ),
            WHAT,
        )
    }

    override fun load(): StoredGrant? {
        val deviceId = items.read(DEVICE_ID) ?: return null
        val grantSecret = items.read(GRANT_SECRET) ?: return null
        return StoredGrant(deviceId = deviceId.decodeToString(), grantSecret = grantSecret.decodeToString())
    }

    override fun clear() = items.delete(ACCOUNTS, WHAT)

    /** Whether every field is stored WhenUnlockedThisDeviceOnly. For tests. */
    internal fun allFieldsWhenUnlockedThisDeviceOnly(): Boolean = items.allWhenUnlockedThisDeviceOnly(ACCOUNTS)

    private companion object {
        const val WHAT = "grant"
        const val DEVICE_ID = "grant-device-id"
        const val GRANT_SECRET = "grant-secret"
        val ACCOUNTS = listOf(DEVICE_ID, GRANT_SECRET)
    }
}