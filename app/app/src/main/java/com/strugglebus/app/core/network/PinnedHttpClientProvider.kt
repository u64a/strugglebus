package com.strugglebus.app.core.network

import android.util.Log
import okhttp3.Dns
import okhttp3.OkHttpClient
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

class PinnedHttpClientProvider(
    systemDns: Dns = Dns.SYSTEM,
    private val log: (String) -> Unit = { Log.i(TAG, it) },
    private val clientFactory: (ByteArray) -> OkHttpClient = ::buildPinnedClient,
) {
    @Volatile
    private var cached: CachedClients? = null

    // Shared by every client this provider makes; it only ever serves the one enrolled bus.
    private val dns = BusFallbackDns(systemDns)

    /**
     * A client for reads: [stream] selects the one with no read timeout. Reads keep OkHttp's
     * retry on a dropped pooled connection, because a GET is safe to send again. [savedIps] are
     * the bus's addresses to use if its name won't resolve (null: none).
     */
    fun client(caDer: ByteArray, stream: Boolean, savedIps: SavedBusIps? = null): OkHttpClient =
        clientsFor(caDer, savedIps).let { if (stream) it.stream else it.regular }

    /**
     * A client for writes (every POST): the read client with OkHttp's retry turned off, so a
     * write the bus may already have read is never sent again by itself. Derived with
     * newBuilder(), so it shares the read client's TLS settings, and so its pinning, unchanged.
     */
    fun writeClient(caDer: ByteArray, savedIps: SavedBusIps? = null): OkHttpClient =
        clientsFor(caDer, savedIps).write

    private fun clientsFor(caDer: ByteArray, savedIps: SavedBusIps?): CachedClients {
        dns.saved = savedIps
        val fingerprint = MessageDigest.getInstance("SHA-256").digest(caDer)
        cached?.takeIf { it.fingerprint.contentEquals(fingerprint) }?.let { return it }
        return synchronized(this) {
            cached?.takeIf { it.fingerprint.contentEquals(fingerprint) } ?: build(caDer, fingerprint)
        }
    }

    private fun build(caDer: ByteArray, fingerprint: ByteArray): CachedClients {
        val regular = clientFactory(caDer).newBuilder()
            .dns(dns)
            .eventListenerFactory { SavedAddressConnectLog(log) }
            .build()
        return CachedClients(
            fingerprint = fingerprint,
            regular = regular,
            stream = regular.newBuilder().readTimeout(0, TimeUnit.MILLISECONDS).build(),
            write = regular.newBuilder().retryOnConnectionFailure(false).build(),
        ).also { cached = it }
    }

    private data class CachedClients(
        val fingerprint: ByteArray,
        val regular: OkHttpClient,
        val stream: OkHttpClient,
        val write: OkHttpClient,
    )

    private companion object {
        const val TAG = "StruggleBusNet"

        fun buildPinnedClient(caDer: ByteArray): OkHttpClient {
            val certificate = CertificateFactory.getInstance("X.509")
                .generateCertificate(caDer.inputStream()) as X509Certificate
            val keyStore = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
                load(null)
                setCertificateEntry("mobile-ca", certificate)
            }
            val trustManagerFactory = TrustManagerFactory.getInstance(
                TrustManagerFactory.getDefaultAlgorithm(),
            ).apply { init(keyStore) }
            val trustManager = trustManagerFactory.trustManagers
                .filterIsInstance<X509TrustManager>()
                .single()
            val sslContext = SSLContext.getInstance("TLS").apply {
                init(null, arrayOf(trustManager), null)
            }
            return OkHttpClient.Builder()
                .sslSocketFactory(sslContext.socketFactory, trustManager)
                .connectTimeout(15, TimeUnit.SECONDS)
                .readTimeout(20, TimeUnit.SECONDS)
                .build()
        }
    }
}
