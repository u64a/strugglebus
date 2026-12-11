package com.strugglebus.shared.ui.theme

import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * The palette parts of Android's ThemeColoursTest. Android turns each derived colour into a
 * Compose Color; here [DerivedColors.toArgb] gives the same opaque 0xAARRGGBB values.
 */
class ThemeColoursTest {
    private fun opaque(rgb: Int): Int = (0xFF000000L or rgb.toLong()).toInt()

    @Test
    fun everyPaletteBecomesOpaqueComposeColoursOfItsDerivedValues() {
        for (palette in Themes.all) {
            val derived = Themes.derive(palette)
            val colours = derived.toArgb()
            val pairs = listOf(
                colours.bg to derived.bg,
                colours.fg to derived.fg,
                colours.accent to derived.accent,
                colours.ok to derived.ok,
                colours.warn to derived.warn,
                colours.bad to derived.bad,
                colours.surface1 to derived.surface1,
                colours.surface2 to derived.surface2,
                colours.line to derived.line,
                colours.muted to derived.muted,
                colours.soft to derived.soft,
                colours.accentSoft to derived.accentSoft,
                colours.accentText to derived.accentText,
                colours.okText to derived.okText,
                colours.badText to derived.badText,
                colours.onAccent to derived.onAccent,
                colours.onBad to derived.onBad,
            )
            pairs.forEachIndexed { index, (colour, rgb) ->
                assertEquals(opaque(rgb), colour, "${palette.id} colour $index")
            }
        }
    }

    @Test
    fun colourValuesAreReadAsRedGreenBlue() {
        val colours = Themes.derive(
            ThemePalette("t", "Test", false, 0x102030, 0xFFFFFF, 0x0000FF, 0x00FF00, 0xFFFF00, 0xFF0000),
        ).toArgb()

        // Compose: Color(red = 0x10, green = 0x20, blue = 0x30) and Color.White.
        assertEquals(0xFF102030.toInt(), colours.bg)
        assertEquals(0x10, (colours.bg shr 16) and 0xFF)
        assertEquals(0x20, (colours.bg shr 8) and 0xFF)
        assertEquals(0x30, colours.bg and 0xFF)
        assertEquals(0xFFFFFFFF.toInt(), colours.fg)
    }
}
