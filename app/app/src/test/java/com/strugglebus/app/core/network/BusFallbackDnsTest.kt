package com.strugglebus.app.core.network

import com.strugglebus.app.core.security.TestCertificates
import okhttp3.Dns
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.IOException
import java.net.InetAddress
import java.net.UnknownHostException
import java.security.KeyStore
import java.security.cert.CertificateFactory
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext

class BusFallbackDnsTest {
    private val busHost = "bus.example.test"
    private val saved = SavedBusIps(busHost, listOf("192.0.2.10", "2001:db8::10"))
    private val systemAddress = InetAddress.getByAddress(byteArrayOf(192.toByte(), 0, 2, 20))

    @Test
    fun aNameThatResolvesGetsTheSystemsAddresses() {
        val dns = BusFallbackDns(fixedDns(listOf(systemAddress))).apply { saved = this@BusFallbackDnsTest.saved }

        assertEquals(listOf(systemAddress), dns.lookup(busHost))
    }

    @Test
    fun theBusNameThatWontResolveGetsTheSavedAddresses() {
        val dns = BusFallbackDns(unresolvable).apply { saved = this@BusFallbackDnsTest.saved }

        assertEquals(saved.addresses, dns.lookup(busHost))
        assertEquals(saved.addresses, dns.lookup("BUS.Example.Test"))
        assertEquals(listOf("192.0.2.10", "2001:db8:0:0:0:0:0:10"), saved.addresses.map { it.hostAddress })
    }

    @Test
    fun anEmptySystemAnswerForTheBusNameGetsTheSavedAddresses() {
        val dns = BusFallbackDns(fixedDns(emptyList())).apply { saved = this@BusFallbackDnsTest.saved }

        assertEquals(saved.addresses, dns.lookup(busHost))
    }

    @Test
    fun anotherNameNeverGetsTheSavedAddresses() {
        val dns = BusFallbackDns(unresolvable).apply { saved = this@BusFallbackDnsTest.saved }

        assertThrows(UnknownHostException::class.java) { dns.lookup("other.example.test") }
    }

    @Test
    fun withNothingSavedTheSystemsFailureStands() {
        val dns = BusFallbackDns(unresolvable)

        assertThrows(UnknownHostException::class.java) { dns.lookup(busHost) }
    }

    @Test
    fun savedAddressesAreOnlyForTheEndpointsHost() {
        val forEndpoint = SavedBusIps.forEndpoint("https://Bus.Example.Test:8443", listOf("192.0.2.10"))

        assertEquals(busHost, forEndpoint?.host)
        assertEquals(null, SavedBusIps.forEndpoint("https://bus.example.test", emptyList()))
    }

    // TLS, end to end: a fake bus on loopback that the phone can reach only by its saved address.

    private val server = MockWebServer()
    private val ca = TestCertificates.der()

    @After
    fun stopServer() = server.shutdown()

    @Test
    fun bySavedAddressTheBusNamesCertificateIsAccepted() {
        serveTls(certificateName = busHost)
        server.enqueue(MockResponse().setBody("ok"))
        val lookups = RecordingDns(unresolvable)

        val body = call(lookups, savedIps = listOf("127.0.0.1"))

        assertEquals("ok", body)
        assertEquals(listOf(busHost), lookups.names)
        assertEquals(busHost, server.takeRequest().getHeader("Host")?.substringBefore(':'))
        assertEquals(listOf("$busHost did not resolve; connecting by saved address 127.0.0.1"), logged)
    }

    @Test
    fun bySavedAddressACertificateForAnotherNameIsRefused() {
        serveTls(certificateName = "other.example.test")
        val lookups = RecordingDns(unresolvable)

        val failure = assertThrows(IOException::class.java) { call(lookups, savedIps = listOf("127.0.0.1")) }

        assertEquals(ConnectionFailure.CERTIFICATE_REFUSED, ConnectionFailure.of(failure))
        assertEquals(0, server.requestCount)
    }

    @Test
    fun aCertificateFailureNeverFallsBackToTheSavedAddresses() {
        // The name resolves, to a server whose certificate is for another name. The saved address
        // (unroutable documentation space) must not be tried: the failure stays a certificate one.
        serveTls(certificateName = "other.example.test")
        val lookups = RecordingDns(fixedDns(listOf(InetAddress.getByName("127.0.0.1"))))

        val failure = assertThrows(IOException::class.java) { call(lookups, savedIps = listOf("192.0.2.10")) }

        assertEquals(ConnectionFailure.CERTIFICATE_REFUSED, ConnectionFailure.of(failure))
        assertEquals(listOf(busHost), lookups.names)
        assertEquals(emptyList<String>(), logged)
    }

    private val logged = mutableListOf<String>()

    private fun call(systemDns: Dns, savedIps: List<String>): String {
        val provider = PinnedHttpClientProvider(systemDns, log = { synchronized(logged) { logged += it } })
        val client = provider.client(ca, stream = false, SavedBusIps(busHost, savedIps))
        val request = Request.Builder().url("https://$busHost:${server.port}/api/mobile/status").build()
        return client.newCall(request).execute().use { it.body!!.string() }
    }

    private fun serveTls(certificateName: String) {
        val issued = TestCertificates.serverCertificate(certificateName)
        val factory = CertificateFactory.getInstance("X.509")
        val chain = arrayOf(issued.der, ca).map { factory.generateCertificate(it.inputStream()) }.toTypedArray()
        val password = "test".toCharArray()
        val keyStore = KeyStore.getInstance("PKCS12").apply {
            load(null)
            setKeyEntry("server", issued.privateKey, password, chain)
        }
        val keyManagers = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm())
            .apply { init(keyStore, password) }.keyManagers
        val context = SSLContext.getInstance("TLS").apply { init(keyManagers, null, null) }
        server.useHttps(context.socketFactory, false)
        server.protocols = listOf(Protocol.HTTP_1_1)
        server.start(InetAddress.getByName("127.0.0.1"), 0)
    }

    private class RecordingDns(private val delegate: Dns) : Dns {
        val names = mutableListOf<String>()
        override fun lookup(hostname: String): List<InetAddress> {
            names += hostname
            return delegate.lookup(hostname)
        }
    }

    private fun fixedDns(addresses: List<InetAddress>) = object : Dns {
        override fun lookup(hostname: String) = addresses
    }

    private val unresolvable = object : Dns {
        override fun lookup(hostname: String): List<InetAddress> = throw UnknownHostException("$hostname: not found")
    }
}
