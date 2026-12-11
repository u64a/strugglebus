package com.strugglebus.shared.enrollment

/**
 * `java.util.Base64.getDecoder().decode(String)` from OpenJDK 17: the basic alphabet, no line
 * breaks, padding optional but checked when present. Throws [IllegalArgumentException] for what
 * java.util.Base64 refuses.
 */
internal object JavaBase64 {
    private val fromBase64 = IntArray(256) { -1 }.also { table ->
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/".forEachIndexed { index, c ->
            table[c.code] = index
        }
        table['='.code] = -2
    }

    fun decode(text: String): ByteArray {
        // String.getBytes(ISO_8859_1): anything past U+00FF becomes '?'.
        val src = ByteArray(text.length) { index ->
            val code = text[index].code
            (if (code > 0xFF) '?'.code else code).toByte()
        }
        val dst = ByteArray(decodedOutLength(src))
        val written = decode0(src, dst)
        return if (written == dst.size) dst else dst.copyOf(written)
    }

    private fun decodedOutLength(src: ByteArray): Int {
        val length = src.size
        if (length == 0) return 0
        require(length >= 2) { "Input byte[] should at least have 2 bytes for base64 bytes" }
        var paddings = 0
        if (src[length - 1] == '='.code.toByte()) {
            paddings++
            if (src[length - 2] == '='.code.toByte()) paddings++
        }
        if (paddings == 0 && (length and 0x3) != 0) paddings = 4 - (length and 0x3)
        return 3 * ((length + 3L) / 4).toInt() - paddings
    }

    private fun decode0(src: ByteArray, dst: ByteArray): Int {
        val sl = src.size
        var sp = 0
        var dp = 0
        var bits = 0
        var shiftTo = 18
        while (sp < sl) {
            val b = fromBase64[src[sp++].toInt() and 0xff]
            if (b < 0) {
                if (b == -2) {
                    if (shiftTo == 6 && (sp == sl || src[sp++] != '='.code.toByte()) || shiftTo == 18) {
                        throw IllegalArgumentException("Input byte array has wrong 4-byte ending unit")
                    }
                    break
                }
                throw IllegalArgumentException("Illegal base64 character ${src[sp - 1].toString(16)}")
            }
            bits = bits or (b shl shiftTo)
            shiftTo -= 6
            if (shiftTo < 0) {
                dst[dp++] = (bits shr 16).toByte()
                dst[dp++] = (bits shr 8).toByte()
                dst[dp++] = bits.toByte()
                shiftTo = 18
                bits = 0
            }
        }
        when (shiftTo) {
            6 -> dst[dp++] = (bits shr 16).toByte()
            0 -> {
                dst[dp++] = (bits shr 16).toByte()
                dst[dp++] = (bits shr 8).toByte()
            }
            12 -> throw IllegalArgumentException("Last unit does not have enough valid bits")
        }
        if (sp < sl) throw IllegalArgumentException("Input byte array has incorrect ending byte at ${sp + 1}")
        return dp
    }
}
