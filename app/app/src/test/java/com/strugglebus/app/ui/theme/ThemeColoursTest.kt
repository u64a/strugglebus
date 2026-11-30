package com.strugglebus.app.ui.theme

import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

class ThemeColoursTest {
    private fun opaque(rgb: Int): Int = (0xFF000000L or rgb.toLong()).toInt()

    @Test
    fun everyPaletteBecomesOpaqueComposeColoursOfItsDerivedValues() {
        for (palette in Themes.all) {
            val derived = Themes.derive(palette)
            val colours = palette.toAppColors()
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
            assertEquals(palette.id, palette.isLight, colours.isLight)
            pairs.forEachIndexed { index, (colour, rgb) ->
                assertEquals("${palette.id} colour $index", opaque(rgb), colour.toArgb())
            }
        }
    }

    @Test
    fun theColourSchemeTakesThePalettesColours() {
        val colours = Themes.find(Themes.DEFAULT_DARK, light = false).toAppColors()
        val scheme = colours.toColorScheme()

        assertEquals(colours.accent, scheme.primary)
        assertEquals(colours.onAccent, scheme.onPrimary)
        assertEquals(colours.accentSoft, scheme.primaryContainer)
        assertEquals(colours.fg, scheme.onPrimaryContainer)
        assertEquals(colours.soft, scheme.secondary)
        assertEquals(colours.bg, scheme.onSecondary)
        assertEquals(colours.surface2, scheme.secondaryContainer)
        assertEquals(colours.fg, scheme.onSecondaryContainer)
        assertEquals(colours.warn, scheme.tertiary)
        assertEquals(colours.bg, scheme.onTertiary)
        assertEquals(colours.bg, scheme.background)
        assertEquals(colours.fg, scheme.onBackground)
        assertEquals(colours.surface1, scheme.surface)
        assertEquals(colours.fg, scheme.onSurface)
        assertEquals(colours.surface2, scheme.surfaceVariant)
        assertEquals(colours.soft, scheme.onSurfaceVariant)
        assertEquals(colours.accent, scheme.surfaceTint)
        assertEquals(colours.muted, scheme.outline)
        assertEquals(colours.line, scheme.outlineVariant)
        assertEquals(colours.badText, scheme.error)
        assertEquals(colours.bg, scheme.onError)
        assertEquals(colours.bad, scheme.errorContainer)
        assertEquals(colours.onBad, scheme.onErrorContainer)
        assertEquals(colours.bg, scheme.scrim)
    }

    @Test
    fun whatThePaletteDoesNotSetComesFromTheLightOrDarkMaterialScheme() {
        val light = Themes.find(Themes.DEFAULT_LIGHT, light = true).toAppColors().toColorScheme()
        val dark = Themes.find(Themes.DEFAULT_DARK, light = false).toAppColors().toColorScheme()

        assertEquals(lightColorScheme().inversePrimary, light.inversePrimary)
        assertEquals(lightColorScheme().inverseSurface, light.inverseSurface)
        assertEquals(darkColorScheme().inversePrimary, dark.inversePrimary)
        assertEquals(darkColorScheme().inverseSurface, dark.inverseSurface)
        assertNotEquals(light.inverseSurface, dark.inverseSurface)
    }

    @Test
    fun colourValuesAreReadAsRedGreenBlue() {
        val colours = ThemePalette("t", "Test", false, 0x102030, 0xFFFFFF, 0x0000FF, 0x00FF00, 0xFFFF00, 0xFF0000)
            .toAppColors()

        assertEquals(Color(red = 0x10, green = 0x20, blue = 0x30), colours.bg)
        assertEquals(Color.White, colours.fg)
    }
}
