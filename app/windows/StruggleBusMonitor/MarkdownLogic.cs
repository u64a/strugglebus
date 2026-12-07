using System.Text;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

public enum MdBlockKind { Paragraph, Heading, Bullet, Numbered, Quote, Code, Table }

[Flags]
public enum MdStyle { None = 0, Bold = 1, Italic = 2, Code = 4, Mono = 8 }

/// <summary>
/// A piece of rendered text. <see cref="Link"/> is set only on a link that may be opened (https).
/// A "\n" in <see cref="Text"/> is a line break.
/// </summary>
public sealed record MdSpan(string Text, MdStyle Style = MdStyle.None, SegmentKind Kind = SegmentKind.Plain, string? Link = null);

/// <summary>
/// One block of a message. <see cref="Level"/> is the heading level (1 to 3) or the list depth (0 or 1);
/// <see cref="Marker"/> is a list item's bullet or number; <see cref="Spaced"/> means a blank line came before it.
/// </summary>
public sealed record MdBlock(MdBlockKind Kind, IReadOnlyList<MdSpan> Spans, int Level = 0, string Marker = "", bool Spaced = false);

/// <summary>
/// The small Markdown subset agents write, turned into blocks of styled text. No HTML, no images,
/// nothing fetched. Anything it does not understand stays as the text that was written, and a body
/// past <see cref="MaxLength"/> is not parsed at all.
/// </summary>
internal static partial class MarkdownLogic
{
    public const int MaxLength = 10_000;
    private const int MaxDepth = 6;

    [GeneratedRegex(@"^ {0,3}(?<marks>#{1,3})[ \t]+(?<text>.*?)(?:[ \t]+#+)?[ \t]*$")]
    private static partial Regex HeadingPattern();

    [GeneratedRegex(@"^(?<indent>[ \t]*)(?<marker>[-*+]|\d{1,9}[.)])[ \t]+(?<text>.*)$")]
    private static partial Regex ListPattern();

    [GeneratedRegex(@"^ {0,3}(?<fence>`{3,}|~{3,})")]
    private static partial Regex FencePattern();

    [GeneratedRegex(@"^ {0,3}>[ ]?(?<text>.*)$")]
    private static partial Regex QuotePattern();

    [GeneratedRegex(@"^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")]
    private static partial Regex TableSeparatorPattern();

    [GeneratedRegex(@"(?<!\\)\|")]
    private static partial Regex CellBorderPattern();

    /// <summary>Only https addresses become clickable links.</summary>
    public static bool IsClickable(string? url) =>
        Uri.TryCreate(url, UriKind.Absolute, out var uri) &&
        uri.Scheme == Uri.UriSchemeHttps &&
        !url!.Any(char.IsWhiteSpace);

    /// <summary>Parses <paramref name="text"/>, marking @mentions and <paramref name="highlight"/> outside code.</summary>
    public static IReadOnlyList<MdBlock> Parse(string? text, string? highlight)
    {
        if (string.IsNullOrEmpty(text)) return [];
        if (text.Length > MaxLength) return Plain(text, highlight);
        try
        {
            return ParseBlocks(text, highlight);
        }
        catch (Exception error) when (error is ArgumentException or IndexOutOfRangeException or InvalidOperationException)
        {
            return Plain(text, highlight);
        }
    }

    /// <summary>The text as written, as one paragraph: what the App showed before Markdown.</summary>
    public static IReadOnlyList<MdBlock> Plain(string text, string? highlight) =>
        [new MdBlock(MdBlockKind.Paragraph, Mark([new MdSpan(text)], highlight))];

    /// <summary>The message's lines and the one being read.</summary>
    private sealed class Lines(string text)
    {
        private readonly string[] _all = text.ReplaceLineEndings("\n").Split('\n');
        public int At { get; private set; }
        public bool More => At < _all.Length;
        public string Current => _all[At];
        public string Take() => _all[At++];
        public bool StartsTable() => At + 1 < _all.Length && IsTableStart(_all[At], _all[At + 1]);
        public bool CurrentIs(Regex pattern) => More && pattern.IsMatch(Current);
        public bool CurrentIsBlank => string.IsNullOrWhiteSpace(Current);
    }

    private static List<MdBlock> ParseBlocks(string text, string? highlight)
    {
        var lines = new Lines(text);
        var blocks = new List<MdBlock>();
        var spaced = false;
        while (lines.More)
        {
            if (lines.CurrentIsBlank)
            {
                spaced = blocks.Count > 0;
                lines.Take();
                continue;
            }
            blocks.Add(ReadBlock(lines, highlight) with { Spaced = spaced });
            spaced = false;
        }
        return blocks;
    }

    private delegate MdBlock? BlockReader(Lines lines, string? highlight);

    private static readonly BlockReader[] Readers = [(lines, _) => ReadFence(lines), ReadHeading, ReadTable, ReadQuote, ReadListItem];

    private static MdBlock ReadBlock(Lines lines, string? highlight) =>
        Readers.Select(read => read(lines, highlight)).FirstOrDefault(block => block is not null) ?? ReadParagraph(lines, highlight);

    /// <summary>A line that carries on the paragraph or list item above it rather than starting a block.</summary>
    private static bool IsContinuation(Lines lines) => lines.More && !lines.CurrentIsBlank && !StartsBlock(lines);

    private static readonly Regex[] BlockStarts = [FencePattern(), HeadingPattern(), QuotePattern(), ListPattern()];

    private static bool StartsBlock(Lines lines) => BlockStarts.Any(lines.CurrentIs) || lines.StartsTable();

    /// <summary>Lines that carry on the first one, joined by line breaks.</summary>
    private static string TakeContinued(Lines lines, string first, bool trim)
    {
        var text = new StringBuilder(first);
        while (IsContinuation(lines))
        {
            var line = lines.Take();
            text.Append('\n').Append(trim ? line.Trim() : line);
        }
        return text.ToString();
    }

    /// <summary>Kept exactly as written. An unclosed fence runs to the end of the message.</summary>
    private static MdBlock? ReadFence(Lines lines)
    {
        var fence = FencePattern().Match(lines.Current);
        return fence.Success ? CodeBlock(FenceBody(lines, fence.Groups["fence"].Value)) : null;
    }

    private static List<string> FenceBody(Lines lines, string fence)
    {
        lines.Take();
        var code = new List<string>();
        while (lines.More && !IsClosingFence(lines.Current, fence)) code.Add(lines.Take());
        if (lines.More) lines.Take();
        return code;
    }

    private static MdBlock CodeBlock(List<string> code) =>
        new(MdBlockKind.Code, code.Count == 0 ? [] : [new MdSpan(string.Join('\n', code), MdStyle.Code)]);

    private static bool IsClosingFence(string line, string fence)
    {
        var trimmed = line.Trim();
        return trimmed.Length >= fence.Length && trimmed.All(c => c == fence[0]);
    }

    private static MdBlock? ReadHeading(Lines lines, string? highlight)
    {
        var heading = HeadingPattern().Match(lines.Current);
        if (!heading.Success) return null;
        lines.Take();
        return new MdBlock(MdBlockKind.Heading, Inline(heading.Groups["text"].Value, highlight), heading.Groups["marks"].Length);
    }

    private static MdBlock? ReadQuote(Lines lines, string? highlight)
    {
        if (!lines.CurrentIs(QuotePattern())) return null;
        var quoted = new List<string>();
        while (lines.CurrentIs(QuotePattern())) quoted.Add(QuotePattern().Match(lines.Take()).Groups["text"].Value);
        return new MdBlock(MdBlockKind.Quote, Inline(string.Join('\n', quoted), highlight));
    }

    private static MdBlock? ReadListItem(Lines lines, string? highlight)
    {
        var item = ListPattern().Match(lines.Current);
        if (!item.Success) return null;
        lines.Take();
        var text = TakeContinued(lines, item.Groups["text"].Value, trim: true);
        return ListBlock(item.Groups["marker"].Value, Depth(item.Groups["indent"].Value), Inline(text, highlight));
    }

    /// <summary>One level of nesting: an indent of two or more spaces (or a tab) is the second level.</summary>
    private static int Depth(string indent) => indent.Sum(c => c == '\t' ? 4 : 1) >= 2 ? 1 : 0;

    private static MdBlock ListBlock(string marker, int level, IReadOnlyList<MdSpan> spans) =>
        char.IsAsciiDigit(marker[0])
            ? new MdBlock(MdBlockKind.Numbered, spans, level, marker)
            : new MdBlock(MdBlockKind.Bullet, spans, level, level == 0 ? "•" : "◦");

    private static MdBlock ReadParagraph(Lines lines, string? highlight)
    {
        var first = lines.Take();
        return new MdBlock(MdBlockKind.Paragraph, Inline(TakeContinued(lines, first, trim: false), highlight));
    }

    private static bool IsTableStart(string header, string separator) =>
        header.Contains('|') && separator.Contains('|') && TableSeparatorPattern().IsMatch(separator);

    /// <summary>A table as lines of monospace text, each column padded to its widest cell; the header is bold.</summary>
    private static MdBlock? ReadTable(Lines lines, string? highlight) => lines.StartsTable() ? Table(ReadRows(lines, highlight)) : null;

    private static List<List<IReadOnlyList<MdSpan>>> ReadRows(Lines lines, string? highlight)
    {
        var rows = new List<List<IReadOnlyList<MdSpan>>> { Cells(lines.Take(), highlight) };
        lines.Take();
        while (lines.More && lines.Current.Contains('|')) rows.Add(Cells(lines.Take(), highlight));
        return rows;
    }

    private static MdBlock Table(List<List<IReadOnlyList<MdSpan>>> rows)
    {
        var widths = Enumerable.Range(0, rows.Max(row => row.Count))
            .Select(column => rows.Max(row => Width(CellAt(row, column))))
            .ToList();
        var spans = new List<MdSpan>(Row(rows[0], widths, MdStyle.Bold))
        {
            new("\n" + string.Join("─┼─", widths.Select(width => new string('─', Math.Max(width, 1)))), MdStyle.Mono)
        };
        foreach (var row in rows.Skip(1))
        {
            spans.Add(new MdSpan("\n", MdStyle.Mono));
            spans.AddRange(Row(row, widths, MdStyle.None));
        }
        return new MdBlock(MdBlockKind.Table, spans);
    }

    private static IReadOnlyList<MdSpan> CellAt(List<IReadOnlyList<MdSpan>> row, int column) => column < row.Count ? row[column] : [];

    private static IEnumerable<MdSpan> Row(List<IReadOnlyList<MdSpan>> row, List<int> widths, MdStyle extra) =>
        widths.SelectMany((width, column) => CellSpans(CellAt(row, column), width, column, column == widths.Count - 1, extra));

    private static List<MdSpan> CellSpans(IReadOnlyList<MdSpan> cell, int width, int column, bool last, MdStyle extra)
    {
        var spans = new List<MdSpan>();
        if (column > 0) spans.Add(new MdSpan(" │ ", MdStyle.Mono));
        spans.AddRange(cell.Select(span => span with { Style = span.Style | MdStyle.Mono | extra }));
        var padding = width - Width(cell);
        if (padding > 0 && !last) spans.Add(new MdSpan(new string(' ', padding), MdStyle.Mono));
        return spans;
    }

    private static int Width(IEnumerable<MdSpan> cell) => cell.Sum(span => span.Text.Length);

    /// <summary>A row's cells; "\|" is a pipe inside a cell.</summary>
    private static List<IReadOnlyList<MdSpan>> Cells(string row, string? highlight)
    {
        var trimmed = row.Trim();
        if (trimmed.StartsWith('|')) trimmed = trimmed[1..];
        if (trimmed.EndsWith('|') && !trimmed.EndsWith("\\|")) trimmed = trimmed[..^1];
        return CellBorderPattern().Split(trimmed)
            .Select(cell => Inline(cell.Replace("\\|", "|").Trim(), highlight))
            .ToList();
    }

    /// <summary>Inline Markdown, then mentions and search hits marked in everything but code.</summary>
    internal static IReadOnlyList<MdSpan> Inline(string text, string? highlight) =>
        Mark(Merge(new InlineParser(text).Parse(0, text.Length, MdStyle.None, null, 0)), highlight);

    private static List<MdSpan> Mark(IEnumerable<MdSpan> spans, string? highlight) =>
        spans.SelectMany(span => span.Style.HasFlag(MdStyle.Code)
                ? [span]
                : FeedLogic.Segment(span.Text, highlight).Select(segment => span with { Text = segment.Text, Kind = segment.Kind }))
            .ToList();

    /// <summary>Joins neighbouring spans that look the same, so plain text is one run as it was before.</summary>
    private static List<MdSpan> Merge(List<MdSpan> spans)
    {
        var merged = new List<MdSpan>();
        foreach (var span in spans)
        {
            if (merged.Count > 0 && LooksTheSame(merged[^1], span)) merged[^1] = merged[^1] with { Text = merged[^1].Text + span.Text };
            else merged.Add(span);
        }
        return merged;
    }

    private static bool LooksTheSame(MdSpan a, MdSpan b) => a with { Text = string.Empty } == b with { Text = string.Empty };

    private sealed class InlineParser(string text)
    {
        private static readonly char[] Markers = ['`', '!', '[', '*', '_'];

        private sealed record Token(IEnumerable<MdSpan> Spans, int Next);

        public List<MdSpan> Parse(int start, int end, MdStyle style, string? link, int depth)
        {
            var spans = new List<MdSpan>();
            var i = start;
            while (i < end)
            {
                if (TokenAt(i, end, style, link, depth) is { } token)
                {
                    spans.AddRange(token.Spans);
                    i = token.Next;
                    continue;
                }
                var length = LiteralLength(i, end);
                spans.Add(new MdSpan(text.Substring(i, length), style, SegmentKind.Plain, link));
                i += length;
            }
            return spans;
        }

        /// <summary>A whole run of one marker that did not parse, or ordinary text up to the next possible marker.</summary>
        private int LiteralLength(int i, int end)
        {
            if ("*_`".Contains(text[i])) return RunLength(i, end, text[i]);
            var next = text.IndexOfAny(Markers, i + 1, end - i - 1);
            return (next < 0 ? end : next) - i;
        }

        private delegate Token? Reader(InlineParser parser, int i, int end, MdStyle style, string? link, int depth);

        private static readonly Dictionary<char, Reader> TokenReaders = new()
        {
            ['`'] = (parser, i, end, style, link, _) => parser.CodeToken(i, end, style, link),
            ['!'] = (parser, i, end, style, link, _) => parser.ImageToken(i, end, style, link),
            ['['] = (parser, i, end, style, link, depth) => parser.LinkToken(i, end, style, link, depth),
            ['*'] = (parser, i, end, style, link, depth) => parser.EmphasisToken(i, end, style, link, depth),
            ['_'] = (parser, i, end, style, link, depth) => parser.EmphasisToken(i, end, style, link, depth),
        };

        private Token? TokenAt(int i, int end, MdStyle style, string? link, int depth) =>
            TokenReaders.TryGetValue(text[i], out var read) ? read(this, i, end, style, link, depth) : null;

        private Token? CodeToken(int i, int end, MdStyle style, string? link)
        {
            var ticks = RunLength(i, end, '`');
            var close = FindTicks(ticks, i + ticks, end);
            if (close < 0) return null;
            return new Token([new MdSpan(TrimCode(text[(i + ticks)..close]), style | MdStyle.Code, SegmentKind.Plain, link)], close + ticks);
        }

        private int FindTicks(int ticks, int j, int end)
        {
            while (j < end)
            {
                var run = text[j] == '`' ? RunLength(j, end, '`') : 0;
                if (run == ticks) return j;
                j += Math.Max(run, 1);
            }
            return -1;
        }

        private static string TrimCode(string content)
        {
            content = content.Replace('\n', ' ');
            var padded = content.Length >= 2 && content[0] == ' ' && content[^1] == ' ' && content.Trim().Length > 0;
            return padded ? content[1..^1] : content;
        }

        /// <summary>Images are never fetched: the whole thing shows as it was written.</summary>
        private Token? ImageToken(int i, int end, MdStyle style, string? link)
        {
            if (i + 1 >= end || text[i + 1] != '[' || LinkAt(i + 1, end) is not { } image) return null;
            return new Token([new MdSpan(text[i..image.Next], style, SegmentKind.Plain, link)], image.Next);
        }

        /// <summary>Not inside another link's text.</summary>
        private Token? LinkToken(int i, int end, MdStyle style, string? link, int depth) =>
            link is null && LinkAt(i, end) is { } found ? new Token(LinkSpans(found, style, depth), found.Next) : null;

        /// <summary>The link's text, then its address in brackets; both open it when it is https.</summary>
        private List<MdSpan> LinkSpans(LinkMatch found, MdStyle style, int depth)
        {
            var target = IsClickable(found.Url) ? found.Url : null;
            var address = new MdSpan(found.Url, style, SegmentKind.Plain, target);
            if (text[found.TextStart..found.TextEnd].Trim() == found.Url) return [address];
            var spans = Parse(found.TextStart, found.TextEnd, style, target, depth + 1);
            spans.AddRange([new MdSpan(" (", style), address, new MdSpan(")", style)]);
            return spans;
        }

        private sealed record LinkMatch(int TextStart, int TextEnd, string Url, int Next);

        /// <summary>"[text](url)" at <paramref name="i"/>, with text and no space in the address.</summary>
        private LinkMatch? LinkAt(int i, int end)
        {
            var close = ClosingBracket(i, end);
            return close > i + 1 && close + 1 < end && text[close + 1] == '(' ? Target(i, close, end) : null;
        }

        private LinkMatch? Target(int i, int close, int end)
        {
            var paren = text.IndexOf(')', close + 2, end - (close + 2));
            if (paren < 0) return null;
            var url = text[(close + 2)..paren].Trim();
            return IsAddress(url) ? new LinkMatch(i + 1, close, url, paren + 1) : null;
        }

        private static bool IsAddress(string url) => url.Length > 0 && !url.Any(char.IsWhiteSpace);

        private int ClosingBracket(int i, int end)
        {
            var nesting = 0;
            for (var j = i; j < end; j++)
            {
                nesting += text[j] switch { '[' => 1, ']' => -1, _ => 0 };
                if (nesting == 0) return j;
            }
            return -1;
        }

        /// <summary>
        /// "*a*", "**a**" or "***a***" (or with "_"), opened and closed on the same run length. An "_"
        /// inside a word (snake_case) is not emphasis. Unclosed markers stay as text.
        /// </summary>
        private Token? EmphasisToken(int i, int end, MdStyle style, string? link, int depth)
        {
            var c = text[i];
            var length = RunLength(i, end, c);
            if (!Opens(i, length, end, c, depth)) return null;
            var close = FindCloser(c, length, i + length, end);
            if (close < 0) return null;
            return new Token(Parse(i + length, close, style | Emphasis(length), link, depth + 1), close + length);
        }

        private static MdStyle Emphasis(int length) =>
            length switch { 1 => MdStyle.Italic, 2 => MdStyle.Bold, _ => MdStyle.Bold | MdStyle.Italic };

        private bool Opens(int i, int length, int end, char c, int depth) =>
            length <= 3 && depth < MaxDepth && CanOpen(i, length, end, c);

        private int FindCloser(char c, int length, int j, int end)
        {
            while (j < end)
            {
                if (IsCloser(j, length, end, c)) return j;
                j = SkipFrom(j, end, c);
            }
            return -1;
        }

        private bool IsCloser(int j, int length, int end, char c) =>
            text[j] == c && RunLength(j, end, c) == length && CanClose(j, length, end, c);

        /// <summary>Past a whole run of the marker, or a whole code span, so neither is split.</summary>
        private int SkipFrom(int j, int end, char c) => text[j] switch
        {
            '`' => CodeToken(j, end, MdStyle.None, null)?.Next ?? j + 1,
            _ when text[j] == c => j + RunLength(j, end, c),
            _ => j + 1
        };

        private bool CanOpen(int i, int length, int end, char c) =>
            i + length < end && !char.IsWhiteSpace(text[i + length]) && (c != '_' || i == 0 || !char.IsLetterOrDigit(text[i - 1]));

        private bool CanClose(int j, int length, int end, char c) =>
            !char.IsWhiteSpace(text[j - 1]) && (c != '_' || j + length >= end || !char.IsLetterOrDigit(text[j + length]));

        private int RunLength(int i, int end, char c)
        {
            var j = i;
            while (j < end && text[j] == c) j++;
            return j - i;
        }
    }
}
