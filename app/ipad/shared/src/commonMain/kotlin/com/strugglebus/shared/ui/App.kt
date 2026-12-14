package com.strugglebus.shared.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.NavigationRailItemDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import com.strugglebus.shared.ui.screens.EnrolScreen
import com.strugglebus.shared.ui.screens.HostsScreen
import com.strugglebus.shared.ui.screens.HumansScreen
import com.strugglebus.shared.ui.screens.MonitorScreen
import com.strugglebus.shared.ui.screens.SettingsScreen
import com.strugglebus.shared.ui.screens.StatusScreen
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.StruggleBusTheme
import com.strugglebus.shared.ui.theme.toColor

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
    // The icons take their labels' tint: the text colour when selected, muted when not.
    val railColors = NavigationRailItemDefaults.colors(
        selectedIconColor = colors.text.toColor(),
        selectedTextColor = colors.text.toColor(),
        unselectedIconColor = colors.muted.toColor(),
        unselectedTextColor = colors.muted.toColor(),
    )
    Row(Modifier.fillMaxSize()) {
        NavigationRail(containerColor = colors.surface.toColor(), modifier = Modifier.fillMaxHeight()) {
            Destination.entries.forEach { place ->
                NavigationRailItem(
                    selected = place == destination,
                    onClick = { model.navigate(place) },
                    icon = { Icon(SidebarIcons.of(place), contentDescription = null, modifier = Modifier.clearAndSetSemantics {}) },
                    label = { Text(place.label) },
                    colors = railColors,
                )
            }
        }
        VerticalDivider(color = colors.line.toColor())
        Box(Modifier.weight(1f).fillMaxHeight()) {
            when (destination) {
                Destination.MONITOR -> MonitorScreen(session.monitor, session.feed, model.zone())
                Destination.HUMANS -> HumansScreen(session.humans, session.feed, model.clock, model.zone())
                Destination.HOSTS -> HostsScreen(session.hosts)
                Destination.STATUS -> StatusScreen(session.status, session.feed)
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
