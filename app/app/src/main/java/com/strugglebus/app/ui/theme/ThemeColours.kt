package com.strugglebus.app.ui.theme

import androidx.compose.material3.ColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.ui.graphics.Color

/** The current palette's colours as Compose colours. */
data class AppColors(
    val isLight: Boolean,
    val bg: Color,
    val fg: Color,
    val accent: Color,
    val ok: Color,
    val warn: Color,
    val bad: Color,
    val surface1: Color,
    val surface2: Color,
    val line: Color,
    val muted: Color,
    val soft: Color,
    val accentSoft: Color,
    val accentText: Color,
    val okText: Color,
    val badText: Color,
    val onAccent: Color,
    val onBad: Color,
)

private fun rgb(value: Int): Color = Color(0xFF000000L or (value.toLong() and 0xFFFFFFL))

fun ThemePalette.toAppColors(): AppColors {
    val derived = Themes.derive(this)
    return AppColors(
        isLight = isLight,
        bg = rgb(derived.bg),
        fg = rgb(derived.fg),
        accent = rgb(derived.accent),
        ok = rgb(derived.ok),
        warn = rgb(derived.warn),
        bad = rgb(derived.bad),
        surface1 = rgb(derived.surface1),
        surface2 = rgb(derived.surface2),
        line = rgb(derived.line),
        muted = rgb(derived.muted),
        soft = rgb(derived.soft),
        accentSoft = rgb(derived.accentSoft),
        accentText = rgb(derived.accentText),
        okText = rgb(derived.okText),
        badText = rgb(derived.badText),
        onAccent = rgb(derived.onAccent),
        onBad = rgb(derived.onBad),
    )
}

internal fun AppColors.toColorScheme(): ColorScheme {
    val base = if (isLight) lightColorScheme() else darkColorScheme()
    return base.copy(
        primary = accent,
        onPrimary = onAccent,
        primaryContainer = accentSoft,
        onPrimaryContainer = fg,
        secondary = soft,
        onSecondary = bg,
        secondaryContainer = surface2,
        onSecondaryContainer = fg,
        tertiary = warn,
        onTertiary = bg,
        background = bg,
        onBackground = fg,
        surface = surface1,
        onSurface = fg,
        surfaceVariant = surface2,
        onSurfaceVariant = soft,
        surfaceTint = accent,
        outline = muted,
        outlineVariant = line,
        error = badText,
        onError = bg,
        errorContainer = bad,
        onErrorContainer = onBad,
        scrim = bg,
    )
}
