package com.strugglebus.shared.text

/** UTF-8 as the Android app's JVM libraries (okio, OkHttp, String) apply it. */
internal object Utf8 {
    /** Encodes [text]; an unpaired surrogate becomes '?', as okio's writeUtf8 and Java's encoder write it. */
    fun encode(text: String): ByteArray {
        val out = ByteArrayBuilder(text.length)
        var i = 0
        while (i < text.length) {
            val c = text[i].code
            when {
                c < 0x80 -> out.add(c)
                c < 0x800 -> {
                    out.add(0xc0 or (c shr 6))
                    out.add(0x80 or (c and 0x3f))
                }
                c in 0xd800..0xdfff -> {
                    val low = if (i + 1 < text.length) text[i + 1].code else 0
                    if (c > 0xdbff || low !in 0xdc00..0xdfff) {
                        out.add('?'.code)
                    } else {
                        val codePoint = 0x10000 + ((c and 0x3ff) shl 10 or (low and 0x3ff))
                        out.add(0xf0 or (codePoint shr 18))
                        out.add(0x80 or ((codePoint shr 12) and 0x3f))
                        out.add(0x80 or ((codePoint shr 6) and 0x3f))
                        out.add(0x80 or (codePoint and 0x3f))
                        i++
                    }
                }
                else -> {
                    out.add(0xe0 or (c shr 12))
                    out.add(0x80 or ((c shr 6) and 0x3f))
                    out.add(0x80 or (c and 0x3f))
                }
            }
            i++
        }
        return out.toByteArray()
    }

    /** Decodes [bytes]; a malformed sequence becomes U+FFFD. */
    fun decode(bytes: ByteArray, from: Int = 0, to: Int = bytes.size): String =
        bytes.decodeToString(from, to)

    /**
     * A response body as OkHttp's `ResponseBody.string()` reads it: a byte-order mark wins, then the
     * Content-Type charset, then UTF-8. Charsets other than UTF-8, UTF-16 and ISO-8859-1/US-ASCII
     * are read as UTF-8 here.
     */
    fun decodeBody(bytes: ByteArray, contentType: String?): String {
        if (bytes.size >= 3 && bytes[0] == 0xEF.toByte() && bytes[1] == 0xBB.toByte() && bytes[2] == 0xBF.toByte()) {
            return decode(bytes, 3)
        }
        if (bytes.size >= 2 && bytes[0] == 0xFE.toByte() && bytes[1] == 0xFF.toByte()) return utf16(bytes, 2, bigEndian = true)
        if (bytes.size >= 2 && bytes[0] == 0xFF.toByte() && bytes[1] == 0xFE.toByte()) return utf16(bytes, 2, bigEndian = false)
        return when (charsetOf(contentType)) {
            "iso-8859-1", "latin1", "l1" -> CharArray(bytes.size) { (bytes[it].toInt() and 0xff).toChar() }.concatToString()
            "us-ascii", "ascii" -> CharArray(bytes.size) {
                val b = bytes[it].toInt()
                if (b < 0) '\uFFFD' else b.toChar()
            }.concatToString()
            "utf-16", "utf-16be" -> utf16(bytes, 0, bigEndian = true)
            "utf-16le" -> utf16(bytes, 0, bigEndian = false)
            else -> decode(bytes)
        }
    }

    private fun charsetOf(contentType: String?): String? =
        contentType?.split(';')?.drop(1)?.map { it.trim() }
            ?.firstOrNull { it.startsWith("charset=", ignoreCase = true) }
            ?.substringAfter('=')?.trim()?.removeSurrounding("\"")?.lowercase()

    private fun utf16(bytes: ByteArray, start: Int, bigEndian: Boolean): String {
        val out = StringBuilder()
        var i = start
        while (i + 1 < bytes.size) {
            val a = bytes[i].toInt() and 0xff
            val b = bytes[i + 1].toInt() and 0xff
            out.append((if (bigEndian) (a shl 8) or b else (b shl 8) or a).toChar())
            i += 2
        }
        if (i < bytes.size) out.append('\uFFFD')
        return out.toString()
    }
}

internal class ByteArrayBuilder(initialCapacity: Int = 64) {
    private var buffer = ByteArray(maxOf(initialCapacity, 16))
    var size = 0
        private set

    fun add(value: Int) {
        if (size == buffer.size) buffer = buffer.copyOf(buffer.size * 2)
        buffer[size++] = value.toByte()
    }

    fun add(bytes: ByteArray, length: Int) {
        if (size + length > buffer.size) buffer = buffer.copyOf(maxOf(buffer.size * 2, size + length))
        bytes.copyInto(buffer, size, 0, length)
        size += length
    }

    fun clear() {
        size = 0
    }

    fun toByteArray(): ByteArray = buffer.copyOf(size)
}
