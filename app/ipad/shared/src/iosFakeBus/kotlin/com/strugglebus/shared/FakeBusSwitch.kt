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

/** The UI tests' `-StruggleBusOffline`: an iPad already enrolled, with #humans cached, that can't reach the bus. */
private const val OFFLINE_ARGUMENT = "-StruggleBusOffline"

/**
 * The TLS end-to-end UI test's `-StruggleBusEnrolmentPayload <json>`: put in Enrol's payload field
 * of the app on the REAL bus path (no -StruggleBusFakeBus), so the test can enrol against the
 * workflow's TLS server without typing it.
 */
private const val ENROLMENT_PAYLOAD_ARGUMENT = "-StruggleBusEnrolmentPayload"

internal fun fakeBus(appVersion: String): Pair<AppDependencies, QrScanner>? {
    val arguments = NSProcessInfo.processInfo.arguments.map { it.toString() }
    val at = arguments.indexOf(THEME_ARGUMENT)
    val name = if (at >= 0) arguments.getOrNull(at + 1) else null
    val mode = ThemeMode.entries.firstOrNull { it.name == name } ?: ThemeMode.SYSTEM
    val bus = FakeBus(offline = OFFLINE_ARGUMENT in arguments)
    return bus.dependencies(appVersion, ThemeSettings(mode = mode)) to bus.scanner
}

internal fun testEnrolmentPayload(): String? {
    val arguments = NSProcessInfo.processInfo.arguments.map { it.toString() }
    val at = arguments.indexOf(ENROLMENT_PAYLOAD_ARGUMENT)
    return if (at >= 0) arguments.getOrNull(at + 1) else null
}
