package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusMessage
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.datetime.TimeZone
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.time.Duration
import kotlin.time.Duration.Companion.days
import kotlin.time.Duration.Companion.hours
import kotlin.time.Duration.Companion.minutes

@OptIn(ExperimentalCoroutinesApi::class)
class HumansHistoryTest {
    private val key = HumansHistoryLogic.key(SESSION.copy(deviceId = "device-1"))

    private fun at(sequence: Long, ago: Duration, channel: String = "humans", body: String = "message $sequence") =
        BusMessage(sequence, "m$sequence", channel, "id-a", "agent-a", body, "chat", null, (NOW - ago).toString())

    /** One #humans message an hour, the newest [count] hours ago … an hour ago. */
    private fun hourly(count: Int, newestAgo: Duration = 1.hours): List<BusMessage> =
        (1..count).map { at(it.toLong(), newestAgo + (count - it).hours) }

    private fun TestScope.history(
        session: FakeSession,
        store: MemoryHumansCacheStore = MemoryHumansCacheStore(),
        keep: HumansKeep = HumansKeep.DEFAULT,
        clock: FixedClock = FixedClock(),
    ) = HumansHistory(session, store, key, clock, backgroundScope, keep)

    @Test
    fun theCutoffIsTheChosenNumberOfDaysBack() {
        assertEquals(NOW - 3.days, HumansHistoryLogic.cutoff(NOW, HumansKeep.DAYS_3))
        assertEquals(NOW - 30.days, HumansHistoryLogic.cutoff(NOW, HumansKeep.DEFAULT))
        assertEquals(HumansKeep.DAYS_30, HumansKeep.of(5))
        assertEquals(HumansKeep.DAYS_14, HumansKeep.of(14))
    }

    @Test
    fun pagingStopsAtTheCutoff() = runTest {
        // One message an hour for about 21 days: 14 days is 336 of them, read in pages of 200.
        val bus = hourly(500)
        val pages = mutableListOf<Long?>()
        val paged = HumansHistoryLogic.pageBack(NOW - 14.days, stopAt = -1, before = null) { before, limit ->
            pages += before
            bus.filter { before == null || it.sequence < before }.takeLast(limit)
        }
        assertTrue(paged.complete)
        assertEquals(listOf<Long?>(null, 301), pages)
        assertEquals(336, HumansHistoryLogic.trim(paged.messages, NOW - 14.days).size)
    }

    @Test
    fun pagingStopsAtTheEndOfTheChannelAndWhereTheCacheBegins() = runTest {
        val bus = hourly(450)
        val read: suspend (Long?, Int) -> List<BusMessage> = { before, limit ->
            bus.filter { before == null || it.sequence < before }.takeLast(limit)
        }
        val all = HumansHistoryLogic.pageBack(NOW - 30.days, stopAt = -1, before = null, read = read)
        assertTrue(all.complete)
        assertEquals(450, all.messages.distinctBy(BusMessage::sequence).size)

        val newer = HumansHistoryLogic.pageBack(NOW - 30.days, stopAt = 300, before = null, read = read)
        assertFalse(newer.complete)
        assertEquals(200, newer.messages.size)
    }

    @Test
    fun pagingStopsAtTheCapAndOnABusThatDoesNotPageBack() = runTest {
        val many = (1..5_000L).map { at(it, 1.minutes) }
        var reads = 0
        val capped = HumansHistoryLogic.pageBack(NOW - 30.days, stopAt = -1, before = null) { before, limit ->
            reads += 1
            many.filter { before == null || it.sequence < before }.takeLast(limit)
        }
        assertEquals(HumansHistoryLogic.MAX_MESSAGES, capped.messages.size)
        assertEquals(10, reads)

        var stuck = 0
        HumansHistoryLogic.pageBack(NOW - 30.days, stopAt = -1, before = null) { _, limit ->
            stuck += 1
            many.takeLast(limit)
        }
        assertEquals(2, stuck)
    }

    @Test
    fun trimKeepsOnlyHumansInsideThePeriodOncePerSequence() {
        val messages = listOf(
            at(1, 40.days),
            at(2, 2.days),
            at(3, 1.hours, channel = "general"),
            at(4, 1.hours),
            at(4, 1.hours, body = "duplicate"),
            at(5, 1.hours).copy(createdAt = "not a time"),
        )
        assertEquals(listOf(2L, 4L), HumansHistoryLogic.trim(messages, NOW - 30.days).map { it.sequence })
        assertEquals(listOf(4L), HumansHistoryLogic.trim(messages, NOW - 1.days).map { it.sequence })
    }

    @Test
    fun theCacheIsKeyedToTheEnrolmentAndACorruptOneIsDiscarded() {
        val cache = HumansCache(key, NOW - 1.hours, 30, 2, listOf(at(1, 2.hours), at(2, 1.hours)))
        val text = HumansHistoryLogic.encode(cache)
        val decoded = HumansHistoryLogic.decode(text, key, NOW, HumansKeep.DEFAULT)!!.messages
        assertEquals(cache.messages.map { it.copy(id = "", agentId = "") }, decoded)
        assertNull(HumansHistoryLogic.decode(text, HumansHistoryLogic.key(SESSION.copy(deviceId = "device-2")), NOW, HumansKeep.DEFAULT))
        assertNull(HumansHistoryLogic.decode(text.dropLast(5), key, NOW, HumansKeep.DEFAULT))
        assertNull(HumansHistoryLogic.decode(text.replace("\"version\":1", "\"version\":9"), key, NOW, HumansKeep.DEFAULT))
        assertFalse(SESSION.credential in text)
    }

    @Test
    fun aCorruptCacheIsClearedAndTheBusIsRead() = runTest {
        val store = MemoryHumansCacheStore("{not json")
        val session = FakeSession().apply { humansHistory = hourly(3) }
        val history = history(session, store)
        assertEquals(1, store.clears)
        history.refresh()
        runCurrent()
        assertEquals(listOf(1L, 2L, 3L), history.state.value.messages.map { it.sequence })
        assertEquals(listOf(1L, 2L, 3L), HumansHistoryLogic.decode(store.text, key, NOW, HumansKeep.DEFAULT)?.messages?.map { it.sequence })
    }

    @Test
    fun theCacheShowsAtOnceThenOnlyNewerMessagesAreRead() = runTest {
        val cached = hourly(3)
        val store = MemoryHumansCacheStore(HumansHistoryLogic.encode(HumansCache(key, NOW - 2.hours, 30, 3, cached)))
        val session = FakeSession().apply { humansHistory = cached + at(4, 10.minutes) }
        val history = history(session, store)
        assertEquals(listOf(1L, 2L, 3L), history.state.value.messages.map { it.sequence })
        assertEquals(NOW - 2.hours, history.state.value.asOf)
        assertFalse(history.state.value.synced)

        history.refresh()
        runCurrent()
        assertEquals(listOf(1L, 2L, 3L, 4L), history.state.value.messages.map { it.sequence })
        assertEquals(listOf(Triple("humans", null as Long?, HumansHistoryLogic.PAGE_SIZE)), session.historyPages)
        assertTrue(history.state.value.synced)
        assertEquals(NOW, history.state.value.asOf)
    }

    @Test
    fun aLongerPeriodReadsFurtherBackAndAShorterOneTrims() = runTest {
        // 5 days were filled; the bus has 10 days, one message an hour.
        val bus = hourly(240)
        val cutoff5 = NOW - 5.days
        val cached = HumansHistoryLogic.trim(bus, cutoff5)
        val store = MemoryHumansCacheStore(HumansHistoryLogic.encode(HumansCache(key, NOW, 5, 240, cached)))
        val session = FakeSession().apply { humansHistory = bus }
        val history = history(session, store, keep = HumansKeep.DAYS_14)
        history.refresh()
        runCurrent()
        assertEquals(240, history.state.value.messages.size)
        // Newer than the cache first, down to where it begins; then on back from the oldest read.
        assertEquals(listOf<Long?>(null, 41), session.historyPages.map { it.second })

        history.setKeep(HumansKeep.DAYS_3)
        assertEquals(72, history.state.value.messages.size)
        assertEquals(72, HumansHistoryLogic.decode(store.text, key, NOW, HumansKeep.DEFAULT)?.messages?.size)
    }

    @Test
    fun liveHumansJoinTheCacheAndReconnectingRetriesAFailedRead() = runTest {
        val store = MemoryHumansCacheStore()
        val session = FakeSession().apply { historyFailure = IllegalStateException("offline") }
        val history = history(session, store)
        val live = MutableStateFlow(LiveFeedState(connection = ConnectionState.RECONNECTING))
        history.follow(live)
        history.refresh()
        runCurrent()
        assertTrue(history.state.value.failed)

        session.historyFailure = null
        session.humansHistory = listOf(at(1, 1.hours))
        live.value = LiveFeedState(connection = ConnectionState.CONNECTED, messages = listOf(at(2, 1.minutes), at(3, 1.minutes, channel = "general")))
        runCurrent()
        assertEquals(listOf(1L, 2L), history.state.value.messages.map { it.sequence })
        assertTrue(history.state.value.synced)
        assertEquals(listOf(1L, 2L), HumansHistoryLogic.decode(store.text, key, NOW, HumansKeep.DEFAULT)?.messages?.map { it.sequence })
    }

    @Test
    fun aClosedHistoryWritesNothing() = runTest {
        val store = MemoryHumansCacheStore()
        val session = FakeSession().apply { humansHistory = hourly(2) }
        val history = history(session, store)
        history.refresh()
        history.close()
        runCurrent()
        assertNull(store.text)
    }

    @Test
    fun theStatusLineSaysHowOldTheCacheIs() {
        val zone = TimeZone.UTC
        val cached = HumansHistoryState(asOf = NOW - 2.hours)
        assertEquals("As of 08:00 · not connected", HumansHistoryLogic.statusLine(cached, ConnectionState.RECONNECTING, NOW, zone))
        assertEquals("As of 08:00 · not updated", HumansHistoryLogic.statusLine(cached.copy(failed = true), ConnectionState.CONNECTED, NOW, zone))
        assertNull(HumansHistoryLogic.statusLine(cached.copy(synced = true), ConnectionState.CONNECTED, NOW, zone))
        assertEquals(HumansHistoryLogic.UPDATING, HumansHistoryLogic.statusLine(cached.copy(updating = true), ConnectionState.CONNECTED, NOW, zone))
        assertTrue(HumansHistoryLogic.statusLine(HumansHistoryState(asOf = NOW - 2.days), ConnectionState.STOPPED, NOW, zone)!!.startsWith("As of 18 Dec"))
    }

    @Test
    fun anEmptyHumansSaysWhy() {
        assertEquals("No #humans messages in the last 7 days", HumansHistoryLogic.emptyText(HumansHistoryState(synced = true, keep = HumansKeep.DAYS_7), ConnectionState.CONNECTED))
        assertEquals(HumansHistoryLogic.NOT_CONNECTED_NOTHING_CACHED, HumansHistoryLogic.emptyText(HumansHistoryState(), ConnectionState.RECONNECTING))
        assertEquals(HumansHistoryLogic.LOADING, HumansHistoryLogic.emptyText(HumansHistoryState(updating = true), ConnectionState.CONNECTED))
    }
}
