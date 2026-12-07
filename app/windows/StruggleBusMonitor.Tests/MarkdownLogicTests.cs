namespace StruggleBusMonitor.Tests;

public sealed class MarkdownLogicTests
{
    private static MdBlock Single(string text, string? highlight = null) => Assert.Single(MarkdownLogic.Parse(text, highlight));

    private static string Shown(MdBlock block) => string.Concat(block.Spans.Select(span => span.Text));

    private static MdSpan SpanOf(MdBlock block, string text) => Assert.Single(block.Spans, span => span.Text == text);

    [Fact]
    public void PlainText_IsOneUnstyledParagraph()
    {
        var block = Single("just words\nand a second line");

        Assert.Equal(MdBlockKind.Paragraph, block.Kind);
        Assert.Equal(new MdSpan("just words\nand a second line"), Assert.Single(block.Spans));
        Assert.Empty(MarkdownLogic.Parse(null, null));
        Assert.Empty(MarkdownLogic.Parse("", null));
    }

    [Fact]
    public void Inline_BoldItalicCodeAndBoth()
    {
        var block = Single("a **bold** b *it* c _also_ d `x = 1` e ***both*** f __strong__");

        Assert.Equal("a bold b it c also d x = 1 e both f strong", Shown(block));
        Assert.Equal(MdStyle.Bold, SpanOf(block, "bold").Style);
        Assert.Equal(MdStyle.Italic, SpanOf(block, "it").Style);
        Assert.Equal(MdStyle.Italic, SpanOf(block, "also").Style);
        Assert.Equal(MdStyle.Code, SpanOf(block, "x = 1").Style);
        Assert.Equal(MdStyle.Bold | MdStyle.Italic, SpanOf(block, "both").Style);
        Assert.Equal(MdStyle.Bold, SpanOf(block, "strong").Style);
    }

    [Fact]
    public void Inline_NestsItalicInBoldAndBoldInItalic()
    {
        var block = Single("**a *b* c** and *d **e** f*");

        Assert.Equal("a b c and d e f", Shown(block));
        Assert.Equal(MdStyle.Bold | MdStyle.Italic, SpanOf(block, "b").Style);
        Assert.Equal(MdStyle.Bold, SpanOf(block, "a ").Style);
        Assert.Equal(MdStyle.Italic | MdStyle.Bold, SpanOf(block, "e").Style);
        Assert.Equal(MdStyle.Italic, SpanOf(block, " f").Style);
    }

    [Theory]
    [InlineData("**bold with no end")]
    [InlineData("*half")]
    [InlineData("`never closed")]
    [InlineData("2 * 3 * 4")]
    [InlineData("snake_case_name and __init__x")]
    [InlineData("****")]
    [InlineData("[text](")]
    [InlineData("[text]")]
    [InlineData("[](https://example.org)")]
    [InlineData("[a](has space)")]
    [InlineData("****a****")]
    public void UnclosedOrStrayMarkers_StayAsWritten(string text)
    {
        var block = Single(text);

        Assert.Equal(text, Shown(block));
        Assert.All(block.Spans, span => Assert.Equal(MdStyle.None, span.Style));
        Assert.All(block.Spans, span => Assert.Null(span.Link));
    }

    [Fact]
    public void Code_KeepsStarsAndMentionsLiteral()
    {
        var block = Single("run `rm *.tmp **now** @agent-one` please", highlight: "tmp");

        var code = SpanOf(block, "rm *.tmp **now** @agent-one");
        Assert.Equal(MdStyle.Code, code.Style);
        Assert.Equal(SegmentKind.Plain, code.Kind);
        Assert.Equal(MdStyle.Code, SpanOf(Single("``a ` b``"), "a ` b").Style);
        Assert.Equal(MdStyle.Code, SpanOf(Single("` padded `"), "padded").Style);
    }

    [Fact]
    public void MentionsAndHits_AreMarkedInsideBold()
    {
        var block = Single("**ask @agent-one about the disk**", highlight: "disk");

        Assert.Equal(new MdSpan("@agent-one", MdStyle.Bold, SegmentKind.Mention), SpanOf(block, "@agent-one"));
        Assert.Equal(new MdSpan("disk", MdStyle.Bold, SegmentKind.Hit), SpanOf(block, "disk"));
        Assert.Equal(MdStyle.Bold, SpanOf(block, "ask ").Style);
    }

    [Fact]
    public void Headings_OneToThree_AndDeeperStaysText()
    {
        var blocks = MarkdownLogic.Parse("# One\n## Two **b** ##\n### Three\n#### Four\n#nospace", null);

        Assert.Equal([1, 2, 3], blocks.Take(3).Select(block => block.Level));
        Assert.All(blocks.Take(3), block => Assert.Equal(MdBlockKind.Heading, block.Kind));
        Assert.Equal("Two b", Shown(blocks[1]));
        Assert.Equal(MdStyle.Bold, SpanOf(blocks[1], "b").Style);
        Assert.Equal(MdBlockKind.Paragraph, blocks[3].Kind);
        Assert.Equal("#### Four\n#nospace", Shown(blocks[3]));
    }

    [Fact]
    public void Lists_BulletsNumbersAndOneLevelOfNesting()
    {
        var blocks = MarkdownLogic.Parse("Intro:\n- one\n* two\n  carried on\n  - inner\n    + deeper\n1. first\n2) second", null);

        Assert.Equal(MdBlockKind.Paragraph, blocks[0].Kind);
        Assert.Equal(
            [(MdBlockKind.Bullet, 0, "•", "one"), (MdBlockKind.Bullet, 0, "•", "two\ncarried on"), (MdBlockKind.Bullet, 1, "◦", "inner"),
             (MdBlockKind.Bullet, 1, "◦", "deeper"), (MdBlockKind.Numbered, 0, "1.", "first"), (MdBlockKind.Numbered, 0, "2)", "second")],
            blocks.Skip(1).Select(block => (block.Kind, block.Level, block.Marker, Shown(block))));
        Assert.All(blocks, block => Assert.False(block.Spaced));
    }

    [Fact]
    public void FencedCode_IsVerbatimWithNoInlineParsing()
    {
        var blocks = MarkdownLogic.Parse("before\n```bash\nls **/*.cs  @agent-one\n  # not a heading\n```\nafter", "agent");

        Assert.Equal([MdBlockKind.Paragraph, MdBlockKind.Code, MdBlockKind.Paragraph], blocks.Select(block => block.Kind));
        Assert.Equal(new MdSpan("ls **/*.cs  @agent-one\n  # not a heading", MdStyle.Code), Assert.Single(blocks[1].Spans));
    }

    [Fact]
    public void FencedCode_UnclosedRunsToTheEnd_AndEmptyHasNoText()
    {
        Assert.Equal("~~~ is fine\n- x", Shown(MarkdownLogic.Parse("~~~~\n~~~ is fine\n- x", null)[0]));
        Assert.Empty(Single("```\n```").Spans);
    }

    [Fact]
    public void Quotes_JoinTheirLines()
    {
        var block = Single("> first **line**\n>second");

        Assert.Equal(MdBlockKind.Quote, block.Kind);
        Assert.Equal("first line\nsecond", Shown(block));
    }

    [Fact]
    public void BlankLines_SeparateParagraphs()
    {
        var blocks = MarkdownLogic.Parse("one\n\n\ntwo\r\nstill two\n\n## head", null);

        Assert.Equal([("one", false), ("two\nstill two", true), ("head", true)], blocks.Select(block => (Shown(block), block.Spaced)));
    }

    [Fact]
    public void Table_IsMonospaceWithColumnsPadded()
    {
        var block = Single("| name | count |\n|---|:---:|\n| **a** | 12 |\n| longer name | 3 | extra |\n| x \\| y |", highlight: "count");

        Assert.Equal(MdBlockKind.Table, block.Kind);
        Assert.Equal(
            "name        │ count │ \n" +
            "────────────┼───────┼──────\n" +
            "a           │ 12    │ \n" +
            "longer name │ 3     │ extra\n" +
            "x | y       │       │ ",
            Shown(block));
        Assert.All(block.Spans, span => Assert.True(span.Style.HasFlag(MdStyle.Mono)));
        Assert.Equal(MdStyle.Mono | MdStyle.Bold, SpanOf(block, "name").Style);
        Assert.Equal(MdStyle.Mono | MdStyle.Bold, SpanOf(block, "a").Style);
        Assert.Equal(SegmentKind.Hit, SpanOf(block, "count").Kind);
    }

    [Fact]
    public void PipesWithoutASeparator_AreNotATable()
    {
        Assert.Equal(MdBlockKind.Paragraph, Single("a | b\nc | d").Kind);
    }

    [Fact]
    public void Links_ShowTextAndTarget_AndOnlyHttpsIsClickable()
    {
        var block = Single("see [the **docs**](https://example.org/a_b) or [x](http://example.org) or [y](javascript:alert(1)) or [https://e.org](https://e.org)");

        Assert.Equal("see the docs (https://example.org/a_b) or x (http://example.org) or y (javascript:alert(1)) or https://e.org", Shown(block));
        Assert.Equal(new MdSpan("docs", MdStyle.Bold, SegmentKind.Plain, "https://example.org/a_b"), SpanOf(block, "docs"));
        Assert.Equal("https://example.org/a_b", SpanOf(block, "https://example.org/a_b").Link);
        Assert.All(block.Spans.Where(span => span.Text.Contains("http:") || span.Text.Contains("javascript") || span.Text.EndsWith(" x")), span => Assert.Null(span.Link));
        Assert.Equal("https://e.org", SpanOf(block, "https://e.org").Link);
    }

    [Theory]
    [InlineData("https://example.org/x", true)]
    [InlineData("HTTPS://example.org", true)]
    [InlineData("http://example.org", false)]
    [InlineData("javascript:alert(1)", false)]
    [InlineData("file:///C:/x", false)]
    [InlineData("example.org", false)]
    [InlineData("https://exa mple.org", false)]
    [InlineData(null, false)]
    public void IsClickable_OnlyHttps(string? url, bool clickable) => Assert.Equal(clickable, MarkdownLogic.IsClickable(url));

    [Fact]
    public void HtmlAndImages_ShowAsWritten()
    {
        const string text = "<b>hi</b> <script>alert(1)</script> ![logo](https://example.org/x.png) <https://e.org>";

        var block = Single(text);

        Assert.Equal(text, Shown(block));
        Assert.All(block.Spans, span => Assert.Null(span.Link));
    }

    [Fact]
    public void PastTheSizeCap_TheWholeBodyIsPlainText()
    {
        var text = "**bold** @agent-one " + new string('x', MarkdownLogic.MaxLength);

        var block = Single(text);

        Assert.Equal(MdBlockKind.Paragraph, block.Kind);
        Assert.Equal(text, Shown(block));
        Assert.All(block.Spans, span => Assert.Equal(MdStyle.None, span.Style));
        Assert.Equal(SegmentKind.Mention, SpanOf(block, "@agent-one").Kind);
    }

    [Fact]
    public void DeepNesting_StopsParsingButKeepsEveryCharacter()
    {
        var text = string.Concat(Enumerable.Repeat("*a _b ", 10)) + string.Concat(Enumerable.Repeat("b_ a*", 10));

        Assert.Equal(text.Replace("*", "").Replace("_", "").Length, Shown(Single(text)).Replace("*", "").Replace("_", "").Length);
    }

    [Fact]
    public void Plain_IsTheTextAsWrittenWithMentionsMarked()
    {
        var block = Assert.Single(MarkdownLogic.Plain("**x** @agent-one", null));

        Assert.Equal([new MdSpan("**x** "), new MdSpan("@agent-one", Kind: SegmentKind.Mention)], block.Spans);
    }
}
