package com.strugglebus.shared.time

import kotlinx.datetime.LocalDateTime

/**
 * The few `DateTimeFormatter` patterns and `String.format` calls the Android app's screens use,
 * written out so every platform prints the same text. The JVM tests check them against the JDK.
 */
internal object JavaFormat {
    /** `MMM` in `Locale.UK` on JDK 17 (CLDR), which writes September as "Sept". */
    val UK_SHORT_MONTHS: List<String> =
        listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec")

    /** `HH:mm`. */
    fun hourMinute(at: LocalDateTime): String = "${twoDigits(at.hour)}:${twoDigits(at.minute)}"

    /** `d MMM HH:mm`. */
    fun dayMonthTime(at: LocalDateTime, months: List<String> = UK_SHORT_MONTHS): String =
        "${at.day} ${months[at.month.ordinal]} ${hourMinute(at)}"

    /** `dd MMM · HH:mm`. */
    fun paddedDayMonthTime(at: LocalDateTime, months: List<String> = UK_SHORT_MONTHS): String =
        "${twoDigits(at.day)} ${months[at.month.ordinal]} · ${hourMinute(at)}"

    private fun twoDigits(value: Int): String = if (value < 10) "0$value" else value.toString()

    /**
     * `String.format(Locale.ROOT, "%.1f", value)`: the digits of `Double.toString`, rounded half up
     * at the first decimal, as java.util.Formatter does.
     */
    fun oneDecimal(value: Double): String {
        if (value.isNaN()) return "NaN"
        if (value.isInfinite()) return if (value > 0) "Infinity" else "-Infinity"
        val negative = value < 0.0 || (value == 0.0 && 1.0 / value < 0.0)
        val (digits, pointAt) = decimalDigits(if (negative) -value else value)
        // digits[0 until pointAt] is the whole part (pointAt may be <= 0); keep one digit after the point.
        val keep = pointAt + 1
        val padded = StringBuilder()
        if (keep <= 0) {
            val roundsUp = keep == 0 && digits.isNotEmpty() && digits[0] >= '5'
            padded.append(if (roundsUp) "0.1" else "0.0")
            return (if (negative) "-" else "") + padded
        }
        val kept = CharArray(keep) { index -> if (index < digits.length) digits[index] else '0' }
        var carry = keep < digits.length && digits[keep] >= '5'
        var index = keep - 1
        while (carry && index >= 0) {
            if (kept[index] == '9') {
                kept[index] = '0'
                index--
            } else {
                kept[index] = kept[index] + 1
                carry = false
            }
        }
        val whole = (if (carry) "1" else "") + kept.concatToString(0, keep - 1)
        padded.append(whole.ifEmpty { "0" }).append('.').append(kept[keep - 1])
        return (if (negative) "-" else "") + padded
    }

    /** The significant digits of `value.toString()` and where the decimal point falls among them. */
    private fun decimalDigits(value: Double): Pair<String, Int> {
        val text = value.toString()
        val exponentAt = text.indexOfFirst { it == 'E' || it == 'e' }
        val mantissa = if (exponentAt < 0) text else text.substring(0, exponentAt)
        val exponent = if (exponentAt < 0) 0 else text.substring(exponentAt + 1).toInt()
        val point = mantissa.indexOf('.')
        val whole = if (point < 0) mantissa else mantissa.substring(0, point)
        val fraction = if (point < 0) "" else mantissa.substring(point + 1)
        val all = whole + fraction
        val leadingZeros = all.indexOfFirst { it != '0' }.let { if (it < 0) all.length else it }
        val digits = all.substring(leadingZeros)
        return digits to (whole.length + exponent - leadingZeros)
    }
}
