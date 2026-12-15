package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.ui.MarkdownLogic
import com.strugglebus.shared.ui.MdBlock
import com.strugglebus.shared.ui.MdBlockKind
import com.strugglebus.shared.ui.MdSpan
import com.strugglebus.shared.ui.MdStyle
import com.strugglebus.shared.ui.SegmentKind
import com.strugglebus.shared.ui.openLink
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.toColor

/** The colours a message's text is drawn in, which differ on the operator's accent bubble. */
data class MessageTextColors(
    val text: Color,
    val muted: Color,
    val mention: Color,
    val link: Color,
    val hit: Color,
    val code: Color,
    val rule: Color,
)

@Composable
fun messageTextColors(onAccent: Boolean = false): MessageTextColors {
    val colors = LocalAppColors.current
    return if (onAccent) {
        val on = colors.onAccent.toColor()
        MessageTextColors(on, on.copy(alpha = 0.85f), on, on, on.copy(alpha = 0.25f), on.copy(alpha = 0.16f), on.copy(alpha = 0.5f))
    } else {
        MessageTextColors(
            text = colors.text.toColor(),
            muted = colors.muted.toColor(),
            mention = colors.accentText.toColor(),
            link = colors.accentText.toColor(),
            hit = colors.selected.toColor(),
            code = colors.raised.toColor(),
            rule = colors.line.toColor(),
        )
    }
}

/**
 * A message body with the Markdown agents write ([MarkdownLogic]): bold, italics, code, headings,
 * lists, quotes and tables, @mentions emphasised. Only https links can be tapped, and they open in
 * the system browser; nothing in a message is ever fetched.
 */
@Composable
fun MessageText(
    text: String,
    modifier: Modifier = Modifier,
    highlight: String? = null,
    colors: MessageTextColors = messageTextColors(),
    style: TextStyle = MaterialTheme.typography.bodyMedium,
) {
    val blocks = remember(text, highlight) { MarkdownLogic.parse(text, highlight) }
    Column(modifier) {
        blocks.forEachIndexed { index, block ->
            val top = when {
                index == 0 -> 0.dp
                block.spaced -> 8.dp
                else -> 2.dp
            }
            Block(block, colors, style, Modifier.padding(top = top))
        }
    }
}

@Composable
private fun Block(block: MdBlock, colors: MessageTextColors, style: TextStyle, modifier: Modifier) {
    val typography = MaterialTheme.typography
    when (block.kind) {
        MdBlockKind.PARAGRAPH -> Text(annotated(block.spans, colors), modifier, color = colors.text, style = style)
        MdBlockKind.HEADING -> Text(
            annotated(block.spans, colors),
            modifier,
            color = colors.text,
            style = when (block.level) {
                1 -> typography.titleLarge
                2 -> typography.titleMedium
                else -> typography.titleSmall
            }.copy(fontWeight = FontWeight.Bold),
        )
        MdBlockKind.BULLET, MdBlockKind.NUMBERED -> Row(modifier.padding(start = (16 * block.level).dp)) {
            Text(block.marker, Modifier.widthIn(min = 20.dp).padding(end = 6.dp), color = colors.muted, style = style)
            Text(annotated(block.spans, colors), Modifier.weight(1f, fill = false), color = colors.text, style = style)
        }
        MdBlockKind.QUOTE -> Row(modifier.height(IntrinsicSize.Min)) {
            Box(Modifier.width(3.dp).fillMaxHeight().background(colors.rule, RoundedCornerShape(2.dp)))
            Text(annotated(block.spans, colors), Modifier.padding(start = 8.dp), color = colors.muted, style = style)
        }
        MdBlockKind.CODE, MdBlockKind.TABLE -> Box(
            modifier
                .background(colors.code, RoundedCornerShape(6.dp))
                .horizontalScroll(rememberScrollState())
                .padding(horizontal = 10.dp, vertical = 8.dp),
        ) {
            Text(
                if (block.kind == MdBlockKind.CODE) AnnotatedString(block.spans.joinToString("") { it.text }) else annotated(block.spans, colors),
                color = colors.text,
                style = typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                softWrap = false,
            )
        }
    }
}

private fun annotated(spans: List<MdSpan>, colors: MessageTextColors): AnnotatedString = buildAnnotatedString {
    for (span in spans) {
        val link = span.link?.takeIf(MarkdownLogic::isClickable)
        if (link == null) {
            withStyle(spanStyle(span, colors)) { append(span.text) }
        } else {
            val linkStyle = TextLinkStyles(SpanStyle(color = colors.link, textDecoration = TextDecoration.Underline))
            withLink(LinkAnnotation.Url(link, linkStyle) { openLink(link) }) {
                withStyle(spanStyle(span, colors)) { append(span.text) }
            }
        }
    }
}

private fun spanStyle(span: MdSpan, colors: MessageTextColors): SpanStyle {
    val code = span.style.has(MdStyle.CODE)
    val mono = code || span.style.has(MdStyle.MONO)
    var style = SpanStyle(
        fontWeight = if (span.style.has(MdStyle.BOLD)) FontWeight.Bold else null,
        fontStyle = if (span.style.has(MdStyle.ITALIC)) FontStyle.Italic else null,
        fontFamily = if (mono) FontFamily.Monospace else null,
        background = if (code && !span.style.has(MdStyle.MONO)) colors.code else Color.Unspecified,
    )
    style = when (span.kind) {
        SegmentKind.PLAIN -> style
        SegmentKind.MENTION -> style.merge(SpanStyle(color = colors.mention, fontWeight = style.fontWeight ?: FontWeight.SemiBold))
        SegmentKind.HIT -> style.merge(SpanStyle(background = colors.hit, fontWeight = FontWeight.Bold))
    }
    return style
}
