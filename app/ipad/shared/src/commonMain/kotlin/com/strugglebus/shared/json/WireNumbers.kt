package com.strugglebus.shared.json

/**
 * The number parsing the JSON reader needs, on the Kotlin standard library. Only plain decimal
 * numbers in ASCII digits are read; where Android's JDK also takes a hexadecimal float, "NaN",
 * "Infinity", a type suffix or non-ASCII digits in a quoted number, this refuses it.
 */
internal object WireNumbers {
    private val DECIMAL = Regex("[+-]?(?:[0-9]+\\.?[0-9]*|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
    private const val MAX_EXPONENT_DIGITS = 10

    fun parseLong(text: String): Long? = text.toLongOrNull()

    fun parseInt(text: String): Int? = text.toIntOrNull()

    /**
     * A finite or infinite double from a plain decimal number, or null. Spaces and control
     * characters around it are ignored, as Double.parseDouble ignores them.
     */
    fun parseDouble(raw: String): Double? {
        val text = raw.trim { it <= ' ' }
        return if (DECIMAL.matches(text)) text.toDoubleOrNull() else null
    }

    /** The exact whole number a plain decimal number stands for, or null if it has a fraction or leaves the Long range. */
    fun exactLong(text: String): Long? {
        if (!DECIMAL.matches(text)) return null
        val negative = text[0] == '-'
        val unsigned = text.trimStart('+', '-')
        val mantissa = unsigned.substringBefore('e').substringBefore('E')
        val exponentText = unsigned.substring(mantissa.length).drop(1).trimStart('+')
        val exponent = when {
            exponentText.isEmpty() -> 0L
            else -> {
                val digits = exponentText.trimStart('-').trimStart('0')
                if (digits.length > MAX_EXPONENT_DIGITS) return null
                val value = digits.ifEmpty { "0" }.toLong()
                if (exponentText.startsWith('-')) -value else value
            }
        }
        val integerPart = mantissa.substringBefore('.')
        val fractionPart = mantissa.substringAfter('.', "")
        val digits = (integerPart + fractionPart).trimStart('0')
        if (digits.isEmpty()) return 0L
        // The value is digits × 10^(exponent − fraction length).
        val shift = exponent - fractionPart.length
        val whole = if (shift >= 0) {
            if (digits.length + shift > 19) return null
            digits + "0".repeat(shift.toInt())
        } else {
            val drop = -shift
            if (drop >= digits.length) return null
            val kept = digits.length - drop.toInt()
            if (digits.substring(kept).any { it != '0' }) return null
            digits.substring(0, kept)
        }
        return (if (negative) "-$whole" else whole).toLongOrNull()
    }
}
