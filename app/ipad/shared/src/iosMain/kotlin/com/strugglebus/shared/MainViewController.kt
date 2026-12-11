package com.strugglebus.shared

import androidx.compose.ui.window.ComposeUIViewController
import com.strugglebus.shared.ui.App
import platform.UIKit.UIViewController

/** The iOS app's root view controller (Swift: MainViewControllerKt.MainViewController()). */
fun MainViewController(): UIViewController = ComposeUIViewController { App() }
