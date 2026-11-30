package com.strugglebus.app.core.network

import okhttp3.OkHttpClient
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class PinnedHttpClientProviderTest {
    @Test
    fun reusesClientsForTheSameCaAndSeparatesTimeoutProfiles() {
        var builds = 0
        val provider = PinnedHttpClientProvider {
            builds += 1
            OkHttpClient()
        }
        val ca = byteArrayOf(1, 2, 3)

        val regular = provider.client(ca, stream = false)
        val stream = provider.client(ca, stream = true)

        assertSame(regular, provider.client(ca.copyOf(), stream = false))
        assertSame(stream, provider.client(ca.copyOf(), stream = true))
        assertNotSame(regular, stream)
        assertEquals(10_000, regular.readTimeoutMillis)
        assertEquals(0, stream.readTimeoutMillis)
        assertEquals(1, builds)
    }

    @Test
    fun changingTheCaReplacesTheCachedClients() {
        var builds = 0
        val provider = PinnedHttpClientProvider {
            builds += 1
            OkHttpClient()
        }

        val first = provider.client(byteArrayOf(1), stream = false)
        val second = provider.client(byteArrayOf(2), stream = false)

        assertNotSame(first, second)
        assertEquals(2, builds)
    }

    @Test
    fun writesAreNeverRetriedAndKeepTheReadClientsTlsSettings() {
        var builds = 0
        val provider = PinnedHttpClientProvider {
            builds += 1
            OkHttpClient()
        }
        val ca = byteArrayOf(1, 2, 3)

        val regular = provider.client(ca, stream = false)
        val stream = provider.client(ca, stream = true)
        val write = provider.writeClient(ca)

        assertFalse(write.retryOnConnectionFailure)
        assertTrue("a read is safe to send again", regular.retryOnConnectionFailure)
        assertTrue("a stream request is a read", stream.retryOnConnectionFailure)
        // Derived from the factory's client, so pinning is the factory's, unchanged.
        assertSame(regular.sslSocketFactory, write.sslSocketFactory)
        assertSame(regular.x509TrustManager, write.x509TrustManager)
        assertSame(regular.hostnameVerifier, write.hostnameVerifier)
        assertSame(regular.certificatePinner, write.certificatePinner)
        assertEquals(regular.readTimeoutMillis, write.readTimeoutMillis)
        assertSame(write, provider.writeClient(ca.copyOf()))
        assertEquals(1, builds)
    }

    @Test
    fun changingTheCaReplacesTheWriteClientToo() {
        val provider = PinnedHttpClientProvider { OkHttpClient() }

        val first = provider.writeClient(byteArrayOf(1))
        val second = provider.writeClient(byteArrayOf(2))

        assertNotSame(first, second)
        assertFalse(second.retryOnConnectionFailure)
    }
}
