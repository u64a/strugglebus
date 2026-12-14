package com.strugglebus.app.ui

import com.strugglebus.app.activity.AdminRepository
import com.strugglebus.app.activity.CredentialEndings
import com.strugglebus.app.activity.MobileMonitorRepository
import com.strugglebus.app.core.EnrollmentParser
import com.strugglebus.app.core.MobileService
import com.strugglebus.app.core.MobileWriteService
import com.strugglebus.app.core.OperatorGrantStore
import com.strugglebus.app.core.ProfileStore
import com.strugglebus.app.core.model.ActionConfirmation
import com.strugglebus.app.core.model.BusAgent
import com.strugglebus.app.core.model.BusChannel
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.model.HumanMessageKind
import com.strugglebus.app.core.model.OperatorAction
import com.strugglebus.app.core.model.OperatorActionResult
import com.strugglebus.app.core.model.SnapshotResult
import com.strugglebus.app.core.model.WriteGrantResult
import com.strugglebus.app.core.network.ApiException
import com.strugglebus.app.core.network.CredentialEndedException
import com.strugglebus.app.core.network.EnrollmentResult
import com.strugglebus.app.core.network.StreamEnd
import com.strugglebus.app.core.security.StoredMobileSession
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.IOException

/**
 * When the bus ends this phone's credential, the phone is signed out once and shows the enroll
 * screen; and the things that are not that leave the enrollment alone. The monitor, Admin and Hosts
 * view models run over the real repositories; only the bus and the stores are fakes, and every
 * credential is made up.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class CredentialEndedTest {
    private val dispatcher = StandardTestDispatcher()
    private val profile = SignedInProfile()
    private val bus = SwitchableBus()
    private val writes = RefusingWrites()
    private val grants = KeptGrant()
    private val repository = MobileMonitorRepository(
        payloadParser = object : EnrollmentParser {
            override fun parse(rawPayload: String): EnrollmentPayload = error("unused")
        },
        profileStore = profile,
        apiClient = bus,
        operatorGrantStore = grants,
    )
    private val adminRepository = AdminRepository(repository, writes, grants)

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private val signedOut = BusMonitorUiState(detail = CredentialEndings.ENDED_SENTENCE)

    private fun TestScope.monitoring(): BusMonitorViewModel {
        val viewModel = BusMonitorViewModel(repository)
        viewModel.onForeground()
        runCurrent()
        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        return viewModel
    }

    private fun TestScope.advanceTimeBy(millis: Long) {
        testScheduler.advanceTimeBy(millis)
        runCurrent()
    }

    @Test
    fun theStreamSayingTheCredentialIsInactiveSignsThePhoneOutAndSaysWhy() = runTest(dispatcher) {
        val viewModel = monitoring()

        bus.ended = true
        bus.endStream(StreamEnd.Terminal("credential_inactive", "authenticated credential is inactive"))
        runCurrent()

        assertEquals(signedOut, viewModel.uiState.value)
        assertEquals(1, profile.clearCalls)
        assertFalse(profile.isEnrolled())
        assertFalse(grants.hasGrant())
    }

    @Test
    fun aRefusedReconnectSignsThePhoneOutToo() = runTest(dispatcher) {
        val viewModel = monitoring()
        bus.endStream(StreamEnd.RoutineClosure)
        runCurrent()

        bus.ended = true
        advanceTimeBy(1_001)

        assertEquals(signedOut, viewModel.uiState.value)
        assertEquals(1, profile.clearCalls)
    }

    @Test
    fun aRefusedSnapshotOnStartSignsThePhoneOut() = runTest(dispatcher) {
        bus.ended = true
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()

        assertEquals(signedOut, viewModel.uiState.value)
        assertEquals(1, profile.clearCalls)
    }

    @Test
    fun theStatusPollHearingItSignsThePhoneOut() = runTest(dispatcher) {
        val viewModel = monitoring()

        bus.ended = true
        advanceTimeBy(5_001)

        assertEquals(signedOut, viewModel.uiState.value)
        assertEquals(1, profile.clearCalls)
    }

    @Test
    fun everyCallThatHearsItAtTheSameMomentSignsThePhoneOutOnce() = runTest(dispatcher) {
        val viewModel = monitoring()
        val admin = AdminViewModel(adminRepository)
        val hosts = HostsViewModel(repository::hosts)
        bus.ended = true
        writes.failure = CredentialEndedException("invalid mobile credential")

        admin.refresh()
        admin.requestAction(OperatorAction.ACTIVATE_FREEZE, "global")
        hosts.refreshNow()
        viewModel.setQuery("disk")
        viewModel.searchBus()
        bus.endStream(StreamEnd.Unauthorized("invalid mobile credential"))
        advanceTimeBy(15_001)

        assertEquals(signedOut, viewModel.uiState.value)
        assertEquals(1, profile.clearCalls)
    }

    @Test
    fun comingBackToTheForegroundAfterwardsDoesNotUseTheDeadCredential() = runTest(dispatcher) {
        val viewModel = monitoring()
        bus.ended = true
        bus.endStream(StreamEnd.Unauthorized("invalid mobile credential"))
        runCurrent()
        val sent = bus.sent.size

        viewModel.onBackground()
        runCurrent()
        viewModel.onForeground()
        viewModel.recover()
        advanceTimeBy(60_000)

        assertEquals(sent, bus.sent.size)
        assertEquals(signedOut, viewModel.uiState.value)
        assertEquals(1, profile.clearCalls)
    }

    @Test
    fun ifTheEnrollmentCannotBeRemovedTheDeadCredentialIsStillNeverSentAgain() = runTest(dispatcher) {
        profile.clearFailure = IllegalStateException("The phone's key store is not available.")
        val viewModel = monitoring()
        bus.ended = true
        bus.endStream(StreamEnd.Unauthorized("invalid mobile credential"))
        runCurrent()
        assertEquals("The phone's key store is not available.", viewModel.uiState.value.detail)
        val sent = bus.sent.size

        viewModel.onBackground()
        runCurrent()
        viewModel.onForeground()
        advanceTimeBy(60_000)

        assertEquals(sent, bus.sent.size)
        assertEquals(ConnectionState.STOPPED, viewModel.uiState.value.connectionState)
        assertEquals(CredentialEndings.ENDED_SENTENCE, viewModel.uiState.value.detail)
        viewModel.onBackground()
        runCurrent()
    }

    // ---- Not this: each keeps the enrollment and its present behaviour. ----

    @Test
    fun anUnreachableBusIsRetriedAndKeepsTheEnrollment() = runTest(dispatcher) {
        val viewModel = monitoring()

        bus.endStream(StreamEnd.RetryableFailure("Connection interrupted."))
        runCurrent()
        assertEquals(ConnectionState.RECONNECTING, viewModel.uiState.value.connectionState)
        bus.statusFailure = IOException("unreachable")
        advanceTimeBy(5_001)

        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        assertEquals(0, profile.clearCalls)
        assertTrue(profile.isEnrolled())
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aBusThatCannotBeReachedOnStartStopsWithTheReasonAndKeepsTheEnrollment() = runTest(dispatcher) {
        bus.statusFailure = IOException("unreachable")
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()

        assertEquals(ConnectionState.STOPPED, viewModel.uiState.value.connectionState)
        assertEquals("unreachable", viewModel.uiState.value.detail)
        assertEquals(0, profile.clearCalls)
    }

    @Test
    fun aFrozenBusKeepsMonitoringAndKeepsTheEnrollment() = runTest(dispatcher) {
        val viewModel = monitoring()

        bus.endStream(StreamEnd.Terminal("agent_access_frozen", "agent access is frozen"))
        runCurrent()

        assertTrue(viewModel.uiState.value.isFrozen)
        assertEquals(0, profile.clearCalls)
        advanceTimeBy(5_001)
        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aForbiddenRequestStopsWithTheReasonAndKeepsTheEnrollment() = runTest(dispatcher) {
        bus.statusFailure = ApiException("route declares no capability", 403)
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()

        assertEquals(ConnectionState.STOPPED, viewModel.uiState.value.connectionState)
        assertEquals("route declares no capability", viewModel.uiState.value.detail)
        assertEquals(0, profile.clearCalls)
    }

    @Test
    fun anEndedOperatorGrantCostsTheGrantButNotTheEnrollment() = runTest(dispatcher) {
        val viewModel = monitoring()
        val admin = AdminViewModel(adminRepository)
        writes.failure = ApiException("write grant is not valid for this device", 401)

        admin.requestAction(OperatorAction.ACTIVATE_FREEZE, "global")
        runCurrent()

        assertEquals("write grant is not valid for this device", admin.uiState.value.error)
        assertEquals(0, profile.clearCalls)
        assertTrue(profile.isEnrolled())
        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aRefusedOperatorPasswordKeepsTheEnrollment() = runTest(dispatcher) {
        val viewModel = monitoring()
        val admin = AdminViewModel(adminRepository)
        writes.failure = ApiException("operator password is not valid", 401)

        admin.establishGrant("made-up-operator-password")
        runCurrent()

        assertEquals("operator password is not valid", admin.uiState.value.error)
        assertEquals(0, profile.clearCalls)
        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun goingToTheBackgroundAfterRemovingTheEnrollmentKeepsTheEnrollScreen() = runTest(dispatcher) {
        val viewModel = monitoring()
        viewModel.removeEnrollment()
        runCurrent()

        viewModel.onBackground()
        runCurrent()

        assertEquals(BusMonitorUiState(), viewModel.uiState.value)
    }
}

/** A stored enrollment; removing it forgets the credential unless [clearFailure] is set. */
private class SignedInProfile : ProfileStore {
    var credential: String? = "made-up-credential-1"
    var clearFailure: Throwable? = null
    var clearCalls = 0
    override fun isEnrolled() = credential != null
    override fun deviceInstanceId() = "instance"
    override fun enrollmentRequestId() = "enrollment"
    override fun updateBusIps(busIps: List<String>) = Unit
    override fun saveEnrollment(endpoint: String, credential: String, caDer: ByteArray, busIps: List<String>) {
        this.credential = credential
    }
    override fun loadSession() =
        StoredMobileSession("https://bus.invalid", checkNotNull(credential) { "Not enrolled." }, byteArrayOf(1), 0)
    override fun updateLastAcceptedSequence(sequence: Long) = Unit
    override fun flushLastAcceptedSequence() = Unit
    override fun clear() {
        clearCalls += 1
        clearFailure?.let { throw it }
        credential = null
    }
}

/**
 * A bus that answers until [ended] is set, then refuses the credential as the real bus does. Each
 * stream stays open until the test ends it.
 */
private class SwitchableBus : MobileService {
    var ended = false
    var statusFailure: Throwable? = null
    val sent = mutableListOf<String>()
    private var streamEnd = CompletableDeferred<StreamEnd>()

    fun endStream(end: StreamEnd) {
        streamEnd.complete(end)
    }

    private fun answer(session: StoredMobileSession) {
        sent += session.credential
        if (ended) throw CredentialEndedException("invalid mobile credential")
    }

    override suspend fun redeem(payload: EnrollmentPayload, requestId: String): EnrollmentResult = error("unused")
    override suspend fun status(session: StoredMobileSession): BusStatus {
        answer(session)
        statusFailure?.let { throw it }
        return BusStatus.READY
    }
    override suspend fun snapshot(session: StoredMobileSession): SnapshotResult =
        answer(session).let { SnapshotResult(4, emptyList(), emptyList(), emptyList()) }
    override suspend fun channels(session: StoredMobileSession): List<BusChannel> = answer(session).let { emptyList() }
    override suspend fun agents(session: StoredMobileSession): List<BusAgent> = answer(session).let { emptyList() }
    override suspend fun search(session: StoredMobileSession, query: String, limit: Int): List<BusMessage> =
        answer(session).let { emptyList() }
    override suspend fun hostsStatus(session: StoredMobileSession) = answer(session).let { error("unused") }
    override suspend fun stream(
        session: StoredMobileSession,
        cursor: Long,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd {
        sent += session.credential
        if (ended) return StreamEnd.Unauthorized("invalid mobile credential")
        onOpen()
        val end = streamEnd.await()
        streamEnd = CompletableDeferred()
        return end
    }
}

/** Write routes that refuse with [failure] when it is set. */
private class RefusingWrites : MobileWriteService {
    var failure: Throwable? = null

    private fun answer() {
        failure?.let { throw it }
    }

    override suspend fun establishGrant(
        session: StoredMobileSession,
        requestId: String,
        operatorPassword: String,
        reason: String,
    ): WriteGrantResult = answer().let { WriteGrantResult("dev_phone", "made-up-grant") }

    override suspend fun requestConfirmation(
        session: StoredMobileSession,
        requestId: String,
        action: OperatorAction,
        targetId: String,
    ): ActionConfirmation = answer().let {
        ActionConfirmation("cf1", action, "system", targetId, "agent access", "2030-01-01T00:05:00Z", "e")
    }

    override suspend fun performAction(
        session: StoredMobileSession,
        requestId: String,
        confirmation: ActionConfirmation,
        grantSecret: String,
        reason: String,
    ): OperatorActionResult = answer().let { error("unused") }

    override suspend fun postHumanMessage(
        session: StoredMobileSession,
        requestId: String,
        body: String,
        kind: HumanMessageKind,
        replyTo: Long?,
        grantSecret: String,
    ): BusMessage = answer().let { error("unused") }
}

private class KeptGrant : OperatorGrantStore {
    var secret: String? = "made-up-grant"
    override fun hasGrant() = secret != null
    override fun deviceId() = secret?.let { "dev_phone" }
    override fun save(deviceId: String, grantSecret: String) {
        secret = grantSecret
    }
    override fun createDecryptionCipher(): javax.crypto.Cipher = javax.crypto.Cipher.getInstance("AES/GCM/NoPadding")
    override fun decrypt(cipher: javax.crypto.Cipher): String = checkNotNull(secret)
    override fun chatSecret(): String? = secret
    override fun clear() {
        secret = null
    }
}
