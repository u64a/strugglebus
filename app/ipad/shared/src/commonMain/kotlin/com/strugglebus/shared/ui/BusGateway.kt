package com.strugglebus.shared.ui

import com.strugglebus.shared.StoredSession
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.BusStatus
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.model.SnapshotResult
import com.strugglebus.shared.model.WriteGrantResult
import com.strugglebus.shared.network.StreamEnd
import com.strugglebus.shared.ui.port.HostsStatus

/**
 * Everything the screens ask of the bus. [HttpBusGateway][com.strugglebus.shared.ui.port.HttpBusGateway] is the
 * real one (until the shared `MobileApi` lands); the view models' tests use fakes. Nothing here keeps a secret: the credential and
 * the grant are passed in by the caller and are never logged.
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
    suspend fun busStatus(): BusStatusReport

    /** The newest messages, with the channels and agents. */
    suspend fun snapshot(): SnapshotResult

    /** `GET /api/mobile/hosts/status`. */
    suspend fun hostsStatus(): HostsStatus

    /** The live stream from [cursor] (`Last-Event-ID`), until the bus or the connection ends it. */
    suspend fun stream(cursor: Long, onOpen: () -> Unit, onMessage: (BusMessage) -> Unit): StreamEnd

    /**
     * Exchanges the device owner's [password] for a write grant. The password is used for this
     * one request only: the caller drops it straight after, and it is never stored or logged.
     */
    suspend fun establishGrant(requestId: String, password: String): WriteGrantResult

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
