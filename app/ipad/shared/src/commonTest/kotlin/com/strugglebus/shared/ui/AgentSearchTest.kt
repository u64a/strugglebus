package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusAgent
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlin.time.Duration
import kotlin.time.Instant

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

    private val now = Instant.parse("2026-12-15T10:00:00Z")

    private fun seen(name: String, ago: String?, host: String = "") =
        agent(name, host).copy(lastSeenAt = ago?.let { (now - Duration.parse(it)).toString() } ?: "")

    private val roster = listOf(
        seen("offline-old", "3d"),
        seen("idle-b", "20m", "devbox2"),
        seen("active-late", "4m"),
        seen("never", null),
        seen("idle-a", "20m"),
        seen("active-now", "10s", "devbox2"),
        seen("offline-new", "2h"),
    )

    @Test
    fun theMonitorListsEveryAgentActiveThenIdleThenOffline() {
        val result = AgentSearch.monitorList(roster, "  ", now)
        assertEquals(
            listOf("active-now", "active-late", "idle-a", "idle-b", "offline-new", "offline-old", "never"),
            result.matches.map { it.name },
        )
        assertEquals("7 agents.", result.text)
        assertEquals("No agents yet.", AgentSearch.monitorList(emptyList(), "", now).text)
    }

    @Test
    fun typingNarrowsTheMonitorListByNameOrHost() {
        assertEquals(
            listOf("active-now", "idle-b"),
            AgentSearch.monitorList(roster, "DEVBOX", now).matches.map { it.name },
        )
        val idle = AgentSearch.monitorList(roster, "idle", now)
        assertEquals(listOf("idle-a", "idle-b"), idle.matches.map { it.name })
        assertEquals("2 matches.", idle.text)
        assertEquals("No agent has \"zzz\" in its name or host.", AgentSearch.monitorList(roster, "zzz", now).text)
    }

    @Test
    fun theMonitorListShowsAtMostFifty() {
        val many = (1..60).map { seen("worker-" + it.toString().padStart(3, '0'), "${it}s") }
        val all = AgentSearch.monitorList(many, "", now)
        assertEquals(AgentSearch.SHOWN_MATCHES, all.matches.size)
        assertEquals("worker-001", all.matches.first().name)
        assertEquals("Showing 50 of 60. Type to narrow.", all.text)
        assertEquals("50 agents.", AgentSearch.monitorList(many.take(50), "", now).text)
        assertEquals("Showing 50 of 60. Type to narrow.", AgentSearch.monitorList(many, "worker", now).text)
    }
}
