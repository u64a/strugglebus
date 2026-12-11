package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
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
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.ui.ActivityModel
import com.strugglebus.shared.ui.LiveFeed
import com.strugglebus.shared.ui.port.AgentPresence
import com.strugglebus.shared.ui.port.FeedLogic
import com.strugglebus.shared.ui.port.connectionDescription
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.toColor
import kotlinx.datetime.TimeZone

/** Activity: the feed across every channel, with the agents beside it to narrow it to one. */
@Composable
fun ActivityScreen(model: ActivityModel, feed: LiveFeed, zone: TimeZone) {
    val state by model.state.collectAsState()
    val live by feed.state.collectAsState()
    var showingFeed by remember { mutableStateOf(true) }
    val now = model.now()
    val bySequence = remember(live.messages) { live.messages.associateBy(BusMessage::sequence) }
    ListDetail(
        showingDetail = showingFeed,
        onBack = { showingFeed = false },
        list = {
            val colors = LocalAppColors.current
            LazyColumn(Modifier.fillMaxSize()) {
                item {
                    ScreenTitle("Agents")
                    OutlinedTextField(
                        value = state.agentText,
                        onValueChange = model::updateAgentSearch,
                        label = { Text("Find an agent") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
                    )
                    if (state.agents.text.isNotEmpty()) Note(state.agents.text)
                }
                items(state.agents.matches, key = { it.id }) { agent ->
                    val lastSeen = FeedLogic.lastSeen(agent)
                    val presence = FeedLogic.presence(lastSeen, now)
                    ListRow(selected = state.query.agent.equals(agent.name, ignoreCase = true), onClick = {
                        model.toggleAgent(agent.name)
                        showingFeed = true
                    }) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                agent.name,
                                style = MaterialTheme.typography.titleSmall,
                                color = colors.text.toColor(),
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.weight(1f),
                            )
                            StatusPill(
                                FeedLogic.presenceLabel(lastSeen, now),
                                when (presence) {
                                    AgentPresence.ACTIVE -> Tone.OK
                                    AgentPresence.IDLE -> Tone.WARN
                                    AgentPresence.OFFLINE -> Tone.QUIET
                                },
                            )
                        }
                        if (agent.host.isNotEmpty()) Text(agent.host, style = MaterialTheme.typography.bodySmall, color = colors.muted.toColor())
                    }
                }
            }
        },
        detail = {
            Column(Modifier.fillMaxSize()) {
                ScreenTitle("Activity") { StatusPill(connectionDescription(live.connection), connectionTone(live.connection)) }
                Row(Modifier.padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        value = state.queryText,
                        onValueChange = model::updateQuery,
                        label = { Text("Search: words, from:agent, in:channel") },
                        singleLine = true,
                        modifier = Modifier.weight(1f),
                    )
                    if (state.queryText.isNotEmpty()) TextButton(onClick = model::clearQuery) { Text("Clear") }
                }
                if (!state.query.isEmpty) Note("${state.messages.size} of ${state.totalMessages} messages")
                LazyColumn(Modifier.weight(1f)) {
                    if (state.messages.isEmpty()) item { Note(if (state.query.isEmpty) "No activity yet." else "Nothing matches.") }
                    items(state.messages, key = { it.sequence }) { message ->
                        MessageRow(
                            message,
                            now,
                            zone,
                            parent = message.replyTo?.let(bySequence::get),
                            highlight = state.query.text.takeIf(String::isNotEmpty),
                        )
                    }
                }
            }
        },
    )
}
