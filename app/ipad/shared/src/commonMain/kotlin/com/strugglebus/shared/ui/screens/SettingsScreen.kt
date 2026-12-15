package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.ui.AppState
import com.strugglebus.shared.ui.HumansKeep
import com.strugglebus.shared.ui.ThemeMode
import com.strugglebus.shared.ui.theme.AppColors
import com.strugglebus.shared.ui.theme.Metrics
import com.strugglebus.shared.ui.theme.ThemePalette
import com.strugglebus.shared.ui.theme.Themes
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.toColor

/** Settings: the theme, how long Humans keeps #humans, this iPad's enrolment (enrol again, sign out) and the app's version. */
@Composable
fun SettingsScreen(
    state: AppState,
    appVersion: String,
    onMode: (ThemeMode) -> Unit,
    onPalette: (ThemePalette) -> Unit,
    onHumansKeep: (HumansKeep) -> Unit,
    onEnrolAgain: () -> Unit,
    onSignOut: () -> Unit,
) {
    var confirmSignOut by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).widthIn(max = 900.dp)) {
        ScreenTitle("Settings")
        SectionLabel("Theme")
        Row(Modifier.padding(horizontal = Metrics.screenEdge), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            ThemeMode.entries.forEach { mode ->
                FilterChip(selected = state.theme.mode == mode, onClick = { onMode(mode) }, label = { Text(mode.label) })
            }
        }
        SectionLabel("Dark themes")
        PaletteGrid(Themes.all.filterNot(ThemePalette::isLight), state.theme.darkThemeId, onPalette)
        SectionLabel("Light themes")
        PaletteGrid(Themes.all.filter(ThemePalette::isLight), state.theme.lightThemeId, onPalette)

        SectionLabel("Keep #humans for")
        Row(Modifier.padding(horizontal = Metrics.screenEdge), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            HumansKeep.entries.forEach { keep ->
                FilterChip(selected = state.humansKeep == keep, onClick = { onHumansKeep(keep) }, label = { Text(keep.label) })
            }
        }
        Note("Humans reads this many days of #humans from the bus and keeps them on this iPad, so they show offline.")

        SectionLabel("This iPad")
        InfoRow("Device label", state.deviceLabel ?: "Not enrolled")
        InfoRow("Bus", state.endpoint ?: "Not enrolled")
        Row(Modifier.padding(horizontal = Metrics.screenEdge, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedButton(onClick = onEnrolAgain) { Text("Enrol again") }
            Button(onClick = { confirmSignOut = true }) { Text("Sign out") }
        }
        Note("Sign out removes this iPad's credential and reply grant from the Keychain, and the #humans it keeps.")

        SectionLabel("About")
        InfoRow("App version", appVersion)
    }
    if (confirmSignOut) {
        AlertDialog(
            onDismissRequest = { confirmSignOut = false },
            title = { Text("Sign out of the bus?") },
            text = { Text("This iPad forgets its enrolment. To use it again, enrol it with a new QR code.") },
            confirmButton = {
                Button(onClick = {
                    confirmSignOut = false
                    onSignOut()
                }) { Text("Sign out") }
            },
            dismissButton = { TextButton(onClick = { confirmSignOut = false }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun PaletteGrid(palettes: List<ThemePalette>, chosenId: String, onPalette: (ThemePalette) -> Unit) {
    // The ring sits outside the card, so pull the grid out by its width: the cards then start on the screen's edge,
    // in line with the mode chips and the rows below. The rings' padding is also the gap between cards.
    val ringInset = Metrics.themeRingWidth + Metrics.themeRingPadding
    Column(Modifier.fillMaxWidth().padding(horizontal = Metrics.screenEdge - ringInset)) {
        palettes.chunked(Metrics.THEME_COLUMNS).forEach { row ->
            Row(Modifier.fillMaxWidth()) {
                row.forEach { palette ->
                    ThemeCard(palette, chosen = palette.id == chosenId, onClick = { onPalette(palette) }, Modifier.weight(1f))
                }
                repeat(Metrics.THEME_COLUMNS - row.size) { Spacer(Modifier.weight(1f)) }
            }
        }
    }
}

/**
 * The Windows App's theme card: painted in the palette it offers, its swatch then its name, and an accent ring
 * around it when it is the one chosen.
 */
@Composable
private fun ThemeCard(palette: ThemePalette, chosen: Boolean, onClick: () -> Unit, modifier: Modifier) {
    val colors = LocalAppColors.current
    val own = remember(palette) { AppColors.from(palette) }
    val ringShape = RoundedCornerShape(Metrics.themeRingRadius)
    val cardShape = RoundedCornerShape(Metrics.themeCardRadius)
    Box(
        modifier
            .border(Metrics.themeRingWidth, if (chosen) colors.accent.toColor() else Color.Transparent, ringShape)
            .clip(ringShape)
            .selectable(selected = chosen, onClick = onClick, role = Role.RadioButton)
            .semantics { contentDescription = "${palette.name}${if (chosen) ", chosen" else ""}" }
            .padding(Metrics.themeRingWidth + Metrics.themeRingPadding),
    ) {
        Row(
            Modifier
                .fillMaxWidth()
                .background(own.background.toColor(), cardShape)
                .border(1.dp, own.line.toColor(), cardShape)
                .padding(horizontal = Metrics.themeCardPaddingH, vertical = Metrics.themeCardPaddingV),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Swatch(palette)
            Spacer(Modifier.width(Metrics.themeCardPaddingH))
            Text(
                palette.name,
                style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.Bold),
                color = own.text.toColor(),
                maxLines = 2,
                modifier = Modifier.weight(1f),
            )
        }
    }
}

/** The palette's colours as dots, in the Windows App's order: accent, OK, warning, bad, foreground. */
@Composable
private fun Swatch(palette: ThemePalette) {
    Row(horizontalArrangement = Arrangement.spacedBy(Metrics.themeSwatchGap)) {
        listOf(palette.accent, palette.ok, palette.warn, palette.bad, palette.foreground).forEach {
            Box(Modifier.size(Metrics.themeSwatchDot).background(it.toColor(), CircleShape))
        }
    }
}
