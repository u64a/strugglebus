package com.strugglebus.shared

import com.strugglebus.shared.model.BusAgent
import com.strugglebus.shared.model.BusChannel
import com.strugglebus.shared.model.BusDetails
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.BusStatus
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.model.HostHistory
import com.strugglebus.shared.model.HostsStatus
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.model.SnapshotResult
import com.strugglebus.shared.model.StatusReport
import com.strugglebus.shared.model.WriteGrantResult
import com.strugglebus.shared.network.ApiException
import com.strugglebus.shared.network.EnrollmentResult
import com.strugglebus.shared.network.StreamEnd
import kotlin.time.Instant

interface EnrollmentParser {
    fun parse(rawPayload: String): EnrollmentPayload
}

interface MobileService {
    suspend fun redeem(
        payload: EnrollmentPayload,
        requestId: String,
    ): EnrollmentResult

    suspend fun status(session: StoredSession): BusStatus

    /** The status answer with its optional `bus_ips` (B-130), for refreshing the saved IPs. */
    suspend fun statusReport(session: StoredSession): StatusReport = StatusReport(status(session), null)
    suspend fun snapshot(session: StoredSession): SnapshotResult

    suspend fun channels(session: StoredSession): List<BusChannel>

    suspend fun agents(session: StoredSession): List<BusAgent>

    /**
     * Older messages for one channel and/or agent, oldest first. [before] is an exclusive
     * sequence bound. Needs StruggleBus 0.2.62 or later.
     */
    suspend fun history(
        session: StoredSession,
        channel: String?,
        agent: String?,
        before: Long?,
        limit: Int,
    ): List<BusMessage> = throw UnsupportedOperationException("History is not available.")

    /** Full-text search across the whole board, newest first. Needs StruggleBus 0.2.62 or later. */
    suspend fun search(
        session: StoredSession,
        query: String,
        limit: Int,
    ): List<BusMessage> = throw UnsupportedOperationException("Search is not available.")

    /**
     * What every marked worker host last reported, as a device without the operator grant gets it
     * (`GET /api/mobile/hosts/status`). Needs StruggleBus 0.2.74 or later; an older bus answers 404.
     */
    suspend fun hostsStatus(session: StoredSession): HostsStatus =
        throw UnsupportedOperationException("Worker host status is not available.")

    /**
     * Up to twelve hours of one host's samples from [since], oldest first
     * (`GET /api/mobile/hosts/{agent_id}/status/history`, a read any enrolled device may make).
     * A host that is not marked, or a bus without the route, answers 404.
     */
    suspend fun hostHistory(session: StoredSession, agentId: String, since: Instant?): HostHistory =
        throw UnsupportedOperationException("Worker host history is not available.")

    /**
     * The bus's version, start, schema, freeze and update state (`GET /api/mobile/admin/bus-status`,
     * with the device credential alone). Not in Android; read as the Windows App reads it (B-140b).
     * Needs StruggleBus 0.2.90 or later; an older bus answers 404, an [ApiException] with that code.
     */
    suspend fun busDetails(session: StoredSession): BusDetails =
        throw UnsupportedOperationException("Bus status is not available.")

    suspend fun stream(
        session: StoredSession,
        cursor: Long,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd
}

/**
 * The writes of the iPad app's first version: setting up the operator write grant, and posting in
 * #humans with it. The same requests and errors as Android's `MobileWriteService`.
 */
interface HumanWriteService {
    /**
     * Sets up this device's write grant with the password of the human who owns the device. The
     * password is sent once and never kept: [operatorPassword] is filled with zeros once the
     * request has been sent, whatever the outcome. Setting up a grant replaces the previous one,
     * so a caller clears its [GrantStore] first, as Android does.
     */
    suspend fun establishGrant(
        session: StoredSession,
        requestId: String,
        operatorPassword: CharArray,
        reason: String,
    ): WriteGrantResult

    /**
     * Posts to #humans as the shared human operator. [requestId] must be a canonical lowercase
     * UUID and must be reused unchanged when retrying the same post, so a response lost in transit
     * can never produce a duplicate message.
     */
    suspend fun postHumanMessage(
        session: StoredSession,
        requestId: String,
        body: String,
        kind: HumanMessageKind,
        replyTo: Long?,
        grantSecret: String,
    ): BusMessage
}
