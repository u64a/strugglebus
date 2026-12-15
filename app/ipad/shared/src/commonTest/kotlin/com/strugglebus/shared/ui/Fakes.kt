package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusDetails
import com.strugglebus.shared.CredentialStore
import com.strugglebus.shared.StoredSession
import com.strugglebus.shared.model.BusAgent
import com.strugglebus.shared.model.BusChannel
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.BusStatus
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.model.SnapshotResult
import com.strugglebus.shared.model.WriteGrantResult
import com.strugglebus.shared.network.StreamEnd
import com.strugglebus.shared.GrantStore
import com.strugglebus.shared.model.HostHistory
import com.strugglebus.shared.model.HostsStatus
import com.strugglebus.shared.StoredGrant
import kotlinx.coroutines.awaitCancellation
import kotlin.time.Clock
import kotlin.time.Instant

val NOW: Instant = Instant.parse("2025-12-20T10:00:00Z")

class FixedClock(var now: Instant = NOW) : Clock {
    override fun now(): Instant = now
}

fun message(
    sequence: Long,
    body: String = "message $sequence",
    agent: String = "agent-a",
    channel: String = "humans",
    kind: String = "chat",
    replyTo: Long? = null,
) = BusMessage(sequence, "m$sequence", channel, "id-$agent", agent, body, kind, replyTo, "2025-12-20T09:5${sequence % 10}:00Z")

fun agent(name: String, lastSeen: String = "2025-12-20T09:59:00Z") =
    BusAgent("id-$name", name, "", "host-1", "registered", "seen", lastSeen)

val SESSION = StoredSession("https://bus.example.test", "bus.example.test", "credential-secret", byteArrayOf(1, 2, 3), "chris-ipad")

class MemoryCredentialStore(var session: StoredSession? = null) : CredentialStore {
    override fun save(session: StoredSession) {
        this.session = session
    }
    override fun load(): StoredSession? = session
    override fun clear() {
        session = null
    }
}

class MemoryGrantStore(var grant: StoredGrant? = null) : GrantStore {
    var clears = 0
    override fun save(grant: StoredGrant) {
        this.grant = grant
    }
    override fun load(): StoredGrant? = grant
    override fun clear() {
        clears += 1
        grant = null
    }
}

data class Post(val requestId: String, val body: String, val kind: HumanMessageKind, val replyTo: Long?, val grantSecret: String)

class FakeSession : BusSession {
    var status = BusStatus.READY
    var report: () -> BusDetails = { error("no report") }
    var snapshot = SnapshotResult(0, listOf(BusChannel("c1", "humans", "")), emptyList(), emptyList())
    var hosts: () -> HostsStatus = { HostsStatus(NOW, emptyList()) }
    /** Each history asked for: the host and the `since` sent. */
    val historyAsks = mutableListOf<Pair<String, Instant?>>()
    var history: (String, Instant?) -> HostHistory = { id, _ -> HostHistory(NOW, id, emptyList()) }
    /** Null keeps the stream open until it is cancelled. */
    var streamEnd: StreamEnd? = null
    var grantAnswer: () -> WriteGrantResult = { WriteGrantResult("device-1", "grant-secret-1") }
    val grantRequests = mutableListOf<String>()
    val posts = mutableListOf<Post>()
    var postAnswer: (Post) -> BusMessage = { post -> message(500L + posts.size, post.body, "human:operator", replyTo = post.replyTo) }
    var closed = false

    override suspend fun status(): BusStatus = status
    override suspend fun busStatus(): BusDetails = report()
    override suspend fun snapshot(): SnapshotResult = snapshot
    override suspend fun hostsStatus(): HostsStatus = hosts()

    /** The bus's #humans history, oldest first; [channelHistory] pages it as the bus does. */
    var humansHistory: List<BusMessage> = emptyList()
    var historyFailure: Throwable? = null
    /** Each history page asked for: the channel, `before` and `limit`. */
    val historyPages = mutableListOf<Triple<String, Long?, Int>>()

    override suspend fun channelHistory(channel: String, before: Long?, limit: Int): List<BusMessage> {
        historyPages += Triple(channel, before, limit)
        historyFailure?.let { throw it }
        return humansHistory.filter { it.channel == channel && (before == null || it.sequence < before) }.takeLast(limit)
    }
    override suspend fun hostHistory(agentId: String, since: Instant?): HostHistory {
        historyAsks += agentId to since
        return history(agentId, since)
    }

    override suspend fun stream(cursor: Long, onOpen: () -> Unit, onMessage: (BusMessage) -> Unit): StreamEnd {
        onOpen()
        return streamEnd ?: awaitCancellation()
    }

    override suspend fun establishGrant(requestId: String, password: CharArray): WriteGrantResult {
        grantRequests += requestId
        return grantAnswer()
    }

    override suspend fun postHumanMessage(
        requestId: String,
        body: String,
        kind: HumanMessageKind,
        replyTo: Long?,
        grantSecret: String,
    ): BusMessage {
        val post = Post(requestId, body, kind, replyTo, grantSecret)
        posts += post
        return postAnswer(post)
    }

    override fun close() {
        closed = true
    }
}

class FakeGateway(val session: FakeSession = FakeSession()) : BusGateway {
    var enrolAnswer: suspend (EnrollmentPayload) -> StoredSession = { SESSION.copy(deviceLabel = it.deviceLabel) }
    val opened = mutableListOf<StoredSession>()

    override suspend fun enrol(payload: EnrollmentPayload): StoredSession = enrolAnswer(payload)

    override fun open(session: StoredSession): BusSession {
        opened += session
        return this.session
    }
}

fun requestIds(): () -> String {
    var next = 0
    return { "request-${++next}" }
}
