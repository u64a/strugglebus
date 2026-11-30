package com.strugglebus.app.ui

import com.strugglebus.app.core.model.HostEngine
import com.strugglebus.app.core.model.HostMachine
import com.strugglebus.app.core.model.HostReport
import com.strugglebus.app.core.model.HostSnapshot
import com.strugglebus.app.core.model.HostWorker
import com.strugglebus.app.core.model.HostsStatus
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

enum class HostTone { OK, WARN, OFF }

/** One host on the Hosts tab: plain text only, worked out from the bus's answer. */
data class HostCard(
    val agentId: String,
    val name: String,
    /** "ONLINE", "NOT REPORTING SINCE …" or "NO REPORT YET". From the bus's clock alone. */
    val badge: String,
    val tone: HostTone,
    val seen: String,
    /** Problems and warnings, one per entry, shown first on the card. */
    val alerts: List<String> = emptyList(),
    val state: String = "",
    val workers: String = "",
    val running: List<String> = emptyList(),
    val release: String = "",
    val engines: String = "",
    val machine: String = "",
    val details: String = "",
)

/** Pure decisions for the Hosts tab, kept apart from the screen so they can be tested. A port of the Windows HostsPage. */
object HostsLogic {
    /** A host reports every minute, so two and a half minutes of silence means it has stopped. */
    val REPORTING_WINDOW: Duration = Duration.ofSeconds(150)
    const val REFRESH_EVERY_MILLIS = 30_000L
    const val UNSUPPORTED = "Worker host status needs StruggleBus 0.2.74 or later."
    const val NONE = "No worker hosts are marked on this bus yet."

    private val TIME = DateTimeFormatter.ofPattern("HH:mm", Locale.UK)
    private val DAY_AND_TIME = DateTimeFormatter.ofPattern("d MMM HH:mm", Locale.UK)

    /** Whether a host is reporting: the bus's receipt time against the bus's own clock, nothing the host says. */
    fun isReporting(receivedAt: Instant?, now: Instant): Boolean =
        receivedAt != null && !receivedAt.isAfter(now.plus(REPORTING_WINDOW)) &&
            Duration.between(receivedAt, now) <= REPORTING_WINDOW

    fun cards(status: HostsStatus, zone: ZoneId = ZoneId.systemDefault()): List<HostCard> =
        status.hosts.map { card(it, status.now, zone) }
            .sortedWith(compareBy<HostCard>({ rank(it) }, { it.name.lowercase(Locale.ROOT) }, { it.agentId }))

    /** Hosts that need a look come first: not reporting, then with a problem, then the rest. */
    private fun rank(card: HostCard): Int = when {
        card.tone == HostTone.OFF -> 0
        card.alerts.isNotEmpty() || card.tone == HostTone.WARN -> 1
        else -> 2
    }

    fun card(report: HostReport, now: Instant, zone: ZoneId = ZoneId.systemDefault()): HostCard {
        val (badge, tone) = badge(report, now, zone)
        val card = HostCard(
            agentId = report.agentId,
            name = displayName(report),
            badge = badge,
            tone = tone,
            seen = seen(report.receivedAt, now),
        )
        val snapshot = report.snapshot ?: return card
        return withSnapshot(card, snapshot, stale = tone == HostTone.OFF)
    }

    /** The host's own name when it reported one, otherwise its agent's name, otherwise its id. */
    private fun displayName(report: HostReport): String =
        report.snapshot?.host?.takeIf { it.isNotEmpty() } ?: report.agent.ifEmpty { report.agentId }

    /** The card filled in from what the host last said; a [stale] report says it is from the past. */
    private fun withSnapshot(card: HostCard, snapshot: HostSnapshot, stale: Boolean): HostCard = card.copy(
        alerts = alerts(snapshot),
        state = (if (stale) "When it last reported: " else "") + stateWords(snapshot.state, snapshot.busy),
        workers = "${snapshot.busy} of ${snapshot.max} workers in use",
        running = snapshot.running.map(::workerLine).filter { it.isNotEmpty() },
        release = releaseLine(snapshot),
        engines = snapshot.engines.joinToString(", ", transform = ::engineLabel),
        machine = machineLine(snapshot.machine),
        details = detailsLine(snapshot),
    )

    private fun detailsLine(snapshot: HostSnapshot): String = joined(
        listOf(
            if (snapshot.model.isNotEmpty()) "default model ${snapshot.model}" else "",
            if (snapshot.heldClones > 0) "${snapshot.heldClones} kept for unsaved work" else "",
            if (snapshot.outbox > 0) "${snapshot.outbox} replies waiting to post" else "",
        ),
    )

    internal fun badge(report: HostReport, now: Instant, zone: ZoneId): Pair<String, HostTone> {
        val received = report.receivedAt
        return when {
            received == null || report.snapshot == null -> "NO REPORT YET" to HostTone.WARN
            isReporting(received, now) -> "ONLINE" to HostTone.OK
            else -> "NOT REPORTING SINCE ${since(received, now, zone)}" to HostTone.OFF
        }
    }

    /** A time of day for today on the bus's clock, otherwise the day as well. */
    internal fun since(received: Instant, now: Instant, zone: ZoneId): String {
        val at = received.atZone(zone)
        return if (at.toLocalDate() == now.atZone(zone).toLocalDate()) TIME.format(at) else DAY_AND_TIME.format(at)
    }

    internal fun seen(receivedAt: Instant?, now: Instant): String {
        if (receivedAt == null) return "It has not reported to the bus yet."
        val age = Duration.between(receivedAt, now)
        return when {
            age < Duration.ofSeconds(90) -> "reported less than a minute ago"
            age < Duration.ofHours(2) -> "last reported ${age.toMinutes()} minutes ago"
            age < Duration.ofDays(2) -> "last reported ${age.toHours()} hours ago"
            else -> "last reported ${age.toDays()} days ago"
        }
    }

    /** The host's state in words. "online" says only that it takes work, so it reads as idle or running. */
    fun stateWords(state: String, busy: Int): String = when (state) {
        "online" -> if (busy > 0) "Running" else "Idle"
        "paused" -> "Paused: takes no new work"
        "draining" -> "Draining: finishing its work, then stopping"
        "updating" -> "Updating"
        "needs-sign-in" -> "Needs sign-in"
        "needs-fleet" -> "Not in the fleet yet: takes no work"
        "error" -> "In error"
        else -> "State not known"
    }

    internal fun workerLine(worker: HostWorker): String = joined(
        listOf(
            worker.slot,
            worker.engine,
            worker.model,
            durationWords(worker.minutes),
        ),
    )

    internal fun durationWords(minutes: Int): String = when {
        minutes < 60 -> "$minutes min"
        else -> "${minutes / 60} h ${minutes % 60} min"
    }

    internal fun engineLabel(engine: HostEngine): String {
        val named = if (engine.version.isNotEmpty()) "${engine.name} ${engine.version}" else engine.name
        return when (engine.signedIn) {
            true -> "$named, signed in"
            false -> "$named, needs sign-in"
            null -> named
        }
    }

    internal fun releaseLine(snapshot: HostSnapshot): String = joined(
        listOf(
            if (snapshot.version.isNotEmpty()) "release ${snapshot.version}" else "",
            updateWords(snapshot),
            sourceWords(snapshot.releaseSource),
        ),
    )

    /** The update the host has been told about, and when it will take it if it said. */
    private fun updateWords(snapshot: HostSnapshot): String = when {
        snapshot.updateVersion.isEmpty() -> ""
        snapshot.updateWhen.isEmpty() -> "update to ${snapshot.updateVersion} announced"
        else -> "update to ${snapshot.updateVersion} at ${snapshot.updateWhen}"
    }

    // "fleet" is the long-standing default; anything else changes whose repository the host follows.
    private fun sourceWords(releaseSource: String): String =
        if (releaseSource.isEmpty() || releaseSource == "fleet") "" else "updates from $releaseSource"

    internal fun machineLine(machine: HostMachine): String = joined(
        listOf(
            machine.ramFreeGb?.let { "${oneDecimal(it)} GB memory free" }.orEmpty(),
            machine.diskFreeGb?.let { "${oneDecimal(it)} GB disk free" }.orEmpty(),
        ),
    )

    private fun oneDecimal(value: Double): String = String.format(Locale.ROOT, "%.1f", value)

    internal fun alerts(snapshot: HostSnapshot): List<String> = buildList {
        if (snapshot.problemText.isNotEmpty()) add("Problem: ${snapshot.problemText}")
        if (snapshot.busState == "down") add("Problem: the host says it cannot reach the bus.")
        if (snapshot.engines.any { it.signedIn == false }) add("Warning: an agent program needs signing in again.")
    }

    fun summary(cards: List<HostCard>): String {
        if (cards.isEmpty()) return NONE
        val silent = cards.count { it.tone == HostTone.OFF }
        val attention = cards.count { it.tone != HostTone.OFF && (it.alerts.isNotEmpty() || it.tone == HostTone.WARN) }
        val hosts = if (cards.size == 1) "1 host" else "${cards.size} hosts"
        return hosts + note(silent, "not reporting") + note(attention, "needing attention") + "."
    }

    private fun note(count: Int, what: String) = if (count > 0) ", $count $what" else ""

    private fun joined(parts: List<String>) = parts.filter { it.isNotEmpty() }.joinToString("  ·  ")
}
