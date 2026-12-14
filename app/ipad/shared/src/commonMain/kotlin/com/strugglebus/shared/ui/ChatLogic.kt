package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.HumanChannel
import kotlinx.datetime.DatePeriod
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlinx.datetime.format.DayOfWeekNames
import kotlinx.datetime.format.MonthNames
import kotlinx.datetime.format.Padding
import kotlinx.datetime.format.char
import kotlinx.datetime.minus
import kotlinx.datetime.toLocalDateTime
import kotlin.time.Duration
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Instant

/** A row of the Humans chat: a day separator or a message bubble. */
sealed interface ChatItem {
    val key: String
}

data class ChatDay(val label: String, val date: LocalDate) : ChatItem {
    override val key: String get() = "day-$date"
}

/**
 * One message as a bubble. [mine] is the operator's own post (on the right); [showName] is the first
 * bubble of a run from one sender; [time] is set on the last bubble of a run, where it is shown.
 */
data class ChatBubble(
    val message: BusMessage,
    val mine: Boolean,
    val showName: Boolean,
    val time: String?,
) : ChatItem {
    override val key: String get() = "m-${message.sequence}"
}

/** How #humans reads as a chat: oldest first, runs from one sender grouped, a separator for each day. */
object ChatLogic {
    /** Messages from one sender closer together than this form one run. */
    val GROUP_WINDOW: Duration = 5.minutes

    private val WEEKDAY_DAY_MONTH = LocalDate.Format {
        dayOfWeek(DayOfWeekNames.ENGLISH_ABBREVIATED)
        char(' ')
        day(padding = Padding.NONE)
        char(' ')
        monthName(MonthNames(DisplayFormat.UK_SHORT_MONTHS))
    }

    fun items(messages: List<BusMessage>, now: Instant, zone: TimeZone): List<ChatItem> {
        val ordered = messages.sortedBy(BusMessage::sequence)
        val today = now.toLocalDateTime(zone).date
        val items = mutableListOf<ChatItem>()
        var lastDay: LocalDate? = null
        ordered.forEachIndexed { index, message ->
            val at = instant(message)
            val day = at?.toLocalDateTime(zone)?.date
            if (day != null && day != lastDay) {
                items += ChatDay(dayLabel(day, today), day)
                lastDay = day
            }
            val previous = ordered.getOrNull(index - 1)
            val next = ordered.getOrNull(index + 1)
            items += ChatBubble(
                message = message,
                mine = HumanChannel.isHumanPost(message),
                showName = previous == null || !sameRun(previous, message, zone),
                time = if (next == null || !sameRun(message, next, zone)) timeLabel(message, zone) else null,
            )
        }
        return items
    }

    /** "Today", "Yesterday", or "Mon 14 Dec" (with the year when it is not this year's). */
    fun dayLabel(day: LocalDate, today: LocalDate): String = when (day) {
        today -> "Today"
        today.minus(DatePeriod(days = 1)) -> "Yesterday"
        else -> WEEKDAY_DAY_MONTH.format(day) + if (day.year == today.year) "" else " ${day.year}"
    }

    /** `HH:mm` local time, or what the bus sent when it is not a time. */
    fun timeLabel(message: BusMessage, zone: TimeZone): String =
        instant(message)?.let { DisplayFormat.hourMinute(it.toLocalDateTime(zone)) } ?: message.createdAt

    /** The same sender, on the same day, within [GROUP_WINDOW] of each other. */
    fun sameRun(earlier: BusMessage, later: BusMessage, zone: TimeZone): Boolean {
        if (earlier.agentName != later.agentName) return false
        val a = instant(earlier) ?: return false
        val b = instant(later) ?: return false
        val gap = b - a
        return !gap.isNegative() && gap <= GROUP_WINDOW && a.toLocalDateTime(zone).date == b.toLocalDateTime(zone).date
    }

    /** The first line of [body] as it reads with its Markdown marks taken off, for a reply's one-line quote. */
    fun firstLine(body: String, limit: Int = 80): String {
        val line = body.lineSequence().firstOrNull { it.isNotBlank() }.orEmpty()
        val shown = MarkdownLogic.parse(line, null).firstOrNull()?.spans?.joinToString("") { it.text }?.takeIf(String::isNotBlank) ?: line.trim()
        return MessagePreview.summarise(shown, limit).preview
    }

    private fun instant(message: BusMessage): Instant? = runCatching { Instant.parse(message.createdAt) }.getOrNull()
}
