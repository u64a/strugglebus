package com.strugglebus.shared.model

import kotlin.time.Instant

/**
 * What `GET /api/mobile/admin/bus-status` says about the bus (StruggleBus 0.2.90 and later,
 * `contracts/bus-status/`): its version, start, database schema, freeze state and updater. Every
 * value is the bus's own: a version, a time, a number or a short code.
 */
data class BusDetails(
    val version: String,
    val releaseId: String,
    /** Null when the bus is not running under `strugglebus serve`. */
    val startedAt: Instant?,
    val schema: Int,
    /** "available" or "frozen" today; kept as sent so a new code still shows. */
    val access: String,
    /** Null when the bus could not read its updater; [updatesUnavailable] then says why. */
    val updates: BusUpdates?,
    /** "updater-unreachable", "not-self-updating" or "timeout" when [updates] is null. */
    val updatesUnavailable: String?,
)

/** The bus's updater: whether it updates by itself, its last check, a newer version, what it is doing, and when it may. */
data class BusUpdates(
    val automatic: Boolean,
    val state: String,
    val lastCheckAt: Instant?,
    val lastCheckResult: String?,
    val availableVersion: String?,
    val operation: BusUpdateOperation?,
    val window: BusUpdateWindow?,
)

/** The updater's operation that is running, or ended within the last hour. */
data class BusUpdateOperation(val action: String, val phase: String, val finishedAt: Instant?)

/** When the bus may update itself: the days, the start time (HH:mm) and the time zone they are in. */
data class BusUpdateWindow(val days: List<String>, val start: String, val timezone: String)
