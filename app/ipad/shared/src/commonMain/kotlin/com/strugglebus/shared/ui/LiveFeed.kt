package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusAgent
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.BusStatus
import com.strugglebus.shared.network.ReconnectDecision
import com.strugglebus.shared.network.TerminalState
import com.strugglebus.shared.network.endsCredential
import com.strugglebus.shared.ui.port.ConnectionState
import com.strugglebus.shared.ui.port.CredentialEndedException
import com.strugglebus.shared.ui.port.MonitorLogic
import com.strugglebus.shared.ui.port.MonitorRetryState
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

data class LiveFeedState(
    val connection: ConnectionState = ConnectionState.LOADING_SNAPSHOT,
    val isFrozen: Boolean = false,
    /** Newest first, at most [LiveFeed.MAX_MESSAGES]. */
    val messages: List<BusMessage> = emptyList(),
    val agents: List<BusAgent> = emptyList(),
    val detail: String? = null,
)

/**
 * The one live view of the bus that Humans, Activity and Status share: the snapshot, then the SSE
 * stream from its sequence, reconnecting as [ReconnectPolicy][com.strugglebus.shared.network.ReconnectPolicy]
 * decides, with the bus's freeze state polled beside it. A port of the Android app's
 * BusMonitorViewModel, without enrolment (the app shell owns that).
 *
 * [onCredentialEnded] is called once when the bus ends this device's credential, so the app can
 * forget it and show Enrol.
 */
class LiveFeed(
    private val session: BusSession,
    private val scope: CoroutineScope,
    private val onCredentialEnded: (String) -> Unit,
) {
    private val _state = MutableStateFlow(LiveFeedState())
    val state: StateFlow<LiveFeedState> = _state.asStateFlow()
    private var job: Job? = null
    private var cursor = -1L

    /** Starts (or restarts) monitoring. Called when the app comes to the foreground. */
    fun start() {
        if (job?.isActive == true) return
        job = scope.launch { runSafely() }
    }

    /** Stops monitoring while the app is in the background. */
    fun stop() {
        job?.cancel()
        job = null
        _state.update {
            it.copy(connection = ConnectionState.STOPPED, detail = "Monitoring paused while the app is in the background.")
        }
    }

    /** Tries again after the stream stopped for good. */
    fun recover() {
        job?.cancel()
        cursor = -1L
        job = scope.launch { runSafely() }
    }

    /** Shows an accepted post at once; the stream's copy of it is de-duplicated by sequence. */
    fun accept(message: BusMessage) {
        _state.update { it.copy(messages = merge(it.messages, message)) }
    }

    private suspend fun runSafely() {
        try {
            run()
        } catch (failure: CancellationException) {
            throw failure
        } catch (failure: Throwable) {
            if (failure is CredentialEndedException) {
                onCredentialEnded(CREDENTIAL_ENDED)
                return
            }
            _state.update { it.copy(connection = ConnectionState.STOPPED, detail = failure.message ?: "The bus could not be reached.") }
        }
    }

    private suspend fun run() = coroutineScope {
        if (cursor < 0) loadSnapshot() else _state.update { it.copy(connection = ConnectionState.CONNECTING, detail = null) }
        val polling = launch { pollStatus() }
        try {
            streamUntilStopped()
        } finally {
            polling.cancel()
        }
    }

    private suspend fun loadSnapshot() {
        _state.update { it.copy(connection = ConnectionState.LOADING_SNAPSHOT, detail = null) }
        val status = session.status()
        val snapshot = session.snapshot()
        cursor = snapshot.latestSequence
        _state.update {
            it.copy(
                connection = ConnectionState.CONNECTING,
                isFrozen = status == BusStatus.FROZEN,
                messages = snapshot.messages.sortedByDescending(BusMessage::sequence).take(MAX_MESSAGES),
                agents = snapshot.agents,
                detail = null,
            )
        }
    }

    private suspend fun pollStatus() = coroutineScope {
        while (isActive) {
            delay(STATUS_REFRESH_MILLIS)
            try {
                val status = session.status()
                _state.update { it.copy(isFrozen = status == BusStatus.FROZEN) }
            } catch (failure: CancellationException) {
                throw failure
            } catch (_: Throwable) {
                // Keep the last known freeze state through a passing failure.
            }
        }
    }

    private suspend fun streamUntilStopped() = coroutineScope {
        val retry = MonitorRetryState()
        while (isActive) {
            val end = session.stream(
                cursor = cursor,
                onOpen = { _state.update { it.copy(connection = ConnectionState.CONNECTED, detail = null) } },
                onMessage = { message ->
                    retry.onMessage()
                    cursor = maxOf(cursor, message.sequence)
                    _state.update { it.copy(messages = merge(it.messages, message)) }
                },
            )
            if (end.endsCredential()) {
                onCredentialEnded(CREDENTIAL_ENDED)
                return@coroutineScope
            }
            when (val decision = retry.decide(end)) {
                is ReconnectDecision.Retry -> {
                    _state.update {
                        it.copy(
                            connection = ConnectionState.RECONNECTING,
                            detail = if (decision.quiet) null else "Connection interrupted; retrying.",
                        )
                    }
                    delay(decision.delayMillis)
                }
                is ReconnectDecision.Stop -> {
                    // A freeze is not an ending: monitoring stays open and tries again until it clears.
                    if (decision.state == TerminalState.FROZEN) {
                        _state.update { it.copy(connection = ConnectionState.FROZEN, isFrozen = true, detail = decision.detail) }
                        delay(FROZEN_POLL_MILLIS)
                    } else {
                        _state.update {
                            it.copy(
                                connection = if (decision.state == TerminalState.REVOKED) ConnectionState.REVOKED else ConnectionState.STOPPED,
                                detail = decision.detail,
                            )
                        }
                        return@coroutineScope
                    }
                }
            }
        }
    }

    private fun merge(current: List<BusMessage>, incoming: BusMessage) =
        MonitorLogic.mergeMessages(current = current, incoming = incoming, limit = MAX_MESSAGES)

    companion object {
        const val MAX_MESSAGES = 200
        const val STATUS_REFRESH_MILLIS = 5_000L
        const val FROZEN_POLL_MILLIS = 5_000L
        const val CREDENTIAL_ENDED = "This iPad's access to the bus has ended. Enrol it again to carry on."
    }
}
