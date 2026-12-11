package com.strugglebus.shared.ui

import kotlin.time.Clock
import kotlin.time.Duration.Companion.seconds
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
    monthNames: List<String> = DisplayFormat.UK_SHORT_MONTHS,
): String {
    val created = runCatching { Instant.parse(createdAt) }.getOrNull() ?: return createdAt
    val elapsed = now - created
    if (elapsed.isNegative()) {
        return if (elapsed >= (-120).seconds) {
            "JUST NOW"
        } else {
            fallback(created, zone, monthNames)
        }
    }

    return when {
        elapsed < 60.seconds -> "JUST NOW"
        elapsed.inWholeMinutes < 60 -> "${elapsed.inWholeMinutes}M AGO"
        elapsed.inWholeHours < 24 -> "${elapsed.inWholeHours}H AGO"
        elapsed.inWholeDays < 7 -> "${elapsed.inWholeDays}D AGO"
        else -> fallback(created, zone, monthNames)
    }
}

private fun fallback(created: Instant, zone: TimeZone, monthNames: List<String>): String =
    DisplayFormat.paddedDayMonthTime(created.toLocalDateTime(zone), monthNames).uppercase()
