package com.strugglebus.shared.ui.port

// STAND-IN until busdev-app1's port of HostReports and HostsLogic lands on app/ipad-shared
// (B-144-1). The same reading and words as app/app's HostReports and HostsLogic. Delete this file
// and switch the imports when app1's version lands.

import kotlin.math.roundToLong
import kotlin.time.Duration
import kotlin.time.Duration.Companion.days
import kotlin.time.Duration.Companion.hours
import kotlin.time.Duration.Companion.seconds
import kotlin.time.Instant
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime

data class HostEngine(val name: String, val version: String, val signedIn: Boolean?)

data class HostWorker(val slot: String, val engine: String, val model: String, val minutes: Int)

data class HostMachine(val ramFreeGb: Double?, val diskFreeGb: Double?)

/** What a worker host last said about itself. Everything here is the host's own word: display text only. */
data class HostSnapshot(
    val host: String,
    val version: String,
    val state: String,
    val engines: List<HostEngine>,
    val busy: Int,
    val max: Int,
    val running: List<HostWorker>,
    val heldClones: Int,
    val outbox: Int,
    val problemText: String,
    val busState: String,
    val model: String,
    val updateVersion: String,
    val updateWhen: String,
    val releaseSource: String,
    val machine: HostMachine,
)

data class HostReport(val agentId: String, val agent: String, val receivedAt: Instant?, val snapshot: HostSnapshot?)

/** Every marked host, with the bus's clock: how old a report is comes from that alone. */
data class HostsStatus(val now: Instant, val hosts: List<HostReport>)

/** Reads `GET /api/mobile/hosts/status` from a parsed JSON tree. Everything in a snapshot is untrusted. */
object HostReports {
    val KNOWN_STATES = setOf("online", "paused", "draining", "needs-sign-in", "needs-fleet", "updating", "error")
    const val MAX_TEXT = 120
    const val MAX_HOSTS = 100
    const val MAX_ENGINES = 8
    const val MAX_RUNNING = 64

    fun read(answer: Any?): HostsStatus {
        val now = time(answer, "now") ?: error("The bus's answer about hosts has no time.")
        val hosts = items(answer, "hosts", MAX_HOSTS)
            .map(::report)
            .filter { it.agentId.isNotEmpty() }
            .distinctBy { it.agentId }
        return HostsStatus(now, hosts)
    }

    private fun report(host: Any?) = HostReport(
        agentId = text(host, "agent_id"),
        agent = text(host, "agent"),
        receivedAt = time(host, "received_at"),
        snapshot = (property(host, "snapshot") as? Map<*, *>)?.let(::snapshot),
    )

    private fun snapshot(snapshot: Map<*, *>): HostSnapshot {
        val workers = property(snapshot, "workers")
        val update = property(snapshot, "update")
        val machine = property(snapshot, "machine")
        return HostSnapshot(
            host = text(snapshot, "host"),
            version = text(snapshot, "version"),
            state = text(snapshot, "state").takeIf { it in KNOWN_STATES } ?: "unknown",
            engines = items(snapshot, "engines", MAX_ENGINES).map(::engine).filter { it.name.isNotEmpty() },
            busy = count(workers, "busy", 999),
            max = count(workers, "max", 999),
            running = items(workers, "running", MAX_RUNNING).filterIsInstance<Map<*, *>>().map(::worker),
            heldClones = count(snapshot, "held_clones", 9_999),
            outbox = count(snapshot, "outbox", 9_999),
            problemText = text(property(snapshot, "problem"), "text"),
            busState = text(property(snapshot, "bus"), "state"),
            model = text(snapshot, "model"),
            updateVersion = text(update, "version"),
            updateWhen = text(update, "when"),
            releaseSource = text(property(snapshot, "release"), "source"),
            machine = HostMachine(figure(machine, "ram_free_gb"), figure(machine, "disk_free_gb")),
        )
    }

    private fun engine(engine: Any?) =
        HostEngine(text(engine, "name"), text(engine, "version"), property(engine, "signed_in") as? Boolean)

    private fun worker(worker: Any?) =
        HostWorker(text(worker, "slot"), text(worker, "engine"), text(worker, "model"), count(worker, "minutes", 100_000))

    private fun property(parent: Any?, name: String): Any? = (parent as? Map<*, *>)?.get(name)

    private fun items(parent: Any?, name: String, most: Int): List<Any?> =
        (property(parent, name) as? List<*>)?.take(most).orEmpty()

    private fun count(parent: Any?, name: String, most: Int): Int {
        val number = (property(parent, name) as? Number)?.toDouble() ?: return 0
        if (!number.isFinite()) return 0
        return number.coerceIn(0.0, most.toDouble()).toInt()
    }

    private fun figure(parent: Any?, name: String): Double? {
        val number = (property(parent, name) as? Number)?.toDouble() ?: return null
        return if (number.isFinite()) number.coerceIn(0.0, 1_000_000_000.0) else null
    }

    private fun time(parent: Any?, name: String): Instant? = parseInstant(property(parent, name) as? String)

    private fun text(parent: Any?, name: String): String = clean(property(parent, name))

    /** A string as short single-line display text, without control or formatting characters. */
    fun clean(value: Any?): String {
        if (value !is String) return ""
        val kept = StringBuilder()
        var index = 0
        while (index < value.length && kept.length <= MAX_TEXT * 4) {
            val c = value[index]
            if (c.isHighSurrogate() && index + 1 < value.length && value[index + 1].isLowSurrogate()) {
                // Plane 14 (U+E0000 to U+E03FF) holds the invisible tag characters.
                if (c.code != 0xDB40) kept.append(c).append(value[index + 1])
                index += 2
                continue
            }
            if (c.category != CharCategory.CONTROL && c.category != CharCategory.FORMAT && !c.isSurrogate()) kept.append(c)
            index += 1
        }
        val text = kept.toString().trim()
        val end = offsetOfCodePoint(text, MAX_TEXT) ?: return text
        return text.substring(0, end) + "…"
    }

    /** Where the [count]th code point starts, or null when the text is no longer than that. */
    private fun offsetOfCodePoint(text: String, count: Int): Int? {
        var index = 0
        var seen = 0
        while (index < text.length) {
            if (seen == count) return index
            index += if (text[index].isHighSurrogate() && index + 1 < text.length) 2 else 1
            seen += 1
        }
        return null
    }
}

enum class HostTone { OK, WARN, OFF }

/** One host on the Hosts screen: plain text only, worked out from the bus's answer. */
data class HostCard(
    val agentId: String,
    val name: String,
    val badge: String,
    val tone: HostTone,
    val seen: String,
    val alerts: List<String> = emptyList(),
    val state: String = "",
    val workers: String = "",
    val running: List<String> = emptyList(),
    val release: String = "",
    val engines: String = "",
    val machine: String = "",
    val details: String = "",
)

object HostsLogic {
    val REPORTING_WINDOW: Duration = 150.seconds
    const val REFRESH_EVERY_MILLIS = 30_000L
    const val UNSUPPORTED = "Worker host status needs StruggleBus 0.2.74 or later."
    const val NONE = "No worker hosts are marked on this bus yet."
    private val MONTHS = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    fun isReporting(receivedAt: Instant?, now: Instant): Boolean =
        receivedAt != null && receivedAt <= now + REPORTING_WINDOW && now - receivedAt <= REPORTING_WINDOW

    fun cards(status: HostsStatus, zone: TimeZone): List<HostCard> =
        status.hosts.map { card(it, status.now, zone) }
            .sortedWith(compareBy<HostCard>({ rank(it) }, { it.name.lowercase() }, { it.agentId }))

    private fun rank(card: HostCard): Int = when {
        card.tone == HostTone.OFF -> 0
        card.alerts.isNotEmpty() || card.tone == HostTone.WARN -> 1
        else -> 2
    }

    fun card(report: HostReport, now: Instant, zone: TimeZone): HostCard {
        val (badge, tone) = badge(report, now, zone)
        val card = HostCard(
            agentId = report.agentId,
            name = report.snapshot?.host?.takeIf { it.isNotEmpty() } ?: report.agent.ifEmpty { report.agentId },
            badge = badge,
            tone = tone,
            seen = seen(report.receivedAt, now),
        )
        val snapshot = report.snapshot ?: return card
        val stale = tone == HostTone.OFF
        return card.copy(
            alerts = alerts(snapshot),
            state = (if (stale) "When it last reported: " else "") + stateWords(snapshot.state, snapshot.busy),
            workers = "${snapshot.busy} of ${snapshot.max} workers in use",
            running = snapshot.running.map(::workerLine).filter { it.isNotEmpty() },
            release = releaseLine(snapshot),
            engines = snapshot.engines.joinToString(", ", transform = ::engineLabel),
            machine = machineLine(snapshot.machine),
            details = joined(
                listOf(
                    if (snapshot.model.isNotEmpty()) "default model ${snapshot.model}" else "",
                    if (snapshot.heldClones > 0) "${snapshot.heldClones} kept for unsaved work" else "",
                    if (snapshot.outbox > 0) "${snapshot.outbox} replies waiting to post" else "",
                ),
            ),
        )
    }

    fun badge(report: HostReport, now: Instant, zone: TimeZone): Pair<String, HostTone> {
        val received = report.receivedAt
        return when {
            received == null || report.snapshot == null -> "NO REPORT YET" to HostTone.WARN
            isReporting(received, now) -> "ONLINE" to HostTone.OK
            else -> "NOT REPORTING SINCE ${since(received, now, zone)}" to HostTone.OFF
        }
    }

    fun since(received: Instant, now: Instant, zone: TimeZone): String {
        val at = received.toLocalDateTime(zone)
        val time = "${two(at.hour)}:${two(at.minute)}"
        return if (at.date == now.toLocalDateTime(zone).date) time else "${at.day} ${MONTHS[at.month.ordinal]} $time"
    }

    fun seen(receivedAt: Instant?, now: Instant): String {
        if (receivedAt == null) return "It has not reported to the bus yet."
        val age = now - receivedAt
        return when {
            age < 90.seconds -> "reported less than a minute ago"
            age < 2.hours -> "last reported ${age.inWholeMinutes} minutes ago"
            age < 2.days -> "last reported ${age.inWholeHours} hours ago"
            else -> "last reported ${age.inWholeDays} days ago"
        }
    }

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

    fun workerLine(worker: HostWorker): String =
        joined(listOf(worker.slot, worker.engine, worker.model, durationWords(worker.minutes)))

    fun durationWords(minutes: Int): String =
        if (minutes < 60) "$minutes min" else "${minutes / 60} h ${minutes % 60} min"

    fun engineLabel(engine: HostEngine): String {
        val named = if (engine.version.isNotEmpty()) "${engine.name} ${engine.version}" else engine.name
        return when (engine.signedIn) {
            true -> "$named, signed in"
            false -> "$named, needs sign-in"
            null -> named
        }
    }

    fun releaseLine(snapshot: HostSnapshot): String = joined(
        listOf(
            if (snapshot.version.isNotEmpty()) "release ${snapshot.version}" else "",
            when {
                snapshot.updateVersion.isEmpty() -> ""
                snapshot.updateWhen.isEmpty() -> "update to ${snapshot.updateVersion} announced"
                else -> "update to ${snapshot.updateVersion} at ${snapshot.updateWhen}"
            },
            if (snapshot.releaseSource.isEmpty() || snapshot.releaseSource == "fleet") "" else "updates from ${snapshot.releaseSource}",
        ),
    )

    fun machineLine(machine: HostMachine): String = joined(
        listOf(
            machine.ramFreeGb?.let { "${oneDecimal(it)} GB memory free" }.orEmpty(),
            machine.diskFreeGb?.let { "${oneDecimal(it)} GB disk free" }.orEmpty(),
        ),
    )

    fun alerts(snapshot: HostSnapshot): List<String> = buildList {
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

    private fun oneDecimal(value: Double): String {
        val tenths = (value * 10).roundToLong()
        return "${tenths / 10}.${tenths % 10}"
    }

    private fun two(value: Int) = value.toString().padStart(2, '0')

    private fun joined(parts: List<String>) = parts.filter { it.isNotEmpty() }.joinToString("  ·  ")
}
