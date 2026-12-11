@file:OptIn(ExperimentalForeignApi::class)

package com.strugglebus.shared

import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.UByteVar
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.alloc
import kotlinx.cinterop.convert
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.readBytes
import kotlinx.cinterop.reinterpret
import kotlinx.cinterop.usePinned
import kotlinx.cinterop.value
import platform.CoreFoundation.CFDataCreate
import platform.CoreFoundation.CFDataGetBytePtr
import platform.CoreFoundation.CFDataGetLength
import platform.CoreFoundation.CFDataRef
import platform.CoreFoundation.CFDictionaryAddValue
import platform.CoreFoundation.CFDictionaryCreateMutable
import platform.CoreFoundation.CFDictionaryGetValue
import platform.CoreFoundation.CFDictionaryRef
import platform.CoreFoundation.CFMutableDictionaryRef
import platform.CoreFoundation.CFRelease
import platform.CoreFoundation.CFRetain
import platform.CoreFoundation.CFStringCreateWithCString
import platform.CoreFoundation.CFStringRef
import platform.CoreFoundation.CFTypeRef
import platform.CoreFoundation.CFTypeRefVar
import platform.CoreFoundation.kCFBooleanTrue
import platform.CoreFoundation.kCFStringEncodingUTF8
import platform.CoreFoundation.kCFTypeDictionaryKeyCallBacks
import platform.CoreFoundation.kCFTypeDictionaryValueCallBacks
import platform.Foundation.CFBridgingRelease
import platform.Security.SecItemAdd
import platform.Security.SecItemCopyMatching
import platform.Security.SecItemDelete
import platform.Security.errSecItemNotFound
import platform.Security.errSecSuccess
import platform.Security.kSecAttrAccessible
import platform.Security.kSecAttrAccessibleWhenUnlockedThisDeviceOnly
import platform.Security.kSecAttrAccount
import platform.Security.kSecAttrService
import platform.Security.kSecClass
import platform.Security.kSecClassGenericPassword
import platform.Security.kSecMatchLimit
import platform.Security.kSecMatchLimitOne
import platform.Security.kSecReturnAttributes
import platform.Security.kSecReturnData
import platform.Security.kSecValueData

/**
 * The session in the Keychain: one generic-password item per field, under [service], each
 * kSecAttrAccessibleWhenUnlockedThisDeviceOnly, so it never syncs to iCloud or goes into a backup.
 *
 * Never logs a value: errors carry only the Keychain's status code.
 */
class KeychainCredentialStore(private val service: String = SERVICE) : CredentialStore {

    override fun save(session: StoredSession) {
        clear()
        val fields = listOf(
            ENDPOINT to session.endpoint.encodeToByteArray(),
            CREDENTIAL to session.credential.encodeToByteArray(),
            CA_DER to session.caDer,
            DEVICE_LABEL to session.deviceLabel.encodeToByteArray(),
        )
        for ((account, value) in fields) {
            val status = cf { scope ->
                SecItemAdd(
                    scope.dictionary(
                        kSecClass to kSecClassGenericPassword,
                        kSecAttrService to scope.string(service),
                        kSecAttrAccount to scope.string(account),
                        kSecAttrAccessible to kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
                        kSecValueData to scope.data(value),
                    ),
                    null,
                )
            }
            if (status != errSecSuccess) {
                clear()
                throw IllegalStateException("Keychain refused to save the session (OSStatus $status)")
            }
        }
    }

    override fun load(): StoredSession? {
        val endpoint = read(ENDPOINT) ?: return null
        val credential = read(CREDENTIAL) ?: return null
        val caDer = read(CA_DER) ?: return null
        val deviceLabel = read(DEVICE_LABEL) ?: return null
        return StoredSession(
            endpoint = endpoint.decodeToString(),
            credential = credential.decodeToString(),
            caDer = caDer,
            deviceLabel = deviceLabel.decodeToString(),
        )
    }

    override fun clear() {
        val status = cf { scope ->
            SecItemDelete(
                scope.dictionary(
                    kSecClass to kSecClassGenericPassword,
                    kSecAttrService to scope.string(service),
                ),
            )
        }
        check(status == errSecSuccess || status == errSecItemNotFound) {
            "Keychain refused to clear the session (OSStatus $status)"
        }
    }

    /** Whether every stored field is WhenUnlockedThisDeviceOnly. For tests. */
    internal fun allFieldsWhenUnlockedThisDeviceOnly(): Boolean =
        ACCOUNTS.all { account -> accessibilityIs(account, kSecAttrAccessibleWhenUnlockedThisDeviceOnly) }

    private fun read(account: String): ByteArray? = cf { scope ->
        memScoped {
            val result = alloc<CFTypeRefVar>()
            val status = SecItemCopyMatching(
                scope.dictionary(
                    kSecClass to kSecClassGenericPassword,
                    kSecAttrService to scope.string(service),
                    kSecAttrAccount to scope.string(account),
                    kSecReturnData to kCFBooleanTrue,
                    kSecMatchLimit to kSecMatchLimitOne,
                ),
                result.ptr,
            )
            val data: CFDataRef? =             result.value?.reinterpret()
            scope.adopt(data)
            if (status != errSecSuccess || data == null) {
                null
            } else {
                val length = CFDataGetLength(data).toInt()
                if (length == 0) ByteArray(0) else CFDataGetBytePtr(data)!!.readBytes(length)
            }
        }
    }

    private fun accessibilityIs(account: String, expected: CFStringRef?): Boolean = cf { scope ->
        memScoped {
            val result = alloc<CFTypeRefVar>()
            val status = SecItemCopyMatching(
                scope.dictionary(
                    kSecClass to kSecClassGenericPassword,
                    kSecAttrService to scope.string(service),
                    kSecAttrAccount to scope.string(account),
                    kSecReturnAttributes to kCFBooleanTrue,
                    kSecMatchLimit to kSecMatchLimitOne,
                ),
                result.ptr,
            )
            val attributes: CFDictionaryRef? = result.value?.reinterpret()
            scope.adopt(attributes)
            status == errSecSuccess && attributes != null &&
                CFDictionaryGetValue(attributes, kSecAttrAccessible).bridgedString() == expected.bridgedString()
        }
    }

    companion object {
        const val SERVICE = "com.strugglebus.ipad"
        private const val ENDPOINT = "endpoint"
        private const val CREDENTIAL = "credential"
        private const val CA_DER = "ca-der"
        private const val DEVICE_LABEL = "device-label"
        private val ACCOUNTS = listOf(ENDPOINT, CREDENTIAL, CA_DER, DEVICE_LABEL)
    }
}

/** Core Foundation objects created in a [cf] block, released when it ends. */
private class CfScope {
    private val owned = mutableListOf<CFTypeRef>()

    fun adopt(ref: CFTypeRef?) {
        if (ref != null) owned += ref
    }

    fun string(value: String): CFStringRef? =
        CFStringCreateWithCString(null, value, kCFStringEncodingUTF8).also { adopt(it) }

    fun data(value: ByteArray): CFDataRef? {
        val bytes = if (value.isEmpty()) ByteArray(1) else value
        return bytes.usePinned { CFDataCreate(null, it.addressOf(0).reinterpret<UByteVar>(), value.size.convert()) }
            .also { adopt(it) }
    }

    fun dictionary(vararg entries: Pair<CFStringRef?, CFTypeRef?>): CFMutableDictionaryRef? {
        val dictionary = CFDictionaryCreateMutable(
            null,
            entries.size.convert(),
            kCFTypeDictionaryKeyCallBacks.ptr,
            kCFTypeDictionaryValueCallBacks.ptr,
        )
        entries.forEach { (key, value) -> CFDictionaryAddValue(dictionary, key, value) }
        adopt(dictionary)
        return dictionary
    }

    fun releaseAll() {
        owned.forEach { CFRelease(it) }
        owned.clear()
    }
}

/** A copy of a Core Foundation string as a Kotlin one. */
private fun CFTypeRef?.bridgedString(): String? = this?.let { CFBridgingRelease(CFRetain(it)) as? String }

private inline fun <T> cf(block: (CfScope) -> T): T {
    val scope = CfScope()
    try {
        return block(scope)
    } finally {
        scope.releaseAll()
    }
}
