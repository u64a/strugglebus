package com.strugglebus.shared.network

import com.strugglebus.shared.json.JsonObjectMapSerializer
import com.strugglebus.shared.json.PropertyName
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// The bus's JSON as the Android app's Moshi models read and write it: the same JSON names, the
// same required, nullable and defaulted fields, in the same order. Read with WireJson.

@Serializable
data class EnrollmentRequestWire(
    @SerialName("request_id") val requestId: String,
)

@Serializable
data class EnrollmentResponseWire(
    @SerialName("device_id") val deviceId: String,
    @SerialName("device_label") val deviceLabel: String,
    @SerialName("credential_id") val credentialId: String,
    @SerialName("credential_secret") val credentialSecret: String,
    val guidance: String,
)

@Serializable
data class DeviceWire(
    val id: String,
    val label: String,
    val status: String,
    @SerialName("created_at") val createdAt: String,
)

@Serializable
data class ErrorWire(val detail: String)

@Serializable
data class StatusWire(
    @SerialName("api_version") val apiVersion: Int,
    @SerialName("server_time") val serverTime: String,
    val state: String,
)

/**
 * The status answer's optional `bus_ips` (B-130), read on its own beside [StatusWire] so the
 * status fields stay exactly Android's. Present only when the bus's IPs setting is on.
 */
@Serializable
data class StatusBusIpsWire(
    @SerialName("bus_ips") val busIps: List<String?>? = null,
)

@Serializable
data class SnapshotWire(
    @SerialName("api_version") val apiVersion: Int,
    @SerialName("server_time") val serverTime: String,
    @PropertyName("latestSequence") @SerialName("latest_seq") val latestSequence: Long? = null,
    val health: HealthWire? = null,
    val channels: List<ChannelWire?>? = null,
    val agents: List<AgentWire?>? = null,
    val messages: List<MessageWire?>? = null,
)

@Serializable
data class HealthWire(val status: String)

@Serializable
data class ChannelWire(
    val id: String,
    val name: String,
    val purpose: String,
    @SerialName("created_at") val createdAt: String,
    @SerialName("created_by") val createdBy: String?,
)

@Serializable
data class AgentWire(
    val id: String,
    val name: String,
    val description: String,
    val host: String,
    @SerialName("created_at") val createdAt: String,
    @SerialName("last_seen_at") val lastSeenAt: String?,
    @SerialName("credential_epoch") val credentialEpoch: Int,
)

@Serializable
data class MessageWire(
    @PropertyName("sequence") @SerialName("seq") val sequence: Long,
    val id: String,
    val channel: String,
    @SerialName("agent_id") val agentId: String,
    @SerialName("agent_name") val agentName: String,
    val body: String,
    val kind: String,
    @SerialName("reply_to") val replyTo: Long?,
    @Serializable(with = JsonObjectMapSerializer::class) val metadata: Map<String, Any?> = emptyMap(),
    @SerialName("created_at") val createdAt: String,
)
