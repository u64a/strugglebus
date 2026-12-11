package com.strugglebus.shared.ui

import com.strugglebus.shared.ui.port.ApiException
import com.strugglebus.shared.ui.port.ConnectionState
import com.strugglebus.shared.ui.port.CredentialEndedException
import com.strugglebus.shared.ui.port.connectionDescription
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone
import kotlin.time.Clock

/** What `GET /api/mobile/admin/bus-status` last gave: the rows, the reason it gave none, or nothing yet. */
data class BusStatusRead(
    val loading: Boolean = false,
    val view: BusStatusView? = null,
    /** Instead of the rows: [BusStatusLogic.TOO_OLD], or the reason the read failed. */
    val unavailable: String? = null,
    val readAt: String? = null,
)

data class StatusUiState(
    val read: BusStatusRead = BusStatusRead(loading = true),
    val connection: ConnectionState = ConnectionState.LOADING_SNAPSHOT,
    val connectionText: String = connectionDescription(ConnectionState.LOADING_SNAPSHOT),
    /** `GET /api/mobile/status`: "Available" or "Frozen". */
    val busAccess: String = AVAILABLE,
    val detail: String? = null,
) {
    companion object {
        const val AVAILABLE = "Available"
        const val FROZEN = "Frozen: agents can't post until the operator unfreezes the bus."
    }
}

/** Status: the bus's version and health as the Windows App shows them, and the connection's state. */
class StatusModel(
    private val session: BusSession,
    feed: LiveFeed,
    private val scope: CoroutineScope,
    private val clock: Clock,
    private val zone: () -> TimeZone,
    private val onCredentialEnded: (String) -> Unit,
) {
    private val read = MutableStateFlow(BusStatusRead(loading = true))
    private var reading: Job? = null

    val state: StateFlow<StatusUiState> = combine(read, feed.state) { read, live ->
        StatusUiState(
            read = read,
            connection = live.connection,
            connectionText = connectionDescription(live.connection),
            busAccess = if (live.isFrozen) StatusUiState.FROZEN else StatusUiState.AVAILABLE,
            detail = live.detail,
        )
    }.stateIn(scope, SharingStarted.Eagerly, StatusUiState())

    fun refresh() {
        if (reading?.isActive == true) return
        read.update { it.copy(loading = true) }
        reading = scope.launch {
            val next = try {
                val report = session.busStatus()
                val now = clock.now()
                BusStatusRead(view = BusStatusLogic.view(report, now, zone()), readAt = BusStatusLogic.readAt(now, zone()))
            } catch (failure: CancellationException) {
                throw failure
            } catch (failure: CredentialEndedException) {
                onCredentialEnded(LiveFeed.CREDENTIAL_ENDED)
                return@launch
            } catch (failure: ApiException) {
                BusStatusRead(unavailable = if (failure.statusCode == 404) BusStatusLogic.TOO_OLD else failure.message)
            } catch (failure: Throwable) {
                BusStatusRead(unavailable = failure.message ?: "The bus could not be reached.")
            }
            read.value = next
        }
    }
}
