package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.text.input.InputTransformation
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.maxLength
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.foundation.text.input.setTextAndPlaceCursorAtEnd
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.text.TextStyle

/**
 * Every text field whose text a model also keeps. The field owns its text and cursor and tells the
 * model each change through [onChange]; it is never fed the model's text back while it is typed in,
 * because that copy arrives a frame or more late and iOS then put the cursor back a character
 * (B-144-9). When the model sets the text itself (a quote, clearing after a send) it bumps
 * [version], and the field takes [text] with the cursor at the end. A keystroke past [maxLength]
 * is refused and the cursor stays where it was.
 */
@Composable
fun ModelTextField(
    text: String,
    version: Int,
    onChange: (String) -> Unit,
    modifier: Modifier = Modifier,
    label: String? = null,
    placeholder: String? = null,
    singleLine: Boolean = false,
    minLines: Int = 1,
    maxLines: Int = Int.MAX_VALUE,
    maxLength: Int? = null,
    textStyle: TextStyle = LocalTextStyle.current,
    shape: Shape = OutlinedTextFieldDefaults.shape,
) {
    val field = rememberTextFieldState(text)
    val seen = remember { Seen(text, version) }
    val change by rememberUpdatedState(onChange)
    LaunchedEffect(version) {
        if (version != seen.version) {
            seen.version = version
            seen.text = text
            field.setTextAndPlaceCursorAtEnd(text)
        }
    }
    LaunchedEffect(field) {
        snapshotFlow { field.text.toString() }.collect {
            if (it != seen.text) {
                seen.text = it
                change(it)
            }
        }
    }
    OutlinedTextField(
        state = field,
        modifier = modifier,
        textStyle = textStyle,
        label = label?.let { { Text(it) } },
        placeholder = placeholder?.let { { Text(it) } },
        inputTransformation = maxLength?.let { InputTransformation.maxLength(it) },
        lineLimits = if (singleLine) TextFieldLineLimits.SingleLine else TextFieldLineLimits.MultiLine(minLines, maxLines),
        shape = shape,
    )
}

/** The text the model was last told or last set, so its own text is never sent back to it; and the version applied. */
private class Seen(var text: String, var version: Int)
