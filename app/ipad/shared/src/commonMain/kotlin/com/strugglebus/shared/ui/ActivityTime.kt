package com.strugglebus.shared.ui

import com.strugglebus.shared.time.JavaDuration
import com.strugglebus.shared.time.JavaFormat
import com.strugglebus.shared.time.JavaTime
import kotlin.time.Clock
import kotlin.time.Instant
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime

/**
 * How long ago something happened, for the activity list. Older than a week, it is the local day
 * and time ("dd MMM · HH:mm", upper case). Android writes the month in the phone's language;
 * here the month names are a parameter, British English by default.
 */
fun formatActivityTime(
    createdAt: String,
    now: Instant = Clock.System.now(),
    zone: TimeZone = TimeZone.currentSystemDefault(),
    monthNames: List<String> = JavaFormat.UK_SHORT_MONTHS,
): String {
    val created = runCatching { JavaTime.parseInstant(createdAt) }.getOrNull() ?: return createdAt
    val elapsed = JavaDuration.between(created, now)
    if (elapsed.isNegative) {
        return if (elapsed.seconds >= -120) {
            "JUST NOW"
        } else {
            fallback(created, zone, monthNames)
        }
    }

    return when {
        elapsed.seconds < 60 -> "JUST NOW"
        elapsed.toMinutes() < 60 -> "${elapsed.toMinutes()}M AGO"
        elapsed.toHours() < 24 -> "${elapsed.toHours()}H AGO"
        elapsed.toDays() < 7 -> "${elapsed.toDays()}D AGO"
        else -> fallback(created, zone, monthNames)
    }
}

private fun fallback(created: Instant, zone: TimeZone, monthNames: List<String>): String =
    JavaFormat.paddedDayMonthTime(created.toLocalDateTime(zone), monthNames).uppercase()
