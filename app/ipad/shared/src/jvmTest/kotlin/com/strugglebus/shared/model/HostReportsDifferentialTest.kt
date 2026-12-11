package com.strugglebus.shared.model

import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.fail

/**
 * HostReports' text cleaning against the Android app's, which drops code points whose
 * `Character.getType` is CONTROL or FORMAT (JDK 17, Unicode 13).
 */
class HostReportsDifferentialTest {
    // The Android app's HostReports.clean, unchanged.
    private fun androidClean(value: Any?): String {
        if (value !is String) return ""
        val maxText = 120
        val kept = StringBuilder(minOf(value.length, maxText + 1))
        var index = 0
        while (index < value.length && kept.length <= maxText * 4) {
            val point = value.codePointAt(index)
            val type = Character.getType(point)
            if (type != Character.CONTROL.toInt() && type != Character.FORMAT.toInt()) kept.appendCodePoint(point)
            index += Character.charCount(point)
        }
        val text = kept.toString().trim()
        if (text.codePointCount(0, text.length) <= maxText) return text
        return text.substring(0, text.offsetByCodePoints(0, maxText)) + "…"
    }

    @Test
    fun runsOnTheUnicodeVersionTheTablesCopy() {
        // The FORMAT table is Unicode 13's; a newer JDK would compare against different data.
        assertEquals("17", System.getProperty("java.specification.version"))
    }

    @Test
    fun everyCodePointIsControlOrFormatExactlyAsCharacterGetTypeSays() {
        val mismatches = (0..Character.MAX_CODE_POINT).filter { point ->
            val type = Character.getType(point)
            val expected = type == Character.CONTROL.toInt() || type == Character.FORMAT.toInt()
            HostReports.isControlOrFormat(point) != expected
        }
        if (mismatches.isNotEmpty()) {
            fail("${mismatches.size} code points differ, e.g. " + mismatches.take(20).joinToString { "U+%04X".format(it) })
        }
    }

    @Test
    fun cleanMatchesTheAndroidAppOnEdgeCases() {
        val inputs = listOf<Any?>(
            null, 1, 2.5, true, listOf("a"), mapOf("a" to "b"), "", " ", "\u0000", "a\u0000b", "  host \n",
            "\u202Eevil", "a\u200Bb", "\uFEFFx", "\uD800", "\uDC00", "a\uD800", "\uD800a", "\uDBFF\uDFFF", "\uDB40\uDC01x",
            "\uD83D\uDE00".repeat(130), "x".repeat(120), "x".repeat(121), " " + "x".repeat(120) + " ", "\u0085x\u0085",
            "\u00A0x\u00A0", "\u2028x", "\u0600\u06DD\u070F\u08E2\u180E\u110BD\u13430", "x\u0001".repeat(300),
            "\u200B".repeat(600) + "visible", "a".repeat(479) + "\uD83D\uDE00" + "b".repeat(10),
            "a".repeat(481) + "\uD83D\uDE00", "\u001F x \u007F", "\u3000x\u3000",
        )
        for (input in inputs) assertEquals(androidClean(input), HostReports.clean(input), "clean(<$input>)")
    }

    @Test
    fun cleanMatchesTheAndroidAppOnSeededRandomText() {
        val random = Random(2026)
        val pool = listOf(
            ' ', '\t', '\n', '\u0000', '\u001F', '\u007F', '\u0085', '\u00A0', '\u00AD', '\u200B', '\u200E', '\u202E',
            '\u2028', '\u2066', '\uFEFF', '\uFFF9', '\uD800', '\uDBFF', '\uDC00', '\uDFFF', 'a', 'Z', '7', '\u00e9', '\u20AC',
        )
        repeat(5_000) {
            val text = buildString {
                repeat(random.nextInt(0, if (random.nextInt(10) == 0) 700 else 40)) {
                    when (random.nextInt(5)) {
                        0 -> appendCodePoint(random.nextInt(0, Character.MAX_CODE_POINT + 1))
                        1 -> append(random.nextInt(0, 0x10000).toChar())
                        else -> append(pool.random(random))
                    }
                }
            }
            assertEquals(androidClean(text), HostReports.clean(text), "clean(<$text>)")
        }
    }
}
