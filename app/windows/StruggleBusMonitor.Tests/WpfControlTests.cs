using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;

namespace StruggleBusMonitor.Tests;

public sealed class RichTextTests
{
    [Fact]
    public void Text_BecomesRunsWithMentionsEmphasised() => Sta.Run(() =>
    {
        var block = new TextBlock();

        RichText.SetText(block, "ask @agent-one now");

        var runs = block.Inlines.Cast<Run>().ToList();
        Assert.Equal(["ask ", "@agent-one", " now"], runs.Select(run => run.Text));
        Assert.Equal("ask @agent-one now", RichText.GetText(block));
        Assert.Equal(FontWeights.SemiBold, runs[1].FontWeight);
        Assert.NotEqual(FontWeights.SemiBold, runs[0].FontWeight);
        Assert.NotEqual(DependencyProperty.UnsetValue, runs[1].ReadLocalValue(TextElement.ForegroundProperty));
        Assert.Equal(DependencyProperty.UnsetValue, runs[0].ReadLocalValue(TextElement.ForegroundProperty));
        Assert.Equal(DependencyProperty.UnsetValue, runs[1].ReadLocalValue(TextElement.BackgroundProperty));
    });

    [Fact]
    public void Highlight_MarksSearchHitsWithTheThemeAccent() => Sta.Run(() =>
    {
        var accent = new SolidColorBrush(Colors.Orange);
        var onAccent = new SolidColorBrush(Colors.Black);
        var block = new TextBlock();
        block.Resources["Accent"] = accent;
        block.Resources["OnAccent"] = onAccent;

        RichText.SetText(block, "the disk is full, Disk again");
        RichText.SetHighlight(block, "disk");

        var runs = block.Inlines.Cast<Run>().ToList();
        Assert.Equal(["the ", "disk", " is full, ", "Disk", " again"], runs.Select(run => run.Text));
        Assert.Equal("disk", RichText.GetHighlight(block));
        Assert.Same(accent, runs[1].Background);
        Assert.Same(onAccent, runs[1].Foreground);
        Assert.Same(accent, runs[3].Background);
        Assert.Null(runs[0].Background);
    });

    [Fact]
    public void ChangingTheTextReplacesTheOldRuns() => Sta.Run(() =>
    {
        var block = new TextBlock();
        RichText.SetText(block, "first @agent-one");

        RichText.SetText(block, "second");
        Assert.Equal("second", Assert.Single(block.Inlines.Cast<Run>()).Text);

        RichText.SetText(block, string.Empty);
        Assert.Empty(block.Inlines);
    });

    [Fact]
    public void OtherElementsAreLeftAlone() => Sta.Run(() =>
    {
        var border = new Border();

        RichText.SetText(border, "text");
        RichText.SetHighlight(border, "t");

        Assert.Equal("text", RichText.GetText(border));
        Assert.Null(border.Child);
    });

    private static List<Inline> Flat(TextBlock block) =>
        block.Inlines.SelectMany(inline => inline is Hyperlink link ? [link, .. link.Inlines] : new[] { inline }).ToList();

    [Fact]
    public void Markdown_RendersHeadingsListsCodeQuotesAndTablesWithoutChangingTheText() => Sta.Run(() =>
    {
        const string text = "## Title\n\n- **one** `code`\n  - two\n1. three\n> said\n> again\n```\nx *y*\n```\n| a | b |\n|---|---|\n| 1 | 2 |";
        var block = new TextBlock { FontSize = 14 };

        RichText.SetText(block, text);

        var inlines = Flat(block);
        var runs = inlines.OfType<Run>().ToList();
        Assert.Equal(text, RichText.GetText(block));
        Assert.Equal(
            "Title||  • one code|      ◦ two|  1. three|▍ said|▍ again|x *y*|a │ b|──┼──|1 │ 2",
            string.Concat(inlines.Select(inline => inline is LineBreak ? "|" : ((Run)inline).Text)));
        var title = runs.Single(run => run.Text == "Title");
        Assert.Equal(FontWeights.SemiBold, title.FontWeight);
        Assert.True(title.FontSize > 14 && title.FontSize < 20);
        Assert.Equal(FontWeights.Bold, runs.Single(run => run.Text == "one").FontWeight);
        var code = runs.Single(run => run.Text == "code");
        Assert.NotEqual(DependencyProperty.UnsetValue, code.ReadLocalValue(TextElement.FontFamilyProperty));
        Assert.NotEqual(DependencyProperty.UnsetValue, code.ReadLocalValue(TextElement.BackgroundProperty));
        Assert.NotEqual(DependencyProperty.UnsetValue, runs.Single(run => run.Text == "said").ReadLocalValue(TextElement.ForegroundProperty));
        Assert.Equal(FontStyles.Italic, Assert.Single(Flat(SetAndGet("*it*")).OfType<Run>()).FontStyle);
    });

    private static TextBlock SetAndGet(string text)
    {
        var block = new TextBlock();
        RichText.SetText(block, text);
        return block;
    }

    [Fact]
    public void Links_OnlyHttpsIsAHyperlinkAndAClickAsksTheWindow() => Sta.Run(() =>
    {
        var block = SetAndGet("[docs](https://example.org/d) and [old](http://example.org)");
        var clicked = new List<string>();
        block.AddHandler(RichText.LinkClickedEvent, new EventHandler<LinkClickedEventArgs>((_, e) => clicked.Add(e.Url)));

        var links = block.Inlines.OfType<Hyperlink>().ToList();
        Assert.Equal(["docs", "https://example.org/d"], links.Select(link => ((Run)link.Inlines.FirstInline).Text));
        Assert.Equal("docs (https://example.org/d) and old (http://example.org)", string.Concat(Flat(block).OfType<Run>().Select(run => run.Text)));
        links[0].RaiseEvent(new RoutedEventArgs(Hyperlink.ClickEvent));

        Assert.Equal(["https://example.org/d"], clicked);
    });
}

public sealed class SelectableTextBlockTests
{
    private static readonly PropertyInfo? Container =
        typeof(TextBlock).GetProperty("TextContainer", BindingFlags.Instance | BindingFlags.NonPublic);

    /// <summary>Has the handler-registration method WPF's editor has, so the call can be observed.</summary>
    private static class FakeEditor
    {
        public static Type? RegisteredFor { get; private set; }

        private static void RegisterCommandHandlers(Type controlType, bool acceptsRichContent, bool readOnly, bool registerEventListeners) =>
            RegisteredFor = (acceptsRichContent, readOnly, registerEventListeners) == (true, true, true) ? controlType : null;
    }

    private static class BrokenEditor
    {
        private static void RegisterCommandHandlers(Type controlType, bool acceptsRichContent, bool readOnly, bool registerEventListeners) =>
            throw new InvalidOperationException("The editor internals changed.");
    }

    [Fact]
    public void OnThisRuntimeTheTextIsSelectable() => Sta.Run(() =>
    {
        Assert.True(SelectableTextBlock.IsSupported);

        var block = new SelectableTextBlock { Text = "copy me" };

        Assert.True(block.HasEditor);
        Assert.True(block.Focusable);
        Assert.Null(block.FocusVisualStyle);
        Assert.Same(Cursors.IBeam, block.Cursor);
        Assert.Equal("copy me", block.Text);
    });

    [Fact]
    public void WithoutTheEditorItIsAnOrdinaryTextBlock() => Sta.Run(() =>
    {
        var block = new SelectableTextBlock(null, Container) { Text = "still readable" };

        Assert.False(block.HasEditor);
        Assert.False(block.Focusable);
        Assert.Null(block.Cursor);
        Assert.Equal("still readable", block.Text);
    });

    [Fact]
    public void AnEditorThatCannotBeAttachedLeavesPlainText() => Sta.Run(() =>
    {
        var wrongType = new SelectableTextBlock(typeof(Uri), Container) { Text = "still readable" };
        var noContainer = new SelectableTextBlock(typeof(Uri), null);

        Assert.False(wrongType.HasEditor);
        Assert.False(wrongType.Focusable);
        Assert.Equal("still readable", wrongType.Text);
        Assert.False(noContainer.HasEditor);
    });

    [Fact]
    public void Register_HandsTheControlTypeToTheEditor()
    {
        Assert.True(SelectableTextBlock.Register(typeof(FakeEditor), Container));
        Assert.Equal(typeof(SelectableTextBlock), FakeEditor.RegisteredFor);
    }

    [Fact]
    public void Register_ReportsMissingOrBrokenInternalsInsteadOfFailing()
    {
        Assert.NotNull(Container);
        Assert.False(SelectableTextBlock.Register(null, Container));
        Assert.False(SelectableTextBlock.Register(typeof(FakeEditor), null));
        Assert.False(SelectableTextBlock.Register(typeof(Uri), Container));
        Assert.False(SelectableTextBlock.Register(typeof(BrokenEditor), Container));
    }
}

public sealed class ThemeApplyTests
{
    [Fact]
    public void Apply_PutsAFrozenBrushForEveryDerivedColourIntoTheResources()
    {
        var palette = Themes.Find("gruvbox", light: false);
        var resources = new ResourceDictionary { ["Bg"] = Brushes.Magenta };

        Themes.Apply(resources, palette);

        foreach (var (key, color) in Themes.Derive(palette))
        {
            var brush = Assert.IsType<SolidColorBrush>(resources[key]);
            Assert.Equal(color, brush.Color);
            Assert.True(brush.IsFrozen);
        }
        var scrim = Assert.IsType<SolidColorBrush>(resources["Scrim"]);
        Assert.Equal(Themes.Parse(palette.Background), scrim.Color);
        Assert.Equal(0.72, scrim.Opacity);
        Assert.True(scrim.IsFrozen);
    }

    [Fact]
    public void Derive_FallsBackToTheForegroundWhenNoBlendIsReadable()
    {
        var murky = new ThemePalette("murky", "Murky", false, "#808080", "#8a8a8a", "#858585", "#808080", "#808080", "#808080");

        var colors = Themes.Derive(murky);

        Assert.Equal(Themes.Parse("#8a8a8a"), colors["Muted"]);
        Assert.Equal(Themes.Parse("#8a8a8a"), colors["AccentText"]);
        Assert.Contains(colors["OnAccent"], new[] { Colors.Black, Colors.White });
    }
}

/// <summary>A link clicked in a message, in the real window.</summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class MessageLinkWindowTests(StaWindowAdminFixture sta)
{
    private static void Click(StaWindowAdminScene scene, string url) =>
        scene.Window.RaiseEvent(new LinkClickedEventArgs(RichText.LinkClickedEvent, url));

    [Fact]
    public void ALinkOpensOnlyAfterTheFullAddressIsConfirmed() => sta.Run(() =>
    {
        using var scene = new StaWindowAdminScene().Open();
        scene.Platform.ConfirmAnswers.Enqueue(false);

        Click(scene, "https://example.org/a?b=c");
        Assert.Empty(scene.Platform.OpenedLinks);
        Click(scene, "https://example.org/a?b=c");

        Assert.Equal(["https://example.org/a?b=c"], scene.Platform.OpenedLinks);
        Assert.All(scene.Platform.MessageBoxes, box => Assert.Contains("https://example.org/a?b=c", box.Message));
        Assert.Equal(2, scene.Platform.MessageBoxes.Count);
    });

    [Fact]
    public void AnAddressThatIsNotHttpsIsNeverAskedAboutOrOpened() => sta.Run(() =>
    {
        using var scene = new StaWindowAdminScene().Open();

        Click(scene, "http://example.org");
        Click(scene, "javascript:alert(1)");

        Assert.Empty(scene.Platform.MessageBoxes);
        Assert.Empty(scene.Platform.OpenedLinks);
    });

    [Fact]
    public void WhenNoBrowserOpensTheAddressIsShownInstead() => sta.Run(() =>
    {
        using var scene = new StaWindowAdminScene().Open();
        scene.Platform.BrowserFails = true;

        Click(scene, "https://example.org");

        Assert.Equal("Windows could not open a browser. The address is https://example.org", scene.Notice);
    });
}
