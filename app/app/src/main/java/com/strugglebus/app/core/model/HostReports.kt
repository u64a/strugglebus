package com.strugglebus.app.core.model

import java.time.Instant
import java.time.OffsetDateTime

/** One agent program (engine) a worker host can run, as the host reported it. */
data class HostEngine(val name: String, val version: String, val signedIn: Boolean?)

/** One worker running on a host, as the host reported it. */
data class HostWorker(val slot: String, val engine: String, val model: String, val minutes: Int)

/** A host's machine figures. A figure the host has not measured yet is null. */
data class HostMachine(val ramFreeGb: Double?, val diskFreeGb: Double?)

/**
 * What a worker host last said about itself (the v2 snapshot, as a device without the operator
 * grant gets it). Everything here is the host's own word: plain display text, never acted on.
 */
data class HostSnapshot(
    val host: String,
    val version: String,
    /** One of [HostReports.KNOWN_STATES], or "unknown" for anything else. */
    val state: String,
    val engines: List<HostEngine>,
    val busy: Int,
    val max: Int,
    val running: List<HostWorker>,
    val heldClones: Int,
    val outbox: Int,
    val problemText: String,
    /** "ok", "down", "unknown" or empty, as the host says it sees the bus. */
    val busState: String,
    val model: String,
    val updateVersion: String,
    val updateWhen: String,
    val releaseSource: String,
    val machine: HostMachine,
)

/**
 * One marked host as the bus knows it. [agentId], [agent] and [receivedAt] are the bus's own;
 * [snapshot] is the host's word, and null until it has reported.
 */
data class HostReport(
    val agentId: String,
    val agent: String,
    val receivedAt: Instant?,
    val snapshot: HostSnapshot?,
)

/** Every marked host, with the bus's clock: how old a report is comes from that alone. */
data class HostsStatus(val now: Instant, val hosts: List<HostReport>)

/**
 * Reads `GET /api/mobile/hosts/status` (StruggleBus 0.2.74 and later) from a parsed JSON tree
 * (maps, lists, strings, numbers, booleans and nulls, as Moshi reads `Any`).
 *
 * The bus's `now` is required: without it there is no way to tell whether a host is reporting.
 * Everything inside a `snapshot` is untrusted: anything missing or of the wrong type becomes an
 * empty value, every text is cut short and stripped of control and formatting characters, and
 * nothing that is not a string is ever turned into text.
 */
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

    private fun report(host: Any?): HostReport = HostReport(
        agentId = text(host, "agent_id"),
        agent = text(host, "agent"),
        receivedAt = time(host, "received_at"),
        snapshot = (property(host, "snapshot") as? Map<*, *>)?.let(::snapshot),
    )

    internal fun snapshot(snapshot: Map<*, *>): HostSnapshot {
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
            machine = HostMachine(
                ramFreeGb = figure(machine, "ram_free_gb"),
                diskFreeGb = figure(machine, "disk_free_gb"),
            ),
        )
    }

    private fun engine(engine: Any?) = HostEngine(
        name = text(engine, "name"),
        version = text(engine, "version"),
        signedIn = property(engine, "signed_in") as? Boolean,
    )

    private fun worker(worker: Any?) = HostWorker(
        slot = text(worker, "slot"),
        engine = text(worker, "engine"),
        model = text(worker, "model"),
        minutes = count(worker, "minutes", 100_000),
    )

    private fun property(parent: Any?, name: String): Any? = (parent as? Map<*, *>)?.get(name)

    private fun items(parent: Any?, name: String, most: Int): List<Any?> =
        (property(parent, name) as? List<*>)?.take(most).orEmpty()

    /** A whole number from 0 to [most]. Anything that is not a finite number is 0. */
    private fun count(parent: Any?, name: String, most: Int): Int {
        val number = (property(parent, name) as? Number)?.toDouble() ?: return 0
        if (!number.isFinite()) return 0
        return number.coerceIn(0.0, most.toDouble()).toInt()
    }

    private fun figure(parent: Any?, name: String): Double? {
        val number = (property(parent, name) as? Number)?.toDouble() ?: return null
        return if (number.isFinite()) number.coerceIn(0.0, 1_000_000_000.0) else null
    }

    private fun time(parent: Any?, name: String): Instant? {
        val value = property(parent, name) as? String ?: return null
        if (value.length > 64) return null
        return runCatching { OffsetDateTime.parse(value).toInstant() }.getOrNull()
            ?: runCatching { Instant.parse(value) }.getOrNull()
    }

    private fun text(parent: Any?, name: String): String = clean(property(parent, name))

    /**
     * A string value as short, single-line display text. Anything that is not a string is empty,
     * so a list or an object never shows as its raw structure. Control and formatting characters
     * (line breaks, direction overrides, zero-width marks) are dropped.
     */
    internal fun clean(value: Any?): String {
        if (value !is String) return ""
        val kept = StringBuilder(minOf(value.length, MAX_TEXT + 1))
        var index = 0
        while (index < value.length && kept.length <= MAX_TEXT * 4) {
            val point = value.codePointAt(index)
            val type = Character.getType(point)
            if (type != Character.CONTROL.toInt() && type != Character.FORMAT.toInt()) kept.appendCodePoint(point)
            index += Character.charCount(point)
        }
        val text = kept.toString().trim()
        if (text.codePointCount(0, text.length) <= MAX_TEXT) return text
        return text.substring(0, text.offsetByCodePoints(0, MAX_TEXT)) + "…"
    }
}
