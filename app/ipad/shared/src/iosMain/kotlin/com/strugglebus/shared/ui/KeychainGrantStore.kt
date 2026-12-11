@file:OptIn(ExperimentalForeignApi::class)

package com.strugglebus.shared.ui

import com.strugglebus.shared.ui.port.GrantStore
import com.strugglebus.shared.ui.port.StoredGrant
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
import kotlin.time.Instant

/**
 * The #humans write grant in the Keychain, beside the session (KeychainCredentialStore) under its own
 * [service]: one generic-password item per field, each kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
 * so it never syncs to iCloud or goes into a backup. The device owner's password is never given to it.
 *
 * Never logs a value: errors carry only the Keychain's status code.
 */
class KeychainGrantStore(private val service: String = SERVICE) : GrantStore {

    override fun save(grant: StoredGrant) {
        clear()
        val fields = buildList {
            add(DEVICE_ID to grant.deviceId.encodeToByteArray())
            add(GRANT_SECRET to grant.grantSecret.encodeToByteArray())
            grant.expiresAt?.let { add(EXPIRES_AT to it.toString().encodeToByteArray()) }
        }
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
                throw IllegalStateException("Keychain refused to save the grant (OSStatus $status)")
            }
        }
    }

    override fun load(): StoredGrant? {
        val deviceId = read(DEVICE_ID) ?: return null
        val grantSecret = read(GRANT_SECRET) ?: return null
        val expiresAt = read(EXPIRES_AT)?.let { runCatching { Instant.parse(it.decodeToString()) }.getOrNull() }
        return StoredGrant(deviceId.decodeToString(), grantSecret.decodeToString(), expiresAt)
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
            "Keychain refused to clear the grant (OSStatus $status)"
        }
    }

    /** Whether every stored field is WhenUnlockedThisDeviceOnly. For tests. */
    internal fun allFieldsWhenUnlockedThisDeviceOnly(): Boolean =
        listOf(DEVICE_ID, GRANT_SECRET).all { account -> accessibilityIs(account, kSecAttrAccessibleWhenUnlockedThisDeviceOnly) } &&
            (read(EXPIRES_AT) == null || accessibilityIs(EXPIRES_AT, kSecAttrAccessibleWhenUnlockedThisDeviceOnly))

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
            val data: CFDataRef? = result.value?.reinterpret()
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
        const val SERVICE = "com.strugglebus.ipad.grant"
        private const val DEVICE_ID = "device-id"
        private const val GRANT_SECRET = "grant-secret"
        private const val EXPIRES_AT = "expires-at"
    }
}

// The same Core Foundation handling as KeychainCredentialStore's (kept private there).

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

private fun CFTypeRef?.bridgedString(): String? = this?.let { CFBridgingRelease(CFRetain(it)) as? String }

private inline fun <T> cf(block: (CfScope) -> T): T {
    val scope = CfScope()
    try {
        return block(scope)
    } finally {
        scope.releaseAll()
    }
}
