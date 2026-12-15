package com.strugglebus.shared

import com.strugglebus.shared.enrollment.IpLiteral

/**
 * The enrolled session in the Keychain: one generic-password item per field under [service]
 * (`com.strugglebus.ipad`), each kSecAttrAccessibleWhenUnlockedThisDeviceOnly. [clear] removes the
 * session's items on sign-out; the grant is [KeychainGrantStore]'s.
 *
 * The bus's IPs (B-130) are one more item, `bus-ips`: the literals in UTF-8, one per line, empty
 * when there are none. A session saved before that item existed has none, and loads with no IPs.
 * The device ID (B-153b) is `device-id`, UTF-8; a session saved before it loads with an empty one.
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
                BUS_IPS to encodeBusIps(session.busIps),
                DEVICE_ID to session.deviceId.encodeToByteArray(),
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
            busIps = items.read(BUS_IPS)?.let { decodeBusIps(it) }.orEmpty(),
            deviceId = items.read(DEVICE_ID)?.decodeToString().orEmpty(),
        )
    }

    override fun clear() = items.delete(ACCOUNTS, WHAT)

    /** Whether every field is stored WhenUnlockedThisDeviceOnly. For tests. */
    internal fun allFieldsWhenUnlockedThisDeviceOnly(): Boolean = items.allWhenUnlockedThisDeviceOnly(ACCOUNTS)

    internal companion object {
        const val WHAT = "session"
        const val ENDPOINT = "endpoint"
        const val HOST = "host"
        const val CREDENTIAL = "credential"
        const val CA_DER = "ca-der"
        const val DEVICE_LABEL = "device-label"
        const val BUS_IPS = "bus-ips"
        const val DEVICE_ID = "device-id"
        val ACCOUNTS = listOf(ENDPOINT, HOST, CREDENTIAL, CA_DER, DEVICE_LABEL, BUS_IPS, DEVICE_ID)

        fun encodeBusIps(busIps: List<String>): ByteArray = busIps.joinToString("\n").encodeToByteArray()

        /** The stored IPs, keeping only valid literals, as the payload and the status refresh do. */
        fun decodeBusIps(bytes: ByteArray): List<String> {
            if (bytes.isEmpty()) return emptyList()
            return IpLiteral.validBusIps(bytes.decodeToString().split('\n'))
        }
    }
}