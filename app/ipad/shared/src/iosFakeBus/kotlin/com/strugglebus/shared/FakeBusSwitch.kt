package com.strugglebus.shared

import com.strugglebus.shared.ui.AppDependencies
import com.strugglebus.shared.ui.QrScanner
import com.strugglebus.shared.ui.ThemeMode
import com.strugglebus.shared.ui.ThemeSettings
import com.strugglebus.shared.ui.fake.FakeBus
import platform.Foundation.NSProcessInfo

// Compiled only with -PstrugglebusFakeBus=true, which only the UI-test build sets (never Release).

/** The UI tests' `-StruggleBusTheme DARK|LIGHT`, so each run photographs the palette it names. */
private const val THEME_ARGUMENT = "-StruggleBusTheme"

internal fun fakeBus(appVersion: String): Pair<AppDependencies, QrScanner>? {
    val arguments = NSProcessInfo.processInfo.arguments.map { it.toString() }
    val at = arguments.indexOf(THEME_ARGUMENT)
    val name = if (at >= 0) arguments.getOrNull(at + 1) else null
    val mode = ThemeMode.entries.firstOrNull { it.name == name } ?: ThemeMode.SYSTEM
    val bus = FakeBus()
    return bus.dependencies(appVersion, ThemeSettings(mode = mode)) to bus.scanner
}
