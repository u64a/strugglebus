package com.strugglebus.app.activity

import com.strugglebus.app.core.MobileService
import com.strugglebus.app.core.OperatorGrantStore
import com.strugglebus.app.core.ProfileStore
import com.strugglebus.app.core.model.BusAgent
import com.strugglebus.app.core.model.BusChannel
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.BusStatusReport
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.model.HostsStatus
import com.strugglebus.app.core.model.MobileDevice
import com.strugglebus.app.core.model.SnapshotResult
import com.strugglebus.app.core.network.EnrollmentResult
import com.strugglebus.app.core.network.StreamEnd
import com.strugglebus.app.core.security.StoredMobileSession
import java.time.Instant
import javax.crypto.Cipher

/** Made-up values only: none of these is a real credential or grant. */
internal val testSession = StoredMobileSession(
    endpoint = "https://bus.example.invalid",
    credential = "test-credential",
    caDer = byteArrayOf(1, 2, 3),
    lastAcceptedSequence = 41,
)

internal fun testMessage(sequence: Long) = BusMessage(
    sequence = sequence,
    id = "msg_$sequence",
    channel = "general",
    agentId = "agent_1",
    agentName = "test-agent",
    body = "message $sequence",
    kind = "chat",
    replyTo = null,
    createdAt = "2026-11-30T10:00:00Z",
)

/** Records what the repositories ask of the profile store. */
internal class RecordingProfileStore(var session: StoredMobileSession = testSession) : ProfileStore {
    val calls = mutableListOf<String>()
    val sequences = mutableListOf<Long>()
    var saved: Triple<String, String, ByteArray>? = null
    var savedBusIps: List<String>? = null
    val updatedBusIps = mutableListOf<List<String>>()

    override fun isEnrolled(): Boolean = true.also { calls += "isEnrolled" }
    override fun deviceInstanceId(): String = "test-instance"
    override fun enrollmentRequestId(): String = "test-enrollment-request"
    override fun saveEnrollment(endpoint: String, credential: String, caDer: ByteArray, busIps: List<String>) {
        calls += "saveEnrollment"
        saved = Triple(endpoint, credential, caDer)
        savedBusIps = busIps
    }
    override fun updateBusIps(busIps: List<String>) {
        updatedBusIps += busIps
    }
    override fun loadSession(): StoredMobileSession = session.also { calls += "loadSession" }
    override fun updateLastAcceptedSequence(sequence: Long) {
        sequences += sequence
    }
    override fun flushLastAcceptedSequence() {
        calls += "flush"
    }
    override fun clear() {
        calls += "clear"
    }
}

internal class RecordingGrantStore(
    var granted: Boolean = true,
    var chat: String? = "test-chat-grant",
) : OperatorGrantStore {
    var cleared = 0
    var chatReads = 0

    override fun hasGrant(): Boolean = granted
    override fun deviceId(): String? = if (granted) "dev_test" else null
    override fun save(deviceId: String, grantSecret: String) = error("unused")
    override fun createDecryptionCipher(): Cipher = error("unused")
    override fun decrypt(cipher: Cipher): String = error("unused")
    override fun chatSecret(): String? = chat.also { chatReads += 1 }
    override fun clear() {
        cleared += 1
    }
}

/** Answers each read with fixed values and records the arguments it was given. */
internal class RecordingService : MobileService {
    var redeemed: EnrollmentPayload? = null
    var redeemRequestId: String? = null
    var historyArguments: List<Any?>? = null
    var searchArguments: List<Any?>? = null
    var streamCursor: Long? = null
    val channelList = listOf(BusChannel("ch_1", "ops", "operations"))
    val agentList = listOf(BusAgent("agent_1", "test-agent", "", "host-1", "active", "active", "2026-11-30T10:00:00Z"))
    val page = listOf(testMessage(5))
    val hostsStatus = HostsStatus(Instant.parse("2026-11-30T10:00:00Z"), emptyList())
    var statusBusIps: List<String>? = null

    override suspend fun redeem(payload: EnrollmentPayload, requestId: String): EnrollmentResult {
        redeemed = payload
        redeemRequestId = requestId
        return EnrollmentResult(MobileDevice("dev_1", "test phone", "active", "2026-11-30T10:00:00Z"), "test-new-credential")
    }

    override suspend fun status(session: StoredMobileSession) = BusStatus.FROZEN

    override suspend fun statusReport(session: StoredMobileSession) = BusStatusReport(status(session), statusBusIps)

    override suspend fun snapshot(session: StoredMobileSession) =
        SnapshotResult(77L, channelList, agentList, emptyList())

    override suspend fun channels(session: StoredMobileSession) = channelList

    override suspend fun agents(session: StoredMobileSession) = agentList

    override suspend fun history(
        session: StoredMobileSession,
        channel: String?,
        agent: String?,
        before: Long?,
        limit: Int,
    ): List<BusMessage> {
        historyArguments = listOf(channel, agent, before, limit)
        return page
    }

    override suspend fun search(session: StoredMobileSession, query: String, limit: Int): List<BusMessage> {
        searchArguments = listOf(query, limit)
        return page
    }

    override suspend fun hostsStatus(session: StoredMobileSession) = hostsStatus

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
