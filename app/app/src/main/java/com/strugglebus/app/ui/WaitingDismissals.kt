package com.strugglebus.app.ui

import com.strugglebus.app.core.model.BusMessage
import java.security.MessageDigest

/** What one dismissal changed, so UNDO can put back exactly that. */
data class DismissChange(
    /** Sequence numbers this dismissal added to the set. */
    val added: Set<Long>,
    /** Older numbers the size limit pushed out to make room. */
    val evicted: Set<Long>,
)

/**
 * Which "Waiting on you" questions the owner has dismissed on this phone. Dismissing only hides a
 * question from the strip; the conversation still shows it. Numbers are bus sequence numbers, so
 * the newest are the highest, and only the newest [MAX_REMEMBERED] are kept.
 */
object WaitingDismissals {
    const val MAX_REMEMBERED = 500
    private const val KEY_PREFIX = "dismissed."

    /** The waiting questions still to show, in the order given. */
    fun visible(waiting: List<BusMessage>, dismissed: Set<Long>): List<BusMessage> =
        waiting.filter { it.sequence !in dismissed }

    /** The set with [sequences] added and trimmed to [limit], and what changed. */
    fun dismiss(
        dismissed: Set<Long>,
        sequences: Collection<Long>,
        limit: Int = MAX_REMEMBERED,
    ): Pair<Set<Long>, DismissChange> {
        val added = sequences.toSet() - dismissed
        val kept = trim(dismissed + added, limit)
        return kept to DismissChange(added = added, evicted = dismissed - kept)
    }

    /** The set as it was before [change]. */
    fun undo(dismissed: Set<Long>, change: DismissChange): Set<Long> = (dismissed - change.added) + change.evicted

    /** The newest [limit] numbers. */
    fun trim(dismissed: Set<Long>, limit: Int = MAX_REMEMBERED): Set<Long> =
        if (dismissed.size <= limit) dismissed else dismissed.sortedDescending().take(limit).toSet()

    /**
     * The settings key for one bus profile. Each bus numbers its own messages, so the profile is
     * named by its endpoint; it is hashed so the key holds no address.
     */
    fun profileKey(endpoint: String): String {
        val normalised = endpoint.trim().trimEnd('/').lowercase()
        val digest = MessageDigest.getInstance("SHA-256").digest(normalised.toByteArray(Charsets.UTF_8))
        return KEY_PREFIX + digest.take(12).joinToString("") { "%02x".format(it) }
    }

    fun encode(dismissed: Set<Long>): String = dismissed.sorted().joinToString(",")

    /** Reads what [encode] wrote; anything unreadable is skipped. */
    fun decode(raw: String?): Set<Long> =
        trim(raw.orEmpty().split(',').mapNotNull { it.trim().toLongOrNull() }.toSet())
}
