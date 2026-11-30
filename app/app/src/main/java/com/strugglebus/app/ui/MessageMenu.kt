package com.strugglebus.app.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.AnnotatedString
import com.strugglebus.app.core.model.BusMessage

/**
 * A message that opens a menu on a long press: Reply in Humans, Quote in Humans and Copy, as the
 * Windows app's right-click does. A plain tap still runs [onClick], when there is one. Choosing
 * Reply or Quote only fills in a draft; nothing is sent from here.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun MessageWithMenu(
    message: BusMessage,
    onHandOff: (message: BusMessage, quote: Boolean) -> Unit,
    modifier: Modifier = Modifier,
    onClick: (() -> Unit)? = null,
    onClickLabel: String? = null,
    content: @Composable (Modifier) -> Unit,
) {
    var open by remember { mutableStateOf(false) }
    val clipboard = LocalClipboardManager.current
    val haptics = LocalHapticFeedback.current
    Box(modifier) {
        content(
            Modifier.combinedClickable(
                onClickLabel = onClickLabel,
                onLongClickLabel = "Reply, quote or copy",
                onLongClick = {
                    haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                    open = true
                },
                onClick = { onClick?.invoke() },
            ),
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            DropdownMenuItem(
                text = { Text("Reply in Humans") },
                onClick = {
                    open = false
                    onHandOff(message, false)
                },
            )
            DropdownMenuItem(
                text = { Text("Quote in Humans") },
                onClick = {
                    open = false
                    onHandOff(message, true)
                },
            )
            DropdownMenuItem(
                text = { Text("Copy") },
                onClick = {
                    open = false
                    clipboard.setText(AnnotatedString(message.body))
                },
            )
        }
    }
}
