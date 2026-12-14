package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusAgent
import kotlin.time.Instant

/** What an agent search shows: the matches to list and the words under the box. */
data class AgentSearchResult(val matches: List<BusAgent>, val text: String)

/**
 * [search] finds an agent to contain among the enabled agents the Admin tab already loaded, in the way the
 * Windows app's FleetAccessLogic does: nothing is listed until something is typed. [monitorList] is the
 * Monitor's list, which shows every agent. Pure, no UI types.
 */
object AgentSearch {
    /** At most this many matches are listed. */
    const val SHOWN_MATCHES = 50

    /** The longest search text accepted from the box. */
    const val MAX_TYPED = 100

    fun search(agents: List<BusAgent>, typed: String): AgentSearchResult {
        val wanted = typed.trim()
        if (wanted.isEmpty()) {
            val noun = if (agents.size == 1) "agent" else "agents"
            return AgentSearchResult(emptyList(), "${agents.size} $noun. Type part of a name to find one.")
        }
        val found = agents.filter { matches(it, wanted) }
        val shown = found
            .sortedWith(
                compareBy<BusAgent> { if (it.name.startsWith(wanted, ignoreCase = true)) 0 else 1 }
                    .thenBy { it.name.lowercase() }
                    .thenBy { it.name },
            )
            .take(SHOWN_MATCHES)
        val text = when {
            found.isEmpty() -> "No agent has \"$wanted\" in its name or host."
            found.size > SHOWN_MATCHES -> "Showing $SHOWN_MATCHES of ${found.size} matches. Keep typing to narrow them."
            found.size == 1 -> "1 match."
            else -> "${found.size} matches."
        }
        return AgentSearchResult(shown, text)
    }

    /**
     * The Monitor's agent list: every agent, active first, then idle, then offline; within each, most
     * recently seen first, then by name. Typing narrows it by name or host. Unlike [search], an empty
     * box lists everyone.
     */
    fun monitorList(agents: List<BusAgent>, typed: String, now: Instant): AgentSearchResult {
        val wanted = typed.trim()
        val found = if (wanted.isEmpty()) agents else agents.filter { matches(it, wanted) }
        val shown = found
            .map { it to FeedLogic.lastSeen(it) }
            .sortedWith(
                compareBy<Pair<BusAgent, Instant?>> { (_, seen) -> FeedLogic.presence(seen, now) }
                    .thenByDescending { (_, seen) -> seen ?: INSTANT_MIN }
                    .thenBy { (agent, _) -> agent.name.lowercase() }
                    .thenBy { (agent, _) -> agent.name },
            )
            .take(SHOWN_MATCHES)
            .map { it.first }
        val noun = if (found.size == 1) "agent" else "agents"
        val text = when {
            found.size > SHOWN_MATCHES -> "Showing $SHOWN_MATCHES of ${found.size}. Type to narrow."
            wanted.isEmpty() && found.isEmpty() -> "No agents yet."
            found.isEmpty() -> "No agent has \"$wanted\" in its name or host."
            wanted.isEmpty() -> "${found.size} $noun."
            found.size == 1 -> "1 match."
            else -> "${found.size} matches."
        }
        return AgentSearchResult(shown, text)
    }

    // The earliest Instant there is: fromEpochSeconds clamps to it.
    private val INSTANT_MIN = Instant.fromEpochSeconds(Long.MIN_VALUE)

    private fun matches(agent: BusAgent, wanted: String): Boolean =
        agent.name.contains(wanted, ignoreCase = true) || agent.host.contains(wanted, ignoreCase = true)
}
