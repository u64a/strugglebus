package com.strugglebus.shared.model

import kotlin.time.Instant

/** One agent program (engine) a worker host can run, as the host reported it. */
data class HostEngine(val name: String, val version: String, val signedIn: Boolean?)

/**
 * One worker running on a host, as the host reported it. [worker] is its name (e.g. busdev-app1), empty unless the
 * row carries one wholly in its form, as the Windows App reads it. The task it runs and when it started are the
 * operator's: the app never reads them, even if a bus sent them.
 */
data class HostWorker(val slot: String, val engine: String, val model: String, val minutes: Int, val worker: String = "")

/** A host's machine figures. A figure the host has not measured yet is null. */
data class HostMachine(
    val ramFreeGb: Double?,
    val diskFreeGb: Double?,
    val cpuPct: Double? = null,
    /** How much of the memory the machine can commit is in use, in per cent. */
    val commitPct: Double? = null,
)

/** One point of a host's twelve hours of history: only the figures its chart draws. A figure not sent is null. */
data class HostSample(
    val at: Instant,
    val busy: Int,
    val max: Int,
    val cpuPct: Double?,
    val commitPct: Double?,
)

/** A host's samples, oldest first, with the bus's clock. */
data class HostHistory(val now: Instant, val agentId: String, val samples: List<HostSample>)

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
    /** How the host's tasks have ended since it started, in [HostReports.TASK_OUTCOMES] order. */
    val tasks: List<Pair<String, Int>> = emptyList(),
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
 * (maps, lists, strings, numbers, booleans and nulls, as WireJson.decodeTree reads it).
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
    const val MAX_SAMPLES = 5000
    val TASK_OUTCOMES = listOf("finished", "failed", "timed-out", "interrupted", "refused", "yielded", "cancelled")

    /** A worker's name as Windows' StopWorkerLogic accepts it. */
    private val WORKER_NAME = Regex("[A-Za-z0-9_-]{1,64}")

    fun read(answer: Any?): HostsStatus {
        val now = time(answer, "now") ?: error("The bus's answer about hosts has no time.")
        val hosts = items(answer, "hosts", MAX_HOSTS)
            .map(::report)
            .filter { it.agentId.isNotEmpty() }
            .distinctBy { it.agentId }
        return HostsStatus(now, hosts)
    }

    /**
     * Reads `GET /api/mobile/hosts/{agent_id}/status/history`. A sample without a time is left out;
     * a figure that is missing or not a number is null, so a chart leaves a gap rather than a zero.
     */
    fun history(answer: Any?): HostHistory {
        val now = time(answer, "now") ?: error("The bus's answer about a host's history has no time.")
        val samples = items(answer, "samples", MAX_SAMPLES).mapNotNull(::sample).sortedBy { it.at }
        return HostHistory(now, text(answer, "agent_id"), samples)
    }

    private fun sample(sample: Any?): HostSample? {
        val at = time(sample, "received_at") ?: return null
        val workers = property(sample, "workers")
        val machine = property(sample, "machine")
        return HostSample(
            at = at,
            busy = count(workers, "busy", 999),
            max = count(workers, "max", 999),
            cpuPct = figure(machine, "cpu_pct"),
            commitPct = figure(machine, "commit_pct"),
        )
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
                cpuPct = figure(machine, "cpu_pct"),
                commitPct = figure(machine, "commit_pct"),
            ),
            tasks = TASK_OUTCOMES.map { it to count(property(snapshot, "tasks"), it, 10_000_000) },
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
        // As received when it is wholly in its form, else empty: never cut short or cleaned into shape.
        worker = (property(worker, "worker") as? String)?.takeIf { WORKER_NAME.matches(it) }.orEmpty(),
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
        return runCatching { Instant.parse(value) }.getOrNull()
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
            val end = nextCodePointEnd(value, index)
            if (!isControlOrFormat(codePointAt(value, index))) kept.append(value, index, end)
            index = end
        }
        val text = kept.toString().trim()
        var points = 0
        var offset = 0
        while (offset < text.length) {
            if (points == MAX_TEXT) return text.substring(0, offset) + "…"
            offset = nextCodePointEnd(text, offset)
            points++
        }
        return text
    }

    private fun nextCodePointEnd(text: String, index: Int): Int =
        if (text[index].isHighSurrogate() && index + 1 < text.length && text[index + 1].isLowSurrogate()) {
            index + 2
        } else {
            index + 1
        }

    private fun codePointAt(text: String, index: Int): Int {
        val high = text[index]
        if (high.isHighSurrogate() && index + 1 < text.length) {
            val low = text[index + 1]
            if (low.isLowSurrogate()) return ((high.code - 0xD800) shl 10) + (low.code - 0xDC00) + 0x10000
        }
        return high.code
    }

    /**
     * The code point is in Unicode's general category Cc (control) or Cf (format), as Android's
     * Character.getType gives them. The ranges are the Cf entries of the Unicode 13 character
     * database (UnicodeData.txt); Kotlin has no code-point category lookup in common code.
     */
    internal fun isControlOrFormat(point: Int): Boolean {
        if (point <= 0x1F || point in 0x7F..0x9F) return true
        return FORMAT_RANGES.any { point in it }
    }

    private val FORMAT_RANGES = listOf(
        0x00AD..0x00AD, 0x0600..0x0605, 0x061C..0x061C, 0x06DD..0x06DD, 0x070F..0x070F, 0x08E2..0x08E2,
        0x180E..0x180E, 0x200B..0x200F, 0x202A..0x202E, 0x2060..0x2064, 0x2066..0x206F, 0xFEFF..0xFEFF,
        0xFFF9..0xFFFB, 0x110BD..0x110BD, 0x110CD..0x110CD, 0x13430..0x13438, 0x1BCA0..0x1BCA3,
        0x1D173..0x1D17A, 0xE0001..0xE0001, 0xE0020..0xE007F,
    )
}
