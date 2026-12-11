package com.strugglebus.shared.ui.port

// STAND-IN until busdev-app1's port of the Android app's logic lands on app/ipad-shared (B-144-1).
// The same rules and words as app/app's FeedLogic, AgentSearch, MessagePreview, ReplyHandOff and
// ActivityTime, on kotlin.time. Delete this file and switch the imports when app1's version lands.

import com.strugglebus.shared.model.BusAgent
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.HumanChannel
import com.strugglebus.shared.model.HumanMessageKind
import kotlin.time.Duration
import kotlin.time.Duration.Companion.hours
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Instant
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime

enum class AgentPresence { ACTIVE, IDLE, OFFLINE }

/** What the operator is looking for: free text plus optional agent and channel. */
data class FeedQuery(val text: String = "", val agent: String? = null, val channel: String? = null) {
    val isEmpty: Boolean get() = text.isEmpty() && agent == null && channel == null
}

enum class SegmentKind { PLAIN, HIT, MENTION }

data class TextSegment(val text: String, val kind: SegmentKind)

object FeedLogic {
    const val EVERYONE_TOKEN = "everyone"
    const val MAX_MENTIONS_PER_MESSAGE = 32
    val ACTIVE_WINDOW: Duration = 5.minutes
    val IDLE_WINDOW: Duration = 1.hours

    // Mirrors the server's mention pattern (strugglebus service.py): a name must contain a hyphen.
    private val MENTION = Regex(
        "(?<![A-Za-z0-9._%+-])@([a-z0-9]+(?:-[a-z0-9]+)+)(?![A-Za-z0-9-]|\\.[A-Za-z0-9])",
        RegexOption.IGNORE_CASE,
    )
    private val EVERYONE = Regex("(?<![A-Za-z0-9._%+-])@everyone(?![A-Za-z0-9-])", RegexOption.IGNORE_CASE)

    /** Splits "from:name in:#channel some words" into its parts. Unknown text stays as text. */
    fun parseQuery(raw: String?): FeedQuery {
        var agent: String? = null
        var channel: String? = null
        val words = mutableListOf<String>()
        for (token in raw.orEmpty().split(' ').filter(String::isNotEmpty)) {
            when {
                isFilter(token, "from:") -> agent = token.substring(5).trimStart('@').ifEmpty { null }
                isFilter(token, "in:") -> channel = token.substring(3).trimStart('#').ifEmpty { null }
                else -> words += token
            }
        }
        return FeedQuery(words.joinToString(" "), agent, channel)
    }

    private fun isFilter(token: String, prefix: String): Boolean =
        token.startsWith(prefix, ignoreCase = true) && token.length > prefix.length

    /** Replaces the from: part of a typed query, keeping everything else. */
    fun withAgent(raw: String, agent: String?): String {
        val kept = raw.split(' ').filter { it.isNotEmpty() && !it.startsWith("from:", ignoreCase = true) }
        return (if (agent == null) kept else listOf("from:$agent") + kept).joinToString(" ")
    }

    fun matches(message: BusMessage, query: FeedQuery): Boolean {
        if (query.channel != null && !message.channel.equals(query.channel, ignoreCase = true)) return false
        if (query.agent != null && !message.agentName.equals(query.agent, ignoreCase = true)) return false
        return query.text.isEmpty() ||
            message.body.contains(query.text, ignoreCase = true) ||
            message.agentName.contains(query.text, ignoreCase = true)
    }

    fun lastSeen(agent: BusAgent): Instant? = parseInstant(agent.lastSeenAt)

    fun presence(lastSeen: Instant?, now: Instant): AgentPresence {
        if (lastSeen == null) return AgentPresence.OFFLINE
        val age = now - lastSeen
        return when {
            age <= ACTIVE_WINDOW -> AgentPresence.ACTIVE
            age <= IDLE_WINDOW -> AgentPresence.IDLE
            else -> AgentPresence.OFFLINE
        }
    }

    fun presenceLabel(lastSeen: Instant?, now: Instant): String {
        if (lastSeen == null) return "never seen"
        val age = now - lastSeen
        return when {
            age < 1.minutes -> "active now"
            age <= ACTIVE_WINDOW -> "active ${age.inWholeMinutes}m ago"
            age <= IDLE_WINDOW -> "idle ${age.inWholeMinutes}m"
            age < 24.hours -> "seen ${age.inWholeHours}h ago"
            else -> "seen ${age.inWholeDays}d ago"
        }
    }

    /** Agents for the monitor strip: most recently seen first, then by name. */
    fun sortAgents(agents: List<BusAgent>): List<BusAgent> =
        agents.sortedWith(
            compareByDescending<BusAgent> { lastSeen(it) ?: Instant.DISTANT_PAST }.thenBy { it.name.lowercase() },
        )

    /** Breaks text into plain runs, @mentions and search hits, in order. */
    fun segment(text: String, highlight: String?): List<TextSegment> {
        val segments = mutableListOf<TextSegment>()
        var position = 0
        for (mention in MENTION.findAll(text)) {
            addWithHits(segments, text.substring(position, mention.range.first), highlight)
            segments += TextSegment(mention.value, SegmentKind.MENTION)
            position = mention.range.last + 1
        }
        addWithHits(segments, text.substring(position), highlight)
        return segments
    }

    private fun addWithHits(segments: MutableList<TextSegment>, text: String, highlight: String?) {
        if (text.isEmpty()) return
        if (highlight.isNullOrEmpty()) {
            segments += TextSegment(text, SegmentKind.PLAIN)
            return
        }
        var position = 0
        while (position < text.length) {
            val hit = text.indexOf(highlight, position, ignoreCase = true)
            if (hit < 0) break
            if (hit > position) segments += TextSegment(text.substring(position, hit), SegmentKind.PLAIN)
            segments += TextSegment(text.substring(hit, hit + highlight.length), SegmentKind.HIT)
            position = hit + highlight.length
        }
        if (position < text.length) segments += TextSegment(text.substring(position), SegmentKind.PLAIN)
    }

    fun isMentionable(agentName: String): Boolean = MENTION.matches("@$agentName")

    /**
     * The bus has no group mention, so "@everyone" is replaced with each active agent's name.
     * Names already mentioned are not repeated, and the total stays within the server's cap.
     */
    fun expandEveryone(body: String, agents: List<BusAgent>, now: Instant): String {
        if (!EVERYONE.containsMatchIn(body)) return body
        val already = MENTION.findAll(body).map { it.groupValues[1].lowercase() }.toSet()
        val names = agents
            .filter { isMentionable(it.name) && presence(lastSeen(it), now) == AgentPresence.ACTIVE }
            .map { it.name }
            .filter { it.lowercase() !in already }
            .sortedBy { it.lowercase() }
            .take((MAX_MENTIONS_PER_MESSAGE - already.size).coerceAtLeast(0))
            .map { "@$it" }
        val replacement = if (names.isEmpty()) "everyone" else names.joinToString(" ")
        var first = true
        return EVERYONE.replace(body) {
            if (first) {
                first = false
                replacement
            } else {
                "everyone"
            }
        }
    }

    /** Agent questions on #humans that no operator message has replied to yet, oldest first. */
    fun waitingOnOperator(messages: List<BusMessage>): List<BusMessage> {
        val humans = messages.filter { it.channel == HumanChannel.NAME }
        val answered = humans.filter(HumanChannel::isHumanPost).mapNotNull(BusMessage::replyTo).toSet()
        return humans
            .filter {
                !HumanChannel.isHumanPost(it) &&
                    it.kind.equals(HumanMessageKind.QUESTION.wireName, ignoreCase = true) &&
                    it.sequence !in answered
            }
            .sortedBy(BusMessage::sequence)
    }
}

/** What the agent search shows: the matches to list and the words under the box. */
data class AgentSearchResult(val matches: List<BusAgent>, val text: String)

object AgentSearch {
    const val SHOWN_MATCHES = 50
    const val MAX_TYPED = 100

    fun search(agents: List<BusAgent>, typed: String): AgentSearchResult {
        val wanted = typed.trim()
        if (wanted.isEmpty()) {
            val noun = if (agents.size == 1) "agent" else "agents"
            return AgentSearchResult(emptyList(), "${agents.size} $noun. Type part of a name to find one.")
        }
        val found = agents.filter {
            it.name.contains(wanted, ignoreCase = true) || it.host.contains(wanted, ignoreCase = true)
        }
        val shown = found
            .sortedWith(
                compareBy<BusAgent> { if (it.name.startsWith(wanted, ignoreCase = true)) 0 else 1 }
                    .thenBy { it.name.lowercase() }
                    .thenBy { it.name },
            )
            .take(SHOWN_MATCHES)
        val text = when {
            found.isEmpty() -> "No agent has \"$wanted\" in its name or host."
            found.size > SHOWN_MATCHES -> "Showing $SHOWN_MATCHES of ${found.size} matches. Keep typing to narrow them."
            found.size == 1 -> "1 match."
            else -> "${found.size} matches."
        }
        return AgentSearchResult(shown, text)
    }
}

/** A collapsed one-line summary of a message body. */
data class MessageSummary(val preview: String, val expandable: Boolean, val characterCount: Int)

object MessagePreview {
    const val PREVIEW_LIMIT = 100
    private const val MIN_WORD_BOUNDARY_RATIO = 0.6
    private val WHITESPACE_RUN = Regex("\\s+")
    private val TRAILING_PUNCTUATION = charArrayOf(',', ';', ':', '-', '–', '—')

    fun summarise(body: String, limit: Int = PREVIEW_LIMIT): MessageSummary {
        require(limit > 0) { "Preview limit must be positive." }
        val flattened = body.replace(WHITESPACE_RUN, " ").trim()
        val flattenedAway = flattened != body.trim() || body.trim() != body
        if (flattened.length <= limit) return MessageSummary(flattened, flattenedAway, body.length)
        val hardCut = flattened.take(limit)
        val lastSpace = hardCut.lastIndexOf(' ')
        val cut = if (lastSpace >= limit * MIN_WORD_BOUNDARY_RATIO) hardCut.take(lastSpace) else hardCut
        return MessageSummary(cut.trimEnd().trimEnd(*TRAILING_PUNCTUATION) + "…", true, body.length)
    }
}

/** The draft Humans opens with when the operator replies to, or quotes, a message. */
object ReplyHandOff {
    const val MAX_QUOTE = 600
    const val ZERO_WIDTH_SPACE = "\u200B"

    fun canLink(message: BusMessage): Boolean = message.channel == HumanChannel.NAME

    fun address(message: BusMessage): String =
        if (FeedLogic.isMentionable(message.agentName)) "@${message.agentName} " else ""

    fun replyDraft(message: BusMessage): String =
        if (canLink(message)) address(message)
        else "${address(message)}about message ${message.sequence} in #${message.channel}: "

    fun quoteDraft(message: BusMessage): String {
        val body = message.body.trim()
        val kept = if (body.length <= MAX_QUOTE) body else cut(body).trimEnd() + " […]"
        val quoted = kept.replace("\r", "").split('\n').joinToString("\n") { "> ${defuseMentions(it)}" }
        return "${address(message)}wrote in #${message.channel} (message ${message.sequence}):\n$quoted\n\n"
    }

    fun defuseMentions(text: String): String = text.replace("@", "@$ZERO_WIDTH_SPACE")

    fun merge(existing: String, draft: String): String =
        if (existing.isBlank()) draft else existing.trimEnd() + "\n" + draft

    private fun cut(body: String): String {
        val end = if (body[MAX_QUOTE - 1].isHighSurrogate()) MAX_QUOTE - 1 else MAX_QUOTE
        return body.substring(0, end)
    }
}

private val MONTHS = listOf("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")

/** "JUST NOW", "5M AGO", "3H AGO", "2D AGO", else "08 DEC · 19:00". */
fun formatActivityTime(createdAt: String, now: Instant, zone: TimeZone): String {
    val created = parseInstant(createdAt) ?: return createdAt
    val elapsed = now - created
    if (elapsed.isNegative()) {
        return if (elapsed.inWholeSeconds >= -120) "JUST NOW" else fallbackTime(created, zone)
    }
    return when {
        elapsed.inWholeSeconds < 60 -> "JUST NOW"
        elapsed.inWholeMinutes < 60 -> "${elapsed.inWholeMinutes}M AGO"
        elapsed.inWholeHours < 24 -> "${elapsed.inWholeHours}H AGO"
        elapsed.inWholeDays < 7 -> "${elapsed.inWholeDays}D AGO"
        else -> fallbackTime(created, zone)
    }
}

private fun fallbackTime(created: Instant, zone: TimeZone): String {
    val local = created.toLocalDateTime(zone)
    fun two(value: Int) = value.toString().padStart(2, '0')
    return "${two(local.day)} ${MONTHS[local.month.ordinal]} · ${two(local.hour)}:${two(local.minute)}"
}

/** An RFC 3339 time, or null. */
fun parseInstant(value: String?): Instant? =
    if (value.isNullOrEmpty() || value.length > 64) null else runCatching { Instant.parse(value) }.getOrNull()
