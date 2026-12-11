package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.HumanChannel
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.ui.HumanThread
import com.strugglebus.shared.ui.HumansModel
import com.strugglebus.shared.ui.HumansUiState
import com.strugglebus.shared.ui.LiveFeed
import com.strugglebus.shared.ui.OutgoingPost
import com.strugglebus.shared.ui.OutgoingStatus
import com.strugglebus.shared.ui.PasswordPrompt
import com.strugglebus.shared.ui.port.MessagePreview
import com.strugglebus.shared.ui.port.formatActivityTime
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.toColor
import kotlinx.datetime.TimeZone
import kotlin.time.Clock

/** Humans: the #humans conversations beside the open one, with the reply box under it. */
@Composable
fun HumansScreen(model: HumansModel, feed: LiveFeed, clock: Clock, zone: TimeZone) {
    val state by model.state.collectAsState()
    val live by feed.state.collectAsState()
    var showingDetail by remember { mutableStateOf(false) }
    val bySequence = remember(live.messages) { live.messages.associateBy(BusMessage::sequence) }
    val now = clock.now()
    ListDetail(
        showingDetail = showingDetail,
        onBack = { showingDetail = false },
        list = {
            ThreadList(state, now = now, zone = zone) { key ->
                model.select(key)
                showingDetail = true
            }
        },
        detail = {
            Column(Modifier.fillMaxSize()) {
                val title = state.threads.firstOrNull { it.key == state.selected }?.let { "Conversation" } ?: "#humans"
                ScreenTitle(title) {
                    StatusPill(com.strugglebus.shared.ui.port.connectionDescription(live.connection), connectionTone(live.connection))
                }
                Thread(state, bySequence, model, now, zone, Modifier.weight(1f))
                Composer(state, model)
            }
        },
    )
    state.prompt?.let { PasswordDialog(it, onSubmit = model::submitPassword, onCancel = model::cancelPassword) }
}

@Composable
private fun ThreadList(state: HumansUiState, now: kotlin.time.Instant, zone: TimeZone, onSelect: (Long?) -> Unit) {
    val colors = LocalAppColors.current
    LazyColumn(Modifier.fillMaxSize()) {
        item {
            ScreenTitle("Humans")
            if (state.waiting.isNotEmpty()) {
                Row(Modifier.padding(horizontal = 20.dp, vertical = 4.dp)) {
                    StatusPill("Waiting on you: ${state.waiting.size}", Tone.WARN)
                }
            }
        }
        item {
            ListRow(selected = state.selected == null, onClick = { onSelect(null) }) {
                Text("All of #humans", style = MaterialTheme.typography.titleSmall, color = colors.text.toColor())
                Text("Every conversation, oldest first", style = MaterialTheme.typography.bodySmall, color = colors.muted.toColor())
            }
        }
        if (state.threads.isEmpty()) item { Note("Nothing in #humans yet.") }
        items(state.threads, key = { it.key }) { thread -> ThreadRow(thread, state.selected == thread.key, now, zone) { onSelect(thread.key) } }
    }
}

@Composable
private fun ThreadRow(thread: HumanThread, selected: Boolean, now: kotlin.time.Instant, zone: TimeZone, onClick: () -> Unit) {
    val colors = LocalAppColors.current
    ListRow(selected = selected, onClick = onClick) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                thread.root.agentName,
                style = MaterialTheme.typography.titleSmall,
                color = colors.text.toColor(),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            Text(formatActivityTime(thread.latest.createdAt, now, zone), style = MaterialTheme.typography.labelSmall, color = colors.muted.toColor())
        }
        Text(
            MessagePreview.summarise(thread.root.body, 90).preview,
            style = MaterialTheme.typography.bodySmall,
            color = colors.text.toColor(),
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
        Row(Modifier.padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val replies = thread.messages.size - 1
            Text(
                if (replies == 1) "1 reply" else "$replies replies",
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted.toColor(),
            )
            if (thread.waiting) Text("Waiting on you", style = MaterialTheme.typography.labelSmall, color = colors.warnText.toColor())
        }
    }
}

@Composable
private fun Thread(
    state: HumansUiState,
    bySequence: Map<Long, BusMessage>,
    model: HumansModel,
    now: kotlin.time.Instant,
    zone: TimeZone,
    modifier: Modifier,
) {
    val list = rememberLazyListState()
    LaunchedEffect(state.selected, state.shown.size) {
        if (state.shown.isNotEmpty()) list.scrollToItem(state.shown.size - 1)
    }
    LazyColumn(modifier.fillMaxWidth(), state = list) {
        if (state.shown.isEmpty()) item { Note("No messages here yet.") }
        items(state.shown, key = { it.sequence }) { message ->
            MessageRow(
                message,
                now,
                zone,
                parent = message.replyTo?.let(bySequence::get),
                showChannel = false,
                selected = state.replyTo?.sequence == message.sequence,
            ) {
                if (!HumanChannel.isHumanPost(message)) {
                    TextButton(onClick = { model.replyTo(message) }) { Text("Reply") }
                }
                TextButton(onClick = { model.quote(message) }) { Text("Quote") }
            }
        }
    }
}

@Composable
private fun Composer(state: HumansUiState, model: HumansModel) {
    val colors = LocalAppColors.current
    HorizontalDivider(color = colors.line.toColor())
    Column(Modifier.fillMaxWidth().background(colors.surface.toColor()).padding(horizontal = 16.dp, vertical = 10.dp)) {
        state.outbox.forEach { OutboxRow(it, model) }
        state.replyTo?.let { target ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "Replying to ${target.author}: ${target.preview}",
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.muted.toColor(),
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                TextButton(onClick = model::cancelReply) { Text("Cancel reply") }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            HumanMessageKind.entries.forEach { kind ->
                FilterChip(
                    selected = state.kind == kind,
                    onClick = { model.selectKind(kind) },
                    label = { Text(kind.wireName.replaceFirstChar(Char::uppercase)) },
                )
            }
        }
        Row(verticalAlignment = Alignment.Bottom) {
            OutlinedTextField(
                value = state.draft,
                onValueChange = model::updateDraft,
                label = { Text("Message to #humans") },
                minLines = 1,
                maxLines = 6,
                modifier = Modifier.weight(1f),
            )
            Spacer(Modifier.width(12.dp))
            Button(onClick = model::send, enabled = state.draft.isNotBlank()) { Text("Send") }
        }
        state.error?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = colors.badText.toColor(), modifier = Modifier.padding(top = 4.dp)) }
    }
}

@Composable
private fun OutboxRow(post: OutgoingPost, model: HumansModel) {
    val colors = LocalAppColors.current
    Column(Modifier.fillMaxWidth().padding(bottom = 6.dp)) {
        Text(
            post.body,
            style = MaterialTheme.typography.bodySmall,
            color = colors.text.toColor(),
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
        when (post.status) {
            OutgoingStatus.SENDING -> Text("Sending…", style = MaterialTheme.typography.labelSmall, color = colors.muted.toColor())
            OutgoingStatus.FAILED -> {
                post.error?.let { Text(it, style = MaterialTheme.typography.labelMedium, color = colors.badText.toColor()) }
                Row {
                    if (post.retryable) TextButton(onClick = { model.retry(post.requestId) }) { Text("Retry") }
                    TextButton(onClick = { model.discard(post.requestId) }) { Text("Discard") }
                }
            }
        }
    }
}

/** Asks for the device owner's password. What is typed lives only in this dialog and is cleared on leaving. */
@Composable
private fun PasswordDialog(prompt: PasswordPrompt, onSubmit: (String) -> Unit, onCancel: () -> Unit) {
    var password by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = {
            password = ""
            onCancel()
        },
        title = { Text("Allow replies from this iPad") },
        text = {
            Column {
                Text(HumansModel.PASSWORD_ASK, style = MaterialTheme.typography.bodyMedium)
                OutlinedTextField(
                    value = password,
                    onValueChange = { password = it },
                    label = { Text("Device owner's password") },
                    singleLine = true,
                    enabled = !prompt.busy,
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false),
                    modifier = Modifier.fillMaxWidth().padding(top = 12.dp),
                )
                prompt.error?.let {
                    Text(it, style = MaterialTheme.typography.bodySmall, color = LocalAppColors.current.badText.toColor(), modifier = Modifier.padding(top = 6.dp))
                }
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    val typed = password
                    password = ""
                    onSubmit(typed)
                },
                enabled = !prompt.busy && password.isNotEmpty(),
            ) { Text(if (prompt.busy) "Checking…" else "Allow and send") }
        },
        dismissButton = {
            TextButton(
                onClick = {
                    password = ""
                    onCancel()
                },
                enabled = !prompt.busy,
            ) { Text("Cancel") }
        },
    )
}
