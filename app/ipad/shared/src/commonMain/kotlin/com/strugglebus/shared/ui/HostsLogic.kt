package com.strugglebus.shared.ui

import com.strugglebus.shared.model.HostEngine
import com.strugglebus.shared.model.HostMachine
import com.strugglebus.shared.model.HostReport
import com.strugglebus.shared.model.HostSnapshot
import com.strugglebus.shared.model.HostWorker
import com.strugglebus.shared.model.HostsStatus
import kotlin.math.roundToInt
import kotlin.time.Duration
import kotlin.time.Duration.Companion.days
import kotlin.time.Duration.Companion.hours
import kotlin.time.Duration.Companion.seconds
import kotlin.time.Instant
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime

/** The state pill's colour, as the Windows App's: OK, QUIET (muted), WARN, and OFF for a host that is not reporting. */
enum class HostTone { OK, QUIET, WARN, OFF }

/**
 * One running worker in the details (the Windows App's HostWorkerBlock): its name (the slot when the host does not
 * say), engine and model, and how long. Windows also shows the task; the bus keeps that for the operator.
 */
data class HostWorkerRow(val name: String, val engine: String, val running: String)

/** One engine in the details: its name and version, and whether the host says it is signed in (null: it did not say). */
data class HostEngineRow(val name: String, val version: String, val signedIn: Boolean?) {
    val signIn: String get() = when (signedIn) {
        true -> "Signed in"
        false -> "Not signed in"
        null -> ""
    }
}

/** A labelled fact in the details (the Windows App's HostFact): "Default model", "claude-opus". */
data class HostFact(val label: String, val value: String)

/** One host on the Hosts tab: plain text only, worked out from the bus's answer. */
data class HostCard(
    val agentId: String,
    val name: String,
    /** The state pill: "Running", "Paused", "Not reporting", … Whether it reports comes from the bus's clock alone. */
    val badge: String,
    val tone: HostTone,
    val seen: String,
    /** For a host that is not reporting: since when, on the bus's clock. Empty otherwise. */
    val since: String = "",
    /** Problems and warnings, one per entry, shown first in the details. */
    val alerts: List<String> = emptyList(),
    /** Beside the pill in the list: "Problem", "Warning" or empty. */
    val marker: String = "",
    /** The host's state in words, e.g. "Paused: takes no new work". */
    val state: String = "",
    val hasReport: Boolean = false,
    val busy: Int = 0,
    val max: Int = 0,
    /** Above the worker rows: "3 of 4 workers busy". */
    val workers: String = "",
    val workerRows: List<HostWorkerRow> = emptyList(),
    /** Under the workers, as Windows: "Since it started: 12 finished, 1 failed". */
    val tasks: String = "",
    val engineRows: List<HostEngineRow> = emptyList(),
    /** Memory free as a figure, "9.5 GB", or empty when the host did not say. */
    val memory: String = "",
    val machine: List<HostFact> = emptyList(),
    /** Under the chart: "CPU 64%  ·  Memory 35% in use  ·  88.0 GB free  ·  Disk 1.7 TB free". */
    val machineNow: String = "",
    val version: String = "",
    val release: List<HostFact> = emptyList(),
    val facts: List<HostFact> = emptyList(),
) {
    /** Its figures are current: it has reported and has not stopped. */
    val isCurrent: Boolean get() = hasReport && tone != HostTone.OFF

    /** The list's workers figure, as the Windows App's: "3 / 4", or "n/a" when not current. */
    val busyText: String get() = if (isCurrent) "$busy / $max" else HostsLogic.NOT_KNOWN

    /** How full the workers bar is, 0 to 1. Empty when not current. */
    val busyShare: Float get() = if (isCurrent && max > 0) (busy.toFloat() / max).coerceIn(0f, 1f) else 0f

    val memoryText: String get() = if (isCurrent && memory.isNotEmpty()) "$memory free" else ""
    val versionText: String get() = version.ifEmpty { HostsLogic.NOT_KNOWN }
    val needsLook: Boolean get() = HostsLogic.needsLook(this)
}

/** How the list is sorted. [ATTENTION] is the page's own order, as on Windows. */
enum class HostSort(val label: String) {
    ATTENTION("Needs a look"),
    STATE("State"),
    WORKERS("Workers"),
    NAME("Name"),
}

/** Pure decisions for the Hosts tab, kept apart from the screen so they can be tested. A port of the Windows HostsPage. */
object HostsLogic {
    /** A host reports every minute, so two and a half minutes of silence means it has stopped. */
    val REPORTING_WINDOW: Duration = 150.seconds
    const val REFRESH_EVERY_MILLIS = 30_000L
    const val UNSUPPORTED = "Worker host status needs StruggleBus 0.2.74 or later."
    const val NONE = "No worker hosts are marked on this bus yet."
    const val NO_WORKERS = "No workers running."
    const val TASKS_ON_WINDOWS = "The task each worker runs is shown in the Windows App."
    const val NOT_KNOWN = "n/a"

    private val NINETY_SECONDS = 90.seconds
    private val TWO_HOURS = 2.hours
    private val TWO_DAYS = 2.days

    /** Whether a host is reporting: the bus's receipt time against the bus's own clock, nothing the host says. */
    fun isReporting(receivedAt: Instant?, now: Instant): Boolean =
        receivedAt != null && receivedAt <= now + REPORTING_WINDOW &&
            now - receivedAt <= REPORTING_WINDOW

    fun cards(status: HostsStatus, zone: TimeZone = TimeZone.currentSystemDefault()): List<HostCard> =
        sorted(status.hosts.map { card(it, status.now, zone) }, HostSort.ATTENTION)

    /** Not reporting, not reported yet, with a problem or warning, or in a state nobody chose. Paused, draining and updating are as told. */
    fun needsLook(card: HostCard): Boolean =
        card.alerts.isNotEmpty() || card.tone == HostTone.OFF ||
            (card.tone == HostTone.WARN && card.badge !in CHOSEN_BADGES)

    /** States a person chose or that pass by themselves: a host in one of them does not need a look for that. */
    private val CHOSEN_BADGES = setOf("Paused", "Draining", "Updating")

    fun sorted(cards: List<HostCard>, sort: HostSort): List<HostCard> {
        val byName = compareBy<HostCard>({ it.name.lowercase() }, { it.agentId })
        return when (sort) {
            HostSort.ATTENTION -> cards.sortedWith(compareBy<HostCard> { rank(it) }.then(byName))
            HostSort.STATE -> cards.sortedWith(compareBy<HostCard>({ toneRank(it.tone) }, { it.badge }).then(byName))
            HostSort.WORKERS -> cards.sortedWith(compareByDescending<HostCard> { if (it.isCurrent) it.busy else -1 }.then(byName))
            HostSort.NAME -> cards.sortedWith(byName)
        }
    }

    /** Hosts that need a look come first: not reporting, then with a problem or an unchosen state, then the rest. */
    private fun rank(card: HostCard): Int = when {
        card.tone == HostTone.OFF -> 0
        card.needsLook -> 1
        else -> 2
    }

    private fun toneRank(tone: HostTone): Int = when (tone) {
        HostTone.OFF -> 0
        HostTone.WARN -> 1
        HostTone.OK -> 2
        HostTone.QUIET -> 3
    }

    fun card(report: HostReport, now: Instant, zone: TimeZone = TimeZone.currentSystemDefault()): HostCard {
        val (badge, tone) = badge(report, now)
        val received = report.receivedAt
        val card = HostCard(
            agentId = report.agentId,
            name = displayName(report),
            badge = badge,
            tone = tone,
            seen = seen(received, now),
            since = if (tone == HostTone.OFF && received != null) "Not reporting since ${since(received, now, zone)}" else "",
        )
        val snapshot = report.snapshot ?: return card
        return withSnapshot(card, snapshot, stale = tone == HostTone.OFF)
    }

    /** The host's own name when it reported one, otherwise its agent's name, otherwise its id. */
    private fun displayName(report: HostReport): String =
        report.snapshot?.host?.takeIf { it.isNotEmpty() } ?: report.agent.ifEmpty { report.agentId }

    /** The card filled in from what the host last said; a [stale] report says it is from the past. */
    private fun withSnapshot(card: HostCard, snapshot: HostSnapshot, stale: Boolean): HostCard {
        val alerts = alerts(snapshot)
        return card.copy(
            alerts = alerts,
            marker = marker(alerts),
            state = (if (stale) "When it last reported: " else "") + stateWords(snapshot.state, snapshot.busy),
            hasReport = true,
            busy = snapshot.busy,
            max = snapshot.max,
            workers = (if (stale) "When it last reported: " else "") + "${snapshot.busy} of ${snapshot.max} workers busy",
            workerRows = snapshot.running.map(::workerRow),
            tasks = tasksLine(snapshot.tasks),
            engineRows = snapshot.engines.map(::engineRow),
            memory = snapshot.machine.ramFreeGb?.let(::size).orEmpty(),
            machine = machineFacts(snapshot.machine),
            machineNow = machineNow(snapshot.machine),
            version = snapshot.version,
            release = releaseFacts(snapshot),
            facts = facts(snapshot),
        )
    }

    /**
     * The state pill. Whether the host is reporting comes from the bus's clock; what it is doing comes from the host.
     * "online" says only that it takes work, so it reads as Running or Idle.
     */
    internal fun badge(report: HostReport, now: Instant): Pair<String, HostTone> {
        val snapshot = report.snapshot
        return when {
            report.receivedAt == null || snapshot == null -> "No report yet" to HostTone.WARN
            !isReporting(report.receivedAt, now) -> "Not reporting" to HostTone.OFF
            else -> when (snapshot.state) {
                "online" -> if (snapshot.busy > 0) "Running" to HostTone.OK else "Idle" to HostTone.QUIET
                "paused" -> "Paused" to HostTone.WARN
                "draining" -> "Draining" to HostTone.WARN
                "updating" -> "Updating" to HostTone.WARN
                "needs-sign-in" -> "Needs sign-in" to HostTone.WARN
                "needs-fleet" -> "Not in the fleet yet" to HostTone.WARN
                "error" -> "In error" to HostTone.WARN
                else -> "Unknown state" to HostTone.WARN
            }
        }
    }

    /** A time of day for today on the bus's clock, otherwise the day as well. */
    internal fun since(received: Instant, now: Instant, zone: TimeZone): String {
        val at = received.toLocalDateTime(zone)
        return if (at.date == now.toLocalDateTime(zone).date) DisplayFormat.hourMinute(at) else DisplayFormat.dayMonthTime(at)
    }

    internal fun seen(receivedAt: Instant?, now: Instant): String {
        if (receivedAt == null) return "It has not reported to the bus yet."
        val age = now - receivedAt
        return when {
            age < NINETY_SECONDS -> "reported less than a minute ago"
            age < TWO_HOURS -> "last reported ${age.inWholeMinutes} minutes ago"
            age < TWO_DAYS -> "last reported ${age.inWholeHours} hours ago"
            else -> "last reported ${age.inWholeDays} days ago"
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

    /** As the Windows App's worker block: the worker's name, else its slot; the engine and model; how long it has run. */
    internal fun workerRow(worker: HostWorker): HostWorkerRow = HostWorkerRow(
        name = worker.worker.ifEmpty { worker.slot }.ifEmpty { "worker" },
        engine = listOf(worker.engine, worker.model).filter { it.isNotEmpty() }.joinToString(" · "),
        running = "running ${durationWords(worker.minutes)}",
    )
    /** How the host's tasks have ended since it started. Outcomes that have not happened are left out. */
    internal fun tasksLine(tasks: List<Pair<String, Int>>): String {
        if (tasks.isEmpty()) return ""
        val ended = tasks.filter { it.second > 0 }.map { "${it.second} ${it.first.replace('-', ' ')}" }
        return if (ended.isEmpty()) "No tasks have ended since it started." else "Since it started: " + ended.joinToString(", ")
    }

    internal fun durationWords(minutes: Int): String = when {
        minutes < 60 -> "$minutes min"
        else -> "${minutes / 60} h ${minutes % 60} min"
    }

    internal fun engineRow(engine: HostEngine): HostEngineRow = HostEngineRow(engine.name, engine.version, engine.signedIn)

    internal fun machineFacts(machine: HostMachine): List<HostFact> = listOf(
        HostFact("CPU", machine.cpuPct?.let(::percent).orEmpty()),
        HostFact("Memory in use", machine.commitPct?.let(::percent).orEmpty()),
        HostFact("Memory free", machine.ramFreeGb?.let(::size).orEmpty()),
        HostFact("Disk free", machine.diskFreeGb?.let(::size).orEmpty()),
    ).filter { it.value.isNotEmpty() }

    /** The figures now, under the chart. Those the host did not measure are left out. */
    internal fun machineNow(machine: HostMachine): String = joined(
        listOf(
            machine.cpuPct?.let { "CPU ${percent(it)}" }.orEmpty(),
            joined(
                listOf(
                    machine.commitPct?.let { "Memory ${percent(it)} in use" }.orEmpty(),
                    machine.ramFreeGb?.let { (if (machine.commitPct == null) "Memory " else "") + "${size(it)} free" }.orEmpty(),
                ),
            ),
            machine.diskFreeGb?.let { "Disk ${size(it)} free" }.orEmpty(),
        ),
    )

    /** A whole per cent: "64%". */
    internal fun percent(value: Double): String = "${value.coerceIn(0.0, 100.0).roundToInt()}%"

    /** Gigabytes as "9.5 GB", or "1.7 TB" from a thousand. */
    internal fun size(gb: Double): String =
        if (gb >= 1000) "${DisplayFormat.oneDecimal(gb / 1000)} TB" else "${DisplayFormat.oneDecimal(gb)} GB"

    /** The machine's figures in one line, as Android's card showed them. */
    internal fun machineLine(machine: HostMachine): String = joined(
        listOf(
            machine.ramFreeGb?.let { "${DisplayFormat.oneDecimal(it)} GB memory free" }.orEmpty(),
            machine.diskFreeGb?.let { "${DisplayFormat.oneDecimal(it)} GB disk free" }.orEmpty(),
        ),
    )

    /** The release it runs, the update it has been told about, and, unless it is the fleet's, where it takes them from. */
    internal fun releaseFacts(snapshot: HostSnapshot): List<HostFact> = listOf(
        HostFact("Release", snapshot.version),
        HostFact(
            "Update ready",
            when {
                snapshot.updateVersion.isEmpty() -> ""
                snapshot.updateWhen.isEmpty() -> snapshot.updateVersion
                else -> "${snapshot.updateVersion} (${snapshot.updateWhen})"
            },
        ),
        // "fleet" is the long-standing default; anything else changes whose repository the host follows.
        HostFact("Updates from", snapshot.releaseSource.takeUnless { it == "fleet" }.orEmpty()),
    ).filter { it.value.isNotEmpty() }

    /** The facts the old card's small grey line held, in plain words. Those the host did not report are left out. */
    internal fun facts(snapshot: HostSnapshot): List<HostFact> = listOf(
        HostFact("Default model", snapshot.model),
        HostFact(
            "Kept for unsaved work",
            when (snapshot.heldClones) {
                0 -> ""
                1 -> "1 worker folder"
                else -> "${snapshot.heldClones} worker folders"
            },
        ),
        HostFact("Messages waiting to send", if (snapshot.outbox > 0) "${snapshot.outbox}" else ""),
    ).filter { it.value.isNotEmpty() }

    internal fun alerts(snapshot: HostSnapshot): List<String> = buildList {
        if (snapshot.problemText.isNotEmpty()) add("Problem: ${snapshot.problemText}")
        if (snapshot.busState == "down") add("Problem: the host says it cannot reach the bus.")
        if (snapshot.engines.any { it.signedIn == false }) add("Warning: an agent program needs signing in again.")
    }

    private fun marker(alerts: List<String>): String = when {
        alerts.any { it.startsWith("Problem") } -> "Problem"
        alerts.isNotEmpty() -> "Warning"
        else -> ""
    }

    fun summary(cards: List<HostCard>): String {
        if (cards.isEmpty()) return NONE
        val silent = cards.count { it.tone == HostTone.OFF }
        val attention = cards.count { it.tone != HostTone.OFF && it.needsLook }
        val hosts = if (cards.size == 1) "1 host" else "${cards.size} hosts"
        return hosts + note(silent, "not reporting") + note(attention, "needing attention") + "."
    }

    private fun note(count: Int, what: String) = if (count > 0) ", $count $what" else ""

    private fun joined(parts: List<String>) = parts.filter { it.isNotEmpty() }.joinToString("  ·  ")
}
