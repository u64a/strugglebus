package com.strugglebus.shared.ui

import platform.Foundation.NSURL
import platform.UIKit.UIApplication

actual fun openLink(url: String) {
    if (!MarkdownLogic.isClickable(url)) return
    val address = NSURL.URLWithString(url) ?: return
    if (address.scheme?.lowercase() != "https") return
    UIApplication.sharedApplication.openURL(address, options = emptyMap<Any?, Any?>(), completionHandler = null)
}
