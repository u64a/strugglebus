package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusAgent
import com.strugglebus.shared.model.BusMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlin.time.Clock

data class MonitorUiState(
    /** The feed's search box: words, `from:agent`, `in:channel`. */
    val queryText: String = "",
    val query: FeedQuery = FeedQuery(),
    /** The feed, newest first, filtered by [query]. */
    val messages: List<BusMessage> = emptyList(),
    val totalMessages: Int = 0,
    /** The agent search box beside the feed. */
    val agentText: String = "",
    val agents: AgentSearchResult = AgentSearchResult(emptyList(), ""),
    val roster: List<BusAgent> = emptyList(),
)

/** Monitor: the live feed across channels, with search and every agent beside it (FeedLogic, AgentSearch). */
class MonitorModel(feed: LiveFeed, scope: CoroutineScope, private val clock: Clock) {
    private val queryText = MutableStateFlow("")
    private val agentText = MutableStateFlow("")

    val state: StateFlow<MonitorUiState> = combine(feed.state, queryText, agentText) { live, text, typed ->
        val query = FeedLogic.parseQuery(text)
        val roster = FeedLogic.sortAgents(live.agents)
        MonitorUiState(
            queryText = text,
            query = query,
            messages = live.messages.filter { FeedLogic.matches(it, query) },
            totalMessages = live.messages.size,
            agentText = typed,
            agents = AgentSearch.monitorList(roster, typed, clock.now()),
            roster = roster,
        )
    }.stateIn(scope, SharingStarted.Eagerly, MonitorUiState())

    fun updateQuery(text: String) {
        queryText.value = text
    }

    fun updateAgentSearch(text: String) {
        agentText.value = text.take(AgentSearch.MAX_TYPED)
    }

    /** Shows only [agent]'s messages, or everyone's again when it is already the one shown. */
    fun toggleAgent(agent: String) {
        queryText.update { raw ->
            val current = FeedLogic.parseQuery(raw).agent
            FeedLogic.withAgent(raw, if (current.equals(agent, ignoreCase = true)) null else agent)
        }
    }

    fun clearQuery() {
        queryText.value = ""
    }

    fun now() = clock.now()
}
