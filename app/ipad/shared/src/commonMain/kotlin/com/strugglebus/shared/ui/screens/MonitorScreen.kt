package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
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
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.ui.AgentSearch
import com.strugglebus.shared.ui.MonitorModel
import com.strugglebus.shared.ui.LiveFeed
import com.strugglebus.shared.ui.FeedLogic
import com.strugglebus.shared.ui.connectionDescription
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.Metrics
import com.strugglebus.shared.ui.theme.toColor
import kotlinx.datetime.TimeZone

/** Monitor: the feed across every channel, with every agent beside it to narrow it to one. */
@Composable
fun MonitorScreen(model: MonitorModel, feed: LiveFeed, zone: TimeZone) {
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
                    ModelTextField(
                        text = state.agentText,
                        version = 0,
                        onChange = model::updateAgentSearch,
                        label = "Find an agent",
                        singleLine = true,
                        maxLength = AgentSearch.MAX_TYPED,
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp).testTag("agent-search"),
                    )
                }
                items(state.agents.matches, key = { it.id }) { agent ->
                    val lastSeen = FeedLogic.lastSeen(agent)
                    val presence = FeedLogic.presence(lastSeen, now)
                    val seen = FeedLogic.presenceLabel(lastSeen, now)
                    ListRow(
                        selected = state.query.agent.equals(agent.name, ignoreCase = true),
                        onClick = {
                            model.toggleAgent(agent.name)
                            showingFeed = true
                        },
                        accentBar = true,
                        padding = PaddingValues(
                            start = Metrics.agentRowPaddingStart,
                            end = Metrics.agentRowPaddingEnd,
                            top = Metrics.agentRowPaddingV,
                            bottom = Metrics.agentRowPaddingV,
                        ),
                    ) {
                        // The Windows App's agent row: presence dot, name, then host and when it was last seen.
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            PresenceDot(presence)
                            Spacer(Modifier.width(Metrics.presenceDotGap))
                            Column(Modifier.weight(1f)) {
                                Text(
                                    agent.name,
                                    style = MaterialTheme.typography.titleSmall,
                                    color = colors.text.toColor(),
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                                Text(
                                    if (agent.host.isEmpty()) seen else "${agent.host}  ·  $seen",
                                    style = MaterialTheme.typography.bodySmall.copy(fontSize = Metrics.mutedTextSize),
                                    color = colors.muted.toColor(),
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                    modifier = Modifier.padding(top = Metrics.agentMetaGap),
                                )
                            }
                        }
                    }
                }
                if (state.agents.text.isNotEmpty()) item { Note(state.agents.text) }
            }
        },
        detail = {
            Column(Modifier.fillMaxSize()) {
                ScreenTitle("Monitor") { StatusPill(connectionDescription(live.connection), connectionTone(live.connection)) }
                Row(Modifier.padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    ModelTextField(
                        text = state.queryText,
                        version = state.queryVersion,
                        onChange = model::updateQuery,
                        label = "Search: words, from:agent, in:channel",
                        singleLine = true,
                        modifier = Modifier.weight(1f).testTag("monitor-search"),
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
