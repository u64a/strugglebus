package com.strugglebus.app.ui

import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.os.PersistableBundle

/** Copies an enrollment secret, marked sensitive where the phone supports it. */
internal fun copySensitive(context: Context, text: String) {
    val clip = ClipData.newPlainText("StruggleBus enrollment", text)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        // Keeps the secret out of the clipboard preview and keyboard suggestions.
        clip.description.extras = PersistableBundle().apply {
            putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true)
        }
    }
    context.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(clip)
}
