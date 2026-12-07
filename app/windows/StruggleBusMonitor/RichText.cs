using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;

namespace StruggleBusMonitor;

/// <summary>A click on a message's https link. The window asks before it opens anything.</summary>
public sealed class LinkClickedEventArgs(RoutedEvent routedEvent, string url) : RoutedEventArgs(routedEvent)
{
    public string Url { get; } = url;
}

/// <summary>
/// Renders message text into a TextBlock: the Markdown subset in <see cref="MarkdownLogic"/>, with
/// @mentions and search hits marked. Colours and fonts are resource references, so they follow a
/// theme change without rebuilding the text. The text itself is never changed, so copying a message
/// still copies what was written.
/// </summary>
public static class RichText
{
    private static readonly double[] HeadingScale = [1.35, 1.2, 1.08];

    public static readonly DependencyProperty TextProperty = DependencyProperty.RegisterAttached(
        "Text", typeof(string), typeof(RichText), new PropertyMetadata(string.Empty, OnChanged));

    public static readonly DependencyProperty HighlightProperty = DependencyProperty.RegisterAttached(
        "Highlight", typeof(string), typeof(RichText), new PropertyMetadata(string.Empty, OnChanged));

    /// <summary>Raised, bubbling, when an https link in a message is clicked.</summary>
    public static readonly RoutedEvent LinkClickedEvent = EventManager.RegisterRoutedEvent(
        "LinkClicked", RoutingStrategy.Bubble, typeof(EventHandler<LinkClickedEventArgs>), typeof(RichText));

    public static string GetText(DependencyObject element) => (string)element.GetValue(TextProperty);
    public static void SetText(DependencyObject element, string value) => element.SetValue(TextProperty, value);
    public static string GetHighlight(DependencyObject element) => (string)element.GetValue(HighlightProperty);
    public static void SetHighlight(DependencyObject element, string value) => element.SetValue(HighlightProperty, value);

    private static void OnChanged(DependencyObject element, DependencyPropertyChangedEventArgs e)
    {
        if (element is not TextBlock block) return;
        block.Inlines.Clear();
        block.Inlines.AddRange(Render(MarkdownLogic.Parse(GetText(block), GetHighlight(block)), block.FontSize));
    }

    internal static List<Inline> Render(IReadOnlyList<MdBlock> blocks, double fontSize)
    {
        var inlines = new List<Inline>();
        for (var index = 0; index < blocks.Count; index++)
        {
            if (index > 0) inlines.Add(new LineBreak());
            if (blocks[index].Spaced) inlines.Add(new LineBreak());
            AddBlock(inlines, blocks[index], fontSize);
        }
        return inlines;
    }

    private static void AddBlock(List<Inline> inlines, MdBlock block, double fontSize)
    {
        var prefix = Prefix(block);
        if (prefix is not null) inlines.Add(prefix());
        foreach (var span in block.Spans)
            AddSpan(inlines, span, block, fontSize, prefix);
    }

    /// <summary>What starts each line of the block: a bullet, a number or a quote bar.</summary>
    private static Func<Inline>? Prefix(MdBlock block) => block.Kind switch
    {
        MdBlockKind.Bullet or MdBlockKind.Numbered => () => new Run(new string(' ', 2 + block.Level * 4) + block.Marker + " "),
        MdBlockKind.Quote => () => Muted(new Run("▍ ")),
        _ => null
    };

    private static void AddSpan(List<Inline> inlines, MdSpan span, MdBlock block, double fontSize, Func<Inline>? prefix)
    {
        var lines = span.Text.Split('\n');
        for (var line = 0; line < lines.Length; line++)
        {
            if (line > 0)
            {
                inlines.Add(new LineBreak());
                if (block.Kind == MdBlockKind.Quote) inlines.Add(prefix!());
            }
            if (lines[line].Length > 0) inlines.Add(Wrap(Style(new Run(lines[line]), span, block, fontSize), span.Link));
        }
    }

    private static Inline Wrap(Run run, string? link)
    {
        if (!MarkdownLogic.IsClickable(link)) return run;
        var hyperlink = new Hyperlink(run) { ToolTip = link };
        hyperlink.SetResourceReference(TextElement.ForegroundProperty, "AccentText");
        hyperlink.Click += (_, _) => hyperlink.RaiseEvent(new LinkClickedEventArgs(LinkClickedEvent, link!));
        return hyperlink;
    }

    private static Run Style(Run run, MdSpan span, MdBlock block, double fontSize)
    {
        if (block.Kind == MdBlockKind.Heading) Heading(run, block.Level, fontSize);
        if (block.Kind == MdBlockKind.Quote) Muted(run);
        ApplyStyle(run, span.Style);
        if (span.Kind == SegmentKind.Mention) MarkMention(run);
        if (span.Kind == SegmentKind.Hit) MarkHit(run);
        return run;
    }

    private static void ApplyStyle(Run run, MdStyle style)
    {
        if (style.HasFlag(MdStyle.Bold)) run.FontWeight = FontWeights.Bold;
        if (style.HasFlag(MdStyle.Italic)) run.FontStyle = FontStyles.Italic;
        if ((style & (MdStyle.Mono | MdStyle.Code)) != 0) run.SetResourceReference(TextElement.FontFamilyProperty, "Mono");
        if (style.HasFlag(MdStyle.Code)) run.SetResourceReference(TextElement.BackgroundProperty, "S2");
    }

    private static void Heading(Run run, int level, double fontSize)
    {
        run.FontWeight = FontWeights.SemiBold;
        run.FontSize = fontSize * HeadingScale[Math.Clamp(level, 1, HeadingScale.Length) - 1];
    }

    private static Run Muted(Run run)
    {
        run.SetResourceReference(TextElement.ForegroundProperty, "Muted");
        return run;
    }

    private static void MarkMention(Run run)
    {
        run.FontWeight = FontWeights.SemiBold;
        run.SetResourceReference(TextElement.ForegroundProperty, "AccentText");
    }

    private static void MarkHit(Run run)
    {
        run.SetResourceReference(TextElement.BackgroundProperty, "Accent");
        run.SetResourceReference(TextElement.ForegroundProperty, "OnAccent");
    }
}
