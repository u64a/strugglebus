@file:OptIn(UnsafeNumber::class)

package com.strugglebus.shared.network

import com.strugglebus.shared.network.ConnectionFailureKind.CANNOT_CONNECT
import com.strugglebus.shared.network.ConnectionFailureKind.CERTIFICATE_REFUSED
import com.strugglebus.shared.network.ConnectionFailureKind.CONNECTION_LOST
import com.strugglebus.shared.network.ConnectionFailureKind.HOST_NOT_FOUND
import com.strugglebus.shared.network.ConnectionFailureKind.OFFLINE
import com.strugglebus.shared.network.ConnectionFailureKind.SECURE_CONNECTION_FAILED
import com.strugglebus.shared.network.ConnectionFailureKind.TIMED_OUT
import com.strugglebus.shared.network.ConnectionFailureKind.UNKNOWN
import io.ktor.client.engine.darwin.DarwinHttpRequestException
import io.ktor.client.network.sockets.SocketTimeoutException
import kotlinx.cinterop.UnsafeNumber
import platform.Foundation.NSError
import platform.Foundation.NSNumber
import platform.Foundation.NSUnderlyingErrorKey
import platform.Foundation.NSURLErrorCancelled
import platform.Foundation.NSURLErrorCannotConnectToHost
import platform.Foundation.NSURLErrorCannotFindHost
import platform.Foundation.NSURLErrorDNSLookupFailed
import platform.Foundation.NSURLErrorDataNotAllowed
import platform.Foundation.NSURLErrorDomain
import platform.Foundation.NSURLErrorInternationalRoamingOff
import platform.Foundation.NSURLErrorNetworkConnectionLost
import platform.Foundation.NSURLErrorNotConnectedToInternet
import platform.Foundation.NSURLErrorSecureConnectionFailed
import platform.Foundation.NSURLErrorServerCertificateHasBadDate
import platform.Foundation.NSURLErrorServerCertificateHasUnknownRoot
import platform.Foundation.NSURLErrorServerCertificateNotYetValid
import platform.Foundation.NSURLErrorServerCertificateUntrusted
import platform.Foundation.NSURLErrorTimedOut

/**
 * Ktor's Darwin engine fails a request with [DarwinHttpRequestException], which carries the
 * NSURLSession error, except for `NSURLErrorTimedOut`, which it turns into [SocketTimeoutException].
 * Coroutines may wrap either to recover its stack trace, so the whole cause chain is searched.
 */
actual fun classifyConnectionFailure(failure: Throwable): ConnectionFailure {
    for (cause in generateSequence(failure) { it.cause }) {
        when (cause) {
            is DarwinHttpRequestException -> return classifyNsError(cause.origin)
            is SocketTimeoutException -> return ConnectionFailure(TIMED_OUT, NSURLErrorDomain, NSURLErrorTimedOut.toLong())
        }
    }
    return ConnectionFailure(UNKNOWN)
}

/**
 * The NSURLSession error's kind, plus what a failed handshake leaves in its userInfo: the
 * underlying error's domain and code, and the CFStream error domain and code (the SecureTransport
 * status), from the error itself or else its underlying error. Never the URL keys.
 */
internal fun classifyNsError(error: NSError): ConnectionFailure {
    val underlying = error.userInfo[NSUnderlyingErrorKey] as? NSError
    return classifyUrlError(error.domain, error.code.toLong()).copy(
        underlying = underlying?.let { "${it.domain} ${it.code}" },
        stream = streamErrorOf(error.userInfo) ?: underlying?.let { streamErrorOf(it.userInfo) },
    )
}

private fun streamErrorOf(info: Map<Any?, *>): String? {
    val domain = numberOf(info["_kCFStreamErrorDomainKey"])
    val code = numberOf(info["_kCFStreamErrorCodeKey"])
    return if (domain == null && code == null) null else "${domain ?: "?"} ${code ?: "?"}"
}

private fun numberOf(value: Any?): Long? = when (value) {
    is NSNumber -> value.longLongValue
    is Number -> value.toLong()
    else -> null
}

internal fun classifyUrlError(domain: String?, code: Long): ConnectionFailure {
    val kind = if (domain != NSURLErrorDomain) {
        UNKNOWN
    } else {
        when (code) {
            NSURLErrorCannotFindHost.toLong(), NSURLErrorDNSLookupFailed.toLong() -> HOST_NOT_FOUND
            NSURLErrorCannotConnectToHost.toLong() -> CANNOT_CONNECT
            // Cancelled is what our challenge handler's refusal of the bus's certificate becomes.
            NSURLErrorCancelled.toLong(),
            NSURLErrorServerCertificateUntrusted.toLong(),
            NSURLErrorServerCertificateHasBadDate.toLong(),
            NSURLErrorServerCertificateHasUnknownRoot.toLong(),
            NSURLErrorServerCertificateNotYetValid.toLong(),
            -> CERTIFICATE_REFUSED
            NSURLErrorSecureConnectionFailed.toLong() -> SECURE_CONNECTION_FAILED
            NSURLErrorNotConnectedToInternet.toLong(),
            NSURLErrorInternationalRoamingOff.toLong(),
            NSURLErrorDataNotAllowed.toLong(),
            -> OFFLINE
            NSURLErrorTimedOut.toLong() -> TIMED_OUT
            NSURLErrorNetworkConnectionLost.toLong() -> CONNECTION_LOST
            else -> UNKNOWN
        }
    }
    return ConnectionFailure(kind, domain, code)
}
