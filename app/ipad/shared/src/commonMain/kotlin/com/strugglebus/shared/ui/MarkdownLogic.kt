package com.strugglebus.shared.ui

import kotlin.jvm.JvmInline

enum class MdBlockKind { PARAGRAPH, HEADING, BULLET, NUMBERED, QUOTE, CODE, TABLE }

/** Bold, italic, inline code and monospace, as flags that combine with [or]. */
@JvmInline
value class MdStyle(val bits: Int) {
    infix fun or(other: MdStyle): MdStyle = MdStyle(bits or other.bits)

    fun has(flag: MdStyle): Boolean = bits and flag.bits == flag.bits

    override fun toString(): String = when (bits) {
        0 -> "None"
        else -> listOf(BOLD to "Bold", ITALIC to "Italic", CODE to "Code", MONO to "Mono")
            .filter { has(it.first) }
            .joinToString("|") { it.second }
    }

    companion object {
        val NONE = MdStyle(0)
        val BOLD = MdStyle(1)
        val ITALIC = MdStyle(2)
        val CODE = MdStyle(4)
        val MONO = MdStyle(8)
    }
}

/** A piece of rendered text. [link] is set only on a link that may be opened (https). A "\n" in [text] is a line break. */
data class MdSpan(
    val text: String,
    val style: MdStyle = MdStyle.NONE,
    val kind: SegmentKind = SegmentKind.PLAIN,
    val link: String? = null,
)

/**
 * One block of a message. [level] is the heading level (1 to 3) or the list depth (0 or 1);
 * [marker] is a list item's bullet or number; [spaced] means a blank line came before it.
 */
data class MdBlock(
    val kind: MdBlockKind,
    val spans: List<MdSpan>,
    val level: Int = 0,
    val marker: String = "",
    val spaced: Boolean = false,
)

/**
 * The small Markdown subset agents write, turned into blocks of styled text. A port of the Windows
 * app's MarkdownLogic.cs with the same rules: no HTML, no images, nothing fetched. Anything it does
 * not understand stays as the text that was written, and a body past [MAX_LENGTH] is not parsed.
 */
object MarkdownLogic {
    const val MAX_LENGTH = 10_000
    private const val MAX_DEPTH = 6

    // Numbered groups only: Kotlin/Native's regex and the JVM's agree on those. Digits are ASCII ([0-9]),
    // where .NET's \d also takes other scripts' digits.
    private val HEADING = Regex("^ {0,3}(#{1,3})[ \\t]+(.*?)(?:[ \\t]+#+)?[ \\t]*$")
    private val LIST = Regex("^([ \\t]*)([-*+]|[0-9]{1,9}[.)])[ \\t]+(.*)$")
    private val FENCE = Regex("^ {0,3}(`{3,}|~{3,})")
    private val QUOTE = Regex("^ {0,3}>[ ]?(.*)$")
    private val TABLE_SEPARATOR = Regex("^[ \\t]*\\|?[ \\t]*:?-+:?[ \\t]*(?:\\|[ \\t]*:?-+:?[ \\t]*)*\\|?[ \\t]*$")
    private val CELL_BORDER = Regex("(?<!\\\\)\\|")

    /** .NET's ReplaceLineEndings: CR LF, CR, LF, NEL, LS, PS and FF all become "\n". */
    private val LINE_ENDINGS = Regex("\r\n|[\r\u0085\u2028\u2029\u000C]")

    // What an https address may hold so that the system can open it as written: RFC 3986's characters, ASCII only.
    private val ADDRESS_CHARS = Regex("^[A-Za-z0-9\\-._~:/?#\\[\\]@!$&'()*+,;=%]+$")
    private val HOST = Regex("^(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*\\.?|\\[[0-9A-Fa-f:.]+])(?::[0-9]{0,5})?$")

    /**
     * Only https addresses become tappable links: "https://", a host, and nothing but URL characters.
     * Anything else shows as the text it is.
     */
    fun isClickable(url: String?): Boolean {
        if (url == null || !url.startsWith("https://", ignoreCase = true)) return false
        if (!ADDRESS_CHARS.matches(url)) return false
        val rest = url.substring("https://".length)
        val authority = rest.substring(0, rest.indexOfAny(charArrayOf('/', '?', '#')).let { if (it < 0) rest.length else it })
        val host = authority.substringAfterLast('@')
        return host.isNotEmpty() && HOST.matches(host)
    }

    /** Parses [text], marking @mentions and [highlight] outside code. */
    fun parse(text: String?, highlight: String?): List<MdBlock> {
        if (text.isNullOrEmpty()) return emptyList()
        if (text.length > MAX_LENGTH) return plain(text, highlight)
        return try {
            parseBlocks(text, highlight)
        } catch (_: IllegalArgumentException) {
            plain(text, highlight)
        } catch (_: IndexOutOfBoundsException) {
            plain(text, highlight)
        } catch (_: IllegalStateException) {
            plain(text, highlight)
        }
    }

    /** The text as written, as one paragraph: what the app showed before Markdown. */
    fun plain(text: String, highlight: String?): List<MdBlock> =
        listOf(MdBlock(MdBlockKind.PARAGRAPH, mark(listOf(MdSpan(text)), highlight)))

    /** The message's lines and the one being read. */
    private class Lines(text: String) {
        private val all = LINE_ENDINGS.replace(text, "\n").split('\n')
        var at = 0
            private set
        val more: Boolean get() = at < all.size
        val current: String get() = all[at]
        fun take(): String = all[at++]
        fun startsTable(): Boolean = at + 1 < all.size && isTableStart(all[at], all[at + 1])
        fun currentIs(pattern: Regex): Boolean = more && pattern.containsMatchIn(current)
        val currentIsBlank: Boolean get() = current.isBlank()
    }

    private fun parseBlocks(text: String, highlight: String?): List<MdBlock> {
        val lines = Lines(text)
        val blocks = mutableListOf<MdBlock>()
        var spaced = false
        while (lines.more) {
            if (lines.currentIsBlank) {
                spaced = blocks.isNotEmpty()
                lines.take()
                continue
            }
            blocks += readBlock(lines, highlight).copy(spaced = spaced)
            spaced = false
        }
        return blocks
    }

    private val readers: List<(Lines, String?) -> MdBlock?> = listOf(
        { lines, _ -> readFence(lines) },
        ::readHeading,
        ::readTable,
        ::readQuote,
        ::readListItem,
    )

    private fun readBlock(lines: Lines, highlight: String?): MdBlock =
        readers.firstNotNullOfOrNull { it(lines, highlight) } ?: readParagraph(lines, highlight)

    /** A line that carries on the paragraph or list item above it rather than starting a block. */
    private fun isContinuation(lines: Lines): Boolean = lines.more && !lines.currentIsBlank && !startsBlock(lines)

    private val blockStarts = listOf(FENCE, HEADING, QUOTE, LIST)

    private fun startsBlock(lines: Lines): Boolean = blockStarts.any(lines::currentIs) || lines.startsTable()

    /** Lines that carry on the first one, joined by line breaks. */
    private fun takeContinued(lines: Lines, first: String, trim: Boolean): String {
        val text = StringBuilder(first)
        while (isContinuation(lines)) {
            val line = lines.take()
            text.append('\n').append(if (trim) line.trim() else line)
        }
        return text.toString()
    }

    /** Kept exactly as written. An unclosed fence runs to the end of the message. */
    private fun readFence(lines: Lines): MdBlock? {
        val fence = FENCE.find(lines.current) ?: return null
        return codeBlock(fenceBody(lines, fence.groupValues[1]))
    }

    private fun fenceBody(lines: Lines, fence: String): List<String> {
        lines.take()
        val code = mutableListOf<String>()
        while (lines.more && !isClosingFence(lines.current, fence)) code += lines.take()
        if (lines.more) lines.take()
        return code
    }

    private fun codeBlock(code: List<String>): MdBlock =
        MdBlock(MdBlockKind.CODE, if (code.isEmpty()) emptyList() else listOf(MdSpan(code.joinToString("\n"), MdStyle.CODE)))

    private fun isClosingFence(line: String, fence: String): Boolean {
        val trimmed = line.trim()
        return trimmed.length >= fence.length && trimmed.all { it == fence[0] }
    }

    private fun readHeading(lines: Lines, highlight: String?): MdBlock? {
        val heading = HEADING.find(lines.current) ?: return null
        lines.take()
        return MdBlock(MdBlockKind.HEADING, inline(heading.groupValues[2], highlight), heading.groupValues[1].length)
    }

    private fun readQuote(lines: Lines, highlight: String?): MdBlock? {
        if (!lines.currentIs(QUOTE)) return null
        val quoted = mutableListOf<String>()
        while (lines.currentIs(QUOTE)) quoted += QUOTE.find(lines.take())!!.groupValues[1]
        return MdBlock(MdBlockKind.QUOTE, inline(quoted.joinToString("\n"), highlight))
    }

    private fun readListItem(lines: Lines, highlight: String?): MdBlock? {
        val item = LIST.find(lines.current) ?: return null
        lines.take()
        val text = takeContinued(lines, item.groupValues[3], trim = true)
        return listBlock(item.groupValues[2], depth(item.groupValues[1]), inline(text, highlight))
    }

    /** One level of nesting: an indent of two or more spaces (or a tab) is the second level. */
    private fun depth(indent: String): Int = if (indent.sumOf { if (it == '\t') 4 else 1 } >= 2) 1 else 0

    private fun listBlock(marker: String, level: Int, spans: List<MdSpan>): MdBlock =
        if (marker[0] in '0'..'9') MdBlock(MdBlockKind.NUMBERED, spans, level, marker)
        else MdBlock(MdBlockKind.BULLET, spans, level, if (level == 0) "•" else "◦")

    private fun readParagraph(lines: Lines, highlight: String?): MdBlock {
        val first = lines.take()
        return MdBlock(MdBlockKind.PARAGRAPH, inline(takeContinued(lines, first, trim = false), highlight))
    }

    private fun isTableStart(header: String, separator: String): Boolean =
        '|' in header && '|' in separator && TABLE_SEPARATOR.containsMatchIn(separator)

    /** A table as lines of monospace text, each column padded to its widest cell; the header is bold. */
    private fun readTable(lines: Lines, highlight: String?): MdBlock? =
        if (lines.startsTable()) table(readRows(lines, highlight)) else null

    private fun readRows(lines: Lines, highlight: String?): List<List<List<MdSpan>>> {
        val rows = mutableListOf(cells(lines.take(), highlight))
        lines.take()
        while (lines.more && '|' in lines.current) rows += cells(lines.take(), highlight)
        return rows
    }

    private fun table(rows: List<List<List<MdSpan>>>): MdBlock {
        val widths = (0 until rows.maxOf { it.size }).map { column -> rows.maxOf { width(cellAt(it, column)) } }
        val spans = row(rows[0], widths, MdStyle.BOLD).toMutableList()
        spans += MdSpan("\n" + widths.joinToString("─┼─") { "─".repeat(maxOf(it, 1)) }, MdStyle.MONO)
        for (row in rows.drop(1)) {
            spans += MdSpan("\n", MdStyle.MONO)
            spans += row(row, widths, MdStyle.NONE)
        }
        return MdBlock(MdBlockKind.TABLE, spans)
    }

    private fun cellAt(row: List<List<MdSpan>>, column: Int): List<MdSpan> = if (column < row.size) row[column] else emptyList()

    private fun row(row: List<List<MdSpan>>, widths: List<Int>, extra: MdStyle): List<MdSpan> =
        widths.flatMapIndexed { column, width -> cellSpans(cellAt(row, column), width, column, column == widths.size - 1, extra) }

    private fun cellSpans(cell: List<MdSpan>, width: Int, column: Int, last: Boolean, extra: MdStyle): List<MdSpan> {
        val spans = mutableListOf<MdSpan>()
        if (column > 0) spans += MdSpan(" │ ", MdStyle.MONO)
        spans += cell.map { it.copy(style = it.style or MdStyle.MONO or extra) }
        val padding = width - width(cell)
        if (padding > 0 && !last) spans += MdSpan(" ".repeat(padding), MdStyle.MONO)
        return spans
    }

    private fun width(cell: List<MdSpan>): Int = cell.sumOf { it.text.length }

    /** A row's cells; "\|" is a pipe inside a cell. */
    private fun cells(row: String, highlight: String?): List<List<MdSpan>> {
        var trimmed = row.trim()
        if (trimmed.startsWith('|')) trimmed = trimmed.substring(1)
        if (trimmed.endsWith('|') && !trimmed.endsWith("\\|")) trimmed = trimmed.dropLast(1)
        return CELL_BORDER.split(trimmed).map { inline(it.replace("\\|", "|").trim(), highlight) }
    }

    /** Inline Markdown, then mentions and search hits marked in everything but code. */
    internal fun inline(text: String, highlight: String?): List<MdSpan> =
        mark(merge(InlineParser(text).parse(0, text.length, MdStyle.NONE, null, 0)), highlight)

    private fun mark(spans: List<MdSpan>, highlight: String?): List<MdSpan> =
        spans.flatMap { span ->
            if (span.style.has(MdStyle.CODE)) listOf(span)
            else FeedLogic.segment(span.text, highlight).map { span.copy(text = it.text, kind = it.kind) }
        }

    /** Joins neighbouring spans that look the same, so plain text is one run as it was before. */
    private fun merge(spans: List<MdSpan>): List<MdSpan> {
        val merged = mutableListOf<MdSpan>()
        for (span in spans) {
            val last = merged.lastOrNull()
            if (last != null && last.copy(text = "") == span.copy(text = "")) merged[merged.size - 1] = last.copy(text = last.text + span.text)
            else merged += span
        }
        return merged
    }

    private class InlineParser(private val text: String) {
        private class Token(val spans: List<MdSpan>, val next: Int)

        private class LinkMatch(val textStart: Int, val textEnd: Int, val url: String, val next: Int)

        fun parse(start: Int, end: Int, style: MdStyle, link: String?, depth: Int): MutableList<MdSpan> {
            val spans = mutableListOf<MdSpan>()
            var i = start
            while (i < end) {
                val token = tokenAt(i, end, style, link, depth)
                if (token != null) {
                    spans += token.spans
                    i = token.next
                    continue
                }
                val length = literalLength(i, end)
                spans += MdSpan(text.substring(i, i + length), style, SegmentKind.PLAIN, link)
                i += length
            }
            return spans
        }

        /** A whole run of one marker that did not parse, or ordinary text up to the next possible marker. */
        private fun literalLength(i: Int, end: Int): Int {
            if (text[i] in "*_`") return runLength(i, end, text[i])
            var next = i + 1
            while (next < end && text[next] !in MARKERS) next++
            return next - i
        }

        private fun tokenAt(i: Int, end: Int, style: MdStyle, link: String?, depth: Int): Token? = when (text[i]) {
            '`' -> codeToken(i, end, style, link)
            '!' -> imageToken(i, end, style, link)
            '[' -> linkToken(i, end, style, link, depth)
            '*', '_' -> emphasisToken(i, end, style, link, depth)
            else -> null
        }

        private fun codeToken(i: Int, end: Int, style: MdStyle, link: String?): Token? {
            val ticks = runLength(i, end, '`')
            val close = findTicks(ticks, i + ticks, end)
            if (close < 0) return null
            return Token(listOf(MdSpan(trimCode(text.substring(i + ticks, close)), style or MdStyle.CODE, SegmentKind.PLAIN, link)), close + ticks)
        }

        private fun findTicks(ticks: Int, from: Int, end: Int): Int {
            var j = from
            while (j < end) {
                val run = if (text[j] == '`') runLength(j, end, '`') else 0
                if (run == ticks) return j
                j += maxOf(run, 1)
            }
            return -1
        }

        private fun trimCode(raw: String): String {
            val content = raw.replace('\n', ' ')
            val padded = content.length >= 2 && content[0] == ' ' && content[content.length - 1] == ' ' && content.trim().isNotEmpty()
            return if (padded) content.substring(1, content.length - 1) else content
        }

        /** Images are never fetched: the whole thing shows as it was written. */
        private fun imageToken(i: Int, end: Int, style: MdStyle, link: String?): Token? {
            if (i + 1 >= end || text[i + 1] != '[') return null
            val image = linkAt(i + 1, end) ?: return null
            return Token(listOf(MdSpan(text.substring(i, image.next), style, SegmentKind.PLAIN, link)), image.next)
        }

        /** Not inside another link's text. */
        private fun linkToken(i: Int, end: Int, style: MdStyle, link: String?, depth: Int): Token? {
            if (link != null) return null
            val found = linkAt(i, end) ?: return null
            return Token(linkSpans(found, style, depth), found.next)
        }

        /** The link's text, then its address in brackets; both open it when it is https. */
        private fun linkSpans(found: LinkMatch, style: MdStyle, depth: Int): List<MdSpan> {
            val target = if (isClickable(found.url)) found.url else null
            val address = MdSpan(found.url, style, SegmentKind.PLAIN, target)
            if (text.substring(found.textStart, found.textEnd).trim() == found.url) return listOf(address)
            val spans = parse(found.textStart, found.textEnd, style, target, depth + 1)
            spans += listOf(MdSpan(" (", style), address, MdSpan(")", style))
            return spans
        }

        /** "[text](url)" at [i], with text and no space in the address. */
        private fun linkAt(i: Int, end: Int): LinkMatch? {
            val close = closingBracket(i, end)
            return if (close > i + 1 && close + 1 < end && text[close + 1] == '(') target(i, close, end) else null
        }

        private fun target(i: Int, close: Int, end: Int): LinkMatch? {
            val paren = text.indexOf(')', close + 2).takeIf { it in 0 until end } ?: return null
            val url = text.substring(close + 2, paren).trim()
            return if (isAddress(url)) LinkMatch(i + 1, close, url, paren + 1) else null
        }

        private fun isAddress(url: String): Boolean = url.isNotEmpty() && url.none(Char::isWhitespace)

        private fun closingBracket(i: Int, end: Int): Int {
            var nesting = 0
            for (j in i until end) {
                nesting += when (text[j]) {
                    '[' -> 1
                    ']' -> -1
                    else -> 0
                }
                if (nesting == 0) return j
            }
            return -1
        }

        /**
         * "*a*", "**a**" or "***a***" (or with "_"), opened and closed on the same run length. An "_"
         * inside a word (snake_case) is not emphasis. Unclosed markers stay as text.
         */
        private fun emphasisToken(i: Int, end: Int, style: MdStyle, link: String?, depth: Int): Token? {
            val c = text[i]
            val length = runLength(i, end, c)
            if (!opens(i, length, end, c, depth)) return null
            val close = findCloser(c, length, i + length, end)
            if (close < 0) return null
            return Token(parse(i + length, close, style or emphasis(length), link, depth + 1), close + length)
        }

        private fun emphasis(length: Int): MdStyle = when (length) {
            1 -> MdStyle.ITALIC
            2 -> MdStyle.BOLD
            else -> MdStyle.BOLD or MdStyle.ITALIC
        }

        private fun opens(i: Int, length: Int, end: Int, c: Char, depth: Int): Boolean =
            length <= 3 && depth < MAX_DEPTH && canOpen(i, length, end, c)

        private fun findCloser(c: Char, length: Int, from: Int, end: Int): Int {
            var j = from
            while (j < end) {
                if (isCloser(j, length, end, c)) return j
                j = skipFrom(j, end, c)
            }
            return -1
        }

        private fun isCloser(j: Int, length: Int, end: Int, c: Char): Boolean =
            text[j] == c && runLength(j, end, c) == length && canClose(j, length, end, c)

        /** Past a whole run of the marker, or a whole code span, so neither is split. */
        private fun skipFrom(j: Int, end: Int, c: Char): Int = when {
            text[j] == '`' -> codeToken(j, end, MdStyle.NONE, null)?.next ?: (j + 1)
            text[j] == c -> j + runLength(j, end, c)
            else -> j + 1
        }

        private fun canOpen(i: Int, length: Int, end: Int, c: Char): Boolean =
            i + length < end && !text[i + length].isWhitespace() && (c != '_' || i == 0 || !text[i - 1].isLetterOrDigit())

        private fun canClose(j: Int, length: Int, end: Int, c: Char): Boolean =
            !text[j - 1].isWhitespace() && (c != '_' || j + length >= end || !text[j + length].isLetterOrDigit())

        private fun runLength(i: Int, end: Int, c: Char): Int {
            var j = i
            while (j < end && text[j] == c) j++
            return j - i
        }

        companion object {
            private const val MARKERS = "`![*_"
        }
    }
}
