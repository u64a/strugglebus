package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.ui.EnrolModel
import com.strugglebus.shared.ui.EnrolPreview
import com.strugglebus.shared.ui.QrScanner
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.toColor

/** Enrol: on first run, and from Settings. Scan the bus's QR code, or paste its payload. */
@Composable
fun EnrolScreen(model: EnrolModel, scanner: QrScanner, canCancel: Boolean, notice: String?, onCancel: () -> Unit) {
    val state by model.state.collectAsState()
    val colors = LocalAppColors.current
    Box(Modifier.fillMaxSize().background(colors.background.toColor()), contentAlignment = Alignment.TopCenter) {
        Column(
            Modifier.widthIn(max = 640.dp).fillMaxWidth().verticalScroll(rememberScrollState()).padding(vertical = 24.dp),
        ) {
            ScreenTitle("Enrol this iPad") {
                if (canCancel) TextButton(onClick = onCancel) { Text("Cancel") }
            }
            if (notice != null) Note(notice, bad = true)
            Note(
                "On the Windows App, open Admin, Devices and make an enrolment for this iPad. " +
                    "Then scan its QR code, or paste the payload under it.",
            )
            val preview = state.preview
            when {
                preview != null -> PreviewCard(preview, state.busy, onEnrol = model::enrol, onBack = model::discardPreview)
                state.scanning -> {
                    scanner.Viewfinder(
                        onCode = model::scanned,
                        onError = model::scanFailed,
                        modifier = Modifier.fillMaxWidth().height(420.dp).padding(horizontal = 20.dp)
                            .semantics { contentDescription = "QR code viewfinder" },
                    )
                    TextButton(onClick = model::stopScan, modifier = Modifier.padding(horizontal = 12.dp)) { Text("Stop scanning") }
                }
                else -> {
                    if (scanner.isAvailable) {
                        Button(onClick = model::startScan, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp)) {
                            Text("Scan the QR code")
                        }
                        SectionLabel("Or paste the payload")
                    } else {
                        SectionLabel("Paste the payload")
                    }
                    OutlinedTextField(
                        value = state.pasted,
                        onValueChange = model::updatePasted,
                        label = { Text("Enrolment payload") },
                        minLines = 4,
                        maxLines = 8,
                        textStyle = MaterialTheme.typography.labelSmall,
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp).testTag("enrol-payload"),
                    )
                    OutlinedButton(
                        onClick = model::reviewPasted,
                        enabled = state.pasted.isNotBlank(),
                        modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp),
                    ) { Text("Check the payload") }
                }
            }
            state.error?.let { Note(it, bad = true) }
        }
    }
}

@Composable
private fun PreviewCard(preview: EnrolPreview, busy: Boolean, onEnrol: () -> Unit, onBack: () -> Unit) {
    val colors = LocalAppColors.current
    Column(
        Modifier.padding(horizontal = 20.dp, vertical = 8.dp).fillMaxWidth()
            .background(colors.surface.toColor(), RoundedCornerShape(10.dp)).padding(vertical = 8.dp),
    ) {
        SectionLabel("Check before you enrol")
        InfoRow("Device label", preview.deviceLabel)
        InfoRow("Bus", preview.endpoint)
        InfoRow("CA fingerprint", preview.caFingerprint)
        Note("The fingerprint's first and last 8 characters should match the ones the Windows App shows.")
        Row(Modifier.padding(horizontal = 20.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Button(onClick = onEnrol, enabled = !busy) { Text(if (busy) "Enrolling…" else "Enrol") }
            TextButton(onClick = onBack, enabled = !busy) { Text("Back") }
        }
    }
}
