package com.strugglebus.shared.network

import com.strugglebus.shared.BusTrust
import com.strugglebus.shared.BusTrustRecord
import com.strugglebus.shared.PinnedClientFactory
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.network.ConnectionFailureKind.CERTIFICATE_REFUSED
import com.strugglebus.shared.network.ConnectionFailureKind.CONNECTION_LOST
import com.strugglebus.shared.network.ConnectionFailureKind.HOST_NOT_FOUND
import com.strugglebus.shared.network.ConnectionFailureKind.SECURE_CONNECTION_FAILED
import com.strugglebus.shared.network.ConnectionFailureKind.TIMED_OUT
import com.strugglebus.shared.network.FakeBus.Companion.ENROLLMENT_TOKEN
import io.ktor.client.plugins.HttpTimeoutConfig
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.time.Instant

/** Every request's timeout, and what a connection failure while enrolling is called. */
class ConnectionFailureTest {
    private val bus = FakeBus()
    private val apis = mutableListOf<MobileApi>()

    @AfterTest
    fun stop() {
        apis.forEach { it.close() }
        bus.close()
    }

    private fun api(
        trust: BusTrustRecord? = null,
        classify: (Throwable) -> ConnectionFailure = ::classifyConnectionFailure,
    ): MobileApi {
        val clients = PinnedClientFactory { caDer, host ->
            bus.clients.create(caDer, host).also { client ->
                trust?.let { client.attributes.put(BusTrust, it) }
            }
        }
        return MobileApi(clients, classify = classify).also { apis += it }
    }

    private val enrollment get() = EnrollmentPayload(
        endpoint = bus.endpoint,
        host = "bus.example.test",
        enrollmentToken = ENROLLMENT_TOKEN,
        caDer = byteArrayOf(1, 2, 3),
        caSha256 = "00",
        deviceLabel = "Test phone",
        expiresAt = Instant.parse("2030-01-01T00:05:00Z"),
    )

    // ---- Timeouts ----

    /** NSURLSession mishandles Ktor's "infinite" (Double.MAX_VALUE): every request asks for a finite one. */
    @Test
    fun everyRequestAsksForAFiniteTimeoutAndTheStreamALongerOne() = runTest {
        val api = api()
        val session = bus.session()
        // Nothing is queued, so each is answered 599 and fails; only the requests matter here.
        runCatching { api.redeem(enrollment, "r") }
        runCatching { api.status(session) }
        runCatching { api.channels(session) }
        runCatching { api.establishGrant(session, "r", "pw".toCharArray(), "reason") }
        runCatching { api.postHumanMessage(session, "r", "hello", HumanMessageKind.CHAT, null, "grant") }
        api.stream(session, 0, null, onOpen = {}, onMessage = {})

        val timeouts = List(bus.requestCount) { bus.request() }.map { assertNotNull(it.timeout, it.path) }
        assertEquals(6, timeouts.size)
        timeouts.forEach(::assertFinite)
        timeouts.dropLast(1).forEach { assertEquals(MobileApi.REQUEST_TIMEOUT_MILLIS, it.socketTimeoutMillis) }
        assertEquals(MobileApi.STREAM_TIMEOUT_MILLIS, timeouts.last().socketTimeoutMillis)
    }

    private fun assertFinite(config: HttpTimeoutConfig) {
        listOf(config.socketTimeoutMillis, config.connectTimeoutMillis, config.requestTimeoutMillis).forEach {
            assertTrue(it == null || it < HttpTimeoutConfig.INFINITE_TIMEOUT_MS, "infinite timeout: $it")
        }
        assertNotNull(config.socketTimeoutMillis)
    }

    // ---- Enrolment failures ----

    @Test
    fun aFailureBeforeSendingLeavesTheEnrolmentUnusedAndSaysWhatFailed() = runTest {
        val api = api(classify = { ConnectionFailure(HOST_NOT_FOUND, "NSURLErrorDomain", -1003) })
        bus.dropConnection()

        val failure = assertFailsWith<EnrollmentNotSentException> { api.redeem(enrollment, "r") }

        val message = failure.message!!
        assertTrue(message.startsWith("Couldn't find the bus by name."), message)
        assertTrue(message.contains("try again"), message)
        assertTrue(message.endsWith("(NSURLErrorDomain -1003)"), message)
        assertFalse(message.contains(ENROLLMENT_TOKEN))
        assertFalse(message.contains("bus.example.test"))
    }

    @Test
    fun aDropAfterSendingStrandsTheEnrolmentWithTheErrorCode() = runTest {
        val api = api(trust = BusTrustRecord(), classify = { ConnectionFailure(CONNECTION_LOST, "NSURLErrorDomain", -1005) })
        bus.dropConnection()

        val failure = assertFailsWith<EnrollmentStrandedException> { api.redeem(enrollment, "r") }

        assertTrue(failure.message!!.startsWith("The connection dropped while enrolling."))
        assertTrue(failure.message!!.endsWith("(NSURLErrorDomain -1005; trust handler not called)"), failure.message)
    }

    /** What the iPad showed on 14 Dec, now with what lies under it and what the certificate check did. */
    @Test
    fun aFailedHandshakeSaysWhatLiesUnderItAndWhatTheCertificateCheckDid() = runTest {
        val handshake = ConnectionFailure(
            SECURE_CONNECTION_FAILED, "NSURLErrorDomain", -1200,
            underlying = "kCFErrorDomainCFNetwork -1200", stream = "3 -9807",
        )
        val trust = BusTrustRecord()
        val api = api(trust = trust, classify = { handshake })
        bus.dropConnection()

        val enrol = assertFailsWith<EnrollmentNotSentException> { api.redeem(enrollment, "r") }

        assertTrue(enrol.message!!.startsWith("Couldn't set up a secure connection to the bus."), enrol.message)
        assertTrue(
            enrol.message!!.endsWith(
                "(NSURLErrorDomain -1200; underlying kCFErrorDomainCFNetwork -1200; stream 3 -9807; " +
                    "trust handler not called)",
            ),
            enrol.message,
        )

        trust.accept()
        bus.dropConnection()
        val read = assertFailsWith<BusConnectionException> { api.status(bus.session()) }

        assertEquals(
            "Couldn't set up a secure connection to the bus. (NSURLErrorDomain -1200; underlying " +
                "kCFErrorDomainCFNetwork -1200; stream 3 -9807; trust handler accepted)",
            read.message,
        )
        assertFalse(read.message!!.contains("bus.example.test"))
        assertFalse(read.message!!.contains(bus.session().credential))
    }

    @Test
    fun aTimeoutBeforeTheBusCertificateWasAcceptedIsATimeoutConnecting() = runTest {
        val api = api(trust = BusTrustRecord(), classify = { ConnectionFailure(TIMED_OUT, "NSURLErrorDomain", -1001) })
        bus.dropConnection()

        val failure = assertFailsWith<EnrollmentNotSentException> { api.redeem(enrollment, "r") }

        assertTrue(failure.message!!.startsWith("Timed out connecting to the bus."))
    }

    @Test
    fun aTimeoutOnceConnectedOrWithoutEvidenceStrandsTheEnrolment() = runTest {
        for (trust in listOf(BusTrustRecord().apply { accept() }, null)) {
            val api = api(trust = trust, classify = { ConnectionFailure(TIMED_OUT, "NSURLErrorDomain", -1001) })
            bus.dropConnection()

            assertFailsWith<EnrollmentStrandedException>("trust record: $trust") { api.redeem(enrollment, "r") }
        }
    }

    @Test
    fun aRefusedCertificateSaysWhyOnce() = runTest {
        val trust = BusTrustRecord().apply { refuse("anchor check failed: “bus.example.test” certificate is not trusted") }
        val api = api(trust = trust, classify = { ConnectionFailure(CERTIFICATE_REFUSED, "NSURLErrorDomain", -999) })
        bus.dropConnection()

        val failure = assertFailsWith<EnrollmentNotSentException> { api.redeem(enrollment, "r") }

        assertEquals(
            "The bus's certificate wasn't accepted: anchor check failed: “bus.example.test” certificate is not " +
                "trusted. Nothing reached the bus, so the enrollment is still unused: you can try again. " +
                "(NSURLErrorDomain -999)",
            failure.message,
        )
        assertNull(trust.takeRefusal())
    }

    @Test
    fun onlyFailuresThatCannotHaveSentAreNeverSent() {
        ConnectionFailureKind.entries.filter { it != TIMED_OUT }.forEach { kind ->
            assertEquals(kind.beforeSending, ConnectionFailure(kind).neverSent(trustAccepted = false), kind.name)
        }
        assertFalse(ConnectionFailure(CONNECTION_LOST).neverSent(trustAccepted = false))
        assertNull(ConnectionFailure(CONNECTION_LOST).diagnostic)
    }
}
