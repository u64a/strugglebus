package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusAgent

/** What the Admin tab's agent search shows: the matches to list and the words under the box. */
data class AgentSearchResult(val matches: List<BusAgent>, val text: String)

/**
 * Finds an agent to contain among the enabled agents the Admin tab already loaded, in the way the
 * Windows app's FleetAccessLogic does. Nothing is listed until something is typed. Pure, no UI types.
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

    private fun matches(agent: BusAgent, wanted: String): Boolean =
        agent.name.contains(wanted, ignoreCase = true) || agent.host.contains(wanted, ignoreCase = true)
}
