@file:OptIn(ExperimentalForeignApi::class)

package com.strugglebus.shared

import com.strugglebus.shared.network.MobileApi
import io.ktor.client.HttpClient
import io.ktor.client.plugins.HttpTimeout
import kotlinx.cinterop.ExperimentalForeignApi
import io.ktor.client.engine.darwin.Darwin
import platform.Foundation.NSURLAuthenticationMethodServerTrust
import platform.Foundation.NSURLCredential
import platform.Foundation.NSURLSessionAuthChallengeCancelAuthenticationChallenge
import platform.Foundation.NSURLSessionAuthChallengeUseCredential
import platform.Foundation.credentialForTrust
import platform.Foundation.serverTrust
import platform.Security.tls_protocol_version_TLSv13

/**
 * Ktor clients on the Darwin engine that trust only the bus's CA. Before enrolment the caller
 * passes the CA from the scanned payload (already checked against its SHA-256); after, the one
 * the [CredentialStore] holds.
 *
 * Every authentication challenge that is not the server trust for [host], or whose chain does not
 * lead to the CA, is cancelled, so the request fails rather than falling back to the system roots.
 *
 * TLS 1.3 only (B-144-7). The app's Info.plist turns App Transport Security off
 * (NSAllowsArbitraryLoads), because ATS refuses a chain our handler accepted from the bus's own CA
 * (-1200, -9802). Every TLS 1.3 key exchange is ephemeral, so this keeps the forward secrecy ATS
 * required. This handler stays the only trust path; MobileApi only builds https:// requests.
 */
class DarwinPinnedClientFactory : PinnedClientFactory {
    override fun create(caDer: ByteArray, host: String): HttpClient {
        val anchor = caDer.copyOf()
        val record = BusTrustRecord()
        return HttpClient(Darwin) {
            // Ktor's Darwin engine turns a request's socket timeout into NSURLRequest.timeoutInterval
            // (the longest idle wait for data), and Ktor's "infinite" into Double.MAX_VALUE, which
            // NSURLSession mishandles. MobileApi sets a finite one on every request; this is the
            // fallback for any request that does not. Nothing may set timeoutInterval in
            // configureRequest: the engine applies that after the request's own timeout.
            install(HttpTimeout) { socketTimeoutMillis = MobileApi.REQUEST_TIMEOUT_MILLIS }
            engine {
                configureSession { TLSMinimumSupportedProtocolVersion = tls_protocol_version_TLSv13 }
                handleChallenge { _, _, challenge, completionHandler ->
                    val space = challenge.protectionSpace
                    val trust = space.serverTrust
                    val refusal = when {
                        space.authenticationMethod != NSURLAuthenticationMethodServerTrust ->
                            "the bus asked for ${space.authenticationMethod}, not server trust"
                        trust == null -> "the bus presented no certificate chain"
                        !space.host.equals(host, ignoreCase = true) ->
                            "host check failed: connected to ${space.host}, enrolled for $host"
                        else -> refusalOf(trust, anchor, host)?.let { "anchor check failed: $it" }
                    }
                    if (refusal == null && trust != null) {
                        record.accept()
                        completionHandler(
                            NSURLSessionAuthChallengeUseCredential,
                            NSURLCredential.credentialForTrust(trust),
                        )
                    } else {
                        record.refuse(refusal ?: "the bus presented no certificate chain")
                        completionHandler(NSURLSessionAuthChallengeCancelAuthenticationChallenge, null)
                    }
                }
            }
        }.also { it.attributes.put(BusTrust, record) }
    }
}
