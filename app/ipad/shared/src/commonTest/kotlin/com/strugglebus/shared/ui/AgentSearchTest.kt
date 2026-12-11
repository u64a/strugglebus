package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusAgent
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class AgentSearchTest {
    private fun agent(name: String, host: String = "") = BusAgent(
        id = "id-$name",
        name = name,
        description = "",
        host = host,
        state = "registered",
        presence = "",
        lastSeenAt = "",
    )

    private val agents = listOf(
        agent("prox-manager", "pve-1"),
        agent("build-proxy", "devbox2"),
        agent("alpha-proxy", "devbox1"),
        agent("disk-watcher", "proxbox"),
        agent("mail-relay", "mx-1"),
    )

    @Test
    fun nothingTypedListsNothingAndSaysHowMany() {
        val result = AgentSearch.search(agents, "")
        assertTrue(result.matches.isEmpty())
        assertEquals("5 agents. Type part of a name to find one.", result.text)
        assertTrue(AgentSearch.search(agents, "   ").matches.isEmpty())
        assertEquals("1 agent. Type part of a name to find one.", AgentSearch.search(agents.take(1), "").text)
    }

    @Test
    fun namesStartingWithTheTextComeFirstThenByName() {
        val result = AgentSearch.search(agents, "prox")
        assertEquals(
            listOf("prox-manager", "alpha-proxy", "build-proxy", "disk-watcher"),
            result.matches.map { it.name },
        )
        assertEquals("4 matches.", result.text)
    }

    @Test
    fun caseIsIgnored() {
        assertEquals(listOf("mail-relay"), AgentSearch.search(agents, "  MAIL-Rel ").matches.map { it.name })
        assertEquals("1 match.", AgentSearch.search(agents, "MAIL").text)
    }

    @Test
    fun hostIsMatched() {
        assertEquals(
            listOf("alpha-proxy", "build-proxy"),
            AgentSearch.search(agents, "DevBox").matches.map { it.name },
        )
    }

    @Test
    fun noMatchSaysSoInWords() {
        val result = AgentSearch.search(agents, "nothing-here")
        assertTrue(result.matches.isEmpty())
        assertEquals("No agent has \"nothing-here\" in its name or host.", result.text)
    }

    @Test
    fun atMostFiftyAreShownAndTheRestAreCounted() {
        // Android: "worker-%03d".format(it).
        val many = (1..912).map { agent("worker-" + it.toString().padStart(3, '0')) }
        val result = AgentSearch.search(many, "worker")
        assertEquals(AgentSearch.SHOWN_MATCHES, result.matches.size)
        assertEquals("worker-001", result.matches.first().name)
        assertEquals("Showing 50 of 912 matches. Keep typing to narrow them.", result.text)

        val exactlyFifty = AgentSearch.search(many.take(50), "worker")
        assertEquals(50, exactlyFifty.matches.size)
        assertEquals("50 matches.", exactlyFifty.text)
    }
}
