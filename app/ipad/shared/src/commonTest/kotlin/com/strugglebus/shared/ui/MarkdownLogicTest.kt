package com.strugglebus.shared.ui

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The Windows app's MarkdownLogicTests, case for case. */
class MarkdownLogicTest {
    private fun single(text: String, highlight: String? = null): MdBlock = MarkdownLogic.parse(text, highlight).single()

    private fun shown(block: MdBlock): String = block.spans.joinToString("") { it.text }

    private fun spanOf(block: MdBlock, text: String): MdSpan = block.spans.single { it.text == text }

    @Test
    fun plainTextIsOneUnstyledParagraph() {
        val block = single("just words\nand a second line")

        assertEquals(MdBlockKind.PARAGRAPH, block.kind)
        assertEquals(MdSpan("just words\nand a second line"), block.spans.single())
        assertTrue(MarkdownLogic.parse(null, null).isEmpty())
        assertTrue(MarkdownLogic.parse("", null).isEmpty())
    }

    @Test
    fun inlineBoldItalicCodeAndBoth() {
        val block = single("a **bold** b *it* c _also_ d `x = 1` e ***both*** f __strong__")

        assertEquals("a bold b it c also d x = 1 e both f strong", shown(block))
        assertEquals(MdStyle.BOLD, spanOf(block, "bold").style)
        assertEquals(MdStyle.ITALIC, spanOf(block, "it").style)
        assertEquals(MdStyle.ITALIC, spanOf(block, "also").style)
        assertEquals(MdStyle.CODE, spanOf(block, "x = 1").style)
        assertEquals(MdStyle.BOLD or MdStyle.ITALIC, spanOf(block, "both").style)
        assertEquals(MdStyle.BOLD, spanOf(block, "strong").style)
    }

    @Test
    fun inlineNestsItalicInBoldAndBoldInItalic() {
        val block = single("**a *b* c** and *d **e** f*")

        assertEquals("a b c and d e f", shown(block))
        assertEquals(MdStyle.BOLD or MdStyle.ITALIC, spanOf(block, "b").style)
        assertEquals(MdStyle.BOLD, spanOf(block, "a ").style)
        assertEquals(MdStyle.ITALIC or MdStyle.BOLD, spanOf(block, "e").style)
        assertEquals(MdStyle.ITALIC, spanOf(block, " f").style)
    }

    @Test
    fun unclosedOrStrayMarkersStayAsWritten() {
        listOf(
            "**bold with no end",
            "*half",
            "`never closed",
            "2 * 3 * 4",
            "snake_case_name and __init__x",
            "****",
            "[text](",
            "[text]",
            "[](https://example.org)",
            "[a](has space)",
            "****a****",
        ).forEach { text ->
            val block = single(text)

            assertEquals(text, shown(block), text)
            block.spans.forEach { assertEquals(MdStyle.NONE, it.style, text) }
            block.spans.forEach { assertNull(it.link, text) }
        }
    }

    @Test
    fun codeKeepsStarsAndMentionsLiteral() {
        val block = single("run `rm *.tmp **now** @agent-one` please", highlight = "tmp")

        val code = spanOf(block, "rm *.tmp **now** @agent-one")
        assertEquals(MdStyle.CODE, code.style)
        assertEquals(SegmentKind.PLAIN, code.kind)
        assertEquals(MdStyle.CODE, spanOf(single("``a ` b``"), "a ` b").style)
        assertEquals(MdStyle.CODE, spanOf(single("` padded `"), "padded").style)
    }

    @Test
    fun mentionsAndHitsAreMarkedInsideBold() {
        val block = single("**ask @agent-one about the disk**", highlight = "disk")

        assertEquals(MdSpan("@agent-one", MdStyle.BOLD, SegmentKind.MENTION), spanOf(block, "@agent-one"))
        assertEquals(MdSpan("disk", MdStyle.BOLD, SegmentKind.HIT), spanOf(block, "disk"))
        assertEquals(MdStyle.BOLD, spanOf(block, "ask ").style)
    }

    @Test
    fun headingsOneToThreeAndDeeperStaysText() {
        val blocks = MarkdownLogic.parse("# One\n## Two **b** ##\n### Three\n#### Four\n#nospace", null)

        assertEquals(listOf(1, 2, 3), blocks.take(3).map { it.level })
        blocks.take(3).forEach { assertEquals(MdBlockKind.HEADING, it.kind) }
        assertEquals("Two b", shown(blocks[1]))
        assertEquals(MdStyle.BOLD, spanOf(blocks[1], "b").style)
        assertEquals(MdBlockKind.PARAGRAPH, blocks[3].kind)
        assertEquals("#### Four\n#nospace", shown(blocks[3]))
    }

    @Test
    fun listsBulletsNumbersAndOneLevelOfNesting() {
        val blocks = MarkdownLogic.parse("Intro:\n- one\n* two\n  carried on\n  - inner\n    + deeper\n1. first\n2) second", null)

        assertEquals(MdBlockKind.PARAGRAPH, blocks[0].kind)
        assertEquals(
            listOf(
                listOf(MdBlockKind.BULLET, 0, "•", "one"),
                listOf(MdBlockKind.BULLET, 0, "•", "two\ncarried on"),
                listOf(MdBlockKind.BULLET, 1, "◦", "inner"),
                listOf(MdBlockKind.BULLET, 1, "◦", "deeper"),
                listOf(MdBlockKind.NUMBERED, 0, "1.", "first"),
                listOf(MdBlockKind.NUMBERED, 0, "2)", "second"),
            ),
            blocks.drop(1).map { listOf(it.kind, it.level, it.marker, shown(it)) },
        )
        blocks.forEach { assertFalse(it.spaced) }
    }

    @Test
    fun fencedCodeIsVerbatimWithNoInlineParsing() {
        val blocks = MarkdownLogic.parse("before\n```bash\nls **/*.cs  @agent-one\n  # not a heading\n```\nafter", "agent")

        assertEquals(listOf(MdBlockKind.PARAGRAPH, MdBlockKind.CODE, MdBlockKind.PARAGRAPH), blocks.map { it.kind })
        assertEquals(MdSpan("ls **/*.cs  @agent-one\n  # not a heading", MdStyle.CODE), blocks[1].spans.single())
    }

    @Test
    fun fencedCodeUnclosedRunsToTheEndAndEmptyHasNoText() {
        assertEquals("~~~ is fine\n- x", shown(MarkdownLogic.parse("~~~~\n~~~ is fine\n- x", null)[0]))
        assertTrue(single("```\n```").spans.isEmpty())
    }

    @Test
    fun quotesJoinTheirLines() {
        val block = single("> first **line**\n>second")

        assertEquals(MdBlockKind.QUOTE, block.kind)
        assertEquals("first line\nsecond", shown(block))
    }

    @Test
    fun blankLinesSeparateParagraphs() {
        val blocks = MarkdownLogic.parse("one\n\n\ntwo\r\nstill two\n\n## head", null)

        assertEquals(listOf("one" to false, "two\nstill two" to true, "head" to true), blocks.map { shown(it) to it.spaced })
    }

    @Test
    fun tableIsMonospaceWithColumnsPadded() {
        val block = single("| name | count |\n|---|:---:|\n| **a** | 12 |\n| longer name | 3 | extra |\n| x \\| y |", highlight = "count")

        assertEquals(MdBlockKind.TABLE, block.kind)
        assertEquals(
            "name        │ count │ \n" +
                "────────────┼───────┼──────\n" +
                "a           │ 12    │ \n" +
                "longer name │ 3     │ extra\n" +
                "x | y       │       │ ",
            shown(block),
        )
        block.spans.forEach { assertTrue(it.style.has(MdStyle.MONO)) }
        assertEquals(MdStyle.MONO or MdStyle.BOLD, spanOf(block, "name").style)
        assertEquals(MdStyle.MONO or MdStyle.BOLD, spanOf(block, "a").style)
        assertEquals(SegmentKind.HIT, spanOf(block, "count").kind)
    }

    @Test
    fun pipesWithoutASeparatorAreNotATable() {
        assertEquals(MdBlockKind.PARAGRAPH, single("a | b\nc | d").kind)
    }

    @Test
    fun linksShowTextAndTargetAndOnlyHttpsIsClickable() {
        val block = single(
            "see [the **docs**](https://example.org/a_b) or [x](http://example.org) or [y](javascript:alert(1)) or [https://e.org](https://e.org)",
        )

        assertEquals(
            "see the docs (https://example.org/a_b) or x (http://example.org) or y (javascript:alert(1)) or https://e.org",
            shown(block),
        )
        assertEquals(MdSpan("docs", MdStyle.BOLD, SegmentKind.PLAIN, "https://example.org/a_b"), spanOf(block, "docs"))
        assertEquals("https://example.org/a_b", spanOf(block, "https://example.org/a_b").link)
        block.spans
            .filter { "http:" in it.text || "javascript" in it.text || it.text.endsWith(" x") }
            .forEach { assertNull(it.link) }
        assertEquals("https://e.org", spanOf(block, "https://e.org").link)
    }

    @Test
    fun isClickableOnlyHttps() {
        mapOf(
            "https://example.org/x" to true,
            "HTTPS://example.org" to true,
            "http://example.org" to false,
            "javascript:alert(1)" to false,
            "file:///C:/x" to false,
            "example.org" to false,
            "https://exa mple.org" to false,
            null to false,
        ).forEach { (url, clickable) -> assertEquals(clickable, MarkdownLogic.isClickable(url), url.toString()) }
    }

    @Test
    fun isClickableRefusesWhatTheSystemCouldNotOpenAsWritten() {
        listOf("https://", "https:///path", "https://ex\"ample.org", "https://exämple.org", "https://a.org/<x>", "https://a.org/\u0000")
            .forEach { assertFalse(MarkdownLogic.isClickable(it), it) }
        assertTrue(MarkdownLogic.isClickable("https://user@bus.example.test:8443/a?b=c#d"))
    }

    @Test
    fun htmlAndImagesShowAsWritten() {
        val text = "<b>hi</b> <script>alert(1)</script> ![logo](https://example.org/x.png) <https://e.org>"

        val block = single(text)

        assertEquals(text, shown(block))
        block.spans.forEach { assertNull(it.link) }
    }

    @Test
    fun pastTheSizeCapTheWholeBodyIsPlainText() {
        val text = "**bold** @agent-one " + "x".repeat(MarkdownLogic.MAX_LENGTH)

        val block = single(text)

        assertEquals(MdBlockKind.PARAGRAPH, block.kind)
        assertEquals(text, shown(block))
        block.spans.forEach { assertEquals(MdStyle.NONE, it.style) }
        assertEquals(SegmentKind.MENTION, spanOf(block, "@agent-one").kind)
    }

    @Test
    fun deepNestingStopsParsingButKeepsEveryCharacter() {
        val text = "*a _b ".repeat(10) + "b_ a*".repeat(10)

        assertEquals(
            text.replace("*", "").replace("_", "").length,
            shown(single(text)).replace("*", "").replace("_", "").length,
        )
    }

    @Test
    fun plainIsTheTextAsWrittenWithMentionsMarked() {
        val block = MarkdownLogic.plain("**x** @agent-one", null).single()

        assertEquals(listOf(MdSpan("**x** "), MdSpan("@agent-one", kind = SegmentKind.MENTION)), block.spans)
    }

    @Test
    fun otherLineEndingsBreakLinesAsWindowsDoes() {
        val blocks = MarkdownLogic.parse("- one\u2028- two\rthree", null)

        assertEquals(listOf("one", "two\nthree"), blocks.map(::shown))
    }
}
