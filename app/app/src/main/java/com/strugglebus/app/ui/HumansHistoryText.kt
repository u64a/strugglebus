package com.strugglebus.app.ui

import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** The quiet line over Humans saying how fresh its #humans is, and what an empty Humans means. */
object HumansHistoryText {
    private val TIME = DateTimeFormatter.ofPattern("HH:mm")
    private val DAY_AND_TIME = DateTimeFormatter.ofPattern("d MMM HH:mm")

    /** Null when there is nothing worth saying: connected, read, and kept up to date by the live feed. */
    fun statusLine(
        syncedAt: Instant?,
        updating: Boolean,
        connected: Boolean,
        failed: Boolean,
        now: Instant = Instant.now(),
        zone: ZoneId = ZoneId.systemDefault(),
    ): String? {
        val asOf = syncedAt?.let { "As of ${time(it, now, zone)}" }
        return when {
            updating -> asOf?.let { "$it · updating…" } ?: "Updating…"
            asOf == null -> if (connected) null else "Not connected"
            !connected -> "$asOf · not connected"
            failed -> "$asOf · couldn't update"
            else -> null
        }
    }

    /** Why Humans has nothing to show, never a bare empty list. */
    fun emptyText(syncedAt: Instant?, updating: Boolean, connected: Boolean, failed: Boolean, days: Int): String =
        when {
            syncedAt != null -> "No #humans messages in the last $days days"
            updating -> "Loading the last $days days of #humans…"
            !connected -> "Not connected; nothing cached yet"
            failed -> "Couldn't read #humans from the bus; nothing cached yet"
            else -> "No #humans messages yet"
        }

    private fun time(at: Instant, now: Instant, zone: ZoneId): String {
        val local = at.atZone(zone)
        val sameDay = local.toLocalDate() == now.atZone(zone).toLocalDate()
        return local.format(if (sameDay) TIME else DAY_AND_TIME)
    }
}
