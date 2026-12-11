package com.strugglebus.shared.ui.theme

import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import com.strugglebus.shared.ui.port.ThemePalette
import com.strugglebus.shared.ui.port.Themes

fun Int.toColor(): Color = Color(0xFF000000.toInt() or this)

val LocalAppColors = staticCompositionLocalOf { AppColors.from(Themes.find(null, false)) }

/** The App's colours as Material's scheme, so the stock components follow the palette. */
fun AppColors.scheme(): ColorScheme {
    val base = if (isLight) lightColorScheme() else darkColorScheme()
    return base.copy(
        primary = accent.toColor(),
        onPrimary = onAccent.toColor(),
        primaryContainer = selected.toColor(),
        onPrimaryContainer = text.toColor(),
        secondary = accent.toColor(),
        onSecondary = onAccent.toColor(),
        secondaryContainer = selected.toColor(),
        onSecondaryContainer = text.toColor(),
        tertiary = accentText.toColor(),
        background = background.toColor(),
        onBackground = text.toColor(),
        surface = background.toColor(),
        onSurface = text.toColor(),
        surfaceVariant = raised.toColor(),
        onSurfaceVariant = muted.toColor(),
        surfaceContainerLowest = background.toColor(),
        surfaceContainerLow = surface.toColor(),
        surfaceContainer = surface.toColor(),
        surfaceContainerHigh = raised.toColor(),
        surfaceContainerHighest = raised.toColor(),
        inverseSurface = text.toColor(),
        inverseOnSurface = background.toColor(),
        outline = muted.toColor(),
        outlineVariant = line.toColor(),
        error = bad.toColor(),
        onError = onBad.toColor(),
        errorContainer = raised.toColor(),
        onErrorContainer = badText.toColor(),
    )
}

// Sizes are in sp, so the text follows the iPad's Dynamic Type setting.
private val Mono = FontFamily.Monospace

private val AppTypography = Typography(
    headlineSmall = TextStyle(fontFamily = Mono, fontWeight = FontWeight.Bold, fontSize = 24.sp, lineHeight = 30.sp),
    titleLarge = TextStyle(fontFamily = Mono, fontWeight = FontWeight.Bold, fontSize = 20.sp, lineHeight = 26.sp),
    titleMedium = TextStyle(fontFamily = Mono, fontWeight = FontWeight.Bold, fontSize = 16.sp, lineHeight = 22.sp),
    titleSmall = TextStyle(fontFamily = Mono, fontWeight = FontWeight.SemiBold, fontSize = 14.sp, lineHeight = 20.sp),
    bodyLarge = TextStyle(fontSize = 17.sp, lineHeight = 24.sp),
    bodyMedium = TextStyle(fontSize = 15.sp, lineHeight = 21.sp),
    bodySmall = TextStyle(fontSize = 13.sp, lineHeight = 18.sp),
    labelLarge = TextStyle(fontWeight = FontWeight.SemiBold, fontSize = 15.sp, lineHeight = 20.sp),
    labelMedium = TextStyle(fontWeight = FontWeight.Medium, fontSize = 13.sp, lineHeight = 18.sp),
    labelSmall = TextStyle(fontFamily = Mono, fontSize = 12.sp, lineHeight = 16.sp),
)

@Composable
fun StruggleBusTheme(palette: ThemePalette, content: @Composable () -> Unit) {
    val colors = remember(palette) { AppColors.from(palette) }
    CompositionLocalProvider(LocalAppColors provides colors) {
        MaterialTheme(colorScheme = colors.scheme(), typography = AppTypography, content = content)
    }
}
