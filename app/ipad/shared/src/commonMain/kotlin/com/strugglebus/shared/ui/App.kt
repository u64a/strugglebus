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

// A fixed palette until Palettes lands from the shared module's port; B-144-3 replaces this screen.
private val PlaceholderColours = darkColorScheme(
    primary = Color(0xFFF2B33D),
    background = Color(0xFF14161A),
    surface = Color(0xFF14161A),
    onBackground = Color(0xFFE8E8EA),
    onSurface = Color(0xFFE8E8EA),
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
