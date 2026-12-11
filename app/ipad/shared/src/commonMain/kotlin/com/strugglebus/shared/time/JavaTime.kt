package com.strugglebus.shared.time

import kotlin.time.Instant

/**
 * The parts of java.time the Android app relies on, ported so this module gives the same answers
 * on every platform: `Instant.parse` (ISO_INSTANT), `OffsetDateTime.parse` (ISO_OFFSET_DATE_TIME),
 * `ZonedDateTime.parse(value, RFC_1123_DATE_TIME)`, `Instant.toEpochMilli` and `Duration.between`.
 * Each parser follows OpenJDK 17's DateTimeFormatterBuilder and Parsed step by step; the JVM tests
 * check them against java.time itself. Failures throw [IllegalArgumentException] where java.time
 * throws DateTimeParseException.
 */
internal object JavaTime {
    /** java.time.Instant.MIN and MAX, in epoch seconds. */
    const val MIN_SECOND = -31557014167219200L
    const val MAX_SECOND = 31556889864403199L

    private const val SECONDS_PER_DAY = 86_400L
    private const val SECONDS_PER_10000_YEARS = 146_097L * 25L * SECONDS_PER_DAY
    private const val DAYS_0000_TO_1970 = 146_097L * 5L - (30L * 365L + 7L)
    private const val MAX_YEAR = 999_999_999L
    private const val MAX_OFFSET = 18 * 3_600L

    /** `Instant.parse(text)`. */
    fun parseInstant(text: String): Instant {
        val cursor = Cursor(text, strict = true)
        val date = cursor.isoLocalDate()
        cursor.literal('T')
        val hour = cursor.number(2, 2, SignStyle.NOT_NEGATIVE)
        cursor.literal(':')
        val minute = cursor.number(2, 2, SignStyle.NOT_NEGATIVE)
        cursor.literal(':')
        val second = cursor.number(2, 2, SignStyle.NOT_NEGATIVE)
        val nano = cursor.fraction() ?: 0
        val offset = cursor.offset(colon = true, strictMinutes = true, noOffsetText = "Z")
        cursor.requireEnd()

        var hourValue = hour
        var sec = second
        var days = 0L
        if (hourValue == 24L && minute == 0L && sec == 0L && nano == 0) {
            hourValue = 0
            days = 1
        } else if (hourValue == 23L && minute == 59L && sec == 60L) {
            sec = 59
        }
        // InstantPrinterParser: (int) yearParsed % 10_000, the rest added as whole 10,000-year spans.
        val year = (date.year.toInt() % 10_000).toLong()
        val epochSeconds = try {
            requireValidDate(year, date.month, date.day)
            require(hourValue in 0..23 && minute in 0..59 && sec in 0..59) { "Invalid time" }
            requireValidOffset(offset)
            val epochDay = toEpochDay(year, date.month, date.day) + days
            val local = epochDay * SECONDS_PER_DAY + hourValue * 3_600L + minute * 60L + sec
            addExact(local - offset, multiplyExact(date.year / 10_000L, SECONDS_PER_10000_YEARS))
        } catch (failure: RuntimeException) {
            throw IllegalArgumentException("Text '$text' could not be parsed", failure)
        }
        return instantOf(epochSeconds, nano, text)
    }

    /** `OffsetDateTime.parse(text).toInstant()`. */
    fun parseOffsetDateTime(text: String): Instant {
        val cursor = Cursor(text, strict = true)
        val date = cursor.isoLocalDate()
        cursor.literal('T')
        val hour = cursor.number(2, 2, SignStyle.NOT_NEGATIVE)
        cursor.literal(':')
        val minute = cursor.number(2, 2, SignStyle.NOT_NEGATIVE)
        var second = 0L
        var nano = 0
        cursor.optional {
            literal(':')
            val parsedSecond = number(2, 2, SignStyle.NOT_NEGATIVE)
            nano = fraction() ?: 0
            second = parsedSecond
        }
        // ISO_OFFSET_DATE_TIME parses its offset id leniently: "+HH", "+HH:mm" or "+HH:mm:ss".
        val offset = cursor.offset(colon = true, strictMinutes = false, noOffsetText = "Z")
        cursor.requireEnd()
        return try {
            require(date.year in -MAX_YEAR..MAX_YEAR) { "Invalid year" }
            requireValidDate(date.year, date.month, date.day)
            require(hour in 0..23 && minute in 0..59 && second in 0..59) { "Invalid time" }
            requireValidOffset(offset)
            val epochDay = toEpochDay(date.year, date.month, date.day)
            val local = epochDay * SECONDS_PER_DAY + hour * 3_600L + minute * 60L + second
            instantOf(local - offset, nano, text)
        } catch (failure: RuntimeException) {
            throw IllegalArgumentException("Text '$text' could not be parsed", failure)
        }
    }

    /** `ZonedDateTime.parse(text, DateTimeFormatter.RFC_1123_DATE_TIME).toInstant()`. */
    fun parseRfc1123(text: String): Instant {
        val cursor = Cursor(text, strict = false)
        var dayOfWeek: Long? = null
        cursor.optional {
            val value = text(DAYS_OF_WEEK)
            literal(", ")
            dayOfWeek = value
        }
        val day = cursor.number(1, 2, SignStyle.NOT_NEGATIVE)
        cursor.literal(' ')
        val month = cursor.text(MONTHS)
        cursor.literal(' ')
        val year = cursor.number(4, 4, SignStyle.NOT_NEGATIVE)
        cursor.literal(' ')
        val hour = cursor.number(2, 2, SignStyle.NOT_NEGATIVE)
        cursor.literal(':')
        val minute = cursor.number(2, 2, SignStyle.NOT_NEGATIVE)
        var second: Long? = null
        cursor.optional {
            literal(':')
            second = number(2, 2, SignStyle.NOT_NEGATIVE)
        }
        cursor.literal(' ')
        // appendOffset("+HHMM", "GMT") parsed leniently: "+HH", "+HHmm" or "+HHmmss".
        val offset = cursor.offset(colon = false, strictMinutes = false, noOffsetText = "GMT")
        cursor.requireEnd()
        return try {
            // ResolverStyle.SMART: a day of 29 to 31 past the month's end becomes its last day.
            require(year in -MAX_YEAR..MAX_YEAR && month in 1..12 && day in 1..31) { "Invalid date" }
            val dayOfMonth = when (month.toInt()) {
                4, 6, 9, 11 -> minOf(day, 30L)
                2 -> minOf(day, if (isLeap(year)) 29L else 28L)
                else -> day
            }
            val epochDay = toEpochDay(year, month, dayOfMonth)
            val sec = second ?: 0L
            require(minute in 0..59) { "Invalid minute" }
            val endOfDay = hour == 24L && minute == 0L && sec == 0L
            if (!endOfDay) require(hour in 0..23 && sec in 0..59) { "Invalid time" }
            dayOfWeek?.let { require(it == dayOfWeekOf(epochDay)) { "Conflict found" } }
            val resolvedDay = if (endOfDay) epochDay + 1 else epochDay
            if (endOfDay) require(resolvedDay <= toEpochDay(MAX_YEAR, 12, 31)) { "Invalid date" }
            requireValidOffset(offset)
            val local = resolvedDay * SECONDS_PER_DAY + if (endOfDay) 0L else hour * 3_600L + minute * 60L + sec
            instantOf(local - offset, 0, text)
        } catch (failure: RuntimeException) {
            throw IllegalArgumentException("Text '$text' could not be parsed", failure)
        }
    }

    /** `Instant.toEpochMilli()`, which throws [ArithmeticException] when it overflows a Long. */
    fun toEpochMilli(instant: Instant): Long {
        val seconds = instant.epochSeconds
        val nanos = instant.nanosecondsOfSecond
        return if (seconds < 0 && nanos > 0) {
            addExact(multiplyExact(seconds + 1, 1_000L), nanos / 1_000_000L - 1_000L)
        } else {
            addExact(multiplyExact(seconds, 1_000L), (nanos / 1_000_000).toLong())
        }
    }

    /** `instant.plusSeconds(seconds)`, which throws past java.time's range. */
    fun plusSeconds(instant: Instant, seconds: Long): Instant =
        instantOf(addExact(instant.epochSeconds, seconds), instant.nanosecondsOfSecond, null)

    /** `LocalDate.of(year, month, day).toEpochDay()`, for a valid date. */
    fun toEpochDay(year: Long, month: Long, day: Long): Long {
        var total = 365L * year
        total += if (year >= 0) {
            (year + 3) / 4 - (year + 99) / 100 + (year + 399) / 400
        } else {
            -(year / -4 - year / -100 + year / -400)
        }
        total += (367 * month - 362) / 12
        total += day - 1
        if (month > 2) {
            total--
            if (!isLeap(year)) total--
        }
        return total - DAYS_0000_TO_1970
    }

    /** 1 for Monday to 7 for Sunday, as java.time's DayOfWeek. */
    fun dayOfWeekOf(epochDay: Long): Long = floorMod(epochDay + 3, 7L) + 1

    fun isLeap(year: Long): Boolean = (year and 3L) == 0L && (year % 100 != 0L || year % 400 == 0L)

    private fun requireValidDate(year: Long, month: Long, day: Long) {
        require(month in 1..12) { "Invalid month" }
        val length = when (month.toInt()) {
            2 -> if (isLeap(year)) 29 else 28
            4, 6, 9, 11 -> 30
            else -> 31
        }
        require(day in 1..length) { "Invalid date" }
    }

    private fun requireValidOffset(offset: Long) {
        require(offset in -MAX_OFFSET..MAX_OFFSET) { "Zone offset not in valid range" }
    }

    private fun instantOf(epochSeconds: Long, nano: Int, text: String?): Instant {
        if (epochSeconds < MIN_SECOND || epochSeconds > MAX_SECOND) {
            throw IllegalArgumentException(
                if (text == null) "Instant exceeds minimum or maximum instant" else "Text '$text' could not be parsed",
            )
        }
        return Instant.fromEpochSeconds(epochSeconds, nano)
    }

    fun multiplyExact(a: Long, b: Long): Long {
        val high = multiplyHigh(a, b)
        val result = a * b
        if ((high != 0L || result < 0) && (high != -1L || result >= 0)) throw ArithmeticException("long overflow")
        return result
    }

    fun addExact(a: Long, b: Long): Long {
        val result = a + b
        if (((a xor result) and (b xor result)) < 0) throw ArithmeticException("long overflow")
        return result
    }

    /** Math.multiplyHigh: the upper 64 bits of the 128-bit product. */
    private fun multiplyHigh(x: Long, y: Long): Long {
        val x1 = x shr 32
        val x2 = x and 0xFFFFFFFFL
        val y1 = y shr 32
        val y2 = y and 0xFFFFFFFFL
        val z2 = x2 * y2
        val t = x1 * y2 + (z2 ushr 32)
        var z1 = t and 0xFFFFFFFFL
        val z0 = t shr 32
        z1 += x2 * y1
        return x1 * y1 + z0 + (z1 shr 32)
    }

    private fun floorMod(x: Long, y: Long): Long = ((x % y) + y) % y

    private val DAYS_OF_WEEK = listOf("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    private val MONTHS = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    private enum class SignStyle { NORMAL, NOT_NEGATIVE, EXCEEDS_PAD }

    private class Date(val year: Long, val month: Long, val day: Long)

    /** One case-insensitive parse over [text]; [strict] is java.time's strict parsing. */
    private class Cursor(private val text: String, private val strict: Boolean) {
        var position = 0

        fun requireEnd() {
            if (position != text.length) fail()
        }

        fun fail(): Nothing = throw IllegalArgumentException("Text '$text' could not be parsed at index $position")

        /** An optional section: when [block] fails, parsing carries on from where it started. */
        fun optional(block: Cursor.() -> Unit) {
            val start = position
            try {
                block()
            } catch (_: IllegalArgumentException) {
                position = start
            }
        }

        fun literal(expected: Char) {
            if (position == text.length || !charEquals(text[position], expected)) fail()
            position++
        }

        fun literal(expected: String) {
            if (!regionEquals(expected, position)) fail()
            position += expected.length
        }

        private fun regionEquals(expected: String, at: Int): Boolean {
            if (at + expected.length > text.length) return false
            for (i in expected.indices) if (!charEquals(text[at + i], expected[i])) return false
            return true
        }

        /** DateTimeFormatter.ISO_LOCAL_DATE. */
        fun isoLocalDate(): Date {
            val year = number(4, 10, SignStyle.EXCEEDS_PAD)
            literal('-')
            val month = number(2, 2, SignStyle.NOT_NEGATIVE)
            literal('-')
            val day = number(2, 2, SignStyle.NOT_NEGATIVE)
            return Date(year, month, day)
        }

        /** NumberPrinterParser.parse, for a value with no adjacent value after it. */
        fun number(minWidth: Int, maxWidth: Int, signStyle: SignStyle): Long {
            val length = text.length
            if (position == length) fail()
            var start = position
            var negative = false
            var positive = false
            val fixedWidth = minWidth == maxWidth
            when (text[start]) {
                '+' -> {
                    if (!signAllowed(signStyle, positive = true, fixedWidth)) fail()
                    positive = true
                    start++
                }
                '-' -> {
                    if (!signAllowed(signStyle, positive = false, fixedWidth)) fail()
                    negative = true
                    start++
                }
            }
            val minEnd = start + if (strict) minWidth else 1
            if (minEnd > length) failAt(start)
            val maxEnd = minOf(start + if (strict) maxWidth else 9, length)
            var total = 0L
            var pos = start
            while (pos < maxEnd) {
                val digit = digitOf(text[pos])
                if (digit < 0) {
                    if (pos < minEnd) failAt(start)
                    break
                }
                total = total * 10 + digit
                pos++
            }
            if (negative) {
                if (total == 0L && strict) failAt(start - 1)
                total = -total
            } else if (signStyle == SignStyle.EXCEEDS_PAD && strict) {
                val parsed = pos - start
                if (positive) {
                    if (parsed <= minWidth) failAt(start - 1)
                } else if (parsed > minWidth) {
                    failAt(start)
                }
            }
            position = pos
            return total
        }

        private fun failAt(index: Int): Nothing {
            position = index
            fail()
        }

        /** SignStyle.parse. */
        private fun signAllowed(style: SignStyle, positive: Boolean, fixedWidth: Boolean): Boolean = when (style) {
            SignStyle.NORMAL -> !positive || !strict
            SignStyle.EXCEEDS_PAD -> true
            SignStyle.NOT_NEGATIVE -> !strict && !fixedWidth
        }

        /** appendFraction(NANO_OF_SECOND, 0, 9, true): null when there is no decimal point. */
        fun fraction(): Int? {
            if (position == text.length || text[position] != '.') return null
            val start = position + 1
            val maxEnd = minOf(start + 9, text.length)
            var pos = start
            var total = 0
            while (pos < maxEnd) {
                val digit = digitOf(text[pos])
                if (digit < 0) break
                total = total * 10 + digit
                pos++
            }
            repeat(9 - (pos - start)) { total *= 10 }
            position = pos
            return total
        }

        /** A text value from [names] (1-based) or, when parsing leniently, a number. */
        fun text(names: List<String>): Long {
            for ((index, name) in names.withIndex()) {
                if (regionEquals(name, position)) {
                    position += name.length
                    return index + 1L
                }
            }
            if (strict) fail()
            return number(1, 19, SignStyle.NORMAL)
        }

        /**
         * OffsetIdPrinterParser.parse with a padded hour, in seconds. [strictMinutes] is the strict
         * "+HH:MM:ss" (minutes required); otherwise minutes and then seconds are each optional.
         */
        fun offset(colon: Boolean, strictMinutes: Boolean, noOffsetText: String): Long {
            if (position == text.length) fail()
            if (regionEquals(noOffsetText, position)) {
                position += noOffsetText.length
                return 0L
            }
            val sign = text[position]
            if (sign != '+' && sign != '-') fail()
            val parts = IntArray(4)
            parts[0] = position + 1
            if (!parseDigits(parts, colon = false, index = 1)) parts[0] = parts[0].inv()
            if (strictMinutes) {
                if (!parseDigits(parts, colon, index = 2)) parts[0] = parts[0].inv()
                parseDigits(parts, colon, index = 3)
            } else if (parseDigits(parts, colon, index = 2)) {
                parseDigits(parts, colon, index = 3)
            }
            if (parts[0] <= 0) fail()
            if (parts[1] > 23 || parts[2] > 59 || parts[3] > 59) {
                throw IllegalArgumentException("Value out of range: Hour[0-23], Minute[0-59], Second[0-59]")
            }
            position = parts[0]
            val seconds = parts[1] * 3_600L + parts[2] * 60L + parts[3]
            return if (sign == '-') -seconds else seconds
        }

        /** OffsetIdPrinterParser.parseDigits. */
        private fun parseDigits(parts: IntArray, colon: Boolean, index: Int): Boolean {
            var pos = parts[0]
            if (pos < 0) return true
            if (colon && index != 1) {
                if (pos + 1 > text.length || text[pos] != ':') return false
                pos++
            }
            if (pos + 2 > text.length) return false
            val first = text[pos++]
            val second = text[pos++]
            if (first !in '0'..'9' || second !in '0'..'9') return false
            val value = (first - '0') * 10 + (second - '0')
            if (value > 59) return false
            parts[index] = value
            parts[0] = pos
            return true
        }

        private fun digitOf(char: Char): Int = if (char in '0'..'9') char - '0' else -1

        /** DateTimeParseContext.charEqualsIgnoreCase. */
        private fun charEquals(a: Char, b: Char): Boolean =
            a == b || a.uppercaseChar() == b.uppercaseChar() || a.lowercaseChar() == b.lowercaseChar()
    }
}

/**
 * `java.time.Duration.between(start, end)`: whole seconds rounded down and the nanoseconds left
 * over, so its getters truncate exactly as java.time's do.
 */
internal class JavaDuration private constructor(val seconds: Long, val nanos: Int) : Comparable<JavaDuration> {
    val isNegative: Boolean get() = seconds < 0

    fun toMinutes(): Long = seconds / 60
    fun toHours(): Long = seconds / 3_600
    fun toDays(): Long = seconds / 86_400

    override fun compareTo(other: JavaDuration): Int =
        if (seconds != other.seconds) seconds.compareTo(other.seconds) else nanos.compareTo(other.nanos)

    override fun equals(other: Any?): Boolean = other is JavaDuration && seconds == other.seconds && nanos == other.nanos
    override fun hashCode(): Int = (seconds xor (seconds ushr 32)).toInt() + 51 * nanos

    companion object {
        fun between(start: Instant, end: Instant): JavaDuration {
            var seconds = JavaTime.addExact(end.epochSeconds, -start.epochSeconds)
            var nanos = end.nanosecondsOfSecond - start.nanosecondsOfSecond
            if (nanos < 0) {
                nanos += 1_000_000_000
                seconds--
            }
            return JavaDuration(seconds, nanos)
        }

        fun ofSeconds(seconds: Long): JavaDuration = JavaDuration(seconds, 0)
    }
}
