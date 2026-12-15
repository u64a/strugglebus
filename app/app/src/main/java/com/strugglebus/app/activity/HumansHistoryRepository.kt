package com.strugglebus.app.activity

import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.HumanChannel
import com.strugglebus.app.core.model.HumansCache
import com.strugglebus.app.core.model.HumansHistory
import com.strugglebus.app.core.model.HumansRetention
import com.strugglebus.app.core.settings.HumansCacheStore
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.Clock
import java.time.Instant

/** #humans for the chosen period, read from the bus by itself and kept on the device. */
interface HumansHistorySource {
    fun retention(): HumansRetention

    /** The cache for this enrolment, trimmed to the period; null when there is none. */
    suspend fun cached(): HumansCache?

    /** Reads what's newer than the cache (and older, when the period grew) and stores the result. */
    suspend fun refresh(): HumansCache

    /** Adds the live feed's #humans messages to the cache, when there is one. */
    suspend fun remember(live: List<BusMessage>): HumansCache?

    /** Trims the stored cache to the period now chosen. */
    suspend fun trim(): HumansCache?
}

class HumansHistoryRepository(
    private val store: HumansCacheStore,
    /** Names the current enrolment (see [HumansHistory.cacheKey]); null when the phone isn't enrolled. */
    private val currentKey: () -> String?,
    private val retention: () -> HumansRetention,
    private val fetch: suspend (before: Long?, limit: Int) -> List<BusMessage>,
    private val clock: Clock = Clock.systemUTC(),
    private val io: CoroutineDispatcher = Dispatchers.IO,
) : HumansHistorySource {
    override fun retention(): HumansRetention = retention.invoke()

    override suspend fun cached(): HumansCache? = withContext(io) { held(HumansHistory.cutoff(clock.instant(), retention())) }

    /** The stored cache if it is this enrolment's, trimmed to [cutoff]. Another enrolment's is deleted. */
    private fun held(cutoff: Instant): HumansCache? {
        val key = currentKey() ?: return null
        val cache = store.load() ?: return null
        if (cache.key != key) {
            store.clear()
            return null
        }
        return cache.copy(messages = HumansHistory.trim(cache.messages, cutoff))
    }

    override suspend fun refresh(): HumansCache {
        val key = currentKey() ?: error("This phone isn't enrolled.")
        val now = clock.instant()
        val cutoff = HumansHistory.cutoff(now, retention())
        val held = withContext(io) { held(cutoff) }

        val newer = HumansHistory.pageBack(
            fetch = fetch,
            before = null,
            stopAt = held?.syncedThrough,
            cutoff = cutoff,
            // Only a few are usually new; the paging goes on with full pages when there are more.
            firstPage = if (held == null) HumansHistory.PAGE_SIZE else FIRST_PAGE_WHEN_HELD,
        )
        // A load stopped by the cap may not reach the cache, so the cache's older messages are dropped.
        var messages = if (newer.capped) newer.messages else HumansHistory.merge(held?.messages.orEmpty(), newer.messages)
        var coveredSince = when {
            newer.capped -> oldestTime(messages, now)
            newer.complete || held == null -> cutoff
            else -> maxOf(held.coveredSince, cutoff)
        }
        val syncedThrough = maxOf(held?.syncedThrough ?: 0L, newer.messages.maxOfOrNull(BusMessage::sequence) ?: 0L)

        // The period grew since the cache was filled: read back from its oldest message to the new cutoff.
        if (!newer.capped && coveredSince.isAfter(cutoff) && messages.size < HumansHistory.HARD_CAP) {
            val older = HumansHistory.pageBack(
                fetch = fetch,
                before = messages.minOfOrNull(BusMessage::sequence) ?: (syncedThrough + 1),
                stopAt = null,
                cutoff = cutoff,
                budget = HumansHistory.HARD_CAP - messages.size,
            )
            messages = HumansHistory.merge(older.messages, messages)
            coveredSince = if (older.capped) oldestTime(messages, now) else cutoff
        }

        val kept = HumansHistory.trim(messages, cutoff)
        if (kept.size == HumansHistory.HARD_CAP && kept.size < messages.count { HumansHistory.isWithin(it, cutoff) }) {
            coveredSince = maxOf(coveredSince, oldestTime(kept, now))
        }
        val cache = HumansCache(
            key = key,
            syncedAt = now,
            syncedThrough = syncedThrough,
            coveredSince = coveredSince,
            messages = kept,
        )
        withContext(io) { store.save(cache, currentKey) }
        return cache
    }

    override suspend fun remember(live: List<BusMessage>): HumansCache? = withContext(io) {
        val cutoff = HumansHistory.cutoff(clock.instant(), retention())
        val held = held(cutoff) ?: return@withContext null
        val known = held.messages.mapTo(HashSet(), BusMessage::sequence)
        val fresh = live.filter { it.channel == HumanChannel.NAME && it.sequence !in known }
        if (fresh.isEmpty()) return@withContext held
        val updated = held.copy(messages = HumansHistory.trim(HumansHistory.merge(held.messages, fresh), cutoff))
        store.save(updated, currentKey)
        updated
    }

    override suspend fun trim(): HumansCache? = withContext(io) {
        val stored = store.load()
        val held = held(HumansHistory.cutoff(clock.instant(), retention())) ?: return@withContext null
        if (held.messages.size != stored?.messages?.size) store.save(held, currentKey)
        held
    }

    private fun oldestTime(messages: List<BusMessage>, fallback: Instant): Instant =
        messages.firstNotNullOfOrNull(HumansHistory::postedAt) ?: fallback

    private companion object {
        const val FIRST_PAGE_WHEN_HELD = 50
    }
}
