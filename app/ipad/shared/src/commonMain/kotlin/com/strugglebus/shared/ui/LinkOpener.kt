package com.strugglebus.shared.ui

/**
 * Opens an https link in the system browser (Safari on the iPad) with a plain `openURL`: nothing is
 * fetched or shown inside the app. Anything [MarkdownLogic.isClickable] refuses is ignored.
 */
expect fun openLink(url: String)
