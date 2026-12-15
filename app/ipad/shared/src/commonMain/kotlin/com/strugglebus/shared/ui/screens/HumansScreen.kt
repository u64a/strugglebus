package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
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
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.HumanChannel
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.ui.ChatBubble
import com.strugglebus.shared.ui.ChatDay
import com.strugglebus.shared.ui.ChatItem
import com.strugglebus.shared.ui.ChatLogic
import com.strugglebus.shared.ui.HumanThread
import com.strugglebus.shared.ui.HumansHistoryLogic
import com.strugglebus.shared.ui.HumansModel
import com.strugglebus.shared.ui.HumansUiState
import com.strugglebus.shared.ui.LiveFeed
import com.strugglebus.shared.ui.OutgoingPost
import com.strugglebus.shared.ui.OutgoingStatus
import com.strugglebus.shared.ui.PasswordPrompt
import com.strugglebus.shared.ui.formatActivityTime
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.Metrics
import com.strugglebus.shared.ui.theme.toColor
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime
import kotlin.time.Clock

/** Humans: the #humans conversations beside the open one, as a chat, with the composer under it. */
@Composable
fun HumansScreen(model: HumansModel, feed: LiveFeed, clock: Clock, zone: TimeZone) {
    val state by model.state.collectAsState()
    val live by feed.state.collectAsState()
    var showingDetail by remember { mutableStateOf(false) }
    val bySequence = remember(live.messages, state.humans) { (live.messages + state.humans).associateBy(BusMessage::sequence) }
    val now = clock.now()
    val asOf = HumansHistoryLogic.statusLine(state.history, live.connection, now, zone)
    val empty = HumansHistoryLogic.emptyText(state.history, live.connection)
    ListDetail(
        showingDetail = showingDetail,
        onBack = { showingDetail = false },
        list = {
            ThreadList(state, asOf, empty, now = now, zone = zone) { key ->
                model.select(key)
                showingDetail = true
            }
        },
        detail = {
            Column(Modifier.fillMaxSize()) {
                val title = state.threads.firstOrNull { it.key == state.selected }?.let { "Conversation" } ?: "#humans"
                ScreenTitle(title) {
                    StatusPill(com.strugglebus.shared.ui.connectionDescription(live.connection), connectionTone(live.connection))
                }
                asOf?.let { HistoryLine(it) }
                Thread(state, bySequence, model, empty, now, zone, Modifier.weight(1f))
                Composer(state, model)
            }
        },
    )
    state.prompt?.let { PasswordDialog(it, onSubmit = model::submitPassword, onCancel = model::cancelPassword) }
}

@Composable
private fun ThreadList(
    state: HumansUiState,
    asOf: String?,
    empty: String,
    now: kotlin.time.Instant,
    zone: TimeZone,
    onSelect: (Long?) -> Unit,
) {
    val colors = LocalAppColors.current
    LazyColumn(Modifier.fillMaxSize()) {
        item {
            ScreenTitle("Humans")
            asOf?.let { HistoryLine(it) }
            if (state.waiting.isNotEmpty()) {
                Row(Modifier.padding(horizontal = Metrics.screenEdge, vertical = 4.dp)) {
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
        if (state.threads.isEmpty()) item { Note(empty) }
        items(state.threads, key = { it.key }) { thread -> ThreadRow(thread, state.selected == thread.key, now, zone) { onSelect(thread.key) } }
    }
}

/** How fresh the kept #humans is, when it is not live: "As of 14:05 · not connected". */
@Composable
private fun HistoryLine(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.bodySmall,
        color = LocalAppColors.current.muted.toColor(),
        modifier = Modifier.padding(horizontal = Metrics.screenEdge, vertical = 2.dp),
    )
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
            ChatLogic.plainPreview(thread.root.body, 90),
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
    empty: String,
    now: kotlin.time.Instant,
    zone: TimeZone,
    modifier: Modifier,
) {
    val today = now.toLocalDateTime(zone).date
    val items = remember(state.shown, today, zone) { ChatLogic.items(state.shown, now, zone) }
    val list = rememberLazyListState()
    val scope = rememberCoroutineScope()
    // The last row is an empty spacer: scrolling to it is scrolling to the very bottom, however tall the last bubble.
    val bottom = items.size + state.outbox.size
    // Pinned while the operator is at the bottom; only their own scrolling changes it, so a new message doesn't.
    var pinned by remember(state.selected) { mutableStateOf(true) }
    var unseen by remember(state.selected) { mutableStateOf(false) }
    var flashed by remember { mutableStateOf<Long?>(null) }
    LaunchedEffect(list) {
        snapshotFlow { list.firstVisibleItemIndex to list.firstVisibleItemScrollOffset }.collect {
            pinned = !list.canScrollForward
            if (pinned) unseen = false
        }
    }
    LaunchedEffect(state.selected, items.isNotEmpty()) {
        if (items.isNotEmpty()) list.scrollToItem(bottom)
        pinned = true
    }
    val newest = state.shown.lastOrNull()
    LaunchedEffect(newest?.sequence, state.outbox.size) {
        if (newest == null) return@LaunchedEffect
        if (pinned || HumanChannel.isHumanPost(newest)) list.animateScrollToItem(bottom) else unseen = true
    }
    Box(modifier.fillMaxWidth()) {
        LazyColumn(Modifier.fillMaxSize(), state = list, contentPadding = PaddingValues(top = 8.dp)) {
            if (items.isEmpty()) item(key = "empty") { Note(if (state.selected == null) empty else "No messages here yet.") }
            items(items, key = ChatItem::key) { item ->
                when (item) {
                    is ChatDay -> DaySeparator(item.label)
                    is ChatBubble -> Bubble(
                        item,
                        parent = item.message.replyTo?.let(bySequence::get),
                        marked = state.replyTo?.sequence == item.message.sequence || flashed == item.message.sequence,
                        model = model,
                        onJump = { sequence ->
                            val index = items.indexOfFirst { it is ChatBubble && it.message.sequence == sequence }
                            if (index >= 0) {
                                scope.launch {
                                    list.animateScrollToItem(index)
                                    flashed = sequence
                                    delay(1_500)
                                    if (flashed == sequence) flashed = null
                                }
                            }
                        },
                    )
                }
            }
            items(state.outbox, key = { "out-${it.requestId}" }) { OutboxBubble(it, model) }
            item(key = "bottom") { Spacer(Modifier.height(8.dp)) }
        }
        if (unseen && !pinned) {
            Button(
                onClick = {
                    unseen = false
                    scope.launch { list.animateScrollToItem(bottom) }
                },
                modifier = Modifier.align(Alignment.BottomCenter).padding(bottom = 12.dp),
            ) { Text("New messages ↓") }
        }
    }
}

@Composable
private fun DaySeparator(label: String) {
    val colors = LocalAppColors.current
    Row(Modifier.fillMaxWidth().padding(vertical = 10.dp), horizontalArrangement = Arrangement.Center) {
        Text(
            label,
            style = MaterialTheme.typography.labelMedium,
            color = colors.muted.toColor(),
            modifier = Modifier
                .background(colors.surface.toColor(), RoundedCornerShape(50))
                .padding(horizontal = 12.dp, vertical = 3.dp)
                .semantics { heading() },
        )
    }
}

/** How far a bubble may reach across: the rest is left for the other side, as in any chat app. */
private const val OTHER_SIDE = 0.15f

/** One side of the chat: the operator's own on the right, everyone else's on the left. */
@Composable
private fun Side(mine: Boolean, content: @Composable () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal = ChatBubbleStyle.EdgeMargin), horizontalArrangement = if (mine) Arrangement.End else Arrangement.Start) {
        if (mine) Spacer(Modifier.fillMaxWidth(OTHER_SIDE))
        Column(Modifier.weight(1f, fill = false).widthIn(max = ChatBubbleStyle.MaxWidth), horizontalAlignment = if (mine) Alignment.End else Alignment.Start) {
            content()
        }
        if (!mine) Spacer(Modifier.fillMaxWidth(OTHER_SIDE))
    }
}

private val bubbleShape: Shape = RoundedCornerShape(ChatBubbleStyle.Corner)

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun Bubble(item: ChatBubble, parent: BusMessage?, marked: Boolean, model: HumansModel, onJump: (Long) -> Unit) {
    val colors = LocalAppColors.current
    val message = item.message
    var menu by remember { mutableStateOf(false) }
    @Suppress("DEPRECATION")
    val clipboard = LocalClipboardManager.current
    Column(Modifier.fillMaxWidth().padding(top = if (item.showName) ChatBubbleStyle.Gap else ChatBubbleStyle.RunGap)) {
        if (item.showName && !item.mine) {
            Text(
                message.agentName,
                style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.Bold),
                color = colors.accentText.toColor(),
                modifier = Modifier.padding(start = ChatBubbleStyle.EdgeMargin + 2.dp, bottom = 2.dp),
            )
        }
        Side(item.mine) {
            message.replyTo?.let { ReplyQuote(it, parent, onJump) }
            val background = if (item.mine) colors.selected else colors.surface
            val shape = bubbleShape
            Box {
                Column(
                    Modifier
                        .background(background.toColor(), shape)
                        .border(
                            if (marked) ChatBubbleStyle.MarkedBorder else ChatBubbleStyle.Border,
                            (if (marked) colors.accentText else if (item.mine) colors.accent else colors.line).toColor(),
                            shape,
                        )
                        .combinedClickable(onClickLabel = null, onLongClickLabel = "Copy or reply", onClick = {}, onLongClick = { menu = true })
                        .padding(horizontal = ChatBubbleStyle.PaddingHorizontal, vertical = ChatBubbleStyle.PaddingVertical),
                ) {
                    if (message.kind != HumanMessageKind.CHAT.wireName) {
                        Text(
                            message.kind,
                            style = MaterialTheme.typography.labelSmall,
                            color = colors.muted.toColor(),
                            modifier = Modifier.padding(bottom = 2.dp),
                        )
                    }
                    MessageText(message.body)
                }
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    DropdownMenuItem(text = { Text("Copy") }, onClick = {
                        menu = false
                        clipboard.setText(AnnotatedString(message.body))
                    })
                    // Reply links the message (every #humans message can be linked) and leaves the composer
                    // empty. The operator's own posts have no Reply, so there Quote is the way to refer to one.
                    if (!item.mine) {
                        DropdownMenuItem(text = { Text("Reply") }, onClick = {
                            menu = false
                            model.replyTo(message)
                        })
                    } else {
                        DropdownMenuItem(text = { Text("Quote") }, onClick = {
                            menu = false
                            model.quote(message)
                        })
                    }
                }
            }
            item.time?.let {
                Text(it, style = MaterialTheme.typography.labelSmall, color = colors.muted.toColor(), modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp))
            }
        }
    }
}

/** The message a reply answers, in one line; tapping it goes to that message when it is loaded. */
@Composable
private fun ReplyQuote(sequence: Long, parent: BusMessage?, onJump: (Long) -> Unit) {
    val colors = LocalAppColors.current
    val words = if (parent == null) {
        "↩ Reply to message #$sequence"
    } else {
        "↩ ${if (HumanChannel.isHumanPost(parent)) "You" else parent.agentName}: ${ChatLogic.firstLine(parent.body, 70)}"
    }
    Text(
        words,
        style = MaterialTheme.typography.labelMedium,
        color = colors.muted.toColor(),
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
        modifier = Modifier
            .padding(bottom = 3.dp)
            .background(colors.raised.toColor(), RoundedCornerShape(8.dp))
            .then(if (parent != null) Modifier.clickable(onClickLabel = "Show the message it answers") { onJump(sequence) } else Modifier)
            .padding(horizontal = 10.dp, vertical = 4.dp)
            .semantics { contentDescription = "In reply to message $sequence" },
    )
}

@Composable
private fun Composer(state: HumansUiState, model: HumansModel) {
    val colors = LocalAppColors.current
    HorizontalDivider(color = colors.line.toColor())
    Column(Modifier.fillMaxWidth().background(colors.surface.toColor()).padding(horizontal = 16.dp, vertical = 8.dp)) {
        state.replyTo?.let { target ->
            Row(
                Modifier.fillMaxWidth().padding(bottom = 6.dp).height(IntrinsicSize.Min),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(Modifier.width(3.dp).fillMaxHeight().background(colors.accent.toColor(), RoundedCornerShape(2.dp)))
                Column(Modifier.weight(1f).padding(start = 8.dp)) {
                    Text("Replying to ${target.author}", style = MaterialTheme.typography.labelMedium, color = colors.accentText.toColor())
                    Text(
                        target.preview,
                        style = MaterialTheme.typography.labelSmall,
                        color = colors.muted.toColor(),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                TextButton(onClick = model::cancelReply, modifier = Modifier.semantics { contentDescription = "Cancel reply" }) {
                    Text("×", style = MaterialTheme.typography.titleLarge)
                }
            }
        }
        // The kind goes with the post; quietly, as the bubbles show it.
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            HumanMessageKind.entries.forEach { kind ->
                FilterChip(
                    selected = state.kind == kind,
                    onClick = { model.selectKind(kind) },
                    label = { Text(kind.wireName.replaceFirstChar(Char::uppercase), style = MaterialTheme.typography.labelSmall) },
                    modifier = Modifier.height(28.dp),
                )
            }
        }
        Row(verticalAlignment = Alignment.Bottom) {
            ModelTextField(
                text = state.draft,
                version = state.draftVersion,
                onChange = model::updateDraft,
                placeholder = "Message #humans",
                minLines = 1,
                maxLines = 6,
                maxLength = HumanChannel.MAX_BODY_CHARS,
                shape = RoundedCornerShape(20.dp),
                modifier = Modifier.weight(1f).testTag("humans-composer"),
            )
            Spacer(Modifier.width(10.dp))
            Button(onClick = model::send, enabled = state.draft.isNotBlank(), modifier = Modifier.padding(bottom = 4.dp)) { Text("Send") }
        }
        state.error?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = colors.badText.toColor(), modifier = Modifier.padding(top = 4.dp)) }
    }
}

/** A post on its way, or one that failed, as a faded bubble of the operator's at the bottom of the chat. */
@Composable
private fun OutboxBubble(post: OutgoingPost, model: HumansModel) {
    val colors = LocalAppColors.current
    Column(Modifier.fillMaxWidth().padding(top = ChatBubbleStyle.Gap)) {
        Side(mine = true) {
            Box(
                Modifier
                    .alpha(0.6f)
                    .background(colors.selected.toColor(), bubbleShape)
                    .border(ChatBubbleStyle.Border, colors.accent.toColor(), bubbleShape)
                    .padding(horizontal = ChatBubbleStyle.PaddingHorizontal, vertical = ChatBubbleStyle.PaddingVertical),
            ) {
                MessageText(post.body)
            }
            when (post.status) {
                OutgoingStatus.SENDING -> Text("Sending…", style = MaterialTheme.typography.labelSmall, color = colors.muted.toColor(), modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp))
                OutgoingStatus.FAILED -> {
                    post.error?.let { Text(it, style = MaterialTheme.typography.labelMedium, color = colors.badText.toColor(), modifier = Modifier.padding(top = 2.dp)) }
                    Row {
                        if (post.retryable) TextButton(onClick = { model.retry(post.requestId) }) { Text("Retry") }
                        TextButton(onClick = { model.discard(post.requestId) }) { Text("Discard") }
                    }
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
