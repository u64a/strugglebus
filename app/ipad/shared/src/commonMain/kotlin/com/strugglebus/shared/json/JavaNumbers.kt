package com.strugglebus.shared.json

/**
 * The number parsing Moshi does through the JDK, which the Android app inherits: `Long.parseLong`,
 * `Integer.parseInt`, `new BigDecimal(text).longValueExact()` and `Double.parseDouble`.
 */
internal object JavaNumbers {
    fun parseLong(text: String): Long? = text.toLongOrNull()

    fun parseInt(text: String): Int? = text.toIntOrNull()

    /** `new BigDecimal(text).longValueExact()`, or null where either would throw. */
    fun bigDecimalLongValueExact(text: String): Long? {
        var i = 0
        var negative = false
        if (text.isNotEmpty() && (text[0] == '-' || text[0] == '+')) {
            negative = text[0] == '-'
            i++
        }
        val digits = StringBuilder()
        var fractionDigits = 0L
        var seenDot = false
        var exponent = 0L
        var anyDigit = false
        while (i < text.length) {
            val c = text[i]
            val digit = decimalDigit(c)
            if (digit != null) {
                digits.append('0' + digit)
                anyDigit = true
                if (seenDot) fractionDigits++
                i++
                continue
            }
            if (c == '.') {
                if (seenDot) return null
                seenDot = true
                i++
                continue
            }
            if (c == 'e' || c == 'E') {
                exponent = parseExponent(text, i + 1) ?: return null
                i = text.length
                break
            }
            return null
        }
        if (!anyDigit) return null
        val scale = fractionDigits - exponent
        if (scale > Int.MAX_VALUE || scale < Int.MIN_VALUE) return null
        val significant = digits.toString().trimStart('0')
        if (significant.isEmpty()) return 0L
        val integral: String = if (scale > 0) {
            if (scale > significant.length) return null
            val kept = significant.length - scale.toInt()
            if (significant.substring(kept).any { it != '0' }) return null
            significant.substring(0, kept)
        } else {
            if (significant.length - scale > 19) return null
            significant + "0".repeat((-scale).toInt())
        }
        if (integral.isEmpty()) return null
        return (if (negative) "-$integral" else integral).toLongOrNull()
    }

    // BigDecimal's exponent: an optional sign, then digits, with at most ten after leading zeros.
    private fun parseExponent(text: String, start: Int): Long? {
        var i = start
        var negative = false
        if (i < text.length && (text[i] == '-' || text[i] == '+')) {
            negative = text[i] == '-'
            i++
        }
        if (i >= text.length) return null
        var length = text.length - i
        while (length > 10 && text[i] == '0') {
            i++
            length--
        }
        if (length > 10) return null
        var value = 0L
        while (i < text.length) {
            val digit = decimalDigit(text[i]) ?: return null
            value = value * 10 + digit
            i++
        }
        return if (negative) -value else value
    }

    private fun decimalDigit(c: Char): Int? =
        if (c in '0'..'9') c - '0' else if (c.isDigit()) c.digitToIntOrNull() else null

    /** `Double.parseDouble(text)`, or null where it would throw NumberFormatException. */
    fun parseDouble(raw: String): Double? {
        val text = raw.trim { it <= ' ' }
        if (text.isEmpty()) return null
        var i = 0
        var negative = false
        if (text[0] == '-' || text[0] == '+') {
            negative = text[0] == '-'
            i++
        }
        if (i < text.length && (text[i] == 'N' || text[i] == 'I')) {
            val word = text.substring(i)
            return when (word) {
                "NaN" -> Double.NaN
                "Infinity" -> if (negative) Double.NEGATIVE_INFINITY else Double.POSITIVE_INFINITY
                else -> null
            }
        }
        if (i + 1 < text.length && text[i] == '0' && (text[i + 1] == 'x' || text[i + 1] == 'X')) {
            val magnitude = parseHex(text, i + 2) ?: return null
            return if (negative) -magnitude else magnitude
        }
        val mantissa = StringBuilder()
        var pointAt = -1
        while (i < text.length && (text[i] in '0'..'9' || text[i] == '.')) {
            if (text[i] == '.') {
                if (pointAt >= 0) return null
                pointAt = mantissa.length
            } else {
                mantissa.append(text[i])
            }
            i++
        }
        if (mantissa.isEmpty()) return null
        if (pointAt < 0) pointAt = mantissa.length
        var exponent = 0L
        if (i < text.length && (text[i] == 'e' || text[i] == 'E')) {
            i++
            var expNegative = false
            if (i < text.length && (text[i] == '-' || text[i] == '+')) {
                expNegative = text[i] == '-'
                i++
            }
            val start = i
            while (i < text.length && text[i] in '0'..'9') {
                if (exponent < 1_000_000_000L) exponent = exponent * 10 + (text[i] - '0')
                i++
            }
            if (i == start) return null
            if (expNegative) exponent = -exponent
        }
        if (i < text.length) {
            if (i != text.length - 1 || text[i] !in "fFdD") return null
        }
        return decimalValue(negative, mantissa.toString(), pointAt, exponent)
    }

    private fun decimalValue(negative: Boolean, digits: String, pointAt: Int, exponent: Long): Double {
        val leading = digits.indexOfFirst { it != '0' }
        val zero = if (negative) -0.0 else 0.0
        if (leading < 0) return zero
        val significant = digits.substring(leading).trimEnd('0')
        // The value is 0.<significant> x 10^decimalExponent.
        val decimalExponent = pointAt - leading + exponent
        if (decimalExponent > 400) return if (negative) Double.NEGATIVE_INFINITY else Double.POSITIVE_INFINITY
        if (decimalExponent < -400) return zero
        val canonical = "0.${significant}E$decimalExponent"
        val magnitude = canonical.toDouble()
        return if (negative) -magnitude else magnitude
    }

    // A hexadecimal floating-point literal after its "0x": hex digits, an optional fraction, a
    // required binary exponent and an optional type suffix, rounded half-even like the JDK.
    private fun parseHex(text: String, start: Int): Double? {
        var i = start
        val hex = StringBuilder()
        var pointAt = -1
        while (i < text.length && (text[i].isHexDigitAscii() || text[i] == '.')) {
            if (text[i] == '.') {
                if (pointAt >= 0) return null
                pointAt = hex.length
            } else {
                hex.append(text[i])
            }
            i++
        }
        if (hex.isEmpty()) return null
        if (pointAt < 0) pointAt = hex.length
        if (i >= text.length || (text[i] != 'p' && text[i] != 'P')) return null
        i++
        var expNegative = false
        if (i < text.length && (text[i] == '-' || text[i] == '+')) {
            expNegative = text[i] == '-'
            i++
        }
        val expStart = i
        var binaryExponent = 0L
        while (i < text.length && text[i] in '0'..'9') {
            if (binaryExponent < 1_000_000_000L) binaryExponent = binaryExponent * 10 + (text[i] - '0')
            i++
        }
        if (i == expStart) return null
        if (expNegative) binaryExponent = -binaryExponent
        if (i < text.length) {
            if (i != text.length - 1 || text[i] !in "fFdD") return null
        }
        val leading = hex.indexOfFirst { it != '0' }
        if (leading < 0) return 0.0
        // Collect the significant bits: the top 64 in [bits], any lower nonzero bit in [sticky].
        var bits = 0UL
        var bitCount = 0
        var sticky = false
        for (k in leading until hex.length) {
            val nibble = hex[k].digitToInt(16)
            if (bitCount <= 60) {
                bits = (bits shl 4) or nibble.toULong()
                bitCount += 4
            } else if (nibble != 0) {
                sticky = true
            }
        }
        // The value is bits x 2^(scaleExponent).
        val nibblesBeforePoint = pointAt - leading
        val scaleExponent = binaryExponent + 4L * nibblesBeforePoint - bitCount
        // Normalise so the highest set bit is bit 63.
        val shift = bits.countLeadingZeroBits()
        bits = bits shl shift
        val unbiased = scaleExponent + 63 - shift // exponent of the leading bit
        if (unbiased > 1023) return Double.POSITIVE_INFINITY
        val keep = if (unbiased >= -1022) 53 else (53 - (-1022 - unbiased)).coerceAtLeast(0).toInt()
        if (keep == 0 && unbiased < -1075) return 0.0
        val dropped = 64 - keep
        var mantissa = if (dropped >= 64) 0UL else bits shr dropped
        val remainder = if (dropped >= 64) bits else bits and ((1UL shl dropped) - 1UL)
        val half = 1UL shl (dropped - 1)
        val roundUp = remainder > half || (remainder == half && (sticky || (mantissa and 1UL) == 1UL)) ||
            (remainder == half && sticky)
        if (roundUp) mantissa += 1UL
        // value = mantissa x 2^(unbiased - (keep - 1))
        return scaleByPowerOfTwo(mantissa.toDouble(), unbiased - (keep - 1))
    }

    private fun scaleByPowerOfTwo(value: Double, exponent: Long): Double {
        var result = value
        var remaining = exponent
        while (remaining > 0) {
            val step = minOf(remaining, 1000L)
            result *= 2.0.pow(step.toInt())
            remaining -= step
        }
        while (remaining < 0) {
            val step = maxOf(remaining, -1000L)
            result *= 2.0.pow(step.toInt())
            remaining -= step
        }
        return result
    }

    private fun Double.pow(n: Int): Double {
        var result = 1.0
        var base = this
        var e = if (n < 0) -n else n
        while (e > 0) {
            if (e and 1 == 1) result *= base
            base *= base
            e = e shr 1
        }
        return if (n < 0) 1.0 / result else result
    }

    private fun Char.isHexDigitAscii(): Boolean = this in '0'..'9' || this in 'a'..'f' || this in 'A'..'F'
}
