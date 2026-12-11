@file:OptIn(ExperimentalForeignApi::class)

package com.strugglebus.shared

import kotlinx.cinterop.COpaquePointerVar
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.UByteVar
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.allocArrayOf
import kotlinx.cinterop.convert
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.reinterpret
import kotlinx.cinterop.usePinned
import platform.CoreFoundation.CFArrayCreate
import platform.CoreFoundation.CFDataCreate
import platform.CoreFoundation.CFDateCreate
import platform.CoreFoundation.CFRelease
import platform.CoreFoundation.CFStringCreateWithCString
import platform.CoreFoundation.CFTypeRef
import platform.CoreFoundation.kCFStringEncodingUTF8
import platform.CoreFoundation.kCFTypeArrayCallBacks
import platform.Security.SecCertificateCreateWithData
import platform.Security.SecCertificateRef
import platform.Security.SecPolicyCreateSSL
import platform.Security.SecTrustEvaluateWithError
import platform.Security.SecTrustRef
import platform.Security.SecTrustSetAnchorCertificates
import platform.Security.SecTrustSetAnchorCertificatesOnly
import platform.Security.SecTrustSetPolicies
import platform.Security.SecTrustSetVerifyDate
import platform.Security.errSecSuccess

/**
 * Whether [trust] (the server's chain) leads to [caDer] and names [host], trusting [caDer] as
 * the ONLY anchor: SecTrustSetAnchorCertificatesOnly(true), so never the system roots. The policy
 * is the default SSL policy for [host]: server use, name, validity dates and key usage.
 *
 * The iOS counterpart of Android's PinnedHttpClientProvider, whose trust store holds only the
 * enrolled CA and whose hostname verifier checks the bus's name.
 *
 * [verifyAtReferenceSeconds] (seconds since 2001-01-01) is for tests only; null means now.
 */
internal fun trustsOnlyAnchor(
    trust: SecTrustRef,
    caDer: ByteArray,
    host: String,
    verifyAtReferenceSeconds: Double? = null,
): Boolean {
    if (host.isEmpty()) return false
    val anchor = certificateFromDer(caDer) ?: return false
    val created = mutableListOf<CFTypeRef?>(anchor)
    try {
        val hostName = CFStringCreateWithCString(null, host, kCFStringEncodingUTF8).also { created += it }
        val policy = SecPolicyCreateSSL(true, hostName).also { created += it } ?: return false
        val anchors = memScoped {
            val values = allocArrayOf(anchor)
            CFArrayCreate(null, values.reinterpret<COpaquePointerVar>(), 1, kCFTypeArrayCallBacks.ptr)
        }.also { created += it } ?: return false

        if (SecTrustSetPolicies(trust, policy) != errSecSuccess) return false
        if (SecTrustSetAnchorCertificates(trust, anchors) != errSecSuccess) return false
        if (SecTrustSetAnchorCertificatesOnly(trust, true) != errSecSuccess) return false
        if (verifyAtReferenceSeconds != null) {
            val date = CFDateCreate(null, verifyAtReferenceSeconds).also { created += it }
            if (SecTrustSetVerifyDate(trust, date) != errSecSuccess) return false
        }
        return SecTrustEvaluateWithError(trust, null)
    } finally {
        created.forEach { if (it != null) CFRelease(it) }
    }
}

/** A certificate from its DER bytes, or null if they aren't one. The caller releases it. */
internal fun certificateFromDer(der: ByteArray): SecCertificateRef? {
    if (der.isEmpty()) return null
    val data = der.usePinned { CFDataCreate(null, it.addressOf(0).reinterpret<UByteVar>(), der.size.convert()) }
        ?: return null
    try {
        return SecCertificateCreateWithData(null, data)
    } finally {
        CFRelease(data)
    }
}
