package com.strugglebus.shared

import com.strugglebus.shared.ui.AppDependencies
import com.strugglebus.shared.ui.QrScanner

// Every build without -PstrugglebusFakeBus=true, so every Release build: there is no fake bus to
// select, whatever the launch arguments say.

@Suppress("UNUSED_PARAMETER")
internal fun fakeBus(appVersion: String): Pair<AppDependencies, QrScanner>? = null
