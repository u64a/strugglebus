package com.strugglebus.shared.ui

import kotlin.time.Duration
import kotlin.time.Instant
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime

/**
 * What `GET /api/mobile/admin/bus-status` answers (contracts/bus-status). Every value is the bus's
 * own: a version, a time, a number or a short code. [updates] is null when the bus could not read
 * its updater, and [updatesUnavailable] then says why.
 */
data class BusStatusReport(
    val version: String,
    val releaseId: String,
    val startedAt: Instant?,
    val schema: Int,
    val access: String,
    val updates: BusStatusUpdates?,
    val updatesUnavailable: String?,
)

data class BusStatusUpdates(
    val automatic: Boolean,
    val state: String,
    val lastCheckAt: Instant?,
    val lastCheckResult: String?,
    val availableVersion: String?,
    val operation: BusStatusOperation?,
    val window: BusStatusWindow?,
)

data class BusStatusOperation(val action: String, val phase: String, val finishedAt: Instant?)

data class BusStatusWindow(val days: List<String>, val start: String, val timezone: String)

/** One line of the Status screen: what it is, and what the bus says, in words. */
data class BusStatusRow(val label: String, val value: String)

data class BusStatusView(
    val about: List<BusStatusRow>,
    val updates: List<BusStatusRow>,
    val updatesUnavailable: String?,
)

/**
 * A port of the Windows App's BusStatusLogic (Admin, Bus status, B-140b): the bus's codes turned
 * into rows of plain text, with the same words. A code this app does not know is shown as itself.
 */
object BusStatusLogic {
    const val VERSION = "Version"
    const val RUNNING_SINCE = "Running since"
    const val SCHEMA = "Database schema"
    const val ACCESS = "Access"
    const val AUTOMATIC = "Automatic updates"
    const val LAST_CHECK = "Last check"
    const val NEWER_VERSION = "Newer version"
    const val IN_PROGRESS = "Update in progress"
    const val WINDOW = "Update window"

    /** What a bus older than the status route (0.2.90) gets instead of the rows (it answers 404). */
    const val TOO_OLD = "Full status needs bus 0.2.90 or later."

    private val UNAVAILABLE = mapOf(
        "updater-unreachable" to "the service didn't answer",
        "not-self-updating" to "this bus doesn't update itself",
        "timeout" to "the service took too long to answer",
    )

    private val CHECK_RESULTS = mapOf(
        "up-to-date" to "Up to date",
        "update-available" to "A newer version is available",
        "blocked" to "A newer version is held back",
        "incomplete" to "Couldn't finish",
        "updated" to "Updated",
        "off" to "Updates are off",
        "source-unreachable" to "Couldn't reach the release source",
        "release-refused" to "The release was refused",
        "install-failed" to "Install failed",
        "check-failed" to "Check failed",
        "unknown" to "Result not known",
    )

    private val ACTIONS = mapOf(
        "check" to "Checking for a new version",
        "prepare" to "Preparing an update",
        "install" to "Installing an update",
    )

    private val PHASES = mapOf(
        "accepted" to "waiting to start",
        "running" to "running",
        "succeeded" to "finished",
        "failed" to "failed",
        "interrupted" to "interrupted",
    )

    private val DAYS = mapOf("daily" to "Every day")

    private val MONTHS = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    fun view(status: BusStatusReport, now: Instant, zone: TimeZone): BusStatusView = BusStatusView(
        about = about(status, now, zone),
        updates = status.updates?.let { updates(it, zone) }.orEmpty(),
        updatesUnavailable = if (status.updates == null) updatesUnavailableText(status.updatesUnavailable) else null,
    )

    fun about(status: BusStatusReport, now: Instant, zone: TimeZone): List<BusStatusRow> = listOf(
        BusStatusRow(VERSION, versionText(status.version, status.releaseId)),
        BusStatusRow(RUNNING_SINCE, running(status.startedAt, now, zone)),
        BusStatusRow(SCHEMA, status.schema.toString()),
        BusStatusRow(ACCESS, accessText(status.access)),
    )

    fun updates(updates: BusStatusUpdates, zone: TimeZone): List<BusStatusRow> = listOf(
        BusStatusRow(AUTOMATIC, if (updates.automatic) "On" else "Off"),
        BusStatusRow(LAST_CHECK, lastCheckText(updates.lastCheckAt, updates.lastCheckResult, zone)),
        BusStatusRow(NEWER_VERSION, updates.availableVersion ?: "None"),
        BusStatusRow(IN_PROGRESS, operationText(updates.operation, zone)),
        BusStatusRow(WINDOW, windowText(updates.window)),
    )

    /** "0.2.90", with the release after it when the bus was installed from a release named otherwise. */
    fun versionText(version: String, releaseId: String): String =
        if (releaseId.isEmpty() || releaseId == version) version else "$version (release $releaseId)"

    fun accessText(access: String): String = when (access) {
        "available" -> "Open"
        "frozen" -> "Frozen"
        else -> access
    }

    /** "8 Dec 2026 at 19:00, for 3 days 4 hours"; "Not known" when the bus did not say. */
    fun running(startedAt: Instant?, now: Instant, zone: TimeZone): String =
        if (startedAt == null) "Not known" else "${whenText(startedAt, zone)}, for ${duration(now - startedAt)}"

    /** A local date and time: "8 Dec 2026 at 19:00". */
    fun whenText(moment: Instant, zone: TimeZone): String {
        val local = moment.toLocalDateTime(zone)
        return "${local.day} ${MONTHS[local.month.ordinal]} ${local.year} at ${two(local.hour)}:${two(local.minute)}"
    }

    /** "3 days 4 hours", "2 hours 5 minutes", "1 minute", "less than a minute": the two largest units. */
    fun duration(span: Duration): String {
        val minutes = span.inWholeMinutes
        if (minutes < 1) return "less than a minute"
        if (minutes < 60) return count(minutes, "minute")
        val hours = span.inWholeHours
        if (hours < 24) return pair(count(hours, "hour"), minutes % 60, "minute")
        return pair(count(span.inWholeDays, "day"), hours % 24, "hour")
    }

    /** "8 Dec 2026 at 12:00: Up to date"; "Never" when the updater has not checked. */
    fun lastCheckText(at: Instant?, result: String?, zone: TimeZone): String {
        val words = result?.let { word(CHECK_RESULTS, it) }
        if (at == null) return words ?: "Never"
        return if (words == null) whenText(at, zone) else "${whenText(at, zone)}: $words"
    }

    /** "Installing an update: running"; "None" when the updater is doing nothing. */
    fun operationText(operation: BusStatusOperation?, zone: TimeZone): String {
        if (operation == null) return "None"
        val text = "${word(ACTIONS, operation.action)}: ${word(PHASES, operation.phase)}"
        return operation.finishedAt?.let { "$text, ${whenText(it, zone)}" } ?: text
    }

    /** "Every day from 02:00, Australia/Brisbane time"; "Not set" when the bus has no window. */
    fun windowText(window: BusStatusWindow?): String {
        if (window == null) return "Not set"
        val days = if (window.days.isEmpty()) "No days" else window.days.joinToString(", ") { word(DAYS, it) }
        return "$days from ${window.start}, ${window.timezone} time"
    }

    /** The one line shown instead of the update rows when the bus could not read its updater. */
    fun updatesUnavailableText(code: String?): String =
        "The bus couldn't read its update service right now (${code?.let { word(UNAVAILABLE, it) } ?: "no reason given"})."

    /** "Read at 07:52:18". */
    fun readAt(at: Instant, zone: TimeZone): String {
        val local = at.toLocalDateTime(zone)
        return "Read at ${two(local.hour)}:${two(local.minute)}:${two(local.second)}"
    }

    private fun pair(first: String, second: Long, unit: String) = if (second == 0L) first else "$first ${count(second, unit)}"

    private fun count(count: Long, unit: String) = "$count $unit${if (count == 1L) "" else "s"}"

    private fun two(value: Int) = value.toString().padStart(2, '0')

    private fun word(words: Map<String, String>, code: String) = words[code] ?: code
}
