package com.strugglebus.app.activity

import com.strugglebus.app.core.EnrollmentParser
import com.strugglebus.app.core.MobileService
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.model.HumansCache
import com.strugglebus.app.core.network.StreamEnd
import com.strugglebus.app.core.security.StoredMobileSession
import com.strugglebus.app.core.security.TestCertificates
import com.strugglebus.app.core.settings.MemoryHumansCacheStore
import java.time.Instant
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class MobileMonitorRepositoryTest {
    private val ca = TestCertificates.der()
    private val payload = EnrollmentPayload(
        endpoint = "https://bus.example.invalid",
        enrollmentToken = "test-enrollment-token",
        caDer = ca,
        caSha256 = TestCertificates.sha256(ca),
        deviceLabel = "test phone",
        expiresAt = Instant.parse("2026-12-01T00:00:00Z"),
    )
    private val profileStore = RecordingProfileStore()
    private val grantStore = RecordingGrantStore()
    private val service = RecordingService()
    private val parsed = mutableListOf<String>()
    private val repository = MobileMonitorRepository(
        payloadParser = object : EnrollmentParser {
            override fun parse(rawPayload: String): EnrollmentPayload = payload.also { parsed += rawPayload }
        },
        profileStore = profileStore,
        apiClient = service,
        operatorGrantStore = grantStore,
    )

    @Test
    fun enrollingRedeemsOnceDropsAnOldGrantAndSavesTheNewCredential() = runBlocking {
        repository.enroll("{raw payload}")

        assertEquals(listOf("{raw payload}"), parsed)
        assertSame(payload, service.redeemed)
        assertEquals("test-enrollment-request", service.redeemRequestId)
        assertEquals(1, grantStore.cleared)
        val (endpoint, credential, savedCa) = requireNotNull(profileStore.saved)
        assertEquals("https://bus.example.invalid", endpoint)
        assertEquals("test-new-credential", credential)
        assertArrayEquals(ca, savedCa)
    }

    @Test
    fun aPayloadWhoseCaDoesNotVerifyIsNeverRedeemed() {
        val other = TestCertificates.der(commonName = "Someone else's CA")
        val repository = MobileMonitorRepository(
            payloadParser = object : EnrollmentParser {
                override fun parse(rawPayload: String) = payload.copy(caSha256 = TestCertificates.sha256(other))
            },
            profileStore = profileStore,
            apiClient = service,
            operatorGrantStore = grantStore,
        )

        assertThrows(IllegalArgumentException::class.java) { runBlocking { repository.enroll("{}") } }

        assertNull(service.redeemed)
        assertNull(profileStore.saved)
        assertEquals(0, grantStore.cleared)
    }

    @Test
    fun withoutAGrantStoreEnrollingAndClearingStillWork() = runBlocking {
        val repository = MobileMonitorRepository(
            payloadParser = object : EnrollmentParser {
                override fun parse(rawPayload: String) = payload
            },
            profileStore = profileStore,
            apiClient = service,
        )

        repository.enroll("{}")
        repository.clearEnrollment()

        assertEquals(listOf("saveEnrollment", "clear"), profileStore.calls.filter { it != "loadSession" })
    }

    @Test
    fun reEnrollingAndUnlinkingBothDropTheHumansCache() = runBlocking {
        val cache = MemoryHumansCacheStore()
        val held = HumansCache("key", Instant.EPOCH, 0L, Instant.EPOCH, emptyList())
        val repository = MobileMonitorRepository(
            payloadParser = object : EnrollmentParser {
                override fun parse(rawPayload: String) = payload
            },
            profileStore = profileStore,
            apiClient = service,
            humansCache = cache,
        )

        cache.save(held) { "key" }
        repository.enroll("{}")
        assertNull(cache.load())

        cache.save(held) { "key" }
        repository.clearEnrollment()
        assertNull(cache.load())
    }

    @Test
    fun enrollingSavesTheBusAddressesWithTheEndpoint() = runBlocking {
        val repository = MobileMonitorRepository(
            payloadParser = object : EnrollmentParser {
                override fun parse(rawPayload: String) = payload.copy(busIps = listOf("192.0.2.10"))
            },
            profileStore = profileStore,
            apiClient = service,
        )

        repository.enroll("{}")

        assertEquals(listOf("192.0.2.10"), profileStore.savedBusIps)
    }

    @Test
    fun statusReplacesTheSavedAddressesWholeWithTheUsableOnesWhenTheyDiffer() = runBlocking {
        profileStore.session = testSession.copy(busIps = listOf("192.0.2.10"))

        repository.status()
        service.statusBusIps = listOf("192.0.2.10", "bus.example.test")
        repository.status()
        service.statusBusIps = listOf("192.0.2.11", "192.0.2.256", "2001:db8::11")
        repository.status()
        service.statusBusIps = listOf("192.0.2.256")
        repository.status()

        assertEquals(listOf(listOf("192.0.2.11", "2001:db8::11"), emptyList()), profileStore.updatedBusIps)
    }

    @Test
    fun readsPassTheirArgumentsAndHandBackTheAnswers() = runBlocking {
        // Which credential each read sends is CredentialEndingsTest's; this checks the rest.
        assertTrue(repository.isEnrolled())
        assertEquals(BusStatus.FROZEN, repository.status())
        assertEquals(service.channelList, repository.channels())
        assertEquals(service.agentList, repository.agents())
        assertEquals(service.page, repository.history("ops", "test-agent", 90L, 25))
        assertEquals(listOf("ops", "test-agent", 90L, 25), service.historyArguments)
        assertEquals(service.page, repository.search("disk full", 10))
        assertEquals(listOf("disk full", 10), service.searchArguments)
        assertSame(service.hostsStatus, repository.hosts())
        assertEquals(41L, repository.lastAcceptedSequence())
    }

    @Test
    fun aSnapshotMovesTheStoredCursorToItsLatestSequence() = runBlocking {
        val snapshot = repository.snapshot()

        assertEquals(77L, snapshot.latestSequence)
        assertEquals(listOf(77L), profileStore.sequences)
    }

    @Test
    fun streamingStoresEachMessagesSequenceBeforeHandingItOn() = runBlocking {
        val seen = mutableListOf<Long>()
        var opened = false

        val end = repository.stream(
            cursor = 41L,
            channel = null,
            onOpen = { opened = true },
            onMessage = { message ->
                assertEquals("stored before the caller sees it", message.sequence, profileStore.sequences.last())
                seen += message.sequence
            },
        )

        assertEquals(StreamEnd.RoutineClosure, end)
        assertTrue(opened)
        assertEquals(listOf(42L, 43L), seen)
        assertEquals(listOf(42L, 43L), profileStore.sequences)
        assertEquals(41L, service.streamCursor)
    }

    @Test
    fun flushingAndClearing() {
        repository.flushCursor()
        repository.clearEnrollment()

        assertEquals(listOf("flush", "clear"), profileStore.calls)
        assertEquals(1, grantStore.cleared)
    }

    @Test
    fun aRepositoryThatDoesNotOfferHistorySearchOrHostsSaysSo() {
        val bare = object : MonitorRepository by repository {
            override suspend fun history(channel: String?, agent: String?, before: Long?, limit: Int) =
                super<MonitorRepository>.history(channel, agent, before, limit)
            override suspend fun search(query: String, limit: Int) = super<MonitorRepository>.search(query, limit)
            override suspend fun hosts() = super<MonitorRepository>.hosts()
        }

        assertThrows(UnsupportedOperationException::class.java) { runBlocking { bare.history(null, null, null, 1) } }
        assertThrows(UnsupportedOperationException::class.java) { runBlocking { bare.search("x", 1) } }
        assertThrows(UnsupportedOperationException::class.java) { runBlocking { bare.hosts() } }
    }

    @Test
    fun aServiceThatDoesNotOfferHistorySearchOrHostsSaysSo() {
        val bare = object : MobileService by service {
            override suspend fun history(
                session: StoredMobileSession,
                channel: String?,
                agent: String?,
                before: Long?,
                limit: Int,
            ) = super<MobileService>.history(session, channel, agent, before, limit)
            override suspend fun search(session: StoredMobileSession, query: String, limit: Int) =
                super<MobileService>.search(session, query, limit)
            override suspend fun hostsStatus(session: StoredMobileSession) = super<MobileService>.hostsStatus(session)
        }

        assertThrows(UnsupportedOperationException::class.java) {
            runBlocking { bare.history(testSession, null, null, null, 1) }
        }
        assertThrows(UnsupportedOperationException::class.java) { runBlocking { bare.search(testSession, "x", 1) } }
        assertThrows(UnsupportedOperationException::class.java) { runBlocking { bare.hostsStatus(testSession) } }
    }
}
