package com.strugglebus.shared

import com.strugglebus.shared.ui.AppDependencies
import com.strugglebus.shared.ui.QrScanner
import com.strugglebus.shared.ui.fake.FakeBus

// Compiled only with -PstrugglebusFakeBus=true, which only the UI-test build sets (never Release).

internal fun fakeBus(appVersion: String): Pair<AppDependencies, QrScanner>? {
    val bus = FakeBus()
    return bus.dependencies(appVersion) to bus.scanner
}
