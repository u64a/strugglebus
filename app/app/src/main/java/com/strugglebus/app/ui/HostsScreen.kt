package com.strugglebus.app.ui

import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.strugglebus.app.ui.theme.RetroAmber
import com.strugglebus.app.ui.theme.RetroCream
import com.strugglebus.app.ui.theme.RetroGreen
import com.strugglebus.app.ui.theme.RetroRed
import com.strugglebus.app.ui.theme.RetroTeal
import com.strugglebus.app.ui.theme.RetroTealMuted

/**
 * The Hosts tab: what each worker host last reported. Read-only; nothing here changes a host.
 * Every text a host sent is shown as plain [Text], never as markup or a link.
 */
@Composable
fun HostsScreen(viewModel: HostsViewModel, modifier: Modifier = Modifier) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    // Refresh while the tab is on screen and the app is in the foreground, and only then.
    LifecycleStartEffect(viewModel) {
        viewModel.startRefreshing()
        onStopOrDispose { viewModel.stopRefreshing() }
    }
    LazyColumn(
        modifier = modifier.fillMaxSize(),
        contentPadding = PaddingValues(vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(
                    text = when {
                        state.cards != null -> state.summary
                        state.error != null -> ""
                        else -> "Asking the bus about worker hosts…"
                    },
                    modifier = Modifier.weight(1f),
                    style = MaterialTheme.typography.bodyMedium,
                    color = RetroTealMuted,
                )
                if (state.loading) {
                    CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                }
                TextButton(onClick = viewModel::refreshNow, enabled = !state.loading) {
                    Text("REFRESH", style = MaterialTheme.typography.labelMedium, color = RetroTeal)
                }
            }
        }
        state.error?.let { error ->
            item {
                Text(
                    text = error,
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp)
                        .border(1.dp, RetroRed, MaterialTheme.shapes.medium)
                        .padding(horizontal = 12.dp, vertical = 10.dp),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurface,
                )
            }
        }
        items(state.cards.orEmpty(), key = HostCard::agentId) { card ->
            HostCardView(card)
        }
    }
}

@Composable
private fun HostCardView(card: HostCard) {
    val tone = toneColor(card.tone)
    Surface(
        color = MaterialTheme.colorScheme.surface,
        shape = MaterialTheme.shapes.medium,
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp)
            .border(1.dp, if (card.tone == HostTone.OK) MaterialTheme.colorScheme.outlineVariant else tone, MaterialTheme.shapes.medium),
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 13.dp, vertical = 11.dp),
            verticalArrangement = Arrangement.spacedBy(5.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(
                    card.name,
                    modifier = Modifier.weight(1f),
                    style = MaterialTheme.typography.titleMedium,
                    color = RetroCream,
                )
                Text(
                    card.badge,
                    modifier = Modifier
                        .border(1.dp, tone, MaterialTheme.shapes.extraSmall)
                        .padding(horizontal = 6.dp, vertical = 3.dp),
                    style = MaterialTheme.typography.labelMedium,
                    color = tone,
                )
            }
            card.alerts.forEach { alert ->
                Text(alert, style = MaterialTheme.typography.bodyMedium, color = RetroRed)
            }
            Line(card.seen, RetroTealMuted)
            Line(listOf(card.state, card.workers).filter { it.isNotEmpty() }.joinToString("  ·  "), RetroAmber)
            card.running.forEach { Line("▸ $it", MaterialTheme.colorScheme.onSurface) }
            Line(card.release, MaterialTheme.colorScheme.onSurface)
            Line(card.engines, MaterialTheme.colorScheme.onSurface)
            Line(card.machine, RetroTealMuted)
            Line(card.details, RetroTealMuted)
        }
    }
}

@Composable
private fun Line(text: String, color: Color) {
    if (text.isEmpty()) return
    Text(text, style = MaterialTheme.typography.bodySmall, color = color)
}

@Composable
private fun toneColor(tone: HostTone): Color = when (tone) {
    HostTone.OK -> RetroGreen
    HostTone.WARN -> RetroAmber
    HostTone.OFF -> RetroRed
}
