package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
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
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.HumanChannel
import com.strugglebus.shared.ui.AgentPresence
import com.strugglebus.shared.ui.ConnectionState
import com.strugglebus.shared.ui.FeedLogic
import com.strugglebus.shared.ui.MessagePreview
import com.strugglebus.shared.ui.SegmentKind
import com.strugglebus.shared.ui.formatActivityTime
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.Metrics
import com.strugglebus.shared.ui.theme.toColor
import kotlinx.datetime.TimeZone
import kotlin.time.Instant

/** Wide enough for the list beside its detail: every iPad in either orientation, full screen. */
val TWO_PANE_WIDTH: Dp = 640.dp

/**
 * The Humans chat's bubbles, as the Windows App draws them (`MainWindow.xaml`, HumansList): the operator's on
 * AccentSoft ([com.strugglebus.shared.ui.theme.AppColors.selected]) edged in Accent, agents' on S1 edged in Line.
 */
object ChatBubbleStyle {
    val Corner: Dp = 10.dp
    val PaddingHorizontal: Dp = 14.dp
    val PaddingVertical: Dp = 10.dp
    val EdgeMargin: Dp = Metrics.screenEdge
    /** Between runs; bubbles within one run sit [RunGap] apart. */
    val Gap: Dp = 6.dp
    val RunGap: Dp = 2.dp
    val MaxWidth: Dp = 760.dp
    val Border: Dp = 1.dp
    val MarkedBorder: Dp = 2.dp
}

/**
 * A list beside its detail when there is room, else one at a time: the list, or the detail with a
 * way back to the list once something is picked.
 */
@Composable
fun ListDetail(
    showingDetail: Boolean,
    onBack: () -> Unit,
    list: @Composable () -> Unit,
    detail: @Composable () -> Unit,
    listWidth: Dp = 340.dp,
) {
    BoxWithConstraints(Modifier.fillMaxSize()) {
        if (maxWidth >= TWO_PANE_WIDTH) {
            Row(Modifier.fillMaxSize()) {
                Box(Modifier.width(listWidth).fillMaxHeight()) { list() }
                VerticalDivider(color = LocalAppColors.current.line.toColor())
                Box(Modifier.weight(1f).fillMaxHeight()) { detail() }
            }
        } else if (showingDetail) {
            Column(Modifier.fillMaxSize()) {
                TextButton(onClick = onBack, modifier = Modifier.padding(start = 8.dp)) { Text("‹ Back") }
                Box(Modifier.weight(1f)) { detail() }
            }
        } else {
            list()
        }
    }
}

@Composable
fun ScreenTitle(text: String, modifier: Modifier = Modifier, trailing: @Composable () -> Unit = {}) {
    Row(
        modifier.fillMaxWidth().padding(horizontal = Metrics.screenEdge, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text,
            style = MaterialTheme.typography.headlineSmall,
            color = LocalAppColors.current.accentText.toColor(),
            modifier = Modifier.weight(1f).semantics { heading() },
        )
        trailing()
    }
}

@Composable
fun SectionLabel(text: String, modifier: Modifier = Modifier) {
    Text(
        text.uppercase(),
        style = MaterialTheme.typography.labelSmall,
        color = LocalAppColors.current.muted.toColor(),
        modifier = modifier.padding(horizontal = Metrics.screenEdge, vertical = 8.dp).semantics { heading() },
    )
}

@Composable
fun Note(text: String, modifier: Modifier = Modifier, bad: Boolean = false) {
    val colors = LocalAppColors.current
    Text(
        text,
        style = MaterialTheme.typography.bodyMedium,
        color = (if (bad) colors.badText else colors.muted).toColor(),
        modifier = modifier.padding(horizontal = Metrics.screenEdge, vertical = 12.dp),
    )
}

/** A labelled value, as the Windows App's status rows. */
@Composable
fun InfoRow(label: String, value: String, modifier: Modifier = Modifier) {
    val colors = LocalAppColors.current
    Row(modifier.fillMaxWidth().padding(horizontal = Metrics.screenEdge, vertical = 8.dp)) {
        Text(label, style = MaterialTheme.typography.bodyMedium, color = colors.muted.toColor(), modifier = Modifier.width(200.dp))
        Text(value, style = MaterialTheme.typography.bodyMedium, color = colors.text.toColor(), modifier = Modifier.weight(1f))
    }
}

enum class Tone { OK, WARN, BAD, QUIET }

/** A coloured dot and words: the shape carries nothing the words don't say. */
@Composable
fun StatusPill(text: String, tone: Tone, modifier: Modifier = Modifier) {
    val colors = LocalAppColors.current
    val (dot, words) = when (tone) {
        Tone.OK -> colors.ok to colors.okText
        Tone.WARN -> colors.warn to colors.warnText
        Tone.BAD -> colors.bad to colors.badText
        Tone.QUIET -> colors.muted to colors.muted
    }
    Row(
        modifier
            .border(1.dp, colors.line.toColor(), RoundedCornerShape(50))
            .padding(horizontal = 10.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(8.dp).background(dot.toColor(), CircleShape))
        Spacer(Modifier.width(6.dp))
        Text(text, style = MaterialTheme.typography.labelMedium, color = words.toColor())
    }
}

fun connectionTone(state: ConnectionState): Tone = when (state) {
    ConnectionState.CONNECTED -> Tone.OK
    ConnectionState.LOADING_SNAPSHOT, ConnectionState.CONNECTING, ConnectionState.RECONNECTING -> Tone.WARN
    ConnectionState.FROZEN, ConnectionState.REVOKED, ConnectionState.STOPPED, ConnectionState.ENROLLMENT_STRANDED -> Tone.BAD
    else -> Tone.QUIET
}

/** [text] with @mentions in the accent colour and search hits marked. */
@Composable
fun messageText(text: String, highlight: String?): AnnotatedString {
    val colors = LocalAppColors.current
    return buildAnnotatedString {
        for (segment in FeedLogic.segment(text, highlight)) {
            when (segment.kind) {
                SegmentKind.PLAIN -> append(segment.text)
                SegmentKind.MENTION -> withStyle(SpanStyle(color = colors.accentText.toColor(), fontWeight = FontWeight.SemiBold)) {
                    append(segment.text)
                }
                SegmentKind.HIT -> withStyle(SpanStyle(background = colors.selected.toColor(), fontWeight = FontWeight.Bold)) {
                    append(segment.text)
                }
            }
        }
    }
}

/**
 * One bus message, as on Android: the author, channel, kind and time, the body in Markdown (long
 * ones folded to a plain preview), and a chip for the message it replies to.
 */
@Composable
fun MessageRow(
    message: BusMessage,
    now: Instant,
    zone: TimeZone,
    modifier: Modifier = Modifier,
    parent: BusMessage? = null,
    highlight: String? = null,
    showChannel: Boolean = true,
    selected: Boolean = false,
    actions: @Composable () -> Unit = {},
) {
    val colors = LocalAppColors.current
    var expanded by remember(message.sequence) { mutableStateOf(false) }
    val summary = remember(message.body) { MessagePreview.summarise(message.body) }
    val human = HumanChannel.isHumanPost(message)
    Column(
        modifier
            .fillMaxWidth()
            .background((if (selected) colors.selected else colors.background).toColor())
            .padding(horizontal = Metrics.screenEdge, vertical = 10.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                if (human) "You (operator)" else message.agentName,
                style = MaterialTheme.typography.titleSmall,
                color = (if (human) colors.accentText else colors.text).toColor(),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f, fill = false),
            )
            if (showChannel) {
                Spacer(Modifier.width(8.dp))
                Text("#${message.channel}", style = MaterialTheme.typography.labelSmall, color = colors.muted.toColor())
            }
            if (message.kind != "chat") {
                Spacer(Modifier.width(8.dp))
                Text(message.kind, style = MaterialTheme.typography.labelSmall, color = colors.warnText.toColor())
            }
            Spacer(Modifier.weight(1f))
            Text(
                formatActivityTime(message.createdAt, now, zone),
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted.toColor(),
            )
        }
        if (message.replyTo != null) {
            ReplyChip(message.replyTo, parent)
        }
        if (expanded || !summary.expandable) {
            MessageText(message.body, Modifier.padding(top = 4.dp), highlight = highlight)
        } else {
            // A folded preview stays plain: one line with its marks as written.
            Text(
                messageText(summary.preview, highlight),
                style = MaterialTheme.typography.bodyMedium,
                color = colors.text.toColor(),
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 4.dp),
            )
        }
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
            if (summary.expandable) {
                TextButton(onClick = { expanded = !expanded }) {
                    Text(if (expanded) "Show less" else "Show all (${summary.characterCount} characters)")
                }
            }
            actions()
        }
    }
    HorizontalDivider(color = colors.line.toColor())
}

@Composable
fun ReplyChip(sequence: Long, parent: BusMessage?) {
    val colors = LocalAppColors.current
    val words = if (parent == null) {
        "↩ Reply to #$sequence"
    } else {
        "↩ ${parent.agentName}: ${MessagePreview.summarise(parent.body, 60).preview}"
    }
    Text(
        words,
        style = MaterialTheme.typography.labelMedium,
        color = colors.muted.toColor(),
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
        modifier = Modifier
            .padding(top = 4.dp)
            .background(colors.raised.toColor(), RoundedCornerShape(6.dp))
            .padding(horizontal = 8.dp, vertical = 3.dp)
            .semantics { contentDescription = "In reply to message $sequence" },
    )
}

/**
 * A row in a list pane: tappable, marked when it is the one open beside it. With [accentBar], the chosen row also
 * carries the Windows App's 2dp accent bar on its leading edge (RowItem).
 */
@Composable
fun ListRow(
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    accentBar: Boolean = false,
    padding: PaddingValues = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
    content: @Composable () -> Unit,
) {
    val colors = LocalAppColors.current
    Row(
        modifier
            .fillMaxWidth()
            .height(IntrinsicSize.Min)
            .background((if (selected) colors.selected else colors.background).toColor())
            .clickable(onClick = onClick),
    ) {
        if (accentBar) {
            Box(
                Modifier
                    .width(Metrics.rowBarWidth)
                    .fillMaxHeight()
                    .background(if (selected) colors.accent.toColor() else Color.Transparent),
            )
        }
        Column(Modifier.weight(1f).padding(padding)) { content() }
    }
    HorizontalDivider(color = colors.line.toColor())
}

/**
 * The Windows App's presence dot (PresenceDot): filled in the OK colour when active, a ring in the warning colour when
 * idle, a thin muted ring when offline, so the shape differs as well as the colour. Decorative: the row says it in words.
 */
@Composable
fun PresenceDot(presence: AgentPresence, modifier: Modifier = Modifier) {
    val colors = LocalAppColors.current
    val base = modifier.size(Metrics.presenceDotSize)
    when (presence) {
        AgentPresence.ACTIVE -> Box(base.background(colors.ok.toColor(), CircleShape))
        AgentPresence.IDLE -> Box(base.border(Metrics.presenceIdleRing, colors.warn.toColor(), CircleShape))
        AgentPresence.OFFLINE -> Box(base.border(Metrics.presenceOfflineRing, colors.muted.toColor(), CircleShape))
    }
}
