package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.ui.HostsModel
import com.strugglebus.shared.ui.port.HostCard
import com.strugglebus.shared.ui.port.HostTone
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.toColor

private fun HostTone.tone(): Tone = when (this) {
    HostTone.OK -> Tone.OK
    HostTone.WARN -> Tone.WARN
    HostTone.OFF -> Tone.BAD
}

/** Hosts: the worker hosts beside the one picked: its state, workers, engines and release. */
@Composable
fun HostsScreen(model: HostsModel) {
    val state by model.state.collectAsState()
    var showingDetail by remember { mutableStateOf(false) }
    ListDetail(
        showingDetail = showingDetail,
        onBack = { showingDetail = false },
        list = {
            val colors = LocalAppColors.current
            LazyColumn(Modifier.fillMaxSize()) {
                item {
                    ScreenTitle("Hosts") {
                        TextButton(onClick = model::refresh, enabled = !state.loading) { Text(if (state.loading) "Reading…" else "Refresh") }
                    }
                    if (state.summary.isNotEmpty()) Note(state.summary)
                    state.message?.let { Note(it) }
                }
                items(state.cards, key = { it.agentId }) { card ->
                    ListRow(selected = state.selectedCard?.agentId == card.agentId, onClick = {
                        model.select(card.agentId)
                        showingDetail = true
                    }) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                card.name,
                                style = MaterialTheme.typography.titleSmall,
                                color = colors.text.toColor(),
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.weight(1f),
                            )
                            StatusPill(card.badge, card.tone.tone())
                        }
                        Text(card.seen, style = MaterialTheme.typography.bodySmall, color = colors.muted.toColor())
                        if (card.workers.isNotEmpty()) {
                            Text(card.workers, style = MaterialTheme.typography.bodySmall, color = colors.text.toColor())
                        }
                    }
                }
            }
        },
        detail = {
            val card = state.selectedCard
            if (card == null) Note(state.message ?: "Pick a host to see it here.") else HostDetail(card)
        },
    )
}

@Composable
private fun HostDetail(card: HostCard) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        ScreenTitle(card.name) { StatusPill(card.badge, card.tone.tone()) }
        Note(card.seen)
        card.alerts.forEach { Note(it, bad = true) }
        if (card.state.isNotEmpty()) InfoRow("State", card.state)
        if (card.workers.isNotEmpty()) InfoRow("Workers", card.workers)
        if (card.running.isNotEmpty()) {
            SectionLabel("Running")
            card.running.forEach { InfoRow("", it) }
        }
        if (card.release.isNotEmpty()) InfoRow("Release", card.release)
        if (card.engines.isNotEmpty()) InfoRow("Engines", card.engines)
        if (card.machine.isNotEmpty()) InfoRow("Machine", card.machine)
        if (card.details.isNotEmpty()) Note(card.details, modifier = Modifier.padding(top = 4.dp))
    }
}
