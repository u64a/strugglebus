package com.strugglebus.shared.ui

import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.format.MonthNames
import kotlinx.datetime.format.Padding
import kotlinx.datetime.format.char
import kotlin.math.abs
import kotlin.math.floor

/** The few date and number formats the screens show, the same text on every platform. */
internal object DisplayFormat {
    /** Short British month names as Android's `MMM` writes them in `Locale.UK`, September as "Sept". */
    val UK_SHORT_MONTHS: List<String> =
        listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec")

    private val HOUR_MINUTE = LocalDateTime.Format {
        hour()
        char(':')
        minute()
    }

    /** `HH:mm`. */
    fun hourMinute(at: LocalDateTime): String = HOUR_MINUTE.format(at)

    /** `d MMM HH:mm`. */
    fun dayMonthTime(at: LocalDateTime, months: List<String> = UK_SHORT_MONTHS): String = LocalDateTime.Format {
        day(padding = Padding.NONE)
        char(' ')
        monthName(MonthNames(months))
        char(' ')
        hour()
        char(':')
        minute()
    }.format(at)

    /** `dd MMM · HH:mm`. */
    fun paddedDayMonthTime(at: LocalDateTime, months: List<String> = UK_SHORT_MONTHS): String = LocalDateTime.Format {
        day()
        char(' ')
        monthName(MonthNames(months))
        chars(" · ")
        hour()
        char(':')
        minute()
    }.format(at)

    /**
     * One decimal place, rounded half up on the value's binary value. Android's `"%.1f"` rounds
     * the shortest decimal text instead, so a value such as 0.15 (just under it in binary) shows
     * as "0.1" here and "0.2" there.
     */
    fun oneDecimal(value: Double): String {
        if (value.isNaN()) return "NaN"
        if (value.isInfinite()) return if (value > 0) "Infinity" else "-Infinity"
        val tenths = floor(abs(value) * 10 + 0.5)
        val negative = value < 0 && tenths > 0
        val whole = floor(tenths / 10).toLong()
        val decimal = (tenths - whole * 10.0).toLong()
        return (if (negative) "-" else "") + "$whole.$decimal"
    }
}
