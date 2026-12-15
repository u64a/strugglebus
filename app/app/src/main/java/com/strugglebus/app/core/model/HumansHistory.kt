package com.strugglebus.app.core.model

import java.security.MessageDigest
import java.time.Duration
import java.time.Instant
import java.time.OffsetDateTime

/** How long Humans keeps #humans on this device. */
enum class HumansRetention(val days: Int) {
    DAYS_3(3),
    DAYS_7(7),
    DAYS_14(14),
    DAYS_30(30),
    ;

    companion object {
        val DEFAULT = DAYS_30

        fun ofDays(days: Int): HumansRetention = entries.firstOrNull { it.days == days } ?: DEFAULT
    }
}

/**
 * The #humans messages held on this device for one enrolment.
 *
 * Every #humans message from [coveredSince] up to [syncedThrough] was read from the bus at [syncedAt];
 * [messages] may also hold newer ones from the live feed. The next load fetches back to
 * [syncedThrough], so a gap in the live feed is filled.
 */
data class HumansCache(
    val key: String,
    val syncedAt: Instant,
    val syncedThrough: Long,
    val coveredSince: Instant,
    val messages: List<BusMessage>,
)

/** What one load read from the bus, merged oldest first. */
data class HumansPages(
    val messages: List<BusMessage>,
    /** The cap stopped the paging before the cutoff or the channel's start was reached. */
    val capped: Boolean = false,
    /** The paging reached back past the cutoff or to the channel's first message. */
    val complete: Boolean = false,
)

/** #humans history for N days: the cutoff, paging, merge, trim and keying. Pure, so it is tested on the JVM. */
object HumansHistory {
    /** Never more than this many messages are fetched in one load or kept on the device. */
    const val HARD_CAP = 2_000

    /** The bus's largest page (`MAX_MESSAGE_LIMIT`). */
    const val PAGE_SIZE = 200

    fun cutoff(now: Instant, retention: HumansRetention): Instant =
        now.minus(Duration.ofDays(retention.days.toLong()))

    /** When [message] was posted, or null when the bus's timestamp can't be read. */
    fun postedAt(message: BusMessage): Instant? =
        runCatching { Instant.parse(message.createdAt) }.getOrNull()
            ?: runCatching { OffsetDateTime.parse(message.createdAt).toInstant() }.getOrNull()

    /** A message whose time can't be read is never kept: it can't be shown to be inside the period. */
    fun isWithin(message: BusMessage, cutoff: Instant): Boolean =
        postedAt(message)?.let { !it.isBefore(cutoff) } ?: false

    /** #humans messages from every list, once each by sequence, oldest first. A later list's copy wins. */
    fun merge(vararg lists: List<BusMessage>): List<BusMessage> {
        val bySequence = LinkedHashMap<Long, BusMessage>()
        lists.forEach { list ->
            list.forEach { if (it.channel == HumanChannel.NAME && it.sequence >= 0) bySequence[it.sequence] = it }
        }
        return bySequence.values.sortedBy(BusMessage::sequence)
    }

    /** Only #humans, only from [cutoff], and only the newest [HARD_CAP]. */
    fun trim(messages: List<BusMessage>, cutoff: Instant): List<BusMessage> =
        merge(messages).filter { isWithin(it, cutoff) }.takeLast(HARD_CAP)

    /** Ties a cache to one enrolment, without keeping the bus's address or the device id in the clear. */
    fun cacheKey(endpoint: String, deviceId: String): String {
        val digest = MessageDigest.getInstance("SHA-256")
            .digest("strugglebus-humans-cache\n$endpoint\n$deviceId".toByteArray(Charsets.UTF_8))
        return digest.joinToString("") { "%02x".format(it) }
    }

    /**
     * Reads #humans backwards from [before] (null for the newest), a page at a time, until a page
     * reaches back past [cutoff], reaches [stopAt] (a sequence already held), the channel has no
     * more, or [budget] messages have been read. The first page asks for [firstPage] at most.
     */
    suspend fun pageBack(
        fetch: suspend (before: Long?, limit: Int) -> List<BusMessage>,
        before: Long?,
        stopAt: Long?,
        cutoff: Instant,
        budget: Int = HARD_CAP,
        firstPage: Int = PAGE_SIZE,
    ): HumansPages {
        val read = mutableListOf<BusMessage>()
        var bound = before
        var pageSize = firstPage.coerceIn(1, PAGE_SIZE)
        while (true) {
            val remaining = budget - read.size
            if (remaining <= 0) return HumansPages(merge(read), capped = true)
            // `before` is at least 1, so nothing lies below sequence 1.
            if (bound != null && bound <= 1) return HumansPages(merge(read), complete = true)
            val limit = minOf(pageSize, remaining)
            pageSize = PAGE_SIZE
            val page = fetch(bound, limit)
            val upper = bound
            // Only what lies below the bound counts, so a bus that ignored it can't keep this looping.
            val fresh = page.filter { it.channel == HumanChannel.NAME && (upper == null || it.sequence < upper) }
            read += fresh
            val oldest = fresh.minByOrNull(BusMessage::sequence)
                ?: return HumansPages(merge(read), complete = page.isEmpty())
            if (postedAt(oldest)?.isBefore(cutoff) == true || page.size < limit) {
                return HumansPages(merge(read), complete = true)
            }
            if (stopAt != null && oldest.sequence <= stopAt) return HumansPages(merge(read))
            bound = oldest.sequence
        }
    }
}
