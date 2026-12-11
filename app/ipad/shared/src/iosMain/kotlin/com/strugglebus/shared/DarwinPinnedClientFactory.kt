@file:OptIn(ExperimentalForeignApi::class)

package com.strugglebus.shared

import io.ktor.client.HttpClient
import kotlinx.cinterop.ExperimentalForeignApi
import io.ktor.client.engine.darwin.Darwin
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
class DarwinPinnedClientFactory : PinnedClientFactory {
    override fun create(caDer: ByteArray, host: String): HttpClient {
        val anchor = caDer.copyOf()
        return HttpClient(Darwin) {
            engine {
                // NSURLRequest's default 60 s idle timeout would cut the SSE stream between events;
                // Android's stream client has no read timeout. HttpTimeout, if installed, overrides this.
                configureRequest { setTimeoutInterval(Double.MAX_VALUE) }
                handleChallenge { _, _, challenge, completionHandler ->
                    val space = challenge.protectionSpace
                    val trust = space.serverTrust
                    val trusted = space.authenticationMethod == NSURLAuthenticationMethodServerTrust &&
                        trust != null &&
                        space.host.equals(host, ignoreCase = true) &&
                        trustsOnlyAnchor(trust, anchor, host)
                    if (trusted) {
                        completionHandler(
                            NSURLSessionAuthChallengeUseCredential,
                            NSURLCredential.credentialForTrust(trust),
                        )
                    } else {
                        completionHandler(NSURLSessionAuthChallengeCancelAuthenticationChallenge, null)
                    }
                }
            }
        }
    }
}
