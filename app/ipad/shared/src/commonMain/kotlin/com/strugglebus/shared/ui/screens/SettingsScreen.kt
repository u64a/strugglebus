package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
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
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.ui.AppState
import com.strugglebus.shared.ui.ThemeMode
import com.strugglebus.shared.ui.theme.ThemePalette
import com.strugglebus.shared.ui.theme.Themes
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.toColor

/** Settings: the theme, this iPad's enrolment (enrol again, sign out) and the app's version. */
@Composable
fun SettingsScreen(
    state: AppState,
    appVersion: String,
    onMode: (ThemeMode) -> Unit,
    onPalette: (ThemePalette) -> Unit,
    onEnrolAgain: () -> Unit,
    onSignOut: () -> Unit,
) {
    var confirmSignOut by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).widthIn(max = 900.dp)) {
        ScreenTitle("Settings")
        SectionLabel("Theme")
        Row(Modifier.padding(horizontal = 20.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            ThemeMode.entries.forEach { mode ->
                FilterChip(selected = state.theme.mode == mode, onClick = { onMode(mode) }, label = { Text(mode.label) })
            }
        }
        SectionLabel("Dark palettes")
        PaletteGrid(Themes.all.filterNot(ThemePalette::isLight), state.theme.darkThemeId, onPalette)
        SectionLabel("Light palettes")
        PaletteGrid(Themes.all.filter(ThemePalette::isLight), state.theme.lightThemeId, onPalette)

        SectionLabel("This iPad")
        InfoRow("Device label", state.deviceLabel ?: "Not enrolled")
        InfoRow("Bus", state.endpoint ?: "Not enrolled")
        Row(Modifier.padding(horizontal = 20.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedButton(onClick = onEnrolAgain) { Text("Enrol again") }
            Button(onClick = { confirmSignOut = true }) { Text("Sign out") }
        }
        Note("Sign out removes this iPad's credential and reply grant from the Keychain.")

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
    val colors = LocalAppColors.current
    Column(Modifier.padding(horizontal = 20.dp)) {
        palettes.chunked(3).forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(vertical = 4.dp)) {
                row.forEach { palette ->
                    val chosen = palette.id == chosenId
                    TextButton(
                        onClick = { onPalette(palette) },
                        modifier = Modifier
                            .width(220.dp)
                            .border(if (chosen) 2.dp else 1.dp, (if (chosen) colors.accent else colors.line).toColor(), RoundedCornerShape(8.dp))
                            .semantics {
                                selected = chosen
                                contentDescription = "${palette.name}${if (chosen) ", chosen" else ""}"
                            },
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Swatch(palette)
                            Spacer(Modifier.width(8.dp))
                            Text(palette.name, style = MaterialTheme.typography.labelMedium, color = colors.text.toColor())
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun Swatch(palette: ThemePalette) {
    Row(
        Modifier.background(palette.background.toColor(), RoundedCornerShape(4.dp)).padding(4.dp),
        horizontalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        listOf(palette.foreground, palette.accent, palette.ok, palette.bad).forEach {
            Box(Modifier.size(8.dp).background(it.toColor(), RoundedCornerShape(2.dp)))
        }
    }
}
