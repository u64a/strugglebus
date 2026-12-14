@file:OptIn(ExperimentalForeignApi::class)

package com.strugglebus.shared

import com.strugglebus.shared.network.MobileApi
import io.ktor.client.HttpClient
import io.ktor.client.plugins.HttpTimeout
import kotlinx.cinterop.ExperimentalForeignApi
import io.ktor.client.engine.darwin.Darwin
import kotlin.concurrent.atomics.AtomicBoolean
import kotlin.concurrent.atomics.ExperimentalAtomicApi
import platform.Foundation.NSURLAuthenticationMethodServerTrust
import platform.Foundation.NSURLCredential
import platform.Foundation.NSURLSessionAuthChallengeCancelAuthenticationChallenge
import platform.Foundation.NSURLSessionAuthChallengeUseCredential
import platform.Foundation.credentialForTrust
import platform.Foundation.serverTrust

/**
 * Ktor clients on the Darwin engine that trust only the bus's CA. Before enrolment the caller
 * passes the CA from the scanned payload (already checked against its SHA-256); after, the one
 * the [CredentialStore] holds.
 *
 * Every authentication challenge that is not the server trust for [host], or whose chain does not
 * lead to the CA, is cancelled, so the request fails rather than falling back to the system roots.
 */
@OptIn(ExperimentalAtomicApi::class)
class DarwinPinnedClientFactory : PinnedClientFactory {
    override fun create(caDer: ByteArray, host: String): HttpClient {
        val anchor = caDer.copyOf()
        val trustAccepted = AtomicBoolean(false)
        return HttpClient(Darwin) {
            // Ktor's Darwin engine turns a request's socket timeout into NSURLRequest.timeoutInterval
            // (the longest idle wait for data), and Ktor's "infinite" into Double.MAX_VALUE, which
            // NSURLSession mishandles. MobileApi sets a finite one on every request; this is the
            // fallback for any request that does not. Nothing may set timeoutInterval in
            // configureRequest: the engine applies that after the request's own timeout.
            install(HttpTimeout) { socketTimeoutMillis = MobileApi.REQUEST_TIMEOUT_MILLIS }
            engine {
                handleChallenge { _, _, challenge, completionHandler ->
                    val space = challenge.protectionSpace
                    val trust = space.serverTrust
                    val trusted = space.authenticationMethod == NSURLAuthenticationMethodServerTrust &&
                        trust != null &&
                        space.host.equals(host, ignoreCase = true) &&
                        trustsOnlyAnchor(trust, anchor, host)
                    if (trusted) {
                        trustAccepted.store(true)
                        completionHandler(
                            NSURLSessionAuthChallengeUseCredential,
                            NSURLCredential.credentialForTrust(trust),
                        )
                    } else {
                        completionHandler(NSURLSessionAuthChallengeCancelAuthenticationChallenge, null)
                    }
                }
            }
        }.also { it.attributes.put(BusTrustAccepted, trustAccepted) }
    }
}
