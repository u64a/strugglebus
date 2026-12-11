package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.ui.LiveFeed
import com.strugglebus.shared.ui.StatusModel
import com.strugglebus.shared.ui.StatusUiState
import com.strugglebus.shared.ui.port.ConnectionState

/** Status: the bus's version and health, as the Windows App's Admin, Bus status shows them. */
@Composable
fun StatusScreen(model: StatusModel, feed: LiveFeed) {
    val state by model.state.collectAsState()
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).widthIn(max = 900.dp)) {
        ScreenTitle("Status") {
            TextButton(onClick = model::refresh, enabled = !state.read.loading) {
                Text(if (state.read.loading) "Reading…" else "Refresh")
            }
        }
        SectionLabel("Connection")
        Row(Modifier.padding(horizontal = 20.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            StatusPill(state.connectionText, connectionTone(state.connection))
            if (state.connection == ConnectionState.STOPPED || state.connection == ConnectionState.REVOKED) {
                OutlinedButton(onClick = feed::recover, modifier = Modifier.padding(start = 12.dp)) { Text("Try again") }
            }
        }
        state.detail?.let { Note(it) }
        Row(Modifier.padding(horizontal = 20.dp, vertical = 6.dp)) {
            StatusPill(
                "Agent access: ${state.busAccess}",
                if (state.busAccess == StatusUiState.AVAILABLE) Tone.OK else Tone.BAD,
            )
        }

        val read = state.read
        val view = read.view
        SectionLabel("Bus")
        when {
            view != null -> {
                view.about.forEach { InfoRow(it.label, it.value) }
                SectionLabel("Updates")
                view.updates.forEach { InfoRow(it.label, it.value) }
                view.updatesUnavailable?.let { Note(it) }
                read.readAt?.let { Note(it) }
            }
            read.unavailable != null -> Note(read.unavailable, bad = read.unavailable != com.strugglebus.shared.ui.BusStatusLogic.TOO_OLD)
            else -> Note("Reading the bus's status…")
        }
    }
}
