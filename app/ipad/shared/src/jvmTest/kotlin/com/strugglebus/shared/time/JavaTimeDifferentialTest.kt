package com.strugglebus.shared.time

import java.time.DateTimeException
import java.time.Duration
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.Year
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlin.test.fail
import kotlin.time.Instant

/**
 * [JavaTime] and [JavaDuration] against java.time itself: fixed edge cases, then seeded random
 * inputs. Each input gives the same instant on both sides, or both throw.
 */
class JavaTimeDifferentialTest {
    private fun java(instant: Instant): java.time.Instant =
        java.time.Instant.ofEpochSecond(instant.epochSeconds, instant.nanosecondsOfSecond.toLong())

    /** "s.nnnnnnnnn", or the kind of failure; the port's failures are IAE (parsing) or ArithmeticException. */
    private fun describe(result: Result<java.time.Instant>): String =
        result.fold({ "${it.epochSecond}.${it.nano.toString().padStart(9, '0')}" }, { "threw" })

    private fun checkPortFailure(input: String, failure: Throwable?) {
        if (failure != null && failure !is IllegalArgumentException && failure !is ArithmeticException) {
            fail("'$input': the port threw ${failure::class.simpleName}: ${failure.message}")
        }
    }

    private fun compareParse(
        inputs: Iterable<String>,
        reference: (String) -> java.time.Instant,
        port: (String) -> Instant,
    ): Int {
        val mismatches = mutableListOf<String>()
        var accepted = 0
        for (input in inputs) {
            val expected = runCatching { reference(input) }
            expected.exceptionOrNull()?.let {
                assertTrue(it is DateTimeException || it is ArithmeticException, "'$input': java.time threw $it")
            }
            val actualResult = runCatching { port(input) }
            checkPortFailure(input, actualResult.exceptionOrNull())
            val actual = actualResult.map(::java)
            if (expected.isSuccess) accepted++
            if (describe(expected) != describe(actual)) {
                mismatches += "'$input': java.time ${describe(expected)}, port ${describe(actual)}"
            }
        }
        if (mismatches.isNotEmpty()) {
            fail("${mismatches.size} mismatches, the first:\n" + mismatches.take(25).joinToString("\n"))
        }
        return accepted
    }

    // ---- Instant.parse ----------------------------------------------------------------------

    private val instantEdges = listOf(
        "2026-09-08T00:00:00Z", "2026-09-08T00:00:00z", "2026-09-08t00:00:00Z", "2026-09-08T00:00:00.Z",
        "2026-09-08T00:00:00.1Z", "2026-09-08T00:00:00.123456789Z", "2026-09-08T00:00:00.1234567891Z",
        "2026-09-08T00:00:00+01:00", "2026-09-08T00:00:00+01:30:15", "2026-09-08T00:00:00+01",
        "2026-09-08T00:00:00+0100", "2026-09-08T00:00:00-18:00", "2026-09-08T00:00:00+18:00:01",
        "2026-09-08T00:00:00+19:00", "2026-09-08T00:00:00+00:60", "2026-09-08T00:00:00-00:00",
        "2026-09-08T24:00:00Z", "2026-09-08T24:00:00.000000001Z", "2026-12-31T24:00:00Z", "2026-09-08T24:00:01Z",
        "2026-09-08T23:59:60Z", "2026-09-08T23:59:60.5Z", "2026-09-08T22:59:60Z", "2026-09-08T23:60:00Z",
        "2024-02-29T00:00:00Z", "2026-02-29T00:00:00Z", "1900-02-29T00:00:00Z", "2000-02-29T00:00:00Z",
        "2026-04-31T00:00:00Z", "2026-00-10T00:00:00Z", "2026-13-10T00:00:00Z", "2026-01-00T00:00:00Z",
        "0000-01-01T00:00:00Z", "-0001-01-01T00:00:00Z", "-0000-01-01T00:00:00Z", "+2026-01-01T00:00:00Z",
        "+12026-01-01T00:00:00Z", "12026-01-01T00:00:00Z", "+1000000000-01-01T00:00:00Z",
        "+1000000000-12-31T23:59:59.999999999Z", "-1000000000-01-01T00:00:00Z", "+999999999-12-31T23:59:59Z",
        "-999999999-01-01T00:00:00Z", "+9999999999-01-01T00:00:00Z", "-9999999999-01-01T00:00:00Z",
        "+1000000001-01-01T00:00:00Z", "999-01-01T00:00:00Z", "2026-1-01T00:00:00Z", "2026-01-01T0:00:00Z",
        "2026-01-01T00:00Z", "2026-01-01 00:00:00Z", "2026-01-01T00:00:00", "2026-01-01T00:00:00Zx", "",
        "unknown", "2026-01-01T00:00:00+01:00[Europe/London]", "２０２６-01-01T00:00:00Z", "2026-01-01T00:00:00GMT",
        "1970-01-01T00:00:00Z", "1969-12-31T23:59:59.999999999Z",
    )

    @Test
    fun instantParseEdges() {
        compareParse(instantEdges, java.time.Instant::parse, JavaTime::parseInstant)
    }

    @Test
    fun instantParseRandom() {
        val random = Random(20261211)
        val inputs = List(40_000) { isoText(random, secondsRequired = true) }
        val accepted = compareParse(inputs, java.time.Instant::parse, JavaTime::parseInstant)
        assertTrue(accepted > 2_000, "only $accepted inputs were valid")
    }

    // ---- OffsetDateTime.parse ---------------------------------------------------------------

    @Test
    fun offsetDateTimeParseEdges() {
        val extra = listOf(
            "2026-09-08T00:00Z", "2026-09-08T00:00+01:00", "2026-09-08T00:00:00+01", "2026-09-08T00:00+01:30:45",
            "2026-09-08T00:00:+01:00", "2026-09-08T00:00.5Z", "+999999999-12-31T23:59:59-18:00",
            "-999999999-01-01T00:00:00+18:00", "+1000000000-01-01T00:00:00Z", "2026-09-08T24:00Z",
        )
        compareParse(instantEdges + extra, { OffsetDateTime.parse(it).toInstant() }, JavaTime::parseOffsetDateTime)
    }

    @Test
    fun offsetDateTimeParseRandom() {
        val random = Random(20261212)
        val inputs = List(40_000) { isoText(random, secondsRequired = false) }
        val accepted = compareParse(inputs, { OffsetDateTime.parse(it).toInstant() }, JavaTime::parseOffsetDateTime)
        assertTrue(accepted > 2_000, "only $accepted inputs were valid")
    }

    // ---- RFC 1123 ---------------------------------------------------------------------------

    private fun rfc1123(text: String): java.time.Instant =
        ZonedDateTime.parse(text, DateTimeFormatter.RFC_1123_DATE_TIME).toInstant()

    @Test
    fun rfc1123Edges() {
        val inputs = listOf(
            "Tue, 3 Jun 2008 11:05:30 GMT", "Tue, 03 Jun 2008 11:05:30 GMT", "3 Jun 2008 11:05:30 GMT",
            "Mon, 3 Jun 2008 11:05:30 GMT", "tue, 3 jun 2008 11:05:30 gmt", "TUE, 3 JUN 2008 11:05:30 GMT",
            "Tue, 3 Jun 2008 11:05 GMT", "Tue, 3 Jun 2008 11:05:30 +0200", "Tue, 3 Jun 2008 11:05:30 -0130",
            "Tue, 3 Jun 2008 11:05:30 +02", "Tue, 3 Jun 2008 11:05:30 +020015", "Tue, 3 Jun 2008 11:05:30 +02:00",
            "Tue, 3 Jun 2008 11:05:30 +1800", "Tue, 3 Jun 2008 11:05:30 +1801", "Tue, 3 Jun 2008 11:05:30 +2400",
            "Tue, 3 Jun 2008 11:05:30 Z", "Tue, 3 Jun 2008 11:05:30 UT", "Tue, 3 Jun 2008 11:05:30 +2",
            "Sat, 31 Jun 2008 11:05:30 GMT", "Mon, 30 Jun 2008 11:05:30 GMT", "Fri, 29 Feb 2008 00:00:00 GMT",
            "Sat, 30 Feb 2008 00:00:00 GMT", "Fri, 29 Feb 2008 00:00:00 GMT", "Sat, 31 Feb 2009 00:00:00 GMT",
            "32 Jan 2008 00:00:00 GMT", "0 Jan 2008 00:00:00 GMT", "1 Jan 2008 24:00:00 GMT", "31 Dec 2008 24:00 GMT",
            "1 Jan 2008 24:01:00 GMT", "1 Jan 2008 23:60:00 GMT", "1 Jan 2008 23:59:60 GMT", "1 Jan 2008 5:05:30 GMT",
            "1 6 2008 11:05:30 GMT", "3, 1 Jan 2008 11:05:30 GMT", "Tue,3 Jun 2008 11:05:30 GMT", "1 Jan 08 11:05:30 GMT",
            "1 Jan 02008 11:05:30 GMT", "1 Jan +2008 11:05:30 GMT", "123 Jan 2008 11:05:30 GMT", "1 Jan 2008 11:05:30",
            "1 Jan 2008 11:05:30  GMT", "1 Jan 2008 11:05:30 GMT ", "", "Tue, 3 Jun 2008", "1 Jan 2008 011:05:30 GMT",
            "1 Jan 0000 00:00:00 GMT", "1 Jan 9999 23:59:59 GMT", "31 Dec 9999 24:00 GMT", "1 13 2008 00:00 GMT",
            "1 Jan 2008 11:5:30 GMT", "1 Jan 2008 11:05:3 GMT", "8, 1 Jan 2008 11:05:30 GMT", "-1 Jan 2008 00:00 GMT",
        )
        compareParse(inputs, ::rfc1123, JavaTime::parseRfc1123)
    }

    @Test
    fun rfc1123Random() {
        val random = Random(20261213)
        val inputs = List(40_000) { rfcText(random) }
        val accepted = compareParse(inputs, ::rfc1123, JavaTime::parseRfc1123)
        assertTrue(accepted > 2_000, "only $accepted inputs were valid")
    }

    // ---- arithmetic -------------------------------------------------------------------------

    private fun randomSecond(random: Random): Long = when (random.nextInt(4)) {
        0 -> random.nextLong(JavaTime.MIN_SECOND, JavaTime.MAX_SECOND + 1)
        1 -> random.nextLong(-10_000_000_000L, 10_000_000_000L)
        2 -> random.nextLong(-1_000L, 1_000L)
        else -> if (random.nextBoolean()) JavaTime.MIN_SECOND + random.nextLong(0, 3) else JavaTime.MAX_SECOND - random.nextLong(0, 3)
    }

    private fun randomNano(random: Random): Int = when (random.nextInt(3)) {
        0 -> 0
        1 -> if (random.nextBoolean()) 999_999_999 else 1
        else -> random.nextInt(0, 1_000_000_000)
    }

    private fun randomInstant(random: Random): Instant = Instant.fromEpochSeconds(randomSecond(random), randomNano(random))

    @Test
    fun theInstantRangeIsJavas() {
        assertEquals(java.time.Instant.MIN.epochSecond, JavaTime.MIN_SECOND)
        assertEquals(java.time.Instant.MAX.epochSecond, JavaTime.MAX_SECOND)
        assertEquals(java.time.Instant.MIN, java(Instant.fromEpochSeconds(JavaTime.MIN_SECOND, 0)))
        assertEquals(java.time.Instant.MAX, java(Instant.fromEpochSeconds(JavaTime.MAX_SECOND, 999_999_999)))
    }

    @Test
    fun durationBetweenAndItsGetters() {
        val random = Random(20261214)
        repeat(100_000) {
            val start = randomInstant(random)
            val end = if (random.nextInt(4) == 0) Instant.fromEpochSeconds(start.epochSeconds + random.nextLong(-200, 200), randomNano(random)) else randomInstant(random)
            val expected = Duration.between(java(start), java(end))
            val actual = JavaDuration.between(start, end)
            val context = "between($start, $end)"
            assertEquals(expected.seconds, actual.seconds, context)
            assertEquals(expected.nano, actual.nanos, context)
            assertEquals(expected.isNegative, actual.isNegative, context)
            assertEquals(expected.toMinutes(), actual.toMinutes(), context)
            assertEquals(expected.toHours(), actual.toHours(), context)
            assertEquals(expected.toDays(), actual.toDays(), context)

            val other = random.nextLong(-1_000_000L, 1_000_000L).let { if (random.nextBoolean()) it else expected.seconds + random.nextLong(-1, 2) }
            assertEquals(
                expected.compareTo(Duration.ofSeconds(other)).coerceIn(-1, 1),
                actual.compareTo(JavaDuration.ofSeconds(other)).coerceIn(-1, 1),
                "$context against $other s",
            )
            assertEquals(expected == Duration.ofSeconds(other), actual == JavaDuration.ofSeconds(other), context)
        }
    }

    @Test
    fun plusSecondsAndToEpochMilli() {
        val random = Random(20261215)
        repeat(100_000) {
            val instant = randomInstant(random)
            val seconds = when (random.nextInt(5)) {
                0 -> random.nextLong()
                1 -> random.nextLong(-1_000_000L, 1_000_000L)
                2 -> if (random.nextBoolean()) Long.MAX_VALUE else Long.MIN_VALUE
                3 -> JavaTime.MAX_SECOND - instant.epochSeconds + random.nextLong(-2, 3)
                else -> JavaTime.MIN_SECOND - instant.epochSeconds + random.nextLong(-2, 3)
            }
            val expected = runCatching { java(instant).plusSeconds(seconds) }
            val actual = runCatching { JavaTime.plusSeconds(instant, seconds) }
            checkPortFailure("$instant + $seconds s", actual.exceptionOrNull())
            assertEquals(describe(expected), describe(actual.map(::java)), "$instant plusSeconds $seconds")

            val expectedMilli = runCatching { java(instant).toEpochMilli() }
            val actualMilli = runCatching { JavaTime.toEpochMilli(instant) }
            assertEquals(expectedMilli.getOrNull(), actualMilli.getOrNull(), "$instant toEpochMilli")
            if (expectedMilli.isFailure) assertTrue(actualMilli.exceptionOrNull() is ArithmeticException)
        }
        val limits = listOf(Long.MAX_VALUE / 1000, Long.MIN_VALUE / 1000, Long.MAX_VALUE / 1000 + 1, Long.MIN_VALUE / 1000 - 1)
        for (second in limits) for (nano in listOf(0, 1, 807_000_000, 807_999_999, 808_000_000, 999_999_999)) {
            val instant = Instant.fromEpochSeconds(second, nano)
            assertEquals(runCatching { java(instant).toEpochMilli() }.getOrNull(), runCatching { JavaTime.toEpochMilli(instant) }.getOrNull(), "$second.$nano")
        }
    }

    @Test
    fun calendarArithmetic() {
        val random = Random(20261216)
        repeat(100_000) {
            val year = when (random.nextInt(3)) {
                0 -> random.nextLong(-999_999_999L, 1_000_000_000L)
                1 -> random.nextLong(-3_000L, 3_000L)
                else -> random.nextLong(-1L, 1L) * 400 + random.nextLong(-1, 2)
            }
            val month = random.nextLong(1, 13)
            val day = random.nextLong(1, LocalDate.of(year.toInt(), month.toInt(), 1).lengthOfMonth() + 1L)
            val date = LocalDate.of(year.toInt(), month.toInt(), day.toInt())
            assertEquals(date.toEpochDay(), JavaTime.toEpochDay(year, month, day), "$date")
            assertEquals(date.dayOfWeek.value.toLong(), JavaTime.dayOfWeekOf(date.toEpochDay()), "$date")
            assertEquals(Year.isLeap(year), JavaTime.isLeap(year), "$year")

            val a = if (random.nextBoolean()) random.nextLong() else random.nextLong(-5_000_000_000L, 5_000_000_000L)
            val b = if (random.nextBoolean()) random.nextLong() else random.nextLong(-5_000_000_000L, 5_000_000_000L)
            assertEquals(runCatching { Math.multiplyExact(a, b) }.getOrNull(), runCatching { JavaTime.multiplyExact(a, b) }.getOrNull(), "$a * $b")
            assertEquals(runCatching { Math.addExact(a, b) }.getOrNull(), runCatching { JavaTime.addExact(a, b) }.getOrNull(), "$a + $b")
        }
        for (a in listOf(Long.MIN_VALUE, Long.MAX_VALUE, -1L, 0L, 1L, 2L, -2L, 3_037_000_499L, 3_037_000_500L, -3_037_000_500L)) {
            for (b in listOf(Long.MIN_VALUE, Long.MAX_VALUE, -1L, 0L, 1L, 2L, -2L, 3_037_000_499L, 3_037_000_500L, -3_037_000_500L)) {
                assertEquals(runCatching { Math.multiplyExact(a, b) }.getOrNull(), runCatching { JavaTime.multiplyExact(a, b) }.getOrNull(), "$a * $b")
                assertEquals(runCatching { Math.addExact(a, b) }.getOrNull(), runCatching { JavaTime.addExact(a, b) }.getOrNull(), "$a + $b")
            }
        }
    }

    @Test
    fun parsedInstantsRoundTripThroughJavaTimesText() {
        val random = Random(20261217)
        repeat(20_000) {
            val instant = randomInstant(random)
            val text = java(instant).toString()
            assertEquals(instant, JavaTime.parseInstant(text), text)
            val offsetText = text.replace("Z", "-01:30")
            assertEquals(
                describe(runCatching { OffsetDateTime.parse(offsetText).toInstant() }),
                describe(runCatching { java(JavaTime.parseOffsetDateTime(offsetText)) }),
                offsetText,
            )
        }
    }

    // ---- generators -------------------------------------------------------------------------

    private fun digits(random: Random, count: Int): String = buildString { repeat(count) { append('0' + random.nextInt(10)) } }

    private fun two(random: Random, usual: IntRange, unusual: IntRange): String {
        val value = if (random.nextInt(8) == 0) random.nextInt(unusual.first, unusual.last + 1) else random.nextInt(usual.first, usual.last + 1)
        return if (random.nextInt(30) == 0) value.toString() else value.toString().padStart(2, '0')
    }

    private fun isoText(random: Random, secondsRequired: Boolean): String {
        val text = StringBuilder()
        when (random.nextInt(12)) {
            0 -> text.append('+').append(digits(random, random.nextInt(3, 11)))
            1 -> text.append('-').append(digits(random, random.nextInt(3, 11)))
            2 -> text.append(digits(random, random.nextInt(1, 12)))
            3 -> text.append(listOf("+1000000000", "-1000000000", "+999999999", "-999999999", "0000", "-0000").random(random))
            else -> text.append(random.nextInt(0, 10_000).toString().padStart(4, '0'))
        }
        text.append('-').append(two(random, 1..12, 0..13)).append('-').append(two(random, 1..28, 0..32))
        text.append(if (random.nextInt(20) == 0) 't' else 'T')
        text.append(two(random, 0..23, 0..25)).append(':').append(two(random, 0..59, 0..61))
        if (secondsRequired || random.nextInt(4) != 0) {
            text.append(':').append(two(random, 0..59, 0..61))
            when (random.nextInt(4)) {
                0 -> text.append('.').append(digits(random, random.nextInt(0, 12)))
                1 -> text.append('.').append(digits(random, random.nextInt(1, 10)))
                else -> Unit
            }
        }
        text.append(offsetText(random, colon = true, noOffset = "Z"))
        return mutate(random, text.toString(), "0123456789-+:.TtZz ")
    }

    private fun offsetText(random: Random, colon: Boolean, noOffset: String): String {
        if (random.nextInt(3) == 0) return if (random.nextInt(8) == 0) noOffset.lowercase() else noOffset
        val separator = if (colon != (random.nextInt(10) == 0)) ":" else ""
        val sign = if (random.nextBoolean()) "+" else "-"
        val hours = two(random, 0..18, 0..24)
        return when (random.nextInt(6)) {
            0 -> sign + hours
            1 -> sign + hours + separator + two(random, 0..59, 0..61) + separator + two(random, 0..59, 0..61)
            2 -> ""
            else -> sign + hours + separator + two(random, 0..59, 0..61)
        }
    }

    private val days = listOf("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    private val months = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    private fun cased(random: Random, word: String): String = when (random.nextInt(8)) {
        0 -> word.lowercase()
        1 -> word.uppercase()
        else -> word
    }

    private fun rfcText(random: Random): String {
        val text = StringBuilder()
        when (random.nextInt(8)) {
            0 -> Unit
            1 -> text.append(random.nextInt(0, 9)).append(", ")
            else -> text.append(cased(random, days.random(random))).append(if (random.nextInt(20) == 0) "," else ", ")
        }
        text.append(random.nextInt(0, if (random.nextInt(8) == 0) 40 else 32).let { if (random.nextInt(4) == 0) it.toString().padStart(2, '0') else it.toString() })
        text.append(' ')
        text.append(if (random.nextInt(20) == 0) random.nextInt(0, 14).toString() else cased(random, months.random(random)))
        text.append(' ')
        text.append(
            when (random.nextInt(10)) {
                0 -> digits(random, random.nextInt(1, 7))
                else -> random.nextInt(1900, 2100).toString()
            },
        )
        text.append(' ').append(two(random, 0..23, 0..25)).append(':').append(two(random, 0..59, 0..61))
        if (random.nextInt(4) != 0) text.append(':').append(two(random, 0..59, 0..61))
        text.append(' ').append(offsetText(random, colon = false, noOffset = "GMT"))
        return mutate(random, text.toString(), "0123456789-+:, GMTJanMon")
    }

    /** One in four inputs gets a random edit: a character dropped, added or changed, or the end cut off. */
    private fun mutate(random: Random, text: String, alphabet: String): String {
        if (text.isEmpty() || random.nextInt(4) != 0) return text
        val at = random.nextInt(text.length)
        val char = alphabet[random.nextInt(alphabet.length)]
        return when (random.nextInt(4)) {
            0 -> text.removeRange(at, at + 1)
            1 -> text.substring(0, at) + char + text.substring(at)
            2 -> text.substring(0, at) + char + text.substring(at + 1)
            else -> text.substring(0, at)
        }
    }
}
