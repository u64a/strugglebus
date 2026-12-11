package com.strugglebus.shared.network

import com.strugglebus.shared.model.BusDetails
import com.strugglebus.shared.model.BusUpdateOperation
import com.strugglebus.shared.model.BusUpdateWindow
import com.strugglebus.shared.model.BusUpdates
import com.strugglebus.shared.time.JavaTime
import kotlin.time.Instant
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.nullable
import kotlinx.serialization.json.Json

@Serializable
internal data class BusDetailsWire(
    val version: String,
    @SerialName("release_id") val releaseId: String,
    @SerialName("started_at") val startedAt: String?,
    val schema: Int,
    val access: String,
    val updates: BusUpdatesWire?,
    @SerialName("updates_unavailable") val updatesUnavailable: String?,
)

@Serializable
internal data class BusUpdatesWire(
    val automatic: Boolean,
    val state: String,
    @SerialName("last_check_at") val lastCheckAt: String?,
    @SerialName("last_check_result") val lastCheckResult: String?,
    @SerialName("available_version") val availableVersion: String?,
    val operation: BusUpdateOperationWire?,
    val window: BusUpdateWindowWire?,
)

@Serializable
internal data class BusUpdateOperationWire(
    val action: String,
    val phase: String,
    @SerialName("finished_at") val finishedAt: String?,
)

@Serializable
internal data class BusUpdateWindowWire(val days: List<String>, val start: String, val timezone: String)

/**
 * Reads the bus-status answer as the Windows App's `BusApi.ParseBusStatus` does (B-140b; Android
 * has no such call): a field the app does not know is ignored, but every field the contract names
 * must be there, null only where the contract allows null. Anything else is refused with
 * [IllegalStateException].
 */
object BusDetailsReader {
    private val json = Json {
        ignoreUnknownKeys = true
        explicitNulls = true
        coerceInputValues = false
        isLenient = false
    }

    fun read(text: String): BusDetails {
        val wire = try {
            json.decodeFromString(NullableBusDetails, text)
        } catch (failure: IllegalArgumentException) {
            throw IllegalStateException("The bus's status could not be read: ${failure.message}", failure)
        } ?: throw IllegalStateException("Bus returned an empty response.")
        return try {
            wire.toDomain()
        } catch (failure: IllegalArgumentException) {
            throw IllegalStateException("The bus's status could not be read: ${failure.message}", failure)
        }
    }

    private val NullableBusDetails = BusDetailsWire.serializer().nullable

    private fun BusDetailsWire.toDomain() = BusDetails(
        version = version,
        releaseId = releaseId,
        startedAt = startedAt?.let(::time),
        schema = schema,
        access = access,
        updates = updates?.let {
            BusUpdates(
                automatic = it.automatic,
                state = it.state,
                lastCheckAt = it.lastCheckAt?.let(::time),
                lastCheckResult = it.lastCheckResult,
                availableVersion = it.availableVersion,
                operation = it.operation?.let { op -> BusUpdateOperation(op.action, op.phase, op.finishedAt?.let(::time)) },
                window = it.window?.let { w -> BusUpdateWindow(w.days, w.start, w.timezone) },
            )
        },
        updatesUnavailable = updatesUnavailable,
    )

    /** An ISO 8601 time with an offset or a Z, as the bus writes them. */
    private fun time(value: String): Instant =
        runCatching { JavaTime.parseOffsetDateTime(value) }.getOrElse { JavaTime.parseInstant(value) }
}
