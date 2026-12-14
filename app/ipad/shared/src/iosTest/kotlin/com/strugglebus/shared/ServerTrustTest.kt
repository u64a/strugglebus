@file:OptIn(ExperimentalForeignApi::class, ExperimentalEncodingApi::class)

package com.strugglebus.shared

import kotlinx.cinterop.COpaquePointerVar
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.alloc
import kotlinx.cinterop.allocArrayOf
import kotlinx.cinterop.convert
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.reinterpret
import kotlinx.cinterop.value
import platform.CoreFoundation.CFArrayCreate
import platform.CoreFoundation.CFRelease
import platform.CoreFoundation.kCFTypeArrayCallBacks
import platform.Security.SecPolicyCreateBasicX509
import platform.Security.SecTrustCreateWithCertificates
import platform.Security.SecTrustRef
import platform.Security.SecTrustRefVar
import platform.Security.errSecSuccess
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ServerTrustTest {
    private val enrolledCa = Base64.decode(TestCertificates.enrolledCa)
    private val otherCa = Base64.decode(TestCertificates.otherCa)
    private val ecdsaRoot = Base64.decode(TestCertificates.ecdsaRootCa)
    private val ecdsaIssuing = Base64.decode(TestCertificates.ecdsaIssuingCa)

    @Test
    fun acceptsAChainToTheEnrolledCa() {
        withServerTrust(TestCertificates.serverFromEnrolledCa) { trust ->
            assertNull(refusalOf(trust, enrolledCa, TestCertificates.HOST, AT_2027_06_01))
        }
    }

    @Test
    fun refusesAChainToADifferentCa() {
        withServerTrust(TestCertificates.serverFromOtherCa) { trust ->
            assertFalse(trustsOnlyAnchor(trust, enrolledCa, TestCertificates.HOST, AT_2027_06_01))
        }
    }

    @Test
    fun refusesTheEnrolledChainWhenAnotherCaIsTheAnchor() {
        withServerTrust(TestCertificates.serverFromEnrolledCa) { trust ->
            assertFalse(trustsOnlyAnchor(trust, otherCa, TestCertificates.HOST, AT_2027_06_01))
        }
    }

    @Test
    fun refusesANameMismatch() {
        withServerTrust(TestCertificates.serverFromEnrolledCa) { trust ->
            assertFalse(trustsOnlyAnchor(trust, enrolledCa, "other.test", AT_2027_06_01))
        }
    }

    @Test
    fun refusesAnExpiredServerCertificate() {
        withServerTrust(TestCertificates.serverFromEnrolledCa) { trust ->
            assertFalse(trustsOnlyAnchor(trust, enrolledCa, TestCertificates.HOST, AT_2029_06_01))
        }
    }

    @Test
    fun refusesCaBytesThatAreNotACertificate() {
        withServerTrust(TestCertificates.serverFromEnrolledCa) { trust ->
            assertFalse(trustsOnlyAnchor(trust, byteArrayOf(1, 2, 3), TestCertificates.HOST, AT_2027_06_01))
            assertFalse(trustsOnlyAnchor(trust, ByteArray(0), TestCertificates.HOST, AT_2027_06_01))
        }
    }

    // The bus's real shape: a 24-hour ECDSA leaf presented with its issuing CA, the root not sent.
    @Test
    fun acceptsTheLiveShapedEcdsaChainWithTheRootAsAnchor() {
        withServerTrust(TestCertificates.ecdsaServer, TestCertificates.ecdsaIssuingCa) { trust ->
            assertNull(refusalOf(trust, ecdsaRoot, TestCertificates.ECDSA_HOST, AT_2027_06_01_NOON))
        }
    }

    @Test
    fun acceptsTheLiveShapedEcdsaChainWithTheIssuingCaAsAnchor() {
        withServerTrust(TestCertificates.ecdsaServer, TestCertificates.ecdsaIssuingCa) { trust ->
            assertNull(refusalOf(trust, ecdsaIssuing, TestCertificates.ECDSA_HOST, AT_2027_06_01_NOON))
        }
    }

    @Test
    fun refusesTheLiveShapedEcdsaChainOnceItsLeafHasExpiredAndSaysWhy() {
        withServerTrust(TestCertificates.ecdsaServer, TestCertificates.ecdsaIssuingCa) { trust ->
            val reason = refusalOf(trust, ecdsaRoot, TestCertificates.ECDSA_HOST, AT_2027_06_03)
            assertNotNull(reason)
            assertTrue(reason.isNotBlank())
        }
    }

    private fun withServerTrust(vararg presentedBase64: String, block: (SecTrustRef) -> Unit) {
        val presented = presentedBase64.map { assertNotNull(certificateFromDer(Base64.decode(it))) }
        // A basic X.509 policy to start, as the server hands over a trust object; the check sets its own.
        val policy = SecPolicyCreateBasicX509()
        try {
            memScoped {
                val certificates = CFArrayCreate(
                    null,
                    allocArrayOf(presented).reinterpret<COpaquePointerVar>(),
                    presented.size.convert(),
                    kCFTypeArrayCallBacks.ptr,
                )
                val trustVar = alloc<SecTrustRefVar>()
                val status = SecTrustCreateWithCertificates(certificates, policy, trustVar.ptr)
                CFRelease(certificates)
                assertTrue(status == errSecSuccess, "SecTrustCreateWithCertificates: $status")
                val trust = assertNotNull(trustVar.value)
                try {
                    block(trust)
                } finally {
                    CFRelease(trust)
                }
            }
        } finally {
            CFRelease(policy)
            presented.forEach { CFRelease(it) }
        }
    }
    private companion object {
        // Seconds since 2001-01-01T00:00:00Z, the reference date Core Foundation counts from.
        const val AT_2027_06_01 = 833_500_800.0
        const val AT_2027_06_01_NOON = 833_544_000.0
        const val AT_2027_06_03 = 833_673_600.0
        const val AT_2029_06_01 = 896_659_200.0
    }
}
