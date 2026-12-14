@file:OptIn(UnsafeNumber::class, ExperimentalForeignApi::class)

package com.strugglebus.shared.network

import com.strugglebus.shared.DarwinPinnedClientFactory
import com.strugglebus.shared.network.ConnectionFailureKind.CANNOT_CONNECT
import com.strugglebus.shared.network.ConnectionFailureKind.CERTIFICATE_REFUSED
import com.strugglebus.shared.network.ConnectionFailureKind.CONNECTION_LOST
import com.strugglebus.shared.network.ConnectionFailureKind.HOST_NOT_FOUND
import com.strugglebus.shared.network.ConnectionFailureKind.OFFLINE
import com.strugglebus.shared.network.ConnectionFailureKind.SECURE_CONNECTION_FAILED
import com.strugglebus.shared.network.ConnectionFailureKind.TIMED_OUT
import com.strugglebus.shared.network.ConnectionFailureKind.UNKNOWN
import io.ktor.client.engine.darwin.DarwinClientEngineConfig
import io.ktor.client.engine.darwin.DarwinHttpRequestException
import io.ktor.client.plugins.SocketTimeoutException
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.url
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.UnsafeNumber
import kotlinx.cinterop.convert
import kotlinx.io.IOException
import platform.Foundation.NSCocoaErrorDomain
import platform.Foundation.NSError
import platform.Foundation.NSMutableURLRequest
import platform.Foundation.NSURL
import platform.Foundation.NSURLErrorDomain
import platform.Foundation.NSUnderlyingErrorKey
import kotlin.test.Test
import kotlin.test.assertEquals

/** How a Darwin NSURLSession error reaches the app, and that no request is sent with an infinite timeout. */
class DarwinConnectionFailureTest {
    private fun darwinFailure(code: Long, domain: String? = NSURLErrorDomain) =
        DarwinHttpRequestException(NSError.errorWithDomain(domain!!, code.convert(), null))

    @Test
    fun eachUrlErrorCodeMapsToItsKind() {
        val expected = mapOf(
            -1003L to HOST_NOT_FOUND, // NSURLErrorCannotFindHost
            -1006L to HOST_NOT_FOUND, // NSURLErrorDNSLookupFailed
            -1004L to CANNOT_CONNECT, // NSURLErrorCannotConnectToHost
            -999L to CERTIFICATE_REFUSED, // NSURLErrorCancelled: our challenge handler's refusal
            -1202L to CERTIFICATE_REFUSED, // NSURLErrorServerCertificateUntrusted
            -1201L to CERTIFICATE_REFUSED, // NSURLErrorServerCertificateHasBadDate
            -1203L to CERTIFICATE_REFUSED, // NSURLErrorServerCertificateHasUnknownRoot
            -1204L to CERTIFICATE_REFUSED, // NSURLErrorServerCertificateNotYetValid
            -1200L to SECURE_CONNECTION_FAILED, // NSURLErrorSecureConnectionFailed
            -1009L to OFFLINE, // NSURLErrorNotConnectedToInternet
            -1018L to OFFLINE, // NSURLErrorInternationalRoamingOff
            -1020L to OFFLINE, // NSURLErrorDataNotAllowed
            -1001L to TIMED_OUT, // NSURLErrorTimedOut
            -1005L to CONNECTION_LOST, // NSURLErrorNetworkConnectionLost
            -1011L to UNKNOWN, // NSURLErrorBadServerResponse
        )
        expected.forEach { (code, kind) ->
            assertEquals(ConnectionFailure(kind, NSURLErrorDomain, code), classifyConnectionFailure(darwinFailure(code)), "code $code")
        }
    }

    @Test
    fun theDiagnosticIsTheDomainAndCodeOnly() {
        assertEquals("NSURLErrorDomain -1003", classifyConnectionFailure(darwinFailure(-1003)).diagnostic)
    }

    /** As NSURLSession reports a failed handshake: the SecureTransport status sits in the userInfo. */
    @Test
    fun aFailedHandshakeKeepsItsUnderlyingErrorAndStreamCodesButNotItsUrl() {
        val stream = mapOf<Any?, Any?>("_kCFStreamErrorDomainKey" to 3, "_kCFStreamErrorCodeKey" to -9807)
        val underlying = NSError.errorWithDomain("kCFErrorDomainCFNetwork", (-1200L).convert(), stream)
        val error = NSError.errorWithDomain(
            NSURLErrorDomain,
            (-1200L).convert(),
            stream + mapOf(NSUnderlyingErrorKey to underlying, "NSErrorFailingURLStringKey" to "https://bus.example.test/?q=1"),
        )

        val failure = classifyConnectionFailure(DarwinHttpRequestException(error))

        assertEquals(SECURE_CONNECTION_FAILED, failure.kind)
        assertEquals(
            "NSURLErrorDomain -1200; underlying kCFErrorDomainCFNetwork -1200; stream 3 -9807",
            failure.diagnostic,
        )
        val onlyUnderneath = NSError.errorWithDomain(NSURLErrorDomain, (-1200L).convert(), mapOf<Any?, Any?>(NSUnderlyingErrorKey to underlying))
        assertEquals("3 -9807", classifyConnectionFailure(DarwinHttpRequestException(onlyUnderneath)).stream)
    }

    @Test
    fun anErrorOfAnotherDomainIsUnknownButKeepsItsCode() {
        assertEquals(ConnectionFailure(UNKNOWN, NSCocoaErrorDomain, -1003), classifyConnectionFailure(darwinFailure(-1003, NSCocoaErrorDomain)))
    }

    /** Ktor turns NSURLErrorTimedOut into its own SocketTimeoutException. */
    @Test
    fun ktorsSocketTimeoutIsATimeout() {
        val request = HttpRequestBuilder().apply { url("https://bus.example.test/") }.build()

        assertEquals(ConnectionFailure(TIMED_OUT, NSURLErrorDomain, -1001), classifyConnectionFailure(SocketTimeoutException(request)))
    }

    @Test
    fun aWrappedErrorIsFoundDownTheCauseChain() {
        val wrapped = IOException("wrapped", darwinFailure(-1004))

        assertEquals(CANNOT_CONNECT, classifyConnectionFailure(wrapped).kind)
        assertEquals(UNKNOWN, classifyConnectionFailure(IOException("plain")).kind)
    }

    /** The engine applies configureRequest after the request's own timeout: it must leave it alone. */
    @Test
    fun theClientNeverOverridesTheRequestTimeout() {
        val client = DarwinPinnedClientFactory().create(byteArrayOf(1, 2, 3), "bus.example.test")
        try {
            val request = NSMutableURLRequest.requestWithURL(NSURL.URLWithString("https://bus.example.test/")!!)
            request.setTimeoutInterval(30.0)

            (client.engine.config as DarwinClientEngineConfig).requestConfig(request)

            assertEquals(30.0, request.timeoutInterval)
        } finally {
            client.close()
        }
    }
}
