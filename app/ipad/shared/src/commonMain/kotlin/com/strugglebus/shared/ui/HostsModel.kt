package com.strugglebus.shared.ui

import com.strugglebus.shared.ui.port.ApiException
import com.strugglebus.shared.ui.port.CredentialEndedException
import com.strugglebus.shared.ui.port.HostCard
import com.strugglebus.shared.ui.port.HostsLogic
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

data class HostsUiState(
    val loading: Boolean = true,
    val cards: List<HostCard> = emptyList(),
    val summary: String = "",
    /** Instead of the cards: [HostsLogic.UNSUPPORTED], [HostsLogic.NONE], or why the read failed. */
    val message: String? = null,
    val selected: String? = null,
) {
    /** The host shown in the detail pane: the one picked, else the first. */
    val selectedCard: HostCard? get() = cards.firstOrNull { it.agentId == selected } ?: cards.firstOrNull()
}

/** Hosts: each worker host's state, workers, engines and release, read again every 30 s. */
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
        _state.update { it.copy(selected = agentId) }
    }

    private suspend fun load() {
        _state.update { it.copy(loading = true) }
        try {
            val status = session.hostsStatus()
            val cards = HostsLogic.cards(status, zone())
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
        } catch (failure: ApiException) {
            val words = if (failure.statusCode == 404) HostsLogic.UNSUPPORTED else failure.message
            _state.update { it.copy(loading = false, cards = emptyList(), summary = "", message = words) }
        } catch (failure: Throwable) {
            // Keep the last cards through a passing failure, and say why they are not new.
            _state.update { it.copy(loading = false, message = failure.message ?: "The bus could not be reached.") }
        }
    }
}
