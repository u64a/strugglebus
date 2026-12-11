package com.strugglebus.shared.network

import com.strugglebus.shared.json.PropertyName
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class GrantRequestWire(
    @SerialName("request_id") val requestId: String,
    @SerialName("operator_password") val operatorPassword: String,
    val reason: String,
)

@Serializable
data class GrantResponseWire(
    @SerialName("device_id") val deviceId: String,
    @SerialName("grant_secret") val grantSecret: String,
    val guidance: String,
)

@Serializable
data class ConfirmationRequestWire(
    @SerialName("request_id") val requestId: String,
    val action: String,
    @SerialName("target_id") val targetId: String,
)

@Serializable
data class ConfirmationResponseWire(
    @SerialName("confirmation_id") val confirmationId: String,
    val action: String,
    @SerialName("target_kind") val targetKind: String,
    @SerialName("target_id") val targetId: String,
    @SerialName("target_label") val targetLabel: String,
    @SerialName("expires_at") val expiresAt: String,
    val effect: String,
)

@Serializable
data class ActionRequestWire(
    @SerialName("request_id") val requestId: String,
    @SerialName("confirmation_id") val confirmationId: String,
    val action: String,
    @SerialName("target_id") val targetId: String,
    @SerialName("grant_secret") val grantSecret: String,
    val reason: String,
)

@Serializable
data class ActionResponseWire(
    val action: String,
    @SerialName("target_id") val targetId: String,
    @SerialName("target_label") val targetLabel: String,
    val applied: Boolean,
    val detail: String,
)

@Serializable
data class HumanPostRequestWire(
    @SerialName("request_id") val requestId: String,
    val body: String,
    val kind: String,
    @SerialName("reply_to") val replyTo: Long?,
    @SerialName("grant_secret") val grantSecret: String,
)

@Serializable
data class AgentEnrollmentRequestWire(
    @SerialName("request_id") val requestId: String,
    val name: String,
    val description: String,
    val reason: String,
    @SerialName("grant_secret") val grantSecret: String,
)

@Serializable
data class AgentEnrollmentResponseWire(
    @SerialName("enrollment_id") val enrollmentId: String,
    @SerialName("agent_name") val agentName: String,
    @SerialName("expires_at") val expiresAt: String,
    @PropertyName("packageText") @SerialName("package") val packageText: String,
)

@Serializable
data class ServicePrincipalRequestWire(
    @SerialName("request_id") val requestId: String,
    val name: String,
    @SerialName("agent_name_prefix") val agentNamePrefix: String,
    val reason: String,
    @SerialName("grant_secret") val grantSecret: String,
)

@Serializable
data class ServicePrincipalResponseWire(
    @SerialName("service_principal_id") val servicePrincipalId: String,
    val name: String,
    @SerialName("agent_name_prefix") val agentNamePrefix: String,
    @SerialName("secret_issued") val secretIssued: Boolean,
    @SerialName("credential_secret") val credentialSecret: String?,
)

@Serializable
data class DeviceEnrollmentRequestWire(
    @SerialName("request_id") val requestId: String,
    val label: String,
    val reason: String,
    @SerialName("grant_secret") val grantSecret: String,
)

@Serializable
data class DeviceEnrollmentResponseWire(
    @SerialName("device_label") val deviceLabel: String,
    @SerialName("expires_at") val expiresAt: String,
    val payload: String,
)
