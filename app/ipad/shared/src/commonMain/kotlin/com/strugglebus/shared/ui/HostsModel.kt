package com.strugglebus.shared.ui

import com.strugglebus.shared.model.HostSample
import com.strugglebus.shared.network.ApiException
import com.strugglebus.shared.network.CredentialEndedException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone
import kotlin.time.Instant

/** The picked host's last twelve hours, as read so far, with the bus's clock of the last read. */
data class HostHistoryState(
    val agentId: String,
    val samples: List<HostSample> = emptyList(),
    val now: Instant? = null,
    /** Why there is no chart, when the read failed. */
    val message: String? = null,
) {
    val chart: HostChart? get() = now?.let { HostChartLogic.chart(samples, it) }
}

data class HostsUiState(
    val loading: Boolean = true,
    val cards: List<HostCard> = emptyList(),
    val summary: String = "",
    /** Instead of the cards: [HostsLogic.UNSUPPORTED], [HostsLogic.NONE], or why the read failed. */
    val message: String? = null,
    val selected: String? = null,
    /** The list's order: needs a look first, as on Windows, unless another was picked. */
    val sort: HostSort = HostSort.ATTENTION,
    /** The history of the host shown, or null before it is read. */
    val history: HostHistoryState? = null,
) {
    /** The host shown in the detail pane: the one picked, else the first. */
    val selectedCard: HostCard? get() = cards.firstOrNull { it.agentId == selected } ?: cards.firstOrNull()

    /** The history, when it is the shown host's. */
    val selectedHistory: HostHistoryState? get() = history?.takeIf { it.agentId == selectedCard?.agentId }
}

/**
 * Hosts: each worker host's state, workers, engines and release, read again every half minute, as on Windows,
 * with the picked host's last twelve hours. Read-only.
 */
class HostsModel(
    private val session: BusSession,
    private val scope: CoroutineScope,
    private val zone: () -> TimeZone,
    private val onCredentialEnded: (String) -> Unit,
) {
    private val _state = MutableStateFlow(HostsUiState())
    val state: StateFlow<HostsUiState> = _state.asStateFlow()
    private var polling: Job? = null

    fun start() {
        if (polling?.isActive == true) return
        polling = scope.launch {
            while (isActive) {
                load()
                delay(HostsLogic.REFRESH_EVERY_MILLIS)
            }
        }
    }

    fun stop() {
        polling?.cancel()
        polling = null
    }

    fun refresh() {
        scope.launch { load() }
    }

    fun select(agentId: String) {
        val changed = _state.value.selectedCard?.agentId != agentId
        _state.update { it.copy(selected = agentId) }
        if (changed) scope.launch { loadHistory() }
    }

    fun sortBy(sort: HostSort) {
        _state.update { it.copy(sort = sort, cards = HostsLogic.sorted(it.cards, sort)) }
    }

    private suspend fun load() {
        _state.update { it.copy(loading = true) }
        try {
            val status = session.hostsStatus()
            val cards = HostsLogic.sorted(HostsLogic.cards(status, zone()), _state.value.sort)
            _state.update {
                it.copy(
                    loading = false,
                    cards = cards,
                    summary = HostsLogic.summary(cards),
                    message = if (cards.isEmpty()) HostsLogic.NONE else null,
                )
            }
        } catch (failure: CancellationException) {
            throw failure
        } catch (failure: CredentialEndedException) {
            onCredentialEnded(LiveFeed.CREDENTIAL_ENDED)
            return
        } catch (failure: ApiException) {
            val words = if (failure.statusCode == 404) HostsLogic.UNSUPPORTED else failure.message
            _state.update { it.copy(loading = false, cards = emptyList(), summary = "", message = words) }
            return
        } catch (failure: Throwable) {
            // Keep the last cards through a passing failure, and say why they are not new.
            _state.update { it.copy(loading = false, message = failure.message ?: "The bus could not be reached.") }
            return
        }
        loadHistory()
    }

    /** Reads the shown host's history: all twelve hours for a newly shown host, else only what came since the last sample. */
    private suspend fun loadHistory() {
        val agentId = _state.value.selectedCard?.agentId ?: return
        val kept = _state.value.history?.takeIf { it.agentId == agentId }
        val since = kept?.samples?.lastOrNull()?.at
        if (kept == null) _state.update { it.copy(history = HostHistoryState(agentId)) }
        try {
            val read = session.hostHistory(agentId, since)
            _state.update { current ->
                val base = current.history?.takeIf { it.agentId == agentId } ?: return@update current
                val samples = HostChartLogic.merge(if (since == null) emptyList() else base.samples, read.samples, read.now)
                current.copy(history = base.copy(samples = samples, now = read.now, message = null))
            }
        } catch (failure: CancellationException) {
            throw failure
        } catch (failure: CredentialEndedException) {
            onCredentialEnded(LiveFeed.CREDENTIAL_ENDED)
        } catch (failure: Throwable) {
            val words = if ((failure as? ApiException)?.statusCode == 404) HISTORY_UNSUPPORTED else HISTORY_FAILED
            _state.update { current ->
                val base = current.history?.takeIf { it.agentId == agentId } ?: return@update current
                current.copy(history = base.copy(message = words))
            }
        }
    }

    companion object {
        const val HISTORY_UNSUPPORTED = "This bus keeps no history for this host."
        const val HISTORY_FAILED = "The last twelve hours could not be read just now."
    }
}
