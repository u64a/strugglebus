package com.strugglebus.shared.network

import com.strugglebus.shared.json.WireJson
import kotlinx.serialization.builtins.serializer

/**
 * The body of `POST /api/mobile/grants`, written straight to UTF-8 bytes so the owner's password
 * never becomes a String (which could not be cleared). The bytes are exactly what
 * `WireJson.encode(GrantRequestWire(...))` (and Android's Moshi) would send.
 */
internal object GrantRequestBody {
    fun encode(requestId: String, operatorPassword: CharArray, reason: String): ByteArray {
        val head = "{\"request_id\":${quoted(requestId)},\"operator_password\":\""
        val tail = "\",\"reason\":${quoted(reason)}}"
        // At most six bytes per password character (an escape such as \u001f), so the buffer never grows.
        val work = ByteArray(head.length * 3 + operatorPassword.size * 6 + tail.length * 3)
        var size = 0
        fun put(value: Int) {
            work[size++] = value.toByte()
        }
        fun putAscii(text: String) = text.forEach { put(it.code) }
        try {
            size = writeUtf8(head, work, size)
            var i = 0
            while (i < operatorPassword.size) {
                val c = operatorPassword[i]
                when {
                    c == '"' -> putAscii("\\\"")
                    c == '\\' -> putAscii("\\\\")
                    c == '\t' -> putAscii("\\t")
                    c == '\b' -> putAscii("\\b")
                    c == '\n' -> putAscii("\\n")
                    c == '\r' -> putAscii("\\r")
                    c == '\u000c' -> putAscii("\\f")
                    c.code < 0x20 -> {
                        putAscii("\\u00")
                        put(HEX[c.code shr 4].code)
                        put(HEX[c.code and 0xf].code)
                    }
                    c == '\u2028' -> putAscii("\\u2028")
                    c == '\u2029' -> putAscii("\\u2029")
                    else -> i = putUtf8(operatorPassword, i, ::put)
                }
                i++
            }
            size = writeUtf8(tail, work, size)
            return work.copyOf(size)
        } finally {
            work.fill(0)
        }
    }

    private fun quoted(value: String): String = WireJson.encode(String.serializer(), value)

    private fun writeUtf8(text: String, into: ByteArray, at: Int): Int {
        var size = at
        val chars = text.toCharArray()
        var i = 0
        while (i < chars.size) {
            i = putUtf8(chars, i) { into[size++] = it.toByte() }
            i++
        }
        return size
    }

    /** Writes the character at [index] as UTF-8 and returns the index of its last char (a pair takes two). */
    private inline fun putUtf8(chars: CharArray, index: Int, put: (Int) -> Unit): Int {
        val c = chars[index].code
        when {
            c < 0x80 -> put(c)
            c < 0x800 -> {
                put(0xc0 or (c shr 6))
                put(0x80 or (c and 0x3f))
            }
            c in 0xd800..0xdfff -> {
                val low = if (index + 1 < chars.size) chars[index + 1].code else 0
                if (c > 0xdbff || low !in 0xdc00..0xdfff) {
                    put('?'.code)
                } else {
                    val codePoint = 0x10000 + ((c and 0x3ff) shl 10 or (low and 0x3ff))
                    put(0xf0 or (codePoint shr 18))
                    put(0x80 or ((codePoint shr 12) and 0x3f))
                    put(0x80 or ((codePoint shr 6) and 0x3f))
                    put(0x80 or (codePoint and 0x3f))
                    return index + 1
                }
            }
            else -> {
                put(0xe0 or (c shr 12))
                put(0x80 or ((c shr 6) and 0x3f))
                put(0x80 or (c and 0x3f))
            }
        }
        return index
    }

    private const val HEX = "0123456789abcdef"
}
