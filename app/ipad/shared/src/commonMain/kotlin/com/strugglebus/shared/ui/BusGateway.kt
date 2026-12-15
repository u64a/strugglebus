package com.strugglebus.shared.ui

import com.strugglebus.shared.HumanWriteService
import com.strugglebus.shared.MobileService
import com.strugglebus.shared.StoredSession
import com.strugglebus.shared.model.BusDetails
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.BusStatus
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.model.HostHistory
import com.strugglebus.shared.model.HostsStatus
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.model.SnapshotResult
import com.strugglebus.shared.model.WriteGrantResult
import com.strugglebus.shared.network.MobileApi
import com.strugglebus.shared.network.StreamEnd
import kotlin.time.Instant

/**
 * Everything the screens ask of the bus, with the session bound in. [MobileBusGateway] is the real
 * one, on the shared [MobileApi]; the view models' tests use fakes. Nothing here keeps a secret: the
 * credential and the grant are passed in by the caller and are never logged.
 */
interface BusGateway {
    /** Redeems the one-time enrolment in [payload] and returns the session to store. */
    suspend fun enrol(payload: EnrollmentPayload): StoredSession

    /** Opens the calls that carry [session]'s credential. */
    fun open(session: StoredSession): BusSession
}

interface BusSession {
    /** `GET /api/mobile/status`: available or frozen. */
    suspend fun status(): BusStatus

    /** `GET /api/mobile/admin/bus-status`: version, start, schema and updates (B-140a). */
    suspend fun busStatus(): BusDetails

    /** The newest messages, with the channels and agents. */
    suspend fun snapshot(): SnapshotResult

    /**
     * One channel's messages older than [before] (the newest when null), at most [limit], oldest first
     * (`GET /api/mobile/snapshot?channel=…&before=…&limit=…`).
     */
    suspend fun channelHistory(channel: String, before: Long?, limit: Int): List<BusMessage>

    /** `GET /api/mobile/hosts/status`. */
    suspend fun hostsStatus(): HostsStatus

    /** `GET /api/mobile/hosts/{agent_id}/status/history`: one host's last twelve hours, from [since]. */
    suspend fun hostHistory(agentId: String, since: Instant?): HostHistory

    /** The live stream from [cursor] (`Last-Event-ID`), until the bus or the connection ends it. */
    suspend fun stream(cursor: Long, onOpen: () -> Unit, onMessage: (BusMessage) -> Unit): StreamEnd

    /**
     * Exchanges the device owner's [password] for a write grant. The password is sent once and
     * never kept: it is filled with zeros once the request is done, whatever the outcome.
     */
    suspend fun establishGrant(requestId: String, password: CharArray): WriteGrantResult

    /** Posts in #humans with [grantSecret]. The only write v1 makes. */
    suspend fun postHumanMessage(
        requestId: String,
        body: String,
        kind: HumanMessageKind,
        replyTo: Long?,
        grantSecret: String,
    ): BusMessage

    /** Releases the connection. */
    fun close()
}

/** [BusGateway] on the shared [MobileApi], whose client trusts only the CA the device enrolled with. */
class MobileBusGateway(
    private val api: MobileApi,
    private val newRequestId: () -> String = { kotlin.uuid.Uuid.random().toString() },
) : BusGateway {
    override suspend fun enrol(payload: EnrollmentPayload): StoredSession {
        val result = api.redeem(payload, newRequestId())
        return StoredSession(
            payload.endpoint, payload.host, result.credential, payload.caDer, result.device.label, payload.busIps,
            deviceId = result.device.id,
        )
    }

    override fun open(session: StoredSession): BusSession = MobileBusSession(api, api, session) { api.close() }

    companion object {
        /** What the bus records as the reason for the iPad's grant. */
        const val GRANT_REASON = "Establish iPad operator access to reply in #humans"
    }
}

/** A [BusSession] over any [MobileService] and [HumanWriteService], for [session]. */
class MobileBusSession(
    private val reads: MobileService,
    private val writes: HumanWriteService,
    private val session: StoredSession,
    private val onClose: () -> Unit = {},
) : BusSession {
    override suspend fun status(): BusStatus = reads.status(session)

    override suspend fun busStatus(): BusDetails = reads.busDetails(session)

    override suspend fun snapshot(): SnapshotResult = reads.snapshot(session)

    override suspend fun channelHistory(channel: String, before: Long?, limit: Int): List<BusMessage> =
        reads.history(session, channel, null, before, limit)

    override suspend fun hostsStatus(): HostsStatus = reads.hostsStatus(session)

    override suspend fun hostHistory(agentId: String, since: Instant?): HostHistory = reads.hostHistory(session, agentId, since)

    override suspend fun stream(cursor: Long, onOpen: () -> Unit, onMessage: (BusMessage) -> Unit): StreamEnd =
        reads.stream(session, cursor, null, onOpen, onMessage)

    override suspend fun establishGrant(requestId: String, password: CharArray): WriteGrantResult =
        writes.establishGrant(session, requestId, password, MobileBusGateway.GRANT_REASON)

    override suspend fun postHumanMessage(
        requestId: String,
        body: String,
        kind: HumanMessageKind,
        replyTo: Long?,
        grantSecret: String,
    ): BusMessage = writes.postHumanMessage(session, requestId, body, kind, replyTo, grantSecret)

    override fun close() = onClose()
}
