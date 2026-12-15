package com.strugglebus.app.activity

import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.FakeHumansBus
import com.strugglebus.app.core.model.HumansCache
import com.strugglebus.app.core.model.HumansHistory
import com.strugglebus.app.core.model.HumansRetention
import com.strugglebus.app.core.model.NOW
import com.strugglebus.app.core.model.posted
import com.strugglebus.app.core.settings.MemoryHumansCacheStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.time.ZoneOffset

class HumansHistoryRepositoryTest {
    private val store = MemoryHumansCacheStore()
    private var key: String? = "this-enrolment"
    private var retention = HumansRetention.DAYS_30
    private var now = NOW
    private val clock = object : Clock() {
        override fun getZone() = ZoneOffset.UTC
        override fun withZone(zone: java.time.ZoneId?) = this
        override fun instant(): Instant = now
    }

    /** #humans once an hour for 40 days, sequences 2, 4, …, among another channel's traffic. */
    private val bus = FakeHumansBus(
        (1L..960L).flatMap { listOf(posted(it * 2, Duration.ofHours(961 - it)), posted(it * 2 + 1, Duration.ofHours(961 - it), "worker-hosts")) },
    )

    private fun repository() = HumansHistoryRepository(
        store = store,
        currentKey = { key },
        retention = { retention },
        fetch = bus::history,
        clock = clock,
        io = Dispatchers.Unconfined,
    )

    private fun ageOf(message: BusMessage) = Duration.between(HumansHistory.postedAt(message), now)

    @Test
    fun aFirstLoadReadsThePeriodAndCachesOnlyIt() = runBlocking {
        retention = HumansRetention.DAYS_7

        val cache = repository().refresh()

        assertEquals(168, cache.messages.size)
        assertTrue(cache.messages.all { ageOf(it) <= Duration.ofDays(7) })
        assertEquals(1_920L, cache.syncedThrough)
        assertEquals("this-enrolment", cache.key)
        assertEquals(now, cache.syncedAt)
        assertEquals(cache, store.load())
    }

    @Test
    fun theNextLoadReadsOnlyWhatIsNewer() = runBlocking {
        retention = HumansRetention.DAYS_7
        repository().refresh()
        bus.messages = bus.messages + posted(1_922, Duration.ZERO) + posted(1_924, Duration.ZERO)
        bus.calls.clear()

        val cache = repository().refresh()

        assertEquals(listOf<Pair<Long?, Int>>(null to 50), bus.calls)
        assertEquals(1_924L, cache.syncedThrough)
        assertEquals(170, cache.messages.size)
    }

    @Test
    fun aLongerPeriodIsFilledFromTheOldestHeldMessage() = runBlocking {
        retention = HumansRetention.DAYS_3
        val short = repository().refresh()
        retention = HumansRetention.DAYS_14
        bus.calls.clear()

        val cache = repository().refresh()

        assertEquals(short.messages.first().sequence, bus.calls[1].first)
        assertEquals(14 * 24, cache.messages.size)
        assertEquals(HumansHistory.cutoff(now, HumansRetention.DAYS_14), cache.coveredSince)
    }

    @Test
    fun aShorterPeriodTrimsTheCache() = runBlocking {
        repository().refresh()
        retention = HumansRetention.DAYS_3

        val trimmed = repository().trim()!!

        assertEquals(72, trimmed.messages.size)
        assertEquals(72, store.load()!!.messages.size)
    }

    @Test
    fun anotherEnrolmentsCacheIsIgnoredAndDropped() = runBlocking {
        store.save(HumansCache("another-bus", now, 5, now, listOf(posted(2, Duration.ofHours(1))))) { "another-bus" }

        assertNull(repository().cached())
        assertNull(store.load())
    }

    @Test
    fun withNoEnrolmentNothingIsReadOrKept() = runBlocking {
        repository().refresh()
        key = null

        assertNull(repository().cached())
        assertNull(repository().remember(listOf(posted(1_922, Duration.ZERO))))
    }

    @Test
    fun aLoadThatEndsAfterSignOutSavesNothing() = runBlocking {
        val repository = HumansHistoryRepository(
            store = store,
            currentKey = { key },
            retention = { retention },
            fetch = { before, limit -> bus.history(before, limit).also { key = null } },
            clock = clock,
            io = Dispatchers.Unconfined,
        )

        runCatching { repository.refresh() }

        assertNull(store.load())
    }

    @Test
    fun liveMessagesAreAddedButTheNextLoadStillReadsBackToWhereItLastSynced() = runBlocking {
        retention = HumansRetention.DAYS_3
        repository().refresh()
        // 1,922 was missed while the feed was down; 1,924 came live.
        bus.messages = bus.messages + posted(1_922, Duration.ofMinutes(2)) + posted(1_924, Duration.ofMinutes(1))
        val remembered = repository().remember(listOf(posted(1_924, Duration.ofMinutes(1)), posted(9, Duration.ZERO, "worker-hosts")))!!
        assertEquals(1_924L, remembered.messages.last().sequence)
        assertEquals(1_920L, remembered.syncedThrough)

        val cache = repository().refresh()

        assertTrue(cache.messages.any { it.sequence == 1_922L })
        assertEquals(1_924L, cache.syncedThrough)
    }

    @Test
    fun moreThanTheCapWhileAwayKeepsTheNewestTwoThousandWithNoGap() = runBlocking {
        retention = HumansRetention.DAYS_3
        repository().refresh()
        val burst = (1L..2_500L).map { posted(10_000 + it, Duration.ofSeconds(2_501 - it)) }
        bus.messages = bus.messages + burst

        val cache = repository().refresh()

        assertEquals(HumansHistory.HARD_CAP, cache.messages.size)
        assertEquals((10_501L..12_500L).toList(), cache.messages.map(BusMessage::sequence))
        assertEquals(HumansHistory.postedAt(cache.messages.first()), cache.coveredSince)
    }
}
