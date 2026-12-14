package com.strugglebus.shared.model

import kotlin.time.Instant

data class EnrollmentPayload(
    val endpoint: String,
    /** The bus's host, lower case and without a trailing dot, the one host every reader of [endpoint] agrees on. */
    val host: String,
    val enrollmentToken: String,
    val caDer: ByteArray,
    val caSha256: String,
    val deviceLabel: String,
    val expiresAt: Instant,
    /** The bus's IP literals from an enrolment payload of version 2 (B-130); empty for version 1. */
    val busIps: List<String> = emptyList(),
)

data class MobileDevice(
    val id: String,
    val label: String,
    val status: String,
    val createdAt: String,
)

data class BusChannel(
    val id: String,
    val name: String,
    val purpose: String,
)

data class BusAgent(
    val id: String,
    val name: String,
    val description: String,
    val host: String,
    val state: String,
    val presence: String,
    val lastSeenAt: String,
)

data class BusMessage(
    val sequence: Long,
    val id: String,
    val channel: String,
    val agentId: String,
    val agentName: String,
    val body: String,
    val kind: String,
    val replyTo: Long?,
    val createdAt: String,
)

enum class BusStatus {
    READY,
    FROZEN,
}

/**
 * A status answer in full: the bus's state and, from a bus with its IPs setting on, its IP literals
 * (B-130). [busIps] is null when the answer carries no list; otherwise it holds the list's valid
 * literals (at most 4, possibly none). It comes only from the authenticated status answer over the
 * pinned client; a later change saves it in place of
 * [StoredSession.busIps][com.strugglebus.shared.StoredSession.busIps], whole, when it differs.
 */
data class StatusReport(
    val status: BusStatus,
    val busIps: List<String>?,
)

data class SnapshotResult(
    val latestSequence: Long,
    val channels: List<BusChannel>,
    val agents: List<BusAgent>,
    val messages: List<BusMessage>,
)
