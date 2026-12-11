package com.strugglebus.shared

/**
 * The enrolled session in the Keychain: one generic-password item per field under [service]
 * (`com.strugglebus.ipad`), each kSecAttrAccessibleWhenUnlockedThisDeviceOnly. [clear] removes the
 * session's items on sign-out; the grant is [KeychainGrantStore]'s.
 *
 * Never logs or formats a session: the credential and the CA are the device's secrets.
 */
class KeychainCredentialStore(service: String = KeychainItems.SERVICE) : CredentialStore {
    private val items = KeychainItems(service)

    override fun save(session: StoredSession) {
        items.replace(
            ACCOUNTS,
            listOf(
                ENDPOINT to session.endpoint.encodeToByteArray(),
                HOST to session.host.encodeToByteArray(),
                CREDENTIAL to session.credential.encodeToByteArray(),
                CA_DER to session.caDer,
                DEVICE_LABEL to session.deviceLabel.encodeToByteArray(),
            ),
            WHAT,
        )
    }

    override fun load(): StoredSession? {
        val endpoint = items.read(ENDPOINT) ?: return null
        val host = items.read(HOST) ?: return null
        val credential = items.read(CREDENTIAL) ?: return null
        val caDer = items.read(CA_DER) ?: return null
        val deviceLabel = items.read(DEVICE_LABEL) ?: return null
        return StoredSession(
            endpoint = endpoint.decodeToString(),
            host = host.decodeToString(),
            credential = credential.decodeToString(),
            caDer = caDer,
            deviceLabel = deviceLabel.decodeToString(),
        )
    }

    override fun clear() = items.delete(ACCOUNTS, WHAT)

    /** Whether every field is stored WhenUnlockedThisDeviceOnly. For tests. */
    internal fun allFieldsWhenUnlockedThisDeviceOnly(): Boolean = items.allWhenUnlockedThisDeviceOnly(ACCOUNTS)

    private companion object {
        const val WHAT = "session"
        const val ENDPOINT = "endpoint"
        const val HOST = "host"
        const val CREDENTIAL = "credential"
        const val CA_DER = "ca-der"
        const val DEVICE_LABEL = "device-label"
        val ACCOUNTS = listOf(ENDPOINT, HOST, CREDENTIAL, CA_DER, DEVICE_LABEL)
    }
}