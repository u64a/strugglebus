package com.strugglebus.app.ui

import com.strugglebus.app.activity.AdminRepository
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
import com.strugglebus.app.core.model.EnrollmentKind
import com.strugglebus.app.core.model.EnrollmentOutcome
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.model.EnrollmentRequest
import com.strugglebus.app.core.model.HumanMessageKind
import com.strugglebus.app.core.model.OperatorAction
import com.strugglebus.app.core.model.OperatorActionResult
import com.strugglebus.app.core.model.SnapshotResult
import com.strugglebus.app.core.model.WriteGrantResult
import com.strugglebus.app.core.network.ApiException
import com.strugglebus.app.core.network.StreamEnd
import com.strugglebus.app.core.security.StoredMobileSession
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.IOException
import javax.crypto.Cipher

/**
 * The Admin tab's view model, over a real [AdminRepository] whose stores and bus clients are fakes.
 * Every credential here is made up.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class AdminViewModelTest {
    private val dispatcher = StandardTestDispatcher()
    private val grantStore = FakeGrantStore()
    private val monitor = FakeMonitorService()
    private val writer = FakeWriteService()
    private val profileStore = FakeProfileStore()
    private val repository = AdminRepository(
        monitorRepository = MobileMonitorRepository(
            payloadParser = object : EnrollmentParser {
                override fun parse(rawPayload: String): EnrollmentPayload = error("unused")
            },
            profileStore = profileStore,
            apiClient = monitor,
        ),
        writeService = writer,
        grantStore = grantStore,
    )

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun viewModel() = AdminViewModel(repository)

    /** A view model holding a confirmation for [action] on [target], as after the operator asked for it. */
    private fun TestScope.confirming(action: OperatorAction, target: String = "agent_1"): AdminViewModel {
        val viewModel = viewModel()
        viewModel.requestAction(action, target)
        runCurrent()
        return viewModel
    }

    /** Every revoke of this device [viewModel] reports from now on, as the app's screen collects them. */
    private fun TestScope.revocationsOf(viewModel: AdminViewModel): List<Unit> {
        val seen = mutableListOf<Unit>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) {
            viewModel.deviceRevocations.collect { seen += it }
        }
        return seen
    }

    private fun TestScope.frozenAndConfirming(action: OperatorAction): AdminViewModel {
        grantStore.save("dev_phone", "grant_made_up")
        monitor.status = BusStatus.FROZEN
        val viewModel = viewModel()
        viewModel.refresh()
        runCurrent()
        assertTrue(viewModel.uiState.value.isFrozen)
        viewModel.requestAction(action, "bus")
        runCurrent()
        return viewModel
    }

    // ---- Starting and refreshing ----

    @Test
    fun startsShowingTheStoredGrantAndItsDeviceId() {
        grantStore.save("dev_phone", "grant_made_up")

        val state = viewModel().uiState.value

        assertTrue(state.grantConfigured)
        assertEquals("dev_phone", state.deviceId)
        assertFalse(state.loading)
        assertFalse(state.isFrozen)
        assertNull(state.confirmation)
        assertNull(state.enrollment)
        assertEquals("", state.agentQuery)
    }

    @Test
    fun startsWithoutOperatorAccessWhenNoGrantIsStored() {
        val state = viewModel().uiState.value

        assertFalse(state.grantConfigured)
        assertNull(state.deviceId)
    }

    @Test
    fun refreshShowsAFrozenBusAndItsAgents() = runTest(dispatcher) {
        monitor.status = BusStatus.FROZEN
        monitor.agents = listOf(agent("build-helper"))
        val viewModel = viewModel()

        val gate = CompletableDeferred<Unit>()
        monitor.gate = gate
        viewModel.refresh()
        runCurrent()
        assertTrue(viewModel.uiState.value.loading)
        gate.complete(Unit)
        runCurrent()

        val state = viewModel.uiState.value
        assertFalse(state.loading)
        assertTrue(state.isFrozen)
        assertEquals(listOf("build-helper"), state.agents.map { it.name })
        assertNull(state.error)
    }

    @Test
    fun refreshShowsAReadyBusAsNotFrozen() = runTest(dispatcher) {
        val viewModel = viewModel()
        viewModel.updateFrozen(true)

        viewModel.refresh()
        runCurrent()

        assertFalse(viewModel.uiState.value.isFrozen)
    }

    @Test
    fun refreshRereadsTheGrantSoAGrantClearedElsewhereIsNotShownAsConfigured() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = viewModel()
        grantStore.clear()

        viewModel.refresh()
        runCurrent()

        assertFalse(viewModel.uiState.value.grantConfigured)
        assertNull(viewModel.uiState.value.deviceId)
    }

    @Test
    fun refreshWhenTheBusIsUnreachableShowsWhyAndKeepsWhatWasShown() = runTest(dispatcher) {
        monitor.status = BusStatus.FROZEN
        monitor.agents = listOf(agent("build-helper"))
        val viewModel = viewModel()
        viewModel.refresh()
        runCurrent()
        monitor.failure = IOException("Unable to resolve host")

        viewModel.refresh()
        runCurrent()

        val state = viewModel.uiState.value
        assertFalse(state.loading)
        assertEquals("Unable to resolve host", state.error)
        assertTrue(state.isFrozen)
        assertEquals(1, state.agents.size)
    }

    @Test
    fun aFailureWithNoMessageIsShownAsTheGenericOne() = runTest(dispatcher) {
        monitor.failure = IOException()
        val viewModel = viewModel()

        viewModel.refresh()
        runCurrent()

        assertEquals("Unable to complete the operator request.", viewModel.uiState.value.error)
    }

    @Test
    fun aBlankFailureMessageIsShownAsTheGenericOne() = runTest(dispatcher) {
        monitor.failure = IOException("   ")
        val viewModel = viewModel()

        viewModel.refresh()
        runCurrent()

        assertEquals("Unable to complete the operator request.", viewModel.uiState.value.error)
    }

    @Test
    fun aNewRefreshClearsTheLastError() = runTest(dispatcher) {
        monitor.failure = IOException("offline")
        val viewModel = viewModel()
        viewModel.refresh()
        runCurrent()
        monitor.failure = null

        viewModel.refresh()
        runCurrent()

        assertNull(viewModel.uiState.value.error)
    }

    // ---- Setting up operator access ----

    @Test
    fun aBlankOperatorPasswordSendsNothing() = runTest(dispatcher) {
        val viewModel = viewModel()

        viewModel.establishGrant("   ")
        runCurrent()

        assertNull(writer.password)
        assertFalse(viewModel.uiState.value.loading)
    }

    @Test
    fun settingUpAccessSendsThePasswordAndShowsTheDeviceAsConfigured() = runTest(dispatcher) {
        val viewModel = viewModel()

        val gate = CompletableDeferred<Unit>()
        writer.gate = gate
        viewModel.establishGrant("made-up operator password")
        runCurrent()
        assertTrue(viewModel.uiState.value.loading)
        gate.complete(Unit)
        runCurrent()

        val state = viewModel.uiState.value
        assertEquals("made-up operator password", writer.password)
        assertFalse(state.loading)
        assertTrue(state.grantConfigured)
        assertEquals("dev_new", state.deviceId)
        assertEquals("Operator access is protected by this device's biometric or screen lock.", state.detail)
        assertNull(state.error)
        assertEquals("grant_new", grantStore.secret)
    }

    @Test
    fun aRefusedPasswordIsShownAndAccessIsNotConfigured() = runTest(dispatcher) {
        writer.grantFailure = ApiException("operator password is not valid", 401)
        val viewModel = viewModel()

        viewModel.establishGrant("wrong password")
        runCurrent()

        val state = viewModel.uiState.value
        assertFalse(state.loading)
        assertFalse(state.grantConfigured)
        assertEquals("operator password is not valid", state.error)
        assertNull(state.detail)
        assertFalse(grantStore.hasGrant())
    }

    @Test
    fun settingUpAccessWhenTheBusIsUnreachableShowsWhyAndConfiguresNothing() = runTest(dispatcher) {
        writer.grantFailure = IOException("timeout")
        val viewModel = viewModel()

        viewModel.establishGrant("made-up operator password")
        runCurrent()

        assertEquals("timeout", viewModel.uiState.value.error)
        assertFalse(viewModel.uiState.value.grantConfigured)
        assertFalse(grantStore.hasGrant())
    }

    @Test
    fun settingUpAccessWhileFrozenShowsTheBusRefusal() = runTest(dispatcher) {
        writer.grantFailure = ApiException("agent access is frozen", 409)
        val viewModel = viewModel()

        viewModel.establishGrant("made-up operator password")
        runCurrent()

        assertEquals("agent access is frozen", viewModel.uiState.value.error)
        assertFalse(viewModel.uiState.value.grantConfigured)
    }

    // ---- Asking for a confirmation ----

    @Test
    fun askingForEachActionHoldsTheConfirmationTheBusReturnedForIt() = runTest(dispatcher) {
        for (action in OperatorAction.values()) {
            val viewModel = confirming(action, "target_${action.wireName}")

            val confirmation = viewModel.uiState.value.confirmation!!
            assertEquals(action, writer.requestedAction)
            assertEquals("target_${action.wireName}", writer.requestedTarget)
            assertEquals(action, confirmation.action)
            assertEquals("target_${action.wireName}", confirmation.targetId)
            assertFalse(viewModel.uiState.value.loading)
        }
    }

    @Test
    fun askingForAConfirmationClearsTheLastMessages() = runTest(dispatcher) {
        val viewModel = viewModel()
        viewModel.authenticationFailed("old error")

        writer.gate = CompletableDeferred()

        viewModel.requestAction(OperatorAction.BLOCK_AGENT, "agent_1")
        runCurrent()

        assertNull(viewModel.uiState.value.error)
        assertNull(viewModel.uiState.value.detail)
        assertTrue(viewModel.uiState.value.loading)
    }

    @Test
    fun aConfirmationNamingAnotherActionOrTargetIsRefusedAndNotHeld() = runTest(dispatcher) {
        // MobileWriteApiClient.requestConfirmation refuses an answer that names another action or target.
        writer.confirmationFailure = IllegalArgumentException("Confirmation binding did not match the requested action.")
        val viewModel = viewModel()

        viewModel.requestAction(OperatorAction.BLOCK_AGENT, "agent_1")
        runCurrent()

        val state = viewModel.uiState.value
        assertNull(state.confirmation)
        assertFalse(state.loading)
        assertEquals("Confirmation binding did not match the requested action.", state.error)
    }

    @Test
    fun askingForAConfirmationWithAnEndedCredentialShowsWhyAndHoldsNone() = runTest(dispatcher) {
        writer.confirmationFailure = ApiException("credential is not valid", 401)
        val viewModel = viewModel()

        viewModel.requestAction(OperatorAction.ACTIVATE_FREEZE, "bus")
        runCurrent()

        assertNull(viewModel.uiState.value.confirmation)
        assertEquals("credential is not valid", viewModel.uiState.value.error)
    }

    @Test
    fun cancellingAConfirmationForgetsItAndTheError() = runTest(dispatcher) {
        val viewModel = confirming(OperatorAction.BLOCK_AGENT)
        viewModel.authenticationFailed("Biometric prompt was cancelled.")

        viewModel.cancelConfirmation()

        assertNull(viewModel.uiState.value.confirmation)
        assertNull(viewModel.uiState.value.error)
    }

    // ---- Performing a confirmed action ----

    @Test
    fun withoutAConfirmationNothingIsSent() = runTest(dispatcher) {
        val viewModel = viewModel()

        viewModel.performConfirmedAction(cipher(), "a reason")
        runCurrent()

        assertNull(writer.performed)
        assertNull(viewModel.uiState.value.error)
    }

    @Test
    fun aBlankReasonIsRefusedAndNothingIsSent() = runTest(dispatcher) {
        val viewModel = confirming(OperatorAction.BLOCK_AGENT)

        viewModel.performConfirmedAction(cipher(), "  \t ")
        runCurrent()

        assertNull(writer.performed)
        assertEquals("Enter an audit reason before authorizing the action.", viewModel.uiState.value.error)
        assertEquals(OperatorAction.BLOCK_AGENT, viewModel.uiState.value.confirmation?.action)
    }

    @Test
    fun theHeldConfirmationIsSentUnchangedWithTheTrimmedReasonAndTheUnlockedGrant() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = confirming(OperatorAction.BLOCK_AGENT, "agent_7")
        val held = viewModel.uiState.value.confirmation
        val unlocked = cipher()

        viewModel.performConfirmedAction(unlocked, "  it is posting secrets  ")
        runCurrent()

        assertEquals(held, writer.performed)
        assertEquals("it is posting secrets", writer.performedReason)
        assertEquals("grant_made_up", writer.performedGrant)
        assertSame(unlocked, grantStore.decryptedWith)
    }

    @Test
    fun anAppliedFreezeShowsTheBusFrozenAndTheBusDetailThenRefreshes() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = confirming(OperatorAction.ACTIVATE_FREEZE, "bus")
        val statusCalls = monitor.statusCalls
        val gate = CompletableDeferred<Unit>()
        monitor.gate = gate
        val revocations = revocationsOf(viewModel)

        viewModel.performConfirmedAction(cipher(), "incident")
        runCurrent()

        val state = viewModel.uiState.value
        assertTrue(state.isFrozen)
        assertNull(state.confirmation)
        assertEquals("activate-freeze applied", state.detail)
        assertTrue(state.grantConfigured)
        assertTrue(revocations.isEmpty())
        assertEquals("the refresh is under way", statusCalls + 1, monitor.statusCalls)

        monitor.status = BusStatus.FROZEN
        gate.complete(Unit)
        runCurrent()
        assertTrue(viewModel.uiState.value.isFrozen)
        assertFalse(viewModel.uiState.value.loading)
    }

    @Test
    fun aFreezeTheBusDidNotApplyLeavesTheBusShownAsBefore() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        writer.applied = false
        val viewModel = confirming(OperatorAction.ACTIVATE_FREEZE, "bus")
        monitor.gate = CompletableDeferred()

        viewModel.performConfirmedAction(cipher(), "incident")
        runCurrent()

        val state = viewModel.uiState.value
        assertFalse(state.isFrozen)
        assertNull(state.confirmation)
        assertEquals("activate-freeze not applied", state.detail)
    }

    @Test
    fun anAppliedClearShowsTheBusNoLongerFrozen() = runTest(dispatcher) {
        val viewModel = frozenAndConfirming(OperatorAction.CLEAR_FREEZE)
        monitor.gate = CompletableDeferred()

        viewModel.performConfirmedAction(cipher(), "incident over")
        runCurrent()

        assertFalse(viewModel.uiState.value.isFrozen)
        assertEquals("clear-freeze applied", viewModel.uiState.value.detail)
    }

    @Test
    fun aClearTheBusDidNotApplyLeavesTheBusShownFrozen() = runTest(dispatcher) {
        writer.applied = false
        val viewModel = frozenAndConfirming(OperatorAction.CLEAR_FREEZE)
        monitor.gate = CompletableDeferred()

        viewModel.performConfirmedAction(cipher(), "incident over")
        runCurrent()

        assertTrue(viewModel.uiState.value.isFrozen)
        assertEquals("clear-freeze not applied", viewModel.uiState.value.detail)
    }

    @Test
    fun blockingAnAgentChangesNeitherTheFreezeNorThisDevicesAccess() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = frozenAndConfirming(OperatorAction.BLOCK_AGENT)
        monitor.gate = CompletableDeferred()
        val revocations = revocationsOf(viewModel)

        viewModel.performConfirmedAction(cipher(), "misbehaving")
        runCurrent()

        val state = viewModel.uiState.value
        assertTrue(state.isFrozen)
        assertTrue(state.grantConfigured)
        assertTrue(revocations.isEmpty())
        assertTrue(grantStore.hasGrant())
        assertEquals("block-agent applied", state.detail)
    }

    @Test
    fun anAppliedRevokeOfThisDeviceForgetsTheGrantAndReportsTheRevokeOnce() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = confirming(OperatorAction.REVOKE_DEVICE, "dev_phone")
        val revocations = revocationsOf(viewModel)

        viewModel.performConfirmedAction(cipher(), "phone lost")
        runCurrent()

        assertEquals(1, revocations.size)
        assertFalse(grantStore.hasGrant())
        val state = viewModel.uiState.value
        assertFalse(state.grantConfigured)
        assertFalse(state.loading)
        assertNull(state.confirmation)
        assertEquals("revoke-device applied", state.detail)
        val later = revocationsOf(viewModel)
        runCurrent()
        assertTrue("a later collector is not told again", later.isEmpty())
        assertEquals(1, revocations.size)
    }

    @Test
    fun anAppliedRevokeOfThisDeviceAsksNothingMoreOfTheBusWithItsDeadCredential() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = confirming(OperatorAction.REVOKE_DEVICE, "dev_phone")
        val statusCalls = monitor.statusCalls

        viewModel.performConfirmedAction(cipher(), "phone lost")
        runCurrent()

        assertEquals("no refresh after the revoke", statusCalls, monitor.statusCalls)
    }

    @Test
    fun anAppliedRevokeOfThisDeviceIsStillReportedAfterTheRefreshThatFollows() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = confirming(OperatorAction.REVOKE_DEVICE, "dev_phone")

        viewModel.performConfirmedAction(cipher(), "phone lost")
        runCurrent()
        viewModel.refresh()
        runCurrent()

        // Nothing was collecting while it happened: the revoke waits for whoever collects first.
        val revocations = revocationsOf(viewModel)
        runCurrent()
        assertEquals(1, revocations.size)
    }

    @Test
    fun aRefreshThatFailsWith401StraightAfterARevokeDoesNotTakeItBack() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = confirming(OperatorAction.REVOKE_DEVICE, "dev_phone")
        val revocations = revocationsOf(viewModel)

        viewModel.performConfirmedAction(cipher(), "phone lost")
        runCurrent()
        monitor.failure = ApiException("credential is not valid", 401)
        viewModel.refresh()
        runCurrent()

        assertEquals(1, revocations.size)
        assertFalse(grantStore.hasGrant())
        assertFalse(viewModel.uiState.value.grantConfigured)
        assertEquals("credential is not valid", viewModel.uiState.value.error)
    }

    @Test
    fun aRevokeTheBusDidNotApplyRemovesNothing() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        writer.applied = false
        val viewModel = confirming(OperatorAction.REVOKE_DEVICE, "dev_phone")
        monitor.gate = CompletableDeferred()
        val revocations = revocationsOf(viewModel)
        val statusCalls = monitor.statusCalls

        viewModel.performConfirmedAction(cipher(), "phone lost")
        runCurrent()

        assertTrue(revocations.isEmpty())
        assertTrue(grantStore.hasGrant())
        assertTrue(viewModel.uiState.value.grantConfigured)
        assertEquals("revoke-device not applied", viewModel.uiState.value.detail)
        assertEquals("the refresh is under way", statusCalls + 1, monitor.statusCalls)
    }

    @Test
    fun revokingAnotherDeviceRemovesNothingFromThisOne() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = confirming(OperatorAction.REVOKE_DEVICE, "dev_tablet")
        monitor.gate = CompletableDeferred()
        val revocations = revocationsOf(viewModel)
        val statusCalls = monitor.statusCalls

        viewModel.performConfirmedAction(cipher(), "tablet lost")
        runCurrent()

        assertTrue(revocations.isEmpty())
        assertTrue(grantStore.hasGrant())
        assertTrue(viewModel.uiState.value.grantConfigured)
        assertEquals("revoke-device applied", viewModel.uiState.value.detail)
        assertEquals("the refresh is under way", statusCalls + 1, monitor.statusCalls)
    }

    @Test
    fun anEndedCredentialOrGrantForgetsTheGrantAndReportsNothingDone() = runTest(dispatcher) {
        for (answer in listOf("credential is not valid", "write grant is not valid for this device")) {
            grantStore.save("dev_phone", "grant_made_up")
            val viewModel = frozenAndConfirming(OperatorAction.CLEAR_FREEZE)
            writer.actionFailure = ApiException(answer, 401)
            val revocations = revocationsOf(viewModel)

            viewModel.performConfirmedAction(cipher(), "incident over")
            runCurrent()

            val state = viewModel.uiState.value
            assertFalse(grantStore.hasGrant())
            assertFalse(state.grantConfigured)
            assertFalse(state.loading)
            assertEquals(answer, state.error)
            assertNull(state.detail)
            assertTrue("still shown frozen", state.isFrozen)
            assertTrue(revocations.isEmpty())
        }
    }

    @Test
    fun aRefusalOtherThan401KeepsTheGrantAndReportsNothingDone() = runTest(dispatcher) {
        val refusals = listOf(
            ApiException("agent access is frozen", 503),
            ApiException("confirmation has expired", 409),
            ApiException("agent is not enabled", 409),
            ApiException("Request failed with HTTP 500.", 500),
        )
        for (refusal in refusals) {
            grantStore.save("dev_phone", "grant_made_up")
            val viewModel = confirming(OperatorAction.BLOCK_AGENT)
            writer.actionFailure = refusal

            viewModel.performConfirmedAction(cipher(), "misbehaving")
            runCurrent()

            val state = viewModel.uiState.value
            assertTrue(grantStore.hasGrant())
            assertTrue(state.grantConfigured)
            assertEquals(refusal.message, state.error)
            assertNull(state.detail)
            assertFalse(state.loading)
        }
    }

    @Test
    fun anActionWhenTheBusIsUnreachableKeepsTheGrantAndReportsNothingDone() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = confirming(OperatorAction.REVOKE_DEVICE, "dev_phone")
        writer.actionFailure = IOException("Unable to resolve host")
        val revocations = revocationsOf(viewModel)

        viewModel.performConfirmedAction(cipher(), "phone lost")
        runCurrent()

        val state = viewModel.uiState.value
        assertTrue(grantStore.hasGrant())
        assertTrue(state.grantConfigured)
        assertTrue(revocations.isEmpty())
        assertEquals("Unable to resolve host", state.error)
        assertNull(state.detail)
    }

    @Test
    fun anAnswerForAnotherActionOrTargetIsRefusedAndNothingIsReportedDone() = runTest(dispatcher) {
        // MobileWriteApiClient.performAction refuses an answer that names another action or target.
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = confirming(OperatorAction.ACTIVATE_FREEZE, "bus")
        writer.actionFailure = IllegalArgumentException("Action response did not match the confirmed action.")

        viewModel.performConfirmedAction(cipher(), "incident")
        runCurrent()

        val state = viewModel.uiState.value
        assertFalse(state.isFrozen)
        assertNull(state.detail)
        assertTrue(state.grantConfigured)
        assertEquals("Action response did not match the confirmed action.", state.error)
    }

    @Test
    fun aGrantThatCannotBeUnlockedSendsNothing() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        grantStore.decryptFailure = IllegalStateException("Key permanently invalidated")
        val viewModel = confirming(OperatorAction.BLOCK_AGENT)

        viewModel.performConfirmedAction(cipher(), "misbehaving")
        runCurrent()

        assertNull(writer.performed)
        assertEquals("Key permanently invalidated", viewModel.uiState.value.error)
    }

    @Test
    fun aCancelledActionIsNotReportedAsAFailure() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = confirming(OperatorAction.BLOCK_AGENT)
        writer.actionFailure = CancellationException("left the screen")

        viewModel.performConfirmedAction(cipher(), "misbehaving")
        runCurrent()

        assertNull(viewModel.uiState.value.error)
        assertNull(viewModel.uiState.value.detail)
        assertTrue(grantStore.hasGrant())
    }

    @Test
    fun theAuthenticationCipherComesFromTheGrantStore() {
        assertSame(grantStore.cipher, viewModel().createAuthenticationCipher())
    }

    @Test
    fun aFailedBiometricPromptIsShownAndClearedWithTheOtherMessages() {
        val viewModel = viewModel()

        viewModel.authenticationFailed("Too many attempts.")
        assertEquals("Too many attempts.", viewModel.uiState.value.error)

        viewModel.clearMessages()
        assertNull(viewModel.uiState.value.error)
        assertNull(viewModel.uiState.value.detail)
    }

    @Test
    fun theMonitorsFreezeStateIsShown() {
        val viewModel = viewModel()

        viewModel.updateFrozen(true)
        assertTrue(viewModel.uiState.value.isFrozen)
        viewModel.updateFrozen(false)
        assertFalse(viewModel.uiState.value.isFrozen)
    }

    // ---- The agent search ----

    @Test
    fun theAgentSearchKeepsWhatWasTypedUpToTheLongestTheBoxAccepts() {
        val viewModel = viewModel()
        val longest = "a".repeat(AgentSearch.MAX_TYPED)

        viewModel.setAgentQuery("build")
        assertEquals("build", viewModel.uiState.value.agentQuery)
        viewModel.setAgentQuery(longest)
        assertEquals(longest, viewModel.uiState.value.agentQuery)
        viewModel.setAgentQuery("")
        assertEquals("", viewModel.uiState.value.agentQuery)
    }

    @Test
    fun theAgentSearchRefusesTextLongerThanTheBoxAcceptsAndKeepsThePrevious() {
        val viewModel = viewModel()
        viewModel.setAgentQuery("build")

        viewModel.setAgentQuery("a".repeat(AgentSearch.MAX_TYPED + 1))

        assertEquals("build", viewModel.uiState.value.agentQuery)
    }

    // ---- Enrolling from the phone ----

    @Test
    fun theEnrollmentFormNamesWhatIsMissing() {
        val viewModel = viewModel()
        data class Case(val kind: EnrollmentKind, val name: String, val extra: String, val reason: String, val problem: String?)
        val lowercase = "Use lowercase words joined by hyphens, for example build-helper."
        val prefix = "Enter the name its workers start with, for example build-worker."
        val cases = listOf(
            Case(EnrollmentKind.AGENT, "", "", "why", "Enter a name."),
            Case(EnrollmentKind.DEVICE, "   ", "", "why", "Enter a name."),
            Case(EnrollmentKind.AGENT, "", "", "", "Enter a name."),
            Case(EnrollmentKind.AGENT, "Build Helper", "", "why", lowercase),
            Case(EnrollmentKind.AGENT, "build", "", "why", lowercase),
            Case(EnrollmentKind.AGENT, "build-", "", "why", lowercase),
            Case(EnrollmentKind.SERVICE_PRINCIPAL, "Fleet", "build-worker", "why", lowercase),
            Case(EnrollmentKind.AGENT, "build-helper", "", "", "Enter an audit reason."),
            Case(EnrollmentKind.AGENT, "  build-helper  ", "Builds things", "why", null),
            Case(EnrollmentKind.DEVICE, "Spare Pixel 9", "", "why", null),
            Case(EnrollmentKind.DEVICE, "Spare Pixel 9", "", " ", "Enter an audit reason."),
            Case(EnrollmentKind.SERVICE_PRINCIPAL, "build-fleet", "", "why", prefix),
            Case(EnrollmentKind.SERVICE_PRINCIPAL, "build-fleet", "Build Worker", "why", prefix),
            Case(EnrollmentKind.SERVICE_PRINCIPAL, "build-fleet", "build-worker", "why", null),
            Case(EnrollmentKind.SERVICE_PRINCIPAL, "build-fleet", " build ", "why", null),
            Case(EnrollmentKind.SERVICE_PRINCIPAL, "build-fleet", "build-worker", "", "Enter an audit reason."),
        )
        for (case in cases) {
            assertEquals(
                case.toString(),
                case.problem,
                viewModel.enrollmentProblem(EnrollmentRequest(case.kind, case.name, case.extra, case.reason)),
            )
        }
    }

    @Test
    fun anIncompleteEnrollmentIsShownAndNothingIsSent() = runTest(dispatcher) {
        val viewModel = viewModel()

        viewModel.createEnrollment(EnrollmentRequest(EnrollmentKind.AGENT, "build-helper", "", ""), cipher())
        runCurrent()

        assertEquals("Enter an audit reason.", viewModel.uiState.value.error)
        assertNull(writer.enrolled)
        assertFalse(viewModel.uiState.value.loading)
    }

    @Test
    fun anEnrollmentIsSentTrimmedWithTheUnlockedGrantAndItsResultHeld() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = viewModel()
        val unlocked = cipher()

        viewModel.createEnrollment(
            EnrollmentRequest(EnrollmentKind.SERVICE_PRINCIPAL, "  build-fleet ", " build-worker ", "  new fleet "),
            unlocked,
        )
        runCurrent()

        assertEquals(EnrollmentRequest(EnrollmentKind.SERVICE_PRINCIPAL, "build-fleet", "build-worker", "new fleet"), writer.enrolled)
        assertEquals("grant_made_up", writer.enrolledGrant)
        assertSame(unlocked, grantStore.decryptedWith)
        val state = viewModel.uiState.value
        assertFalse(state.loading)
        assertNull(state.error)
        assertEquals(EnrollmentOutcome("Enrolled build-fleet", "Shown once.", "made-up-secret"), state.enrollment)
    }

    @Test
    fun aNewEnrollmentForgetsTheLastOneAndItsSecretWhileItIsSent() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = viewModel()
        val request = EnrollmentRequest(EnrollmentKind.AGENT, "build-helper", "", "why")
        viewModel.createEnrollment(request, cipher())
        runCurrent()

        assertEquals("made-up-secret", viewModel.uiState.value.enrollment?.secret)
        writer.gate = CompletableDeferred()

        viewModel.createEnrollment(request, cipher())
        runCurrent()

        assertNull(viewModel.uiState.value.enrollment)
        assertTrue(viewModel.uiState.value.loading)
    }

    @Test
    fun clearingTheEnrollmentForgetsItsSecret() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        val viewModel = viewModel()
        viewModel.createEnrollment(EnrollmentRequest(EnrollmentKind.AGENT, "build-helper", "", "why"), cipher())
        runCurrent()

        viewModel.clearEnrollment()

        assertNull(viewModel.uiState.value.enrollment)
    }

    @Test
    fun anEnrollmentRefusedWith401ForgetsTheGrant() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        writer.enrollmentFailure = ApiException("write grant is not valid for this device", 401)
        val viewModel = viewModel()

        viewModel.createEnrollment(EnrollmentRequest(EnrollmentKind.AGENT, "build-helper", "", "why"), cipher())
        runCurrent()

        val state = viewModel.uiState.value
        assertFalse(grantStore.hasGrant())
        assertFalse(state.grantConfigured)
        assertEquals("write grant is not valid for this device", state.error)
        assertNull(state.enrollment)
        assertFalse(state.loading)
    }

    @Test
    fun anOlderBusThatCannotEnrollFromADeviceIsNamedAsSuch() = runTest(dispatcher) {
        val olderBus = listOf<Throwable?>(
            ApiException("Not Found", 404),
            ApiException("Method Not Allowed", 405),
            null, // the write service's default: enrollment is not available
        )
        for (failure in olderBus) {
            grantStore.save("dev_phone", "grant_made_up")
            writer.enrollmentFailure = failure
            writer.enrollmentSupported = failure != null
            val viewModel = viewModel()

            viewModel.createEnrollment(EnrollmentRequest(EnrollmentKind.DEVICE, "Spare Pixel", "", "why"), cipher())
            runCurrent()

            assertEquals(
                "This bus cannot enroll from a device yet. It needs StruggleBus 0.2.62 or later.",
                viewModel.uiState.value.error,
            )
            assertTrue("grant kept for $failure", grantStore.hasGrant())
            assertTrue(viewModel.uiState.value.grantConfigured)
            assertNull(viewModel.uiState.value.enrollment)
        }
    }

    @Test
    fun anyOtherEnrollmentFailureShowsTheBusAnswerAndKeepsTheGrant() = runTest(dispatcher) {
        val failures = listOf(
            ApiException("agent name is already enrolled", 409),
            ApiException("Request failed with HTTP 500.", 500),
            IOException("timeout"),
        )
        for (failure in failures) {
            grantStore.save("dev_phone", "grant_made_up")
            writer.enrollmentFailure = failure
            val viewModel = viewModel()

            viewModel.createEnrollment(EnrollmentRequest(EnrollmentKind.AGENT, "build-helper", "", "why"), cipher())
            runCurrent()

            assertEquals(failure.message, viewModel.uiState.value.error)
            assertTrue(grantStore.hasGrant())
            assertNull(viewModel.uiState.value.enrollment)
        }
    }

    @Test
    fun aCancelledEnrollmentIsNotReportedAsAFailure() = runTest(dispatcher) {
        grantStore.save("dev_phone", "grant_made_up")
        writer.enrollmentFailure = CancellationException("left the screen")
        val viewModel = viewModel()

        viewModel.createEnrollment(EnrollmentRequest(EnrollmentKind.AGENT, "build-helper", "", "why"), cipher())
        runCurrent()

        assertNull(viewModel.uiState.value.error)
        assertTrue(grantStore.hasGrant())
    }
}

/** The plain decisions split out of performConfirmedAction and createEnrollment. */
class AdminDecisionsTest {
    private fun result(action: OperatorAction, applied: Boolean) =
        OperatorActionResult(action, "target", "Target", applied, "detail")

    @Test
    fun onlyAnAppliedFreezeOrClearChangesTheFreezeState() {
        for (wasFrozen in listOf(false, true)) {
            assertTrue(AdminDecisions.frozenAfter(result(OperatorAction.ACTIVATE_FREEZE, true), wasFrozen))
            assertFalse(AdminDecisions.frozenAfter(result(OperatorAction.CLEAR_FREEZE, true), wasFrozen))
            for (action in OperatorAction.values()) {
                assertEquals("$action not applied", wasFrozen, AdminDecisions.frozenAfter(result(action, false), wasFrozen))
            }
            for (action in listOf(OperatorAction.BLOCK_AGENT, OperatorAction.REVOKE_DEVICE)) {
                assertEquals("$action applied", wasFrozen, AdminDecisions.frozenAfter(result(action, true), wasFrozen))
            }
        }
    }

    @Test
    fun onlyAnAppliedRevokeOfThisDeviceRevokesThisDevice() {
        for (action in OperatorAction.values()) {
            assertFalse("$action not applied", AdminDecisions.revokedThisDevice(result(action, false), "target"))
            assertEquals(
                "$action applied",
                action == OperatorAction.REVOKE_DEVICE,
                AdminDecisions.revokedThisDevice(result(action, true), "target"),
            )
        }
        val revoke = result(OperatorAction.REVOKE_DEVICE, true)
        assertFalse("another device", AdminDecisions.revokedThisDevice(revoke, "other"))
        assertFalse("no device id held", AdminDecisions.revokedThisDevice(revoke, null))
    }

    @Test
    fun anActionFailureEndsTheGrantOnlyOnA401AndShowsTheBusAnswer() {
        assertEquals(OperatorFailure(true, "credential is not valid"), AdminDecisions.actionFailure(ApiException("credential is not valid", 401)))
        assertEquals(OperatorFailure(false, "agent access is frozen"), AdminDecisions.actionFailure(ApiException("agent access is frozen", 503)))
        assertEquals(OperatorFailure(false, "Not Found"), AdminDecisions.actionFailure(ApiException("Not Found", 404)))
        assertEquals(OperatorFailure(false, "timeout"), AdminDecisions.actionFailure(IOException("timeout")))
        assertEquals(
            OperatorFailure(false, "Unable to complete the operator request."),
            AdminDecisions.actionFailure(UnsupportedOperationException()),
        )
    }

    @Test
    fun anEnrollmentFailureNamesAnOlderBusAndEndsTheGrantOnlyOnA401() {
        val older = AdminDecisions.ENROLLMENT_UNSUPPORTED
        assertEquals(OperatorFailure(true, "write grant is not valid for this device"), AdminDecisions.enrollmentFailure(ApiException("write grant is not valid for this device", 401)))
        assertEquals(OperatorFailure(false, older), AdminDecisions.enrollmentFailure(ApiException("Not Found", 404)))
        assertEquals(OperatorFailure(false, older), AdminDecisions.enrollmentFailure(ApiException("Method Not Allowed", 405)))
        assertEquals(OperatorFailure(false, older), AdminDecisions.enrollmentFailure(UnsupportedOperationException("Enrollment is not available.")))
        assertEquals(OperatorFailure(false, "conflict"), AdminDecisions.enrollmentFailure(ApiException("conflict", 409)))
        assertEquals(OperatorFailure(false, "boom"), AdminDecisions.enrollmentFailure(ApiException("boom", 500)))
        assertEquals(OperatorFailure(false, "timeout"), AdminDecisions.enrollmentFailure(IOException("timeout")))
        assertEquals(OperatorFailure(false, AdminDecisions.GENERIC_FAILURE), AdminDecisions.enrollmentFailure(IOException(" ")))
    }
}

private fun cipher(): Cipher = Cipher.getInstance("AES/GCM/NoPadding")

private fun agent(name: String) = BusAgent(
    id = "agent_$name",
    name = name,
    description = "",
    host = "devbox",
    state = "enabled",
    presence = "online",
    lastSeenAt = "2026-11-30T00:00:00Z",
)

private class FakeGrantStore : OperatorGrantStore {
    var id: String? = null
    var secret: String? = null
    var decryptFailure: Throwable? = null
    var decryptedWith: Cipher? = null
    val cipher: Cipher = cipher()

    override fun hasGrant() = id != null && secret != null
    override fun deviceId() = id
    override fun save(deviceId: String, grantSecret: String) {
        id = deviceId
        secret = grantSecret
    }
    override fun createDecryptionCipher(): Cipher = cipher
    override fun decrypt(cipher: Cipher): String {
        decryptFailure?.let { throw it }
        decryptedWith = cipher
        return requireNotNull(secret)
    }
    override fun chatSecret(): String? = secret
    override fun clear() {
        id = null
        secret = null
    }
}

private class FakeWriteService : MobileWriteService {
    var password: String? = null
    var grantFailure: Throwable? = null
    var requestedAction: OperatorAction? = null
    var requestedTarget: String? = null
    var confirmationFailure: Throwable? = null
    var performed: ActionConfirmation? = null
    var performedGrant: String? = null
    var performedReason: String? = null
    var actionFailure: Throwable? = null
    var applied = true
    var enrolled: EnrollmentRequest? = null
    var enrolledGrant: String? = null
    var enrollmentFailure: Throwable? = null
    var enrollmentSupported = true
    /** While set and not complete, every call waits, so a test can look at the state while it is sent. */
    var gate: CompletableDeferred<Unit>? = null

    override suspend fun establishGrant(
        session: StoredMobileSession,
        requestId: String,
        operatorPassword: String,
        reason: String,
    ): WriteGrantResult {
        gate?.await()
        password = operatorPassword
        grantFailure?.let { throw it }
        return WriteGrantResult("dev_new", "grant_new")
    }

    override suspend fun requestConfirmation(
        session: StoredMobileSession,
        requestId: String,
        action: OperatorAction,
        targetId: String,
    ): ActionConfirmation {
        gate?.await()
        requestedAction = action
        requestedTarget = targetId
        confirmationFailure?.let { throw it }
        return ActionConfirmation(
            id = "confirmation_${action.wireName}",
            action = action,
            targetKind = "agent",
            targetId = targetId,
            targetLabel = "Target $targetId",
            expiresAt = "2026-11-30T01:00:00Z",
            effect = "${action.wireName} $targetId",
        )
    }

    override suspend fun performAction(
        session: StoredMobileSession,
        requestId: String,
        confirmation: ActionConfirmation,
        grantSecret: String,
        reason: String,
    ): OperatorActionResult {
        gate?.await()
        actionFailure?.let { throw it }
        performed = confirmation
        performedGrant = grantSecret
        performedReason = reason
        val word = if (applied) "applied" else "not applied"
        return OperatorActionResult(
            action = confirmation.action,
            targetId = confirmation.targetId,
            targetLabel = confirmation.targetLabel,
            applied = applied,
            detail = "${confirmation.action.wireName} $word",
        )
    }

    override suspend fun createEnrollment(
        session: StoredMobileSession,
        requestId: String,
        request: EnrollmentRequest,
        grantSecret: String,
    ): EnrollmentOutcome {
        gate?.await()
        if (!enrollmentSupported) return super.createEnrollment(session, requestId, request, grantSecret)
        enrollmentFailure?.let { throw it }
        enrolled = request
        enrolledGrant = grantSecret
        return EnrollmentOutcome("Enrolled ${request.name}", "Shown once.", "made-up-secret")
    }

    override suspend fun postHumanMessage(
        session: StoredMobileSession,
        requestId: String,
        body: String,
        kind: HumanMessageKind,
        replyTo: Long?,
        grantSecret: String,
    ): BusMessage = error("unused")
}

private class FakeMonitorService : MobileService {
    var status = BusStatus.READY
    var agents: List<BusAgent> = emptyList()
    var failure: Throwable? = null
    var statusCalls = 0
    /** While set and not complete, a status call waits, so a test can look at the state before a refresh lands. */
    var gate: CompletableDeferred<Unit>? = null

    override suspend fun redeem(payload: EnrollmentPayload, requestId: String) = error("unused")
    override suspend fun status(session: StoredMobileSession): BusStatus {
        statusCalls++
        gate?.await()
        failure?.let { throw it }
        return status
    }
    override suspend fun snapshot(session: StoredMobileSession): SnapshotResult = error("unused")
    override suspend fun channels(session: StoredMobileSession): List<BusChannel> = emptyList()
    override suspend fun agents(session: StoredMobileSession): List<BusAgent> = agents
    override suspend fun stream(
        session: StoredMobileSession,
        cursor: Long,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd = error("unused")
}

private class FakeProfileStore : ProfileStore {
    private val session = StoredMobileSession(
        endpoint = "https://bus.example.invalid",
        credential = "made-up-credential",
        caDer = byteArrayOf(1),
        lastAcceptedSequence = 0,
    )
    override fun isEnrolled() = true
    override fun deviceInstanceId() = "instance"
    override fun enrollmentRequestId() = "enrollment"
    override fun updateBusIps(busIps: List<String>) = Unit
    override fun saveEnrollment(endpoint: String, credential: String, caDer: ByteArray, busIps: List<String>) = Unit
    override fun loadSession() = session
    override fun updateLastAcceptedSequence(sequence: Long) = Unit
    override fun flushLastAcceptedSequence() = Unit
    override fun clear() = Unit
}
