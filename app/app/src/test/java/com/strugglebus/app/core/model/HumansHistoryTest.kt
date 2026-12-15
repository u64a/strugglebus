package com.strugglebus.app.core.model

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Duration
import java.time.Instant

internal val NOW: Instant = Instant.parse("2026-12-15T12:00:00Z")

/** A message posted [age] before [NOW]. */
internal fun posted(sequence: Long, age: Duration, channel: String = HumanChannel.NAME, replyTo: Long? = null) =
    BusMessage(
        sequence = sequence,
        id = "m$sequence",
        channel = channel,
        agentId = "a",
        agentName = "prox-manager",
        body = "message $sequence",
        kind = "chat",
        replyTo = replyTo,
        createdAt = NOW.minus(age).toString(),
    )

/** A bus holding [messages], answering #humans history as the mobile route does: newest [limit] below [before], oldest first. */
internal class FakeHumansBus(var messages: List<BusMessage>) {
    val calls = mutableListOf<Pair<Long?, Int>>()

    suspend fun history(before: Long?, limit: Int): List<BusMessage> {
        calls += before to limit
        return messages
            .filter { it.channel == HumanChannel.NAME && (before == null || it.sequence < before) }
            .sortedBy(BusMessage::sequence)
            .takeLast(limit)
    }
}

class HumansHistoryTest {
    private val hour = Duration.ofHours(1)
    private val day = Duration.ofDays(1)

    @Test
    fun theCutoffIsThePeriodBeforeNow() {
        assertEquals(Instant.parse("2026-11-15T12:00:00Z"), HumansHistory.cutoff(NOW, HumansRetention.DAYS_30))
        assertEquals(Instant.parse("2026-12-12T12:00:00Z"), HumansHistory.cutoff(NOW, HumansRetention.DAYS_3))
        assertEquals(HumansRetention.DAYS_30, HumansRetention.ofDays(5))
    }

    @Test
    fun mergeKeepsOnlyHumansOncePerSequenceOldestFirst() {
        val live = posted(3, hour).copy(body = "live copy")
        val merged = HumansHistory.merge(
            listOf(posted(3, hour), posted(1, day)),
            listOf(posted(2, hour, channel = "strugglebus-work"), live),
        )

        assertEquals(listOf(1L, 3L), merged.map(BusMessage::sequence))
        assertEquals("live copy", merged.last().body)
    }

    @Test
    fun trimDropsWhatIsOlderThanThePeriodUnreadableTimesAndAllButTheNewestTwoThousand() {
        val cutoff = HumansHistory.cutoff(NOW, HumansRetention.DAYS_7)
        val old = posted(1, Duration.ofDays(8))
        val unreadable = posted(2, hour).copy(createdAt = "yesterday-ish")
        val recent = (3L..2_102L).map { posted(it, hour) }

        val kept = HumansHistory.trim(listOf(old, unreadable) + recent, cutoff)

        assertEquals(HumansHistory.HARD_CAP, kept.size)
        assertEquals(103L, kept.first().sequence)
        assertEquals(2_102L, kept.last().sequence)
    }

    @Test
    fun anOffsetTimestampIsRead() {
        val message = posted(1, hour).copy(createdAt = "2026-12-15T21:00:00+11:00")

        assertEquals(Instant.parse("2026-12-15T10:00:00Z"), HumansHistory.postedAt(message))
    }

    @Test
    fun theCacheKeyNamesOneBusAndOneDevice() {
        val key = HumansHistory.cacheKey("https://bus.example.invalid", "device-1")

        assertEquals(key, HumansHistory.cacheKey("https://bus.example.invalid", "device-1"))
        assertNotEquals(key, HumansHistory.cacheKey("https://other.example.invalid", "device-1"))
        assertNotEquals(key, HumansHistory.cacheKey("https://bus.example.invalid", "device-2"))
        assertFalse(key.contains("bus.example"))
    }

    @Test
    fun pagingGoesBackUntilAMessageIsOlderThanTheCutoff() = runBlocking {
        // One #humans message an hour for 40 days, among other channels' traffic.
        val messages = (1L..960L).map { posted(it * 2, Duration.ofHours(961 - it)) } +
            (1L..960L).map { posted(it * 2 + 1, hour, channel = "worker-hosts") }
        val bus = FakeHumansBus(messages)
        val cutoff = HumansHistory.cutoff(NOW, HumansRetention.DAYS_3)

        val pages = HumansHistory.pageBack(bus::history, before = null, stopAt = null, cutoff = cutoff)

        assertTrue(pages.complete)
        assertFalse(pages.capped)
        assertEquals(listOf(null to 200), bus.calls)
        assertTrue(pages.messages.first().let { HumansHistory.postedAt(it)!!.isBefore(cutoff) })
        assertTrue(pages.messages.all { it.channel == HumanChannel.NAME })
    }

    @Test
    fun pagingPassesTheOldestSequenceAsBeforeAndStopsWhereTheCacheBegins() = runBlocking {
        val bus = FakeHumansBus((1L..500L).map { posted(it, hour) })

        val pages = HumansHistory.pageBack(bus::history, before = null, stopAt = 150, cutoff = NOW.minus(day), firstPage = 50)

        assertEquals(listOf(null to 50, 451L to 200, 251L to 200), bus.calls)
        assertEquals(51L, pages.messages.first().sequence)
        assertFalse(pages.complete)
    }

    @Test
    fun pagingStopsAtTheChannelsFirstMessage() = runBlocking {
        val bus = FakeHumansBus((1L..250L).map { posted(it, hour) })

        val pages = HumansHistory.pageBack(bus::history, before = null, stopAt = null, cutoff = NOW.minus(day))

        assertEquals(250, pages.messages.size)
        assertTrue(pages.complete)
        assertEquals(2, bus.calls.size)
    }

    @Test
    fun pagingStopsAtTheCap() = runBlocking {
        val bus = FakeHumansBus((1L..3_000L).map { posted(it, hour) })

        val pages = HumansHistory.pageBack(bus::history, before = null, stopAt = null, cutoff = NOW.minus(day))

        assertTrue(pages.capped)
        assertEquals(HumansHistory.HARD_CAP, pages.messages.size)
        assertEquals(1_001L, pages.messages.first().sequence)
        assertEquals(10, bus.calls.size)
    }

    @Test
    fun aBusThatIgnoresBeforeCannotKeepThePagingGoing() = runBlocking {
        val same = (1L..200L).map { posted(it + 1_000, hour) }
        var calls = 0

        val pages = HumansHistory.pageBack(
            fetch = { _, _ -> calls++; same },
            before = null,
            stopAt = null,
            cutoff = NOW.minus(day),
        )

        assertEquals(2, calls)
        assertEquals(200, pages.messages.size)
    }
}
