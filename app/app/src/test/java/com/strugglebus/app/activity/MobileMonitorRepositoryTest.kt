package com.strugglebus.app.activity

import com.strugglebus.app.core.EnrollmentParser
import com.strugglebus.app.core.MobileService
import com.strugglebus.app.core.model.BusAgent
import com.strugglebus.app.core.model.BusChannel
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.model.HostsStatus
import com.strugglebus.app.core.model.MobileDevice
import com.strugglebus.app.core.model.SnapshotResult
import com.strugglebus.app.core.network.EnrollmentResult
import com.strugglebus.app.core.network.StreamEnd
import com.strugglebus.app.core.security.StoredMobileSession
import com.strugglebus.app.core.security.TestCertificates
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
    fun readsPassTheStoredSessionAndTheirArguments() = runBlocking {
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
        assertTrue(service.sessions.all { it === testSession })
        assertEquals(6, service.sessions.size)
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

    private class RecordingService : MobileService {
        val sessions = mutableListOf<StoredMobileSession>()
        var redeemed: EnrollmentPayload? = null
        var redeemRequestId: String? = null
        var historyArguments: List<Any?>? = null
        var searchArguments: List<Any?>? = null
        var streamCursor: Long? = null
        val channelList = listOf(BusChannel("ch_1", "ops", "operations"))
        val agentList = listOf(BusAgent("agent_1", "test-agent", "", "host-1", "active", "active", "2026-11-30T10:00:00Z"))
        val page = listOf(testMessage(5))
        val hostsStatus = HostsStatus(Instant.parse("2026-11-30T10:00:00Z"), emptyList())

        override suspend fun redeem(payload: EnrollmentPayload, requestId: String): EnrollmentResult {
            redeemed = payload
            redeemRequestId = requestId
            return EnrollmentResult(MobileDevice("dev_1", "test phone", "active", "2026-11-30T10:00:00Z"), "test-new-credential")
        }

        override suspend fun status(session: StoredMobileSession) = BusStatus.FROZEN.also { sessions += session }

        override suspend fun snapshot(session: StoredMobileSession) =
            SnapshotResult(77L, channelList, agentList, emptyList()).also { sessions += session }

        override suspend fun channels(session: StoredMobileSession) = channelList.also { sessions += session }

        override suspend fun agents(session: StoredMobileSession) = agentList.also { sessions += session }

        override suspend fun history(
            session: StoredMobileSession,
            channel: String?,
            agent: String?,
            before: Long?,
            limit: Int,
        ): List<BusMessage> {
            sessions += session
            historyArguments = listOf(channel, agent, before, limit)
            return page
        }

        override suspend fun search(session: StoredMobileSession, query: String, limit: Int): List<BusMessage> {
            sessions += session
            searchArguments = listOf(query, limit)
            return page
        }

        override suspend fun hostsStatus(session: StoredMobileSession) = hostsStatus.also { sessions += session }

        override suspend fun stream(
            session: StoredMobileSession,
            cursor: Long,
            channel: String?,
            onOpen: () -> Unit,
            onMessage: (BusMessage) -> Unit,
        ): StreamEnd {
            streamCursor = cursor
            onOpen()
            onMessage(testMessage(42))
            onMessage(testMessage(43))
            return StreamEnd.RoutineClosure
        }
    }
}
