package com.strugglebus.app.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.strugglebus.app.core.model.HostsStatus
import com.strugglebus.app.core.network.ApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.time.ZoneId

data class HostsUiState(
    val loading: Boolean = false,
    /** Null until the first answer arrives. */
    val cards: List<HostCard>? = null,
    val summary: String = "",
    /** Set when the last refresh failed; the cards from before stay on screen. */
    val error: String? = null,
)

/**
 * The Hosts tab. It only reads: nothing here changes a host. It asks the bus when the tab is
 * shown and every half minute while it stays shown ([startRefreshing] / [stopRefreshing]),
 * and never in the background.
 */
class HostsViewModel(
    private val load: suspend () -> HostsStatus,
    private val zone: () -> ZoneId = { ZoneId.systemDefault() },
) : ViewModel() {
    private val _uiState = MutableStateFlow(HostsUiState())
    val uiState: StateFlow<HostsUiState> = _uiState.asStateFlow()
    private var refreshing: Job? = null

    /** Called when the tab comes into view: refreshes now, then every half minute. */
    fun startRefreshing() {
        if (refreshing?.isActive == true) return
        refreshing = viewModelScope.launch {
            while (isActive) {
                refresh()
                delay(HostsLogic.REFRESH_EVERY_MILLIS)
            }
        }
    }

    /** Called when the tab leaves view or the app goes to the background. */
    fun stopRefreshing() {
        refreshing?.cancel()
        refreshing = null
    }

    /** Ask the bus once, unless a request is already on its way. */
    fun refreshNow() {
        if (_uiState.value.loading) return
        viewModelScope.launch { refresh() }
    }

    private suspend fun refresh() {
        _uiState.update { it.copy(loading = true) }
        try {
            val cards = HostsLogic.cards(load(), zone())
            _uiState.value = HostsUiState(cards = cards, summary = HostsLogic.summary(cards))
        } catch (failure: CancellationException) {
            _uiState.update { it.copy(loading = false) }
            throw failure
        } catch (failure: Exception) {
            _uiState.update { it.copy(loading = false, error = failureText(failure)) }
        }
    }

    companion object {
        /** In words, for the page. A bus older than 0.2.74 has no such route and answers 404. */
        fun failureText(failure: Exception): String = when {
            failure is UnsupportedOperationException -> HostsLogic.UNSUPPORTED
            failure is ApiException && failure.statusCode == 404 -> HostsLogic.UNSUPPORTED
            failure is ApiException && failure.statusCode == 401 ->
                "The bus no longer accepts this phone's credential."
            failure is ApiException && failure.statusCode == 503 ->
                "The bus could not read worker host reports just now. It will try again."
            else -> "Could not reach the bus for worker host status. It will try again."
        }
    }
}
