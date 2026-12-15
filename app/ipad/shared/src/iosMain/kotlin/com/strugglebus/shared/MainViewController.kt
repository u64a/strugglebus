package com.strugglebus.shared

import androidx.compose.ui.window.ComposeUIViewController
import com.strugglebus.shared.ui.App
import com.strugglebus.shared.ui.AppDependencies
import com.strugglebus.shared.ui.AppModel
import com.strugglebus.shared.ui.UserDefaultsSettingsStore
import com.strugglebus.shared.ui.platformHumansCacheStore
import com.strugglebus.shared.ui.platformQrScanner
import com.strugglebus.shared.network.MobileApi
import com.strugglebus.shared.ui.MobileBusGateway
import kotlinx.coroutines.MainScope
import platform.Foundation.NSBundle
import platform.Foundation.NSProcessInfo
import platform.UIKit.UIViewController

/** The launch argument the UI tests pass to photograph the screens against the fake bus. */
private const val FAKE_BUS_ARGUMENT = "-StruggleBusFakeBus"

/** The iOS app's root view controller (Swift: MainViewControllerKt.MainViewController()). */
fun MainViewController(): UIViewController {
    val version = appVersion()
    // fakeBus() is null in every build without -PstrugglebusFakeBus=true, so in every Release build.
    val launchedOnFakeBus = NSProcessInfo.processInfo.arguments.any { it == FAKE_BUS_ARGUMENT }
    val fake = if (launchedOnFakeBus) fakeBus(version) else null
    val dependencies = fake?.first ?: AppDependencies(
        gateway = MobileBusGateway(MobileApi(DarwinPinnedClientFactory())),
        credentials = KeychainCredentialStore(),
        grants = KeychainGrantStore(),
        settings = UserDefaultsSettingsStore(),
        appVersion = version,
        humansCache = platformHumansCacheStore(),
    )
    val scanner = fake?.second ?: platformQrScanner()
    val model = AppModel(dependencies, MainScope())
    // Null in every build without -PstrugglebusFakeBus=true: only the TLS end-to-end UI test passes one.
    testEnrolmentPayload()?.let(model.enrol::updatePasted)
    return ComposeUIViewController { App(model, scanner) }
}

private fun appVersion(): String {
    val info = NSBundle.mainBundle.infoDictionary
    val short = info?.get("CFBundleShortVersionString") as? String ?: "?"
    val build = info?.get("CFBundleVersion") as? String
    return if (build == null || build == short) short else "$short ($build)"
}
