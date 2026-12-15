package com.strugglebus.app.activity

import com.strugglebus.app.core.EnrollmentParser
import com.strugglebus.app.core.MobileService
import com.strugglebus.app.core.OperatorGrantStore
import com.strugglebus.app.core.ProfileStore
import com.strugglebus.app.core.model.BusAgent
import com.strugglebus.app.core.model.BusChannel
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.model.HostsStatus
import com.strugglebus.app.core.model.SnapshotResult
import com.strugglebus.app.core.network.BusIps
import com.strugglebus.app.core.network.CredentialEndedException
import com.strugglebus.app.core.network.StreamEnd
import com.strugglebus.app.core.network.endsCredential
import com.strugglebus.app.core.security.CaCertificate
import com.strugglebus.app.core.security.StoredMobileSession
import com.strugglebus.app.core.settings.HumansCacheStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emptyFlow

interface MonitorRepository {
    fun isEnrolled(): Boolean
    suspend fun enroll(rawPayload: String)
    suspend fun status(): BusStatus
    suspend fun snapshot(): SnapshotResult
    suspend fun channels(): List<BusChannel>
    suspend fun agents(): List<BusAgent>
    suspend fun history(channel: String?, agent: String?, before: Long?, limit: Int): List<BusMessage> =
        throw UnsupportedOperationException("History is not available.")
    suspend fun search(query: String, limit: Int): List<BusMessage> =
        throw UnsupportedOperationException("Search is not available.")
    /** What every worker host last reported. Read-only. Needs StruggleBus 0.2.74 or later. */
    suspend fun hosts(): HostsStatus = throw UnsupportedOperationException("Worker host status is not available.")
    fun lastAcceptedSequence(): Long
    suspend fun stream(
        cursor: Long,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd
    fun flushCursor()
    fun clearEnrollment()

    /** One item each time the bus ends the credential this phone holds. See [CredentialEndings]. */
    val credentialEndings: Flow<Unit> get() = emptyFlow()
}

class MobileMonitorRepository(
    private val payloadParser: EnrollmentParser,
    private val profileStore: ProfileStore,
    private val apiClient: MobileService,
    private val operatorGrantStore: OperatorGrantStore? = null,
    private val endings: CredentialEndings = CredentialEndings(),
    /** The #humans kept on the phone; it belongs to one enrolment and goes with it. */
    private val humansCache: HumansCacheStore? = null,
) : MonitorRepository {
    override val credentialEndings: Flow<Unit> = endings.events

    override fun isEnrolled(): Boolean = profileStore.isEnrolled()

    /**
     * Runs [call] with the stored session. Every request that sends this phone's credential goes
     * through here, the Admin and Humans tabs' writes too. A credential the bus has already ended
     * is not sent again, and a call the bus answers by ending it is reported to [CredentialEndings].
     */
    suspend fun <T> withSession(call: suspend (StoredMobileSession) -> T): T {
        val session = profileStore.loadSession()
        if (endings.hasEnded(session.credential)) {
            throw CredentialEndedException(CredentialEndings.ENDED_SENTENCE)
        }
        try {
            return call(session)
        } catch (failure: CredentialEndedException) {
            reportEnded(session)
            throw failure
        }
    }

    /** Reports [session]'s credential as ended, unless the phone holds another one by now. */
    private fun reportEnded(session: StoredMobileSession) {
        if (profileStore.isEnrolled() && profileStore.loadSession().credential == session.credential) {
            endings.report(session.credential)
        }
    }

    override suspend fun enroll(rawPayload: String) {
        val payload: EnrollmentPayload = payloadParser.parse(rawPayload)
        val caDer = CaCertificate.parseAndVerify(payload.caDer, payload.caSha256)
        val result = apiClient.redeem(
            payload = payload,
            requestId = profileStore.enrollmentRequestId(),
        )
        operatorGrantStore?.clear()
        humansCache?.clear()
        profileStore.saveEnrollment(payload.endpoint, result.credential, caDer, payload.busIps)
        // Again, in case a load from the old enrolment finished in between.
        humansCache?.clear()
    }

    /**
     * The bus's state. Its addresses, when it sends them in this authenticated, pinned response,
     * replace the saved list whole (only the usable entries; none left clears it).
     */
    override suspend fun status(): BusStatus = withSession { session ->
        val report = apiClient.statusReport(session)
        val busIps = report.busIps?.let(BusIps::usable)
        if (busIps != null && busIps != session.busIps) {
            profileStore.updateBusIps(busIps)
        }
        report.status
    }

    override suspend fun snapshot(): SnapshotResult {
        val result = withSession { session -> apiClient.snapshot(session) }
        profileStore.updateLastAcceptedSequence(result.latestSequence)
        return result
    }

    override suspend fun channels(): List<BusChannel> = withSession { session -> apiClient.channels(session) }

    override suspend fun agents(): List<BusAgent> = withSession { session -> apiClient.agents(session) }

    override suspend fun history(channel: String?, agent: String?, before: Long?, limit: Int): List<BusMessage> =
        withSession { session -> apiClient.history(session, channel, agent, before, limit) }

    override suspend fun search(query: String, limit: Int): List<BusMessage> =
        withSession { session -> apiClient.search(session, query, limit) }

    override suspend fun hosts(): HostsStatus = withSession { session -> apiClient.hostsStatus(session) }

    override fun lastAcceptedSequence(): Long = profileStore.loadSession().lastAcceptedSequence

    override suspend fun stream(
        cursor: Long,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd = withSession { session ->
        val end = apiClient.stream(
            session = session,
            cursor = cursor,
            channel = channel,
            onOpen = onOpen,
            onMessage = { message ->
                profileStore.updateLastAcceptedSequence(message.sequence)
                onMessage(message)
            },
        )
        if (end.endsCredential()) reportEnded(session)
        end
    }

    override fun flushCursor() = profileStore.flushLastAcceptedSequence()

    override fun clearEnrollment() {
        operatorGrantStore?.clear()
        profileStore.clear()
        // After the profile, so a load that ends in between finds no enrolment to save under.
        humansCache?.clear()
    }
}
