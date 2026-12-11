package com.strugglebus.shared.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.sp
import com.strugglebus.shared.ui.screens.ActivityScreen
import com.strugglebus.shared.ui.screens.EnrolScreen
import com.strugglebus.shared.ui.screens.HostsScreen
import com.strugglebus.shared.ui.screens.HumansScreen
import com.strugglebus.shared.ui.screens.SettingsScreen
import com.strugglebus.shared.ui.screens.StatusScreen
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.StruggleBusTheme
import com.strugglebus.shared.ui.theme.toColor

private fun Destination.glyph(): String = when (this) {
    Destination.STATUS -> "◉"
    Destination.HUMANS -> "✉"
    Destination.HOSTS -> "▤"
    Destination.ACTIVITY -> "≋"
    Destination.SETTINGS -> "⚙"
}

/** The app's root: Enrol until the iPad is enrolled, then the sidebar and its places. */
@Composable
fun App(model: AppModel, scanner: QrScanner) {
    val state by model.state.collectAsState()
    val session by model.session.collectAsState()
    val palette = state.theme.resolve(systemPrefersLight = !isSystemInDarkTheme())
    StruggleBusTheme(palette) {
        Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
            Box(Modifier.fillMaxSize().safeDrawingPadding()) {
                val screen = state.screen
                val models = session
                if (screen is AppScreen.Main && models != null) {
                    Main(model, state, screen.destination, models)
                } else {
                    EnrolScreen(
                        model = model.enrol,
                        scanner = scanner,
                        canCancel = (screen as? AppScreen.Enrol)?.canCancel == true,
                        notice = state.notice,
                        onCancel = model::cancelEnrol,
                    )
                }
            }
        }
    }
}

@Composable
private fun Main(model: AppModel, state: AppState, destination: Destination, session: SessionModels) {
    val colors = LocalAppColors.current
    Row(Modifier.fillMaxSize()) {
        NavigationRail(containerColor = colors.surface.toColor(), modifier = Modifier.fillMaxHeight()) {
            Destination.entries.forEach { place ->
                NavigationRailItem(
                    selected = place == destination,
                    onClick = { model.navigate(place) },
                    icon = { Text(place.glyph(), fontSize = 22.sp, modifier = Modifier.clearAndSetSemantics {}) },
                    label = { Text(place.label) },
                    modifier = Modifier.semantics { contentDescription = place.label },
                )
            }
        }
        VerticalDivider(color = colors.line.toColor())
        Box(Modifier.weight(1f).fillMaxHeight()) {
            when (destination) {
                Destination.STATUS -> StatusScreen(session.status, session.feed)
                Destination.HUMANS -> HumansScreen(session.humans, session.feed, model.clock, model.zone())
                Destination.HOSTS -> HostsScreen(session.hosts)
                Destination.ACTIVITY -> ActivityScreen(session.activity, session.feed, model.zone())
                Destination.SETTINGS -> SettingsScreen(
                    state = state,
                    appVersion = model.appVersion,
                    onMode = model::selectMode,
                    onPalette = model::selectTheme,
                    onEnrolAgain = model::enrolAgain,
                    onSignOut = model::signOut,
                )
            }
        }
    }
}
