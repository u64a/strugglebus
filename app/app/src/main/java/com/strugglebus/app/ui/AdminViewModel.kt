package com.strugglebus.app.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.strugglebus.app.activity.AdminRepository
import com.strugglebus.app.core.model.ActionConfirmation
import com.strugglebus.app.core.model.BusAgent
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.EnrollmentKind
import com.strugglebus.app.core.model.EnrollmentOutcome
import com.strugglebus.app.core.model.EnrollmentRequest
import com.strugglebus.app.core.model.OperatorAction
import com.strugglebus.app.core.model.OperatorActionResult
import com.strugglebus.app.core.network.ApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.crypto.Cipher

data class AdminUiState(
    val grantConfigured: Boolean = false,
    val deviceId: String? = null,
    val loading: Boolean = false,
    val isFrozen: Boolean = false,
    val agents: List<BusAgent> = emptyList(),
    /** What the operator typed to find an agent to block. Nothing is listed while it is empty. */
    val agentQuery: String = "",
    val confirmation: ActionConfirmation? = null,
    val detail: String? = null,
    val error: String? = null,
    /** The result of the last enrollment. Its secret is shown once and held only in memory. */
    val enrollment: EnrollmentOutcome? = null,
)

class AdminViewModel(
    private val repository: AdminRepository,
) : ViewModel() {
    private val _uiState = MutableStateFlow(
        AdminUiState(
            grantConfigured = repository.hasGrant(),
            deviceId = repository.currentDeviceId(),
        ),
    )
    val uiState: StateFlow<AdminUiState> = _uiState.asStateFlow()

    private val revocations = Channel<Unit>(Channel.UNLIMITED)

    /**
     * One item each time the bus applies a revoke of this device: the app must then remove its
     * enrollment. An event, not a state, so no later state can take it back; it waits in the
     * channel until it is collected, and is delivered once.
     */
    val deviceRevocations: Flow<Unit> = revocations.receiveAsFlow()

    fun refresh() {
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    loading = true,
                    error = null,
                    grantConfigured = repository.hasGrant(),
                    deviceId = repository.currentDeviceId(),
                )
            }
            runCatching { repository.status() to repository.agents() }
                .onSuccess { (status, agents) ->
                    _uiState.update {
                        it.copy(
                            loading = false,
                            isFrozen = status == BusStatus.FROZEN,
                            agents = agents,
                        )
                    }
                }
                .onFailure { failure ->
                    failure.rethrowCancellation()
                    _uiState.update { it.copy(loading = false, error = AdminDecisions.safeMessage(failure)) }
                }
        }
    }

    fun establishGrant(operatorPassword: String) {
        if (operatorPassword.isBlank()) return
        viewModelScope.launch {
            _uiState.update { it.copy(loading = true, error = null, detail = null) }
            runCatching { repository.establishGrant(operatorPassword) }
                .onSuccess {
                    _uiState.update {
                        it.copy(
                            loading = false,
                            grantConfigured = true,
                            deviceId = repository.currentDeviceId(),
                            detail = "Operator access is protected by this device's biometric or screen lock.",
                        )
                    }
                }
                .onFailure { failure ->
                    failure.rethrowCancellation()
                    _uiState.update { it.copy(loading = false, error = AdminDecisions.safeMessage(failure)) }
                }
        }
    }

    fun requestAction(action: OperatorAction, targetId: String) {
        viewModelScope.launch {
            _uiState.update { it.copy(loading = true, error = null, detail = null) }
            runCatching { repository.requestConfirmation(action, targetId) }
                .onSuccess { confirmation ->
                    _uiState.update { it.copy(loading = false, confirmation = confirmation) }
                }
                .onFailure { failure ->
                    failure.rethrowCancellation()
                    _uiState.update { it.copy(loading = false, error = AdminDecisions.safeMessage(failure)) }
                }
        }
    }

    /** Sets the agent search text, refusing anything longer than the box accepts. */
    fun setAgentQuery(typed: String) {
        if (typed.length > AgentSearch.MAX_TYPED) return
        _uiState.update { it.copy(agentQuery = typed) }
    }

    fun createAuthenticationCipher(): Cipher = repository.createGrantDecryptionCipher()

    fun performConfirmedAction(authenticatedCipher: Cipher, reason: String) {
        val confirmation = _uiState.value.confirmation ?: return
        if (reason.isBlank()) {
            _uiState.update { it.copy(error = "Enter an audit reason before authorizing the action.") }
            return
        }
        viewModelScope.launch {
            _uiState.update { it.copy(loading = true, error = null) }
            runCatching {
                repository.performAction(confirmation, authenticatedCipher, reason.trim())
            }.onSuccess { result ->
                // After a revoke of this device its credential is dead: nothing more is asked of the bus.
                if (!showActionResult(result)) refresh()
            }.onFailure { failure ->
                failure.rethrowCancellation()
                showFailure(AdminDecisions.actionFailure(failure))
            }
        }
    }

    /**
     * Shows what the bus said it did. When the bus revoked this device, forgets the grant, reports
     * the revoke as an event and returns true.
     */
    private fun showActionResult(result: OperatorActionResult): Boolean {
        val revoked = AdminDecisions.revokedThisDevice(result, repository.currentDeviceId())
        if (revoked) repository.clearGrant()
        _uiState.update {
            it.copy(
                loading = false,
                grantConfigured = !revoked,
                confirmation = null,
                detail = result.detail,
                isFrozen = AdminDecisions.frozenAfter(result, it.isFrozen),
            )
        }
        if (revoked) revocations.trySend(Unit)
        return revoked
    }

    /** Shows a failed operator request, forgetting the grant first when the bus no longer accepts it. */
    private fun showFailure(failure: OperatorFailure) {
        if (failure.grantEnded) {
            repository.clearGrant()
            _uiState.update { it.copy(grantConfigured = false) }
        }
        _uiState.update { it.copy(loading = false, error = failure.message) }
    }

    /** Describes what is missing from an enrollment form, or null when it can be submitted. */
    fun enrollmentProblem(request: EnrollmentRequest): String? = when {
        request.name.isBlank() -> "Enter a name."
        request.kind != EnrollmentKind.DEVICE && !FeedLogic.isMentionable(request.name.trim()) ->
            "Use lowercase words joined by hyphens, for example build-helper."
        request.kind == EnrollmentKind.SERVICE_PRINCIPAL && !FeedLogic.isMentionable(request.extra.trim() + "-x") ->
            "Enter the name its workers start with, for example build-worker."
        request.reason.isBlank() -> "Enter an audit reason."
        else -> null
    }

    fun createEnrollment(request: EnrollmentRequest, authenticatedCipher: Cipher) {
        enrollmentProblem(request)?.let { problem ->
            _uiState.update { it.copy(error = problem) }
            return
        }
        val cleaned = request.copy(
            name = request.name.trim(),
            extra = request.extra.trim(),
            reason = request.reason.trim(),
        )
        viewModelScope.launch {
            _uiState.update { it.copy(loading = true, error = null, detail = null, enrollment = null) }
            runCatching { repository.createEnrollment(cleaned, authenticatedCipher) }
                .onSuccess { outcome ->
                    _uiState.update { it.copy(loading = false, enrollment = outcome) }
                }
                .onFailure { failure ->
                    failure.rethrowCancellation()
                    showFailure(AdminDecisions.enrollmentFailure(failure))
                }
        }
    }

    /** Forgets the displayed enrollment secret. */
    fun clearEnrollment() {
        _uiState.update { it.copy(enrollment = null) }
    }

    fun cancelConfirmation() {
        _uiState.update { it.copy(confirmation = null, error = null) }
    }

    fun authenticationFailed(message: String) {
        _uiState.update { it.copy(error = message) }
    }

    fun updateFrozen(isFrozen: Boolean) {
        _uiState.update { it.copy(isFrozen = isFrozen) }
    }

    fun clearMessages() {
        _uiState.update { it.copy(detail = null, error = null) }
    }

    private fun Throwable.rethrowCancellation() {
        if (this is CancellationException) throw this
    }
}

/** What a failed operator request means: the message to show, and whether the grant has ended. */
internal data class OperatorFailure(val grantEnded: Boolean, val message: String)

/** The Admin tab's decisions about what the bus answered. Pure, no Android types. */
internal object AdminDecisions {
    const val GENERIC_FAILURE = "Unable to complete the operator request."
    const val ENROLLMENT_UNSUPPORTED =
        "This bus cannot enroll from a device yet. It needs StruggleBus 0.2.62 or later."

    /** Whether the bus is frozen after [result], given whether it was before. Only an applied freeze or clear changes it. */
    fun frozenAfter(result: OperatorActionResult, wasFrozen: Boolean): Boolean = when {
        !result.applied -> wasFrozen
        result.action == OperatorAction.ACTIVATE_FREEZE -> true
        result.action == OperatorAction.CLEAR_FREEZE -> false
        else -> wasFrozen
    }

    /** True only when the bus says it applied a revoke of this device, the one named [thisDeviceId]. */
    fun revokedThisDevice(result: OperatorActionResult, thisDeviceId: String?): Boolean =
        result.applied && result.action == OperatorAction.REVOKE_DEVICE &&
            thisDeviceId != null && result.targetId == thisDeviceId

    /** A failed freeze, clear, block or revoke: a 401 means the credential or the grant has ended. */
    fun actionFailure(failure: Throwable): OperatorFailure =
        OperatorFailure(grantEnded = statusOf(failure) == 401, message = safeMessage(failure))

    /** A failed enrollment: as [actionFailure], except that a bus too old to enroll from a device says so. */
    fun enrollmentFailure(failure: Throwable): OperatorFailure {
        val status = statusOf(failure)
        val tooOld = failure is UnsupportedOperationException || status == 404 || status == 405
        return OperatorFailure(
            grantEnded = status == 401,
            message = if (tooOld) ENROLLMENT_UNSUPPORTED else safeMessage(failure),
        )
    }

    fun safeMessage(failure: Throwable): String =
        failure.message?.takeIf(String::isNotBlank) ?: GENERIC_FAILURE

    private fun statusOf(failure: Throwable): Int? = (failure as? ApiException)?.statusCode
}
