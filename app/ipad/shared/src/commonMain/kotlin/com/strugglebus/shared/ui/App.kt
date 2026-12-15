package com.strugglebus.shared.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import com.strugglebus.shared.ui.screens.EnrolScreen
import com.strugglebus.shared.ui.screens.HostsScreen
import com.strugglebus.shared.ui.screens.HumansScreen
import com.strugglebus.shared.ui.screens.MonitorScreen
import com.strugglebus.shared.ui.screens.SettingsScreen
import com.strugglebus.shared.ui.screens.StatusScreen
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.Metrics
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
    Row(Modifier.fillMaxSize()) {
        // The Windows App's rail: places from the top, Settings docked at the bottom.
        Column(
            Modifier
                .width(Metrics.railWidth)
                .fillMaxHeight()
                .background(colors.surface.toColor())
                .padding(vertical = Metrics.railPaddingV)
                .selectableGroup(),
        ) {
            Destination.entries.forEach { place ->
                if (place == Destination.SETTINGS) Spacer(Modifier.weight(1f))
                RailItem(place, selected = place == destination, onClick = { model.navigate(place) })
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
                    onHumansKeep = model::selectHumansKeep,
                    onEnrolAgain = model::enrolAgain,
                    onSignOut = model::signOut,
                )
            }
        }
    }
}

/** A place in the rail (the Windows App's NavItem): its icon over its name, on AccentSoft when chosen. */
@Composable
private fun RailItem(place: Destination, selected: Boolean, onClick: () -> Unit) {
    val colors = LocalAppColors.current
    val tint = (if (selected) colors.accentText else colors.muted).toColor()
    val shape = RoundedCornerShape(Metrics.railItemRadius)
    Column(
        Modifier
            .padding(horizontal = Metrics.railItemMarginH, vertical = Metrics.railItemMarginV)
            .fillMaxWidth()
            .clip(shape)
            .background(if (selected) colors.selected.toColor() else Color.Transparent, shape)
            .selectable(selected = selected, onClick = onClick, role = Role.Tab)
            .padding(vertical = Metrics.railItemPaddingV),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Icon(
            SidebarIcons.of(place),
            contentDescription = null,
            tint = tint,
            modifier = Modifier.size(Metrics.railIconSize).clearAndSetSemantics {},
        )
        Spacer(Modifier.height(Metrics.railLabelGap))
        Text(place.label, color = tint, fontSize = Metrics.railLabelSize, maxLines = 1)
    }
}
