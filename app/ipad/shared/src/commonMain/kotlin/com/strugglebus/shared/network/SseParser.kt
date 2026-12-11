package com.strugglebus.shared.network

import com.strugglebus.shared.text.ByteArrayBuilder
import com.strugglebus.shared.text.Utf8

data class SseFrame(
    val id: String?,
    val event: String?,
    val data: String,
)

class SseParser(
    private val onFrame: (SseFrame) -> Unit,
) {
    private val line = ByteArrayBuilder()
    private var id: String? = null
    private var event: String? = null
    private val data = mutableListOf<String>()

    fun feed(bytes: ByteArray, length: Int = bytes.size) {
        require(length in 0..bytes.size)
        for (index in 0 until length) {
            val value = bytes[index]
            if (value == NEWLINE) {
                consumeLine()
            } else {
                if (line.size >= MAX_LINE_BYTES) {
                    throw ProtocolException("SSE line exceeds the 8 MiB safety limit.")
                }
                line.add(value.toInt())
            }
        }
    }

    fun finish() {
        if (line.size > 0) {
            consumeLine()
        }
        if (data.isNotEmpty()) {
            dispatch()
        }
    }

    private fun consumeLine() {
        val value = takeLine()
        if (value.isEmpty()) {
            dispatch()
            return
        }
        if (value.startsWith(":")) return

        val separator = value.indexOf(':')
        if (separator < 0) {
            applyField(value, "")
        } else {
            applyField(value.substring(0, separator), value.substring(separator + 1).removePrefix(" "))
        }
    }

    /** The buffered line as text, without the carriage return of a CRLF ending, leaving the buffer empty. */
    private fun takeLine(): String {
        var bytes = line.toByteArray()
        line.clear()
        if (bytes.lastOrNull() == CARRIAGE_RETURN) {
            bytes = bytes.copyOf(bytes.size - 1)
        }
        return Utf8.decode(bytes)
    }

    /** Records one field of the event being built; an id containing NUL and unknown fields are ignored. */
    private fun applyField(field: String, fieldValue: String) {
        when (field) {
            "id" -> if (!fieldValue.contains('\u0000')) id = fieldValue
            "event" -> event = fieldValue
            "data" -> data += fieldValue
        }
    }

    private fun dispatch() {
        if (data.isNotEmpty()) {
            onFrame(SseFrame(id = id, event = event, data = data.joinToString("\n")))
        }
        id = null
        event = null
        data.clear()
    }

    private companion object {
        // The API permits a 1 MiB body; JSON escaping can expand its encoded SSE data line.
        const val MAX_LINE_BYTES = 8 * 1_024 * 1_024
        const val NEWLINE: Byte = 10
        const val CARRIAGE_RETURN: Byte = 13
    }
}
