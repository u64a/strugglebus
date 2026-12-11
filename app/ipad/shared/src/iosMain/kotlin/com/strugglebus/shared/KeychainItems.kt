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
 * Generic-password items under one Keychain [service], each kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
 * so nothing syncs to iCloud or goes into a backup. A value is never logged and never put in an
 * exception: errors carry only what was being stored and the Keychain's status code.
 */
internal class KeychainItems(private val service: String) {

    /** Replaces [accounts]' items with [fields]; on a failure none of them is left behind. */
    fun replace(accounts: List<String>, fields: List<Pair<String, ByteArray>>, what: String) {
        delete(accounts, what)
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
                delete(accounts, what)
                throw IllegalStateException("Keychain refused to save the $what (OSStatus $status)")
            }
        }
    }

    fun read(account: String): ByteArray? = cf { scope ->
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

    fun delete(accounts: List<String>, what: String) {
        for (account in accounts) {
            val status = cf { scope ->
                SecItemDelete(
                    scope.dictionary(
                        kSecClass to kSecClassGenericPassword,
                        kSecAttrService to scope.string(service),
                        kSecAttrAccount to scope.string(account),
                    ),
                )
            }
            check(status == errSecSuccess || status == errSecItemNotFound) {
                "Keychain refused to clear the $what (OSStatus $status)"
            }
        }
    }

    /** Whether every one of [accounts] is stored, WhenUnlockedThisDeviceOnly. For tests. */
    fun allWhenUnlockedThisDeviceOnly(accounts: List<String>): Boolean =
        accounts.all { account -> accessibilityIs(account, kSecAttrAccessibleWhenUnlockedThisDeviceOnly) }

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
    }
}
/** Core Foundation objects created in a [cf] block, released when it ends. */
internal class CfScope {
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
internal fun CFTypeRef?.bridgedString(): String? = this?.let { CFBridgingRelease(CFRetain(it)) as? String }

internal inline fun <T> cf(block: (CfScope) -> T): T {
    val scope = CfScope()
    try {
        return block(scope)
    } finally {
        scope.releaseAll()
    }
}
