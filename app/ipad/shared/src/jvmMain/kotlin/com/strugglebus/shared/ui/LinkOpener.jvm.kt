package com.strugglebus.shared.ui

/** The JVM build only runs tests: there is nothing to open a link in. */
actual fun openLink(url: String) = Unit
