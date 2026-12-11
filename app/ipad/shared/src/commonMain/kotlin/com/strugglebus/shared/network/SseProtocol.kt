package com.strugglebus.shared.network

import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.model.BusMessage

sealed interface DecodedSseEvent {
    data class Message(val message: BusMessage) : DecodedSseEvent
    data class Terminal(val name: String, val detail: String) : DecodedSseEvent
}

class SseProtocol {
    fun decode(frame: SseFrame, requestedChannel: String?): DecodedSseEvent {
        return when (frame.event) {
            MESSAGE_EVENT -> decodeMessage(frame, requestedChannel)
            in TERMINAL_EVENTS -> decodeTerminal(frame)
            else -> throw ProtocolException("Unsupported SSE event type.")
        }
    }

    /** A message is accepted only when its SSE id, its own sequence and its channel all agree. */
    private fun decodeMessage(frame: SseFrame, requestedChannel: String?): DecodedSseEvent.Message {
        val eventSequence = messageEventSequence(frame)
        val wire = WireJson.decode(MessageWire.serializer(), frame.data)
            ?: throw ProtocolException("Message event data is empty.")
        requireProtocol(wire.sequence == eventSequence) {
            "Message sequence does not match its SSE id."
        }
        requireInChannel(wire.channel, requestedChannel)
        return DecodedSseEvent.Message(wire.toDomain())
    }

    /** The SSE id of a message event, which must be a non-negative signed 64-bit number. */
    private fun messageEventSequence(frame: SseFrame): Long {
        val eventSequence = frame.id?.toLongOrNull()
            ?: throw ProtocolException("Message event has no valid signed 64-bit id.")
        requireProtocol(eventSequence >= 0) { "Message event id is negative." }
        return eventSequence
    }

    private fun requireInChannel(channel: String, requestedChannel: String?) {
        requireProtocol(channel.isNotBlank()) { "Message channel is empty." }
        requireProtocol(requestedChannel == null || channel == requestedChannel) {
            "Received a message outside the requested channel."
        }
    }

    /** A terminal event carries no id and says why in its detail. */
    private fun decodeTerminal(frame: SseFrame): DecodedSseEvent.Terminal {
        requireProtocol(frame.id == null) { "Terminal event must not carry an id." }
        // Lenient: a terminal event is honoured by its name; an extra field in its data must not
        // turn a deliberate ending into a protocol failure.
        val detail = WireJson.decode(ErrorWire.serializer(), frame.data)?.detail
            ?: throw ProtocolException("Terminal event data is empty.")
        return DecodedSseEvent.Terminal(frame.event.orEmpty(), detail)
    }

    private fun requireProtocol(condition: Boolean, message: () -> String) {
        if (!condition) throw ProtocolException(message())
    }

    companion object {
        const val MESSAGE_EVENT = "message"
        const val SERVER_STOPPING_EVENT = "server_stopping"
        val TERMINAL_EVENTS = setOf(
            "agent_access_frozen",
            "credential_inactive",
            "agent_access_unavailable",
            // Sent by the bus when it is shutting down for a restart. Reconnect from the cursor.
            SERVER_STOPPING_EVENT,
        )
    }
}

internal fun MessageWire.toDomain() = BusMessage(
    sequence = sequence,
    id = id,
    channel = channel,
    agentId = agentId,
    agentName = agentName,
    body = body,
    kind = kind,
    replyTo = replyTo,
    createdAt = createdAt,
)

class ProtocolException(message: String, cause: Throwable? = null) :
    IllegalStateException(message, cause)
