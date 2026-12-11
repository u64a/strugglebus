package com.strugglebus.shared.network

import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.BusStatus
import io.ktor.http.Url
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull

/** What the read API asks the bus for, and how it checks what comes back, without a server. */
class MobileApiRequestsTest {
    private val endpoint = "https://bus.example.test:8443/"
    private val host = "bus.example.test"

    // OkHttp's HttpUrl accessors, read from the URL the API sends.
    private val BusUrl.encodedPath: String get() = Url(toString()).encodedPath
    private fun BusUrl.queryParameter(name: String): String? = Url(toString()).parameters[name]
    private val BusUrl.queryParameterNames: Set<String> get() = Url(toString()).parameters.names()

    @Test
    fun theSnapshotAsksForTheNewestHundred() {
        assertEquals(
            "https://bus.example.test:8443/api/mobile/snapshot?limit=100",
            snapshotUrl(endpoint, host).toString(),
        )
    }

    @Test
    fun requestsAreBuiltOnlyFromTheEnrolledHost() {
        // Enrollment refuses an endpoint with a path, so a stored one never has one; and the
        // endpoint must be the enrolled host's origin, never a second reading of some other host.
        for (stored in listOf("https://bus.example.test:8443/bus/", "https://other.test:8443", "https://bus.example.test.evil:8443")) {
            assertFailsWith<IllegalArgumentException>(stored) { snapshotUrl(stored, host) }
        }
        assertEquals("https://bus.example.test/api/mobile/snapshot?limit=100", snapshotUrl("https://bus.example.test:443", host).toString())
    }

    @Test
    fun historySendsEveryFilterItIsGiven() {
        val url = historyUrl(endpoint, host, channel = "announce", agent = "example-agent", before = 42, limit = 100)

        assertEquals("/api/mobile/snapshot", url.encodedPath)
        assertEquals("100", url.queryParameter("limit"))
        assertEquals("announce", url.queryParameter("channel"))
        assertEquals("example-agent", url.queryParameter("agent"))
        assertEquals("42", url.queryParameter("before"))
    }

    @Test
    fun historyLeavesOutBlankAndMissingFilters() {
        val byChannel = historyUrl(endpoint, host, channel = "announce", agent = " ", before = null, limit = 50)
        val byAgent = historyUrl(endpoint, host, channel = null, agent = "example-agent", before = null, limit = 50)

        assertEquals(setOf("limit", "channel"), byChannel.queryParameterNames)
        assertEquals(setOf("limit", "agent"), byAgent.queryParameterNames)
    }

    @Test
    fun historyEncodesAFilterRatherThanLettingItChangeTheQuery() {
        val url = historyUrl(endpoint, host, channel = "a&before=1", agent = null, before = null, limit = 10)

        assertEquals("a&before=1", url.queryParameter("channel"))
        assertNull(url.queryParameter("before"))
    }

    @Test
    fun historyWithNeitherAChannelNorAnAgentIsRefused() {
        assertFailsWith<IllegalArgumentException> {
            historyUrl(endpoint, host, channel = null, agent = null, before = 5, limit = 100)
        }
        assertFailsWith<IllegalArgumentException> {
            historyUrl(endpoint, host, channel = "", agent = "  ", before = null, limit = 100)
        }
    }

    @Test
    fun searchSendsTheQueryAndLimit() {
        val url = searchUrl(endpoint, host, query = "rebase main", limit = 50)

        assertEquals("/api/mobile/search", url.encodedPath)
        assertEquals("rebase main", url.queryParameter("query"))
        assertEquals("50", url.queryParameter("limit"))
    }

    @Test
    fun theStreamStartsFromTheCursorAndSendsAChannelOnlyWhenGiven() {
        val global = streamUrl(endpoint, host, cursor = 1234, channel = null)
        val filtered = streamUrl(endpoint, host, cursor = 0, channel = "humans")

        assertEquals("/api/mobile/stream", global.encodedPath)
        assertEquals(setOf("since"), global.queryParameterNames)
        assertEquals("1234", global.queryParameter("since"))
        assertEquals("humans", filtered.queryParameter("channel"))
    }

    @Test
    fun aBlankStreamChannelIsStillSent() {
        assertEquals("", streamUrl(endpoint, host, cursor = 0, channel = "").queryParameter("channel"))
    }

    @Test
    fun statusMapsAvailableAndFrozen() {
        assertEquals(BusStatus.READY, busStatusOf(StatusWire(1, "2030-01-01T00:00:00Z", "available")))
        assertEquals(BusStatus.FROZEN, busStatusOf(StatusWire(1, "2030-01-01T00:00:00Z", "frozen")))
    }

    @Test
    fun statusOfAnotherApiVersionIsRefused() {
        assertFailsWith<IllegalArgumentException> {
            busStatusOf(StatusWire(2, "2030-01-01T00:00:00Z", "available"))
        }
    }

    @Test
    fun anUnknownBusStateIsRefusedRatherThanShownAsReady() {
        assertFailsWith<IllegalStateException> {
            busStatusOf(StatusWire(1, "2030-01-01T00:00:00Z", "maintenance"))
        }
    }

    @Test
    fun aNegativeSequenceIsRefused() {
        requireNonNegativeSequences(listOf(message(0), message(3)))
        assertFailsWith<IllegalArgumentException> {
            requireNonNegativeSequences(listOf(message(2), message(-1)))
        }
    }

    @Test
    fun messagesMustBeInStrictlyAscendingOrder() {
        requireAscendingSequences(emptyList())
        requireAscendingSequences(listOf(message(1), message(2), message(9)))
        assertFailsWith<IllegalArgumentException> {
            requireAscendingSequences(listOf(message(1), message(3), message(2)))
        }
        assertFailsWith<IllegalArgumentException> {
            requireAscendingSequences(listOf(message(4), message(4)))
        }
    }

    @Test
    fun theLatestSequenceIsTheHighestOrZeroForAnEmptyBoard() {
        assertEquals(9L, latestSequenceOf(listOf(message(1), message(9), message(5))))
        assertEquals(0L, latestSequenceOf(emptyList()))
    }

    @Test
    fun anAgentTheBusHasSeenIsMarkedSeenWithItsTime() {
        val agent = AgentWire("a1", "example-agent", "Example", "box1", "2030-01-01T00:00:00Z", "2030-01-02T00:00:00Z", 3)
            .toBusAgent()

        assertEquals("a1", agent.id)
        assertEquals("example-agent", agent.name)
        assertEquals("Example", agent.description)
        assertEquals("box1", agent.host)
        assertEquals("registered", agent.state)
        assertEquals("seen", agent.presence)
        assertEquals("2030-01-02T00:00:00Z", agent.lastSeenAt)
    }

    @Test
    fun anAgentTheBusHasNeverSeenIsMarkedNeverSeenWithNoTime() {
        val agent = AgentWire("a2", "new-agent", "", "box2", "2030-01-01T00:00:00Z", null, 1).toBusAgent()

        assertEquals("never-seen", agent.presence)
        assertEquals("", agent.lastSeenAt)
    }

    @Test
    fun aChannelKeepsItsIdNameAndPurpose() {
        val channel = ChannelWire("c1", "humans", "People", "2030-01-01T00:00:00Z", null).toBusChannel()

        assertEquals("c1", channel.id)
        assertEquals("humans", channel.name)
        assertEquals("People", channel.purpose)
    }

    private fun message(sequence: Long) = BusMessage(
        sequence = sequence,
        id = "m$sequence",
        channel = "announce",
        agentId = "a1",
        agentName = "example-agent",
        body = "",
        kind = "status",
        replyTo = null,
        createdAt = "2030-01-01T00:00:00Z",
    )
}
