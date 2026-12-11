package com.strugglebus.shared.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import com.strugglebus.shared.ui.theme.Themes

// The default dark palette (Retro 82), as the other apps start; B-144-3 replaces this screen.
private val Colours = Themes.derive(Themes.find(null, light = false)).toArgb()

private val PlaceholderColours = darkColorScheme(
    primary = Color(Colours.accent),
    onPrimary = Color(Colours.onAccent),
    background = Color(Colours.bg),
    surface = Color(Colours.bg),
    onBackground = Color(Colours.fg),
    onSurface = Color(Colours.fg),
)

/** The app's root: for now only its name and that the iPad is not enrolled. */
@Composable
fun App() {
    MaterialTheme(colorScheme = PlaceholderColours) {
        Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
            Column(
                modifier = Modifier.fillMaxSize(),
                verticalArrangement = Arrangement.Center,
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text(
                    text = "StruggleBus",
                    style = MaterialTheme.typography.displayMedium,
                    color = MaterialTheme.colorScheme.primary,
                )
                Text(
                    text = "Not enrolled",
                    style = MaterialTheme.typography.titleLarge,
                    color = MaterialTheme.colorScheme.onBackground,
                )
            }
        }
    }
}
