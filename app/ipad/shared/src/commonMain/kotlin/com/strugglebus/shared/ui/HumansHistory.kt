package com.strugglebus.shared.ui

import com.strugglebus.shared.StoredSession
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.HumanChannel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlin.time.Clock
import kotlin.time.Duration.Companion.days
import kotlin.time.Instant

/** Settings' "Keep #humans for": how many days of #humans the iPad reads and keeps (B-153b). */
enum class HumansKeep(val days: Int) {
    DAYS_3(3),
    DAYS_7(7),
    DAYS_14(14),
    DAYS_30(30),
    ;

    val label: String get() = "$days days"

    companion object {
        val DEFAULT = DAYS_30

        /** The choice for [days], or the default for anything that is not one of the choices. */
        fun of(days: Int?): HumansKeep = entries.firstOrNull { it.days == days } ?: DEFAULT
    }
}

/**
 * Where the #humans cache is kept: a file in Application Support on iOS, excluded from backups and
 * protected until first unlock ([platformHumansCacheStore]). It holds only #humans messages.
 */
interface HumansCacheStore {
    /** The cache's text, or null when there is none or it can't be read. */
    fun read(): String?

    /** Replaces the cache, atomically. */
    fun write(text: String)

    fun clear()
}

/** A cache in memory: the JVM's (for tests) and the fake bus's. */
class MemoryHumansCacheStore(var text: String? = null) : HumansCacheStore {
    var clears = 0
        private set

    override fun read(): String? = text

    override fun write(text: String) {
        this.text = text
    }

    override fun clear() {
        clears += 1
        text = null
    }
}

/** The platform's cache file: Application Support on iOS, memory on the JVM. */
expect fun platformHumansCacheStore(): HumansCacheStore

/**
 * What the cache holds for one enrolment ([key]): #humans messages inside the period, oldest first.
 * [filledDays] is the period the bus was last read back through (0 when never), so a longer period
 * reads further back; [through] is the newest sequence read from the bus's history, where the next
 * read can stop.
 */
data class HumansCache(
    val key: String,
    val savedAt: Instant,
    val filledDays: Int,
    val through: Long,
    val messages: List<BusMessage>,
)

/** The cache file. Only #humans messages, and only these fields of them: never a credential, grant or token. */
@Serializable
private data class CacheFile(
    val version: Int,
    val key: String,
    @SerialName("saved_at") val savedAt: String,
    @SerialName("filled_days") val filledDays: Int,
    val through: Long,
    val messages: List<CachedMessage>,
)

@Serializable
private data class CachedMessage(
    val sequence: Long,
    val channel: String,
    val author: String,
    val kind: String,
    val body: String,
    @SerialName("reply_to") val replyTo: Long? = null,
    @SerialName("created_at") val createdAt: String,
)

/** The pure part of #humans history: the period, paging, merging, trimming, keying and the cache file. */
object HumansHistoryLogic {
    /** The most messages read or kept, whatever the period. */
    const val MAX_MESSAGES = 2_000
    const val PAGE_SIZE = 200
    const val VERSION = 1
    const val UPDATING = "Updating…"
    const val NOT_CONNECTED_NOTHING_CACHED = "Not connected; nothing cached yet"
    const val LOADING = "Loading #humans…"
    const val NONE_YET = "No #humans messages yet"

    private val json = Json { encodeDefaults = true }

    /** The enrolment a cache belongs to: the bus's endpoint and this device's ID. */
    fun key(session: StoredSession): String = "${session.endpoint}|${session.deviceId}"

    fun cutoff(now: Instant, keep: HumansKeep): Instant = now - keep.days.days

    fun createdAt(message: BusMessage): Instant? = runCatching { Instant.parse(message.createdAt) }.getOrNull()

    /** Only #humans, from [cutoff] on (a message without a readable time is left out), one per sequence, oldest first, at most [MAX_MESSAGES]. */
    fun trim(messages: List<BusMessage>, cutoff: Instant): List<BusMessage> =
        messages
            .filter { it.channel == HumanChannel.NAME && it.sequence >= 0 && createdAt(it)?.let { at -> at >= cutoff } == true }
            .associateBy(BusMessage::sequence)
            .values
            .sortedBy(BusMessage::sequence)
            .takeLast(MAX_MESSAGES)

    /** [older] and [newer] by sequence, oldest first; [newer]'s copy wins. */
    fun merge(older: List<BusMessage>, newer: List<BusMessage>): List<BusMessage> =
        (older + newer).associateBy(BusMessage::sequence).values.sortedBy(BusMessage::sequence)

    /**
     * What a read back through #humans found. [complete] when it went all the way back: past the
     * cutoff, to the channel's first message, or to the cap. Otherwise it stopped where the cache begins.
     */
    class Paged(val messages: List<BusMessage>, val complete: Boolean)

    /**
     * Reads #humans backwards a page at a time from [before] (the newest when null), each page
     * `before` the oldest so far, until a page reaches [stopAt] (what the cache already holds),
     * goes past [cutoff], the channel has no more, or [MAX_MESSAGES] are read.
     */
    suspend fun pageBack(
        cutoff: Instant,
        stopAt: Long,
        before: Long?,
        read: suspend (before: Long?, limit: Int) -> List<BusMessage>,
    ): Paged {
        val found = mutableListOf<BusMessage>()
        var cursor = before
        while (true) {
            val page = read(cursor, PAGE_SIZE)
            found += page.filter { it.channel == HumanChannel.NAME }
            if (page.size < PAGE_SIZE) return Paged(found, complete = true)
            val oldest = page.minBy(BusMessage::sequence)
            if (oldest.sequence <= stopAt) return Paged(found, complete = false)
            if (createdAt(oldest)?.let { it < cutoff } != false) return Paged(found, complete = true)
            if (found.size >= MAX_MESSAGES) return Paged(found, complete = true)
            // A bus that does not page backwards would be read forever.
            if (cursor != null && oldest.sequence >= cursor) return Paged(found, complete = true)
            cursor = oldest.sequence
        }
    }

    fun encode(cache: HumansCache): String = json.encodeToString(
        CacheFile.serializer(),
        CacheFile(
            version = VERSION,
            key = cache.key,
            savedAt = cache.savedAt.toString(),
            filledDays = cache.filledDays,
            through = cache.through,
            messages = cache.messages.filter { it.channel == HumanChannel.NAME }.map {
                CachedMessage(it.sequence, it.channel, it.agentName, it.kind, it.body, it.replyTo, it.createdAt)
            },
        ),
    )

    /**
     * The cache in [text] if it is this enrolment's ([key]) and reads whole, trimmed to [keep];
     * null for no cache, another enrolment's, another version's, or one that is corrupt.
     */
    fun decode(text: String?, key: String, now: Instant, keep: HumansKeep): HumansCache? {
        if (text.isNullOrEmpty()) return null
        val file = try {
            json.decodeFromString(CacheFile.serializer(), text)
        } catch (_: Exception) {
            return null
        }
        if (file.version != VERSION || file.key != key) return null
        val savedAt = runCatching { Instant.parse(file.savedAt) }.getOrNull() ?: return null
        val messages = file.messages.map {
            BusMessage(it.sequence, "", it.channel, "", it.author, it.body, it.kind, it.replyTo, it.createdAt)
        }
        return HumansCache(
            key = key,
            savedAt = savedAt,
            filledDays = file.filledDays.coerceIn(0, keep.days),
            through = file.through,
            messages = trim(messages, cutoff(now, keep)),
        )
    }

    /** The quiet line over the chat: null while it is live, else "Updating…" or "As of 14:05 · not connected". */
    fun statusLine(state: HumansHistoryState, connection: ConnectionState, now: Instant, zone: TimeZone): String? {
        if (state.updating) return UPDATING
        val connected = connection == ConnectionState.CONNECTED
        if (connected && state.synced) return null
        val asOf = state.asOf ?: return null
        val local = asOf.toLocalDateTime(zone)
        val time = if (local.date == now.toLocalDateTime(zone).date) DisplayFormat.hourMinute(local) else DisplayFormat.dayMonthTime(local)
        return "As of $time · ${if (connected) "not updated" else "not connected"}"
    }

    /** Why Humans is empty, never a bare empty list. */
    fun emptyText(state: HumansHistoryState, connection: ConnectionState): String = when {
        state.synced || state.asOf != null -> "No #humans messages in the last ${state.keep.days} days"
        state.updating -> LOADING
        connection == ConnectionState.CONNECTED -> NONE_YET
        else -> NOT_CONNECTED_NOTHING_CACHED
    }
}

data class HumansHistoryState(
    /** #humans from the bus's history and the cache, oldest first. */
    val messages: List<BusMessage> = emptyList(),
    /** When the cache last matched the bus; null when nothing is cached. */
    val asOf: Instant? = null,
    val updating: Boolean = false,
    /** Read from the bus since the app opened. */
    val synced: Boolean = false,
    val failed: Boolean = false,
    val keep: HumansKeep = HumansKeep.DEFAULT,
)

/**
 * #humans for [keep]'s days, apart from the general feed (which a busy board fills with other
 * channels): shown from the cache at once, then read from the bus, newer than the cache first and
 * further back when the period grew, and kept in the cache. A port of the Windows App's own
 * #humans history load, kept on the device (B-153).
 */
class HumansHistory(
    private val session: BusSession,
    private val store: HumansCacheStore,
    private val key: String,
    private val clock: Clock,
    private val scope: CoroutineScope,
    keep: HumansKeep,
) {
    private val cached: HumansCache? = load(keep)
    private var filledDays = cached?.filledDays ?: 0
    private var through = cached?.through ?: -1L
    private var refreshing: Job? = null
    private var closed = false

    private val _state = MutableStateFlow(
        HumansHistoryState(messages = cached?.messages.orEmpty(), asOf = cached?.savedAt, keep = keep),
    )
    val state: StateFlow<HumansHistoryState> = _state.asStateFlow()

    /** The live feed's #humans join the cache; the stream connecting again retries a read that failed. */
    fun follow(live: StateFlow<LiveFeedState>) {
        scope.launch {
            var wasConnected = false
            live.collect { feed ->
                val connected = feed.connection == ConnectionState.CONNECTED
                absorb(feed.messages, connected)
                if (connected && !wasConnected && !_state.value.synced) refresh()
                wasConnected = connected
            }
        }
    }

    /** Reads what is newer than the cache, and further back when the period grew. One read at a time. */
    fun refresh() {
        if (closed || refreshing?.isActive == true) return
        refreshing = scope.launch {
            _state.update { it.copy(updating = true) }
            try {
                val keep = _state.value.keep
                val cutoff = HumansHistoryLogic.cutoff(clock.now(), keep)
                val read: suspend (Long?, Int) -> List<BusMessage> = { before, limit ->
                    session.channelHistory(HumanChannel.NAME, before, limit)
                }
                val newer = HumansHistoryLogic.pageBack(cutoff, stopAt = through, before = null, read = read)
                var merged = HumansHistoryLogic.trim(HumansHistoryLogic.merge(_state.value.messages, newer.messages), cutoff)
                var filled = if (newer.complete) keep.days else filledDays
                if (filled < keep.days) {
                    val older = HumansHistoryLogic.pageBack(cutoff, stopAt = -1, before = merged.firstOrNull()?.sequence, read = read)
                    merged = HumansHistoryLogic.trim(HumansHistoryLogic.merge(older.messages, merged), cutoff)
                    filled = keep.days
                }
                if (closed) return@launch
                filledDays = filled
                newer.messages.maxOfOrNull(BusMessage::sequence)?.let { through = maxOf(through, it) }
                _state.update {
                    it.copy(
                        messages = HumansHistoryLogic.trim(HumansHistoryLogic.merge(merged, it.messages), cutoff),
                        asOf = clock.now(),
                        updating = false,
                        synced = true,
                        failed = false,
                    )
                }
                save()
            } catch (failure: Throwable) {
                // Only this read being cancelled ends it quietly; a client's own cancellation is a failed read.
                if (failure is CancellationException) currentCoroutineContext().ensureActive()
                _state.update { it.copy(updating = false, failed = true) }
            }
        }
    }

    /** A shorter period trims the cache now; a longer one reads further back. */
    fun setKeep(keep: HumansKeep) {
        val before = _state.value.keep
        if (keep == before) return
        filledDays = minOf(filledDays, keep.days)
        val cutoff = HumansHistoryLogic.cutoff(clock.now(), keep)
        _state.update { it.copy(keep = keep, messages = HumansHistoryLogic.trim(it.messages, cutoff)) }
        save()
        if (keep.days > before.days) refresh()
    }

    /** Stops reading and writing; the session has ended. */
    fun close() {
        closed = true
        refreshing?.cancel()
    }

    private fun absorb(live: List<BusMessage>, connected: Boolean) {
        val current = _state.value
        val cutoff = HumansHistoryLogic.cutoff(clock.now(), current.keep)
        val merged = HumansHistoryLogic.trim(HumansHistoryLogic.merge(current.messages, live), cutoff)
        if (merged == current.messages) return
        _state.update {
            it.copy(
                messages = HumansHistoryLogic.trim(HumansHistoryLogic.merge(it.messages, live), cutoff),
                asOf = if (connected) clock.now() else it.asOf,
            )
        }
        save()
    }

    private fun load(keep: HumansKeep): HumansCache? {
        val text = runCatching { store.read() }.getOrNull() ?: return null
        val cache = HumansHistoryLogic.decode(text, key, clock.now(), keep)
        // Corrupt, or another enrolment's: discarded, never trusted.
        if (cache == null) runCatching { store.clear() }
        return cache
    }

    private fun save() {
        if (closed) return
        val current = _state.value
        val cache = HumansCache(key, current.asOf ?: clock.now(), filledDays, through, current.messages)
        // Only a cache: one that can't be written is read from the bus next time.
        runCatching { store.write(HumansHistoryLogic.encode(cache)) }
    }
}
