package com.strugglebus.shared.time

import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlinx.datetime.LocalDateTime

/** [JavaFormat] against java.util.Formatter and DateTimeFormatter on the same inputs. */
class JavaFormatDifferentialTest {
    // HostsLogic's oneDecimal: String.format(Locale.ROOT, "%.1f", value).
    private fun reference(value: Double): String = String.format(Locale.ROOT, "%.1f", value)

    private fun check(value: Double) {
        assertEquals(reference(value), JavaFormat.oneDecimal(value), "${value.toRawBits().toULong().toString(16)} ($value)")
    }

    @Test
    fun oneDecimalEdges() {
        val values = listOf(
            0.0, -0.0, Double.NaN, Double.POSITIVE_INFINITY, Double.NEGATIVE_INFINITY,
            Double.MIN_VALUE, -Double.MIN_VALUE, Double.MAX_VALUE, -Double.MAX_VALUE, java.lang.Double.MIN_NORMAL,
            0.05, 0.15, 0.25, 0.35, 0.45, 0.55, 0.65, 0.75, 0.85, 0.95, -0.05, -0.95, 0.04999999999999999,
            0.049999999999999996, 0.5, 1.5, 2.5, -0.5, -1.5, 9.95, 9.949999999999999, 99.95, 999.95, -999.95,
            12.25, 3.0, 0.01, -0.01, 0.1, 0.2, 0.3, 1.0 / 3, 2.0 / 3, 1e-5, 5e-2, 1e-300, 1e7, 1e15, 1e16, 1e17,
            1e20, 1e21, 1e22, 1e23, 2e23, 1.0E-3, 2.0E-3, 1e100, 1e300, 123456789.95, 4.35, 4.45, 2.675, 1.005,
            9007199254740991.0, 9007199254740993.0, 0.000999, 0.00099, 1e-4, 9.5e-2, 0.0999999, 0.99999, 999999.95,
        )
        values.forEach(::check)
    }

    @Test
    fun oneDecimalRandom() {
        val random = Random(20261218)
        repeat(100_000) { check(Double.fromBits(random.nextLong())) }
        repeat(50_000) {
            // Halves at the second decimal, where rounding decides.
            val tenths = random.nextLong(-10_000_000L, 10_000_000L)
            check((tenths * 10 + 5) / 100.0)
            check(tenths / 10.0 + 0.05)
        }
        repeat(50_000) { check(random.nextInt() / 2.0) }
        repeat(50_000) { check(random.nextDouble(-1e6, 1e6)) }
        repeat(20_000) { check(random.nextDouble() * 10.0.pow(random.nextInt(-12, 309))) }
        repeat(20_000) { check(-random.nextDouble() * 10.0.pow(random.nextInt(-320, 25))) }
        repeat(20_000) { check(random.nextLong().toDouble()) }
        repeat(20_000) { check(random.nextDouble(0.0, 2048.0).let { (it * 1000).toLong() / 1000.0 }) }
    }

    private fun Double.pow(exponent: Int): Double = Math.pow(this, exponent.toDouble())

    @Test
    fun monthNamesAreLocaleUks() {
        val formatter = DateTimeFormatter.ofPattern("MMM", Locale.UK)
        val expected = (1..12).map { formatter.format(LocalDate.of(2026, it, 1)) }
        assertEquals(expected, JavaFormat.UK_SHORT_MONTHS)
        assertEquals("Sept", JavaFormat.UK_SHORT_MONTHS[8])
    }

    @Test
    fun datePatternsAreLocaleUks() {
        val hourMinute = DateTimeFormatter.ofPattern("HH:mm", Locale.UK)
        val dayMonthTime = DateTimeFormatter.ofPattern("d MMM HH:mm", Locale.UK)
        val padded = DateTimeFormatter.ofPattern("dd MMM · HH:mm", Locale.UK)
        val random = Random(20261219)
        val fixed = listOf(
            java.time.LocalDateTime.of(2026, 9, 5, 7, 5, 0),
            java.time.LocalDateTime.of(2026, 1, 1, 0, 0, 0),
            java.time.LocalDateTime.of(2026, 12, 31, 23, 59, 59, 999_999_999),
            java.time.LocalDateTime.of(2024, 2, 29, 12, 0, 0),
        )
        val randomDates = List(50_000) {
            val date = LocalDate.ofEpochDay(random.nextLong(LocalDate.of(1, 1, 1).toEpochDay(), LocalDate.of(9999, 12, 31).toEpochDay()))
            date.atTime(random.nextInt(24), random.nextInt(60), random.nextInt(60), random.nextInt(1_000_000_000))
        }
        for (at in fixed + randomDates) {
            val ported = LocalDateTime(at.year, at.monthValue, at.dayOfMonth, at.hour, at.minute, at.second, at.nano)
            assertEquals(hourMinute.format(at), JavaFormat.hourMinute(ported), "$at")
            assertEquals(dayMonthTime.format(at), JavaFormat.dayMonthTime(ported), "$at")
            assertEquals(padded.format(at), JavaFormat.paddedDayMonthTime(ported), "$at")
        }
    }
}
