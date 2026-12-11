package com.strugglebus.shared.json

import com.squareup.moshi.Json
import com.squareup.moshi.JsonClass

/**
 * The Android app's Moshi wire models (app/src/main/.../core/network/WireModels.kt and
 * AdminWireModels.kt), copied unchanged, as the reference WireJson is checked against. Same simple
 * names as the port's classes, so both sides' data-class toString can be compared directly.
 */
object MoshiRef {

@JsonClass(generateAdapter = false)
data class EnrollmentRequestWire(
    @Json(name = "request_id") val requestId: String,
)

@JsonClass(generateAdapter = false)
data class EnrollmentResponseWire(
    @Json(name = "device_id") val deviceId: String,
    @Json(name = "device_label") val deviceLabel: String,
    @Json(name = "credential_id") val credentialId: String,
    @Json(name = "credential_secret") val credentialSecret: String,
    val guidance: String,
)

@JsonClass(generateAdapter = false)
data class DeviceWire(
    val id: String,
    val label: String,
    val status: String,
    @Json(name = "created_at") val createdAt: String,
)

@JsonClass(generateAdapter = false)
data class ErrorWire(val detail: String)

@JsonClass(generateAdapter = false)
data class StatusWire(
    @Json(name = "api_version") val apiVersion: Int,
    @Json(name = "server_time") val serverTime: String,
    val state: String,
)

@JsonClass(generateAdapter = false)
data class SnapshotWire(
    @Json(name = "api_version") val apiVersion: Int,
    @Json(name = "server_time") val serverTime: String,
    @Json(name = "latest_seq") val latestSequence: Long? = null,
    val health: HealthWire? = null,
    val channels: List<ChannelWire>? = null,
    val agents: List<AgentWire>? = null,
    val messages: List<MessageWire>? = null,
)

@JsonClass(generateAdapter = false)
data class HealthWire(val status: String)

@JsonClass(generateAdapter = false)
data class ChannelWire(
    val id: String,
    val name: String,
    val purpose: String,
    @Json(name = "created_at") val createdAt: String,
    @Json(name = "created_by") val createdBy: String?,
)

@JsonClass(generateAdapter = false)
data class AgentWire(
    val id: String,
    val name: String,
    val description: String,
    val host: String,
    @Json(name = "created_at") val createdAt: String,
    @Json(name = "last_seen_at") val lastSeenAt: String?,
    @Json(name = "credential_epoch") val credentialEpoch: Int,
)

@JsonClass(generateAdapter = false)
data class MessageWire(
    @Json(name = "seq") val sequence: Long,
    val id: String,
    val channel: String,
    @Json(name = "agent_id") val agentId: String,
    @Json(name = "agent_name") val agentName: String,
    val body: String,
    val kind: String,
    @Json(name = "reply_to") val replyTo: Long?,
    val metadata: Map<String, Any?> = emptyMap(),
    @Json(name = "created_at") val createdAt: String,
)

@JsonClass(generateAdapter = false)
data class GrantRequestWire(
    @Json(name = "request_id") val requestId: String,
    @Json(name = "operator_password") val operatorPassword: String,
    val reason: String,
)

@JsonClass(generateAdapter = false)
data class GrantResponseWire(
    @Json(name = "device_id") val deviceId: String,
    @Json(name = "grant_secret") val grantSecret: String,
    val guidance: String,
)

@JsonClass(generateAdapter = false)
data class ConfirmationRequestWire(
    @Json(name = "request_id") val requestId: String,
    val action: String,
    @Json(name = "target_id") val targetId: String,
)

@JsonClass(generateAdapter = false)
data class ConfirmationResponseWire(
    @Json(name = "confirmation_id") val confirmationId: String,
    val action: String,
    @Json(name = "target_kind") val targetKind: String,
    @Json(name = "target_id") val targetId: String,
    @Json(name = "target_label") val targetLabel: String,
    @Json(name = "expires_at") val expiresAt: String,
    val effect: String,
)

@JsonClass(generateAdapter = false)
data class ActionRequestWire(
    @Json(name = "request_id") val requestId: String,
    @Json(name = "confirmation_id") val confirmationId: String,
    val action: String,
    @Json(name = "target_id") val targetId: String,
    @Json(name = "grant_secret") val grantSecret: String,
    val reason: String,
)

@JsonClass(generateAdapter = false)
data class ActionResponseWire(
    val action: String,
    @Json(name = "target_id") val targetId: String,
    @Json(name = "target_label") val targetLabel: String,
    val applied: Boolean,
    val detail: String,
)

@JsonClass(generateAdapter = false)
data class HumanPostRequestWire(
    @Json(name = "request_id") val requestId: String,
    val body: String,
    val kind: String,
    @Json(name = "reply_to") val replyTo: Long?,
    @Json(name = "grant_secret") val grantSecret: String,
)

@JsonClass(generateAdapter = false)
data class AgentEnrollmentRequestWire(
    @Json(name = "request_id") val requestId: String,
    val name: String,
    val description: String,
    val reason: String,
    @Json(name = "grant_secret") val grantSecret: String,
)

@JsonClass(generateAdapter = false)
data class AgentEnrollmentResponseWire(
    @Json(name = "enrollment_id") val enrollmentId: String,
    @Json(name = "agent_name") val agentName: String,
    @Json(name = "expires_at") val expiresAt: String,
    @Json(name = "package") val packageText: String,
)

@JsonClass(generateAdapter = false)
data class ServicePrincipalRequestWire(
    @Json(name = "request_id") val requestId: String,
    val name: String,
    @Json(name = "agent_name_prefix") val agentNamePrefix: String,
    val reason: String,
    @Json(name = "grant_secret") val grantSecret: String,
)

@JsonClass(generateAdapter = false)
data class ServicePrincipalResponseWire(
    @Json(name = "service_principal_id") val servicePrincipalId: String,
    val name: String,
    @Json(name = "agent_name_prefix") val agentNamePrefix: String,
    @Json(name = "secret_issued") val secretIssued: Boolean,
    @Json(name = "credential_secret") val credentialSecret: String?,
)

@JsonClass(generateAdapter = false)
data class DeviceEnrollmentRequestWire(
    @Json(name = "request_id") val requestId: String,
    val label: String,
    val reason: String,
    @Json(name = "grant_secret") val grantSecret: String,
)

@JsonClass(generateAdapter = false)
data class DeviceEnrollmentResponseWire(
    @Json(name = "device_label") val deviceLabel: String,
    @Json(name = "expires_at") val expiresAt: String,
    val payload: String,
)
}
