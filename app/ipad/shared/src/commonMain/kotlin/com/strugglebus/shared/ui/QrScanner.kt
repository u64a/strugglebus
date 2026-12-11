package com.strugglebus.shared.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

/**
 * The camera's QR reader for Enrol. iOS reads with AVFoundation; elsewhere (the JVM tests) there
 * is no camera and Enrol offers only the pasted payload.
 */
interface QrScanner {
    val isAvailable: Boolean

    /** The live viewfinder; [onCode] gets the first QR code's text, once. */
    @Composable
    fun Viewfinder(onCode: (String) -> Unit, onError: (String) -> Unit, modifier: Modifier)
}

object NoQrScanner : QrScanner {
    override val isAvailable: Boolean = false

    @Composable
    override fun Viewfinder(onCode: (String) -> Unit, onError: (String) -> Unit, modifier: Modifier) {
        Box(modifier, contentAlignment = Alignment.Center) {
            Text("This device has no camera. Paste the payload instead.", Modifier.padding(16.dp), style = MaterialTheme.typography.bodyMedium)
        }
    }
}

/** This platform's scanner. */
expect fun platformQrScanner(): QrScanner
