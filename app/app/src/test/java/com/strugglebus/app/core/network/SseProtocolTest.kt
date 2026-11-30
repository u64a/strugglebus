package com.strugglebus.app.core.network

import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

/** Every frame the protocol refuses, with its reason, so a refusal is never silently lost. */
class SseProtocolTest {
    private val protocol = SseProtocol(Moshi.Builder().add(KotlinJsonAdapterFactory()).build())

    @Test
    fun aMessageWithoutANumericIdIsRefused() {
        assertRefused("Message event has no valid signed 64-bit id.", message(id = null))
        assertRefused("Message event has no valid signed 64-bit id.", message(id = "seven"))
        assertRefused("Message event has no valid signed 64-bit id.", message(id = "9223372036854775808"))
    }

    @Test
    fun aMessageWithANegativeIdIsRefused() {
        assertRefused("Message event id is negative.", message(id = "-1", sequence = -1))
    }

    @Test
    fun aMessageWithJsonNullDataIsRefusedAsEmpty() {
        assertRefused("Message event data is empty.", SseFrame(id = "1", event = "message", data = "null"))
    }

    @Test
    fun aMessageWhoseSequenceDiffersFromItsIdIsRefused() {
        assertRefused("Message sequence does not match its SSE id.", message(id = "2", sequence = 3))
    }

    @Test
    fun aMessageWithABlankChannelIsRefused() {
        assertRefused("Message channel is empty.", message(channel = " "))
    }

    @Test
    fun aMessageFromAnotherChannelIsRefusedOnlyWhenAChannelWasRequested() {
        assertRefused("Received a message outside the requested channel.", message(channel = "ops"), "announce")

        val decoded = protocol.decode(message(channel = "ops"), null) as DecodedSseEvent.Message
        assertEquals("ops", decoded.message.channel)
    }

    @Test
    fun anUnknownOrMissingEventTypeIsRefused() {
        assertRefused("Unsupported SSE event type.", SseFrame(id = null, event = "surprise", data = "{}"))
        assertRefused("Unsupported SSE event type.", SseFrame(id = null, event = null, data = "{}"))
    }

    @Test
    fun aTerminalEventCarryingAnIdIsRefused() {
        assertRefused(
            "Terminal event must not carry an id.",
            SseFrame(id = "4", event = "agent_access_frozen", data = """{"detail":"frozen"}"""),
        )
    }

    @Test
    fun aTerminalEventWithJsonNullDataIsRefusedAsEmpty() {
        assertRefused("Terminal event data is empty.", SseFrame(id = null, event = "agent_access_frozen", data = "null"))
    }

    @Test
    fun eachTerminalEventIsDecodedByName() {
        for (name in SseProtocol.TERMINAL_EVENTS) {
            val decoded = protocol.decode(SseFrame(null, name, """{"detail":"why"}"""), null) as DecodedSseEvent.Terminal
            assertEquals(name, decoded.name)
            assertEquals("why", decoded.detail)
        }
    }

    private fun assertRefused(expected: String, frame: SseFrame, requestedChannel: String? = null) {
        val refusal = assertThrows(ProtocolException::class.java) { protocol.decode(frame, requestedChannel) }
        assertEquals(expected, refusal.message)
    }

    private fun message(id: String? = "1", sequence: Long = 1, channel: String = "announce") = SseFrame(
        id = id,
        event = "message",
        data = """{"seq":$sequence,"id":"m","channel":"$channel","agent_id":"a","agent_name":"agent",""" +
            """"body":"x","kind":"status","reply_to":null,"created_at":"2030-01-01T00:00:00Z"}""",
    )
}
