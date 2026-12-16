package com.strugglebus.shared.ui

import com.strugglebus.shared.CredentialStore
import com.strugglebus.shared.StoredSession
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.enrollment.EnrollmentPayloadParser
import com.strugglebus.shared.network.EnrollmentStrandedException
import com.strugglebus.shared.GrantStore
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the operator checks before enrolling: never the token, which stays out of the UI state. */
data class EnrolPreview(val deviceLabel: String, val endpoint: String, val caFingerprint: String)

data class EnrolUiState(
    val pasted: String = "",
    /** Bumped when the model sets [pasted] itself (cleared), so the payload box takes it. */
    val pastedVersion: Int = 0,
    val scanning: Boolean = false,
    val preview: EnrolPreview? = null,
    val busy: Boolean = false,
    val error: String? = null,
)

/** Enrol: scan or paste the payload, check it, then redeem it and keep the session in the Keychain. */
class EnrolModel(
    private val gateway: BusGateway,
    private val credentials: CredentialStore,
    private val grants: GrantStore,
    private val scope: CoroutineScope,
    private val parser: EnrollmentPayloadParser,
    private val onEnrolled: (StoredSession) -> Unit,
) {
    private val _state = MutableStateFlow(EnrolUiState())
    val state: StateFlow<EnrolUiState> = _state.asStateFlow()
    private var payload: EnrollmentPayload? = null

    fun updatePasted(text: String) {
        _state.update { it.copy(pasted = text, error = null) }
    }

    fun reviewPasted() = review(_state.value.pasted)

    fun startScan() {
        _state.update { it.copy(scanning = true, error = null) }
    }

    fun stopScan() {
        _state.update { it.copy(scanning = false) }
    }

    fun scanned(raw: String) {
        _state.update { it.copy(scanning = false) }
        review(raw)
    }

    fun scanFailed(detail: String) {
        _state.update { it.copy(scanning = false, error = detail) }
    }

    /** Back from the preview to scanning or pasting. */
    fun discardPreview() {
        payload = null
        _state.update { it.copy(preview = null, error = null) }
    }

    fun reset() {
        payload = null
        _state.update { EnrolUiState(pastedVersion = it.pastedVersion + 1) }
    }

    fun enrol() {
        val chosen = payload ?: return
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, error = null) }
        scope.launch {
            try {
                val session = gateway.enrol(chosen)
                credentials.save(session)
                // A grant belongs to the device it was made for; a new enrolment starts without one.
                grants.clear()
                reset()
                onEnrolled(session)
            } catch (failure: CancellationException) {
                throw failure
            } catch (failure: EnrollmentStrandedException) {
                // Redemption is single-use: this payload can't be tried again.
                payload = null
                _state.update { it.copy(busy = false, preview = null, pasted = "", pastedVersion = it.pastedVersion + 1, error = failure.message) }
            } catch (failure: Throwable) {
                _state.update { it.copy(busy = false, error = failure.message ?: "Enrollment failed.") }
            }
        }
    }

    private fun review(raw: String) {
        val parsed = try {
            parser.parse(raw.trim())
        } catch (failure: CancellationException) {
            throw failure
        } catch (failure: Throwable) {
            payload = null
            _state.update { it.copy(preview = null, error = failure.message ?: "The enrollment payload is not valid.") }
            return
        }
        payload = parsed
        _state.update {
            it.copy(
                preview = EnrolPreview(parsed.deviceLabel, parsed.endpoint, fingerprint(parsed.caSha256)),
                error = null,
            )
        }
    }

    companion object {
        /** The CA's SHA-256, as its first and last 8 hex characters. */
        fun fingerprint(sha256Hex: String): String {
            val hex = sha256Hex.filter { it.isLetterOrDigit() }.lowercase()
            return if (hex.length <= 16) hex else "${hex.take(8)}…${hex.takeLast(8)}"
        }
    }
}
