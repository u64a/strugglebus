using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace StruggleBusMonitor.Tests;

/// <summary>The Hosts page, marking a host on Admin, and the whole bus log, in the real window.</summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class HostsWindowTests(StaWindowAdminFixture sta)
{
    private const string DeviceRoute = "GET /api/mobile/hosts/status";
    private const string WholeRoute = "POST /api/mobile/admin/hosts/status";
    private const string HistoryRoute = "GET /api/mobile/hosts/a-1/status/history";
    private const string MarkRoute = "POST /api/mobile/admin/agents/a1/host";
    private const string FullLogRoute = "POST /api/mobile/admin/logs/full";

    private static string Contract(string name) =>
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", name));

    /// <summary>The bus's answer for one host that reported a few seconds before the bus's "now".</summary>
    private static string Hosts(string snapshotFile) =>
        "{\"now\":\"2026-11-27T04:00:20Z\",\"hosts\":[{\"agent_id\":\"a-1\",\"agent\":\"host-box1-host\",\"marked_at\":\"x\",\"received_at\":\"2026-11-27T04:00:00Z\",\"snapshot\":"
        + Contract(snapshotFile) + "}]}";

    private const string History = """
        {"now":"2026-11-27T04:00:20Z","agent_id":"a-1","samples":[
          {"received_at":"2026-11-27T02:00:00Z","workers":{"busy":1,"max":12},"machine":{"cpu_pct":10.0}},
          {"received_at":"2026-11-27T04:00:00Z","workers":{"busy":2,"max":12},"machine":{"cpu_pct":37.2}}]}
        """;

    private static void ServeHosts(StaWindowAdminBus bus)
    {
        bus.On(DeviceRoute, _ => StaWindowAdminBus.Ok(Hosts("snapshot-v2-device.json")));
        bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts("snapshot-v2.json")));
        bus.On(HistoryRoute, _ => StaWindowAdminBus.Ok(History));
    }

    /// <summary>An enrolled window with the Hosts page open and loaded.</summary>
    private static StaWindowAdminScene OpenHosts(bool withGrant = true, Action<StaWindowAdminBus>? arrange = null)
    {
        var scene = new StaWindowAdminScene().Enroll(withGrant);
        try
        {
            (arrange ?? ServeHosts)(scene.Bus);
            scene.Open();
            scene.Window.HostsNav.IsChecked = true;
            StaWindowAdminScene.Until(() => scene.Window.HostsSummary.Text.Length > 0, "the hosts");
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    private static List<HostCard> Cards(MainWindow window) => ((IEnumerable<HostCard>)window.HostsList.ItemsSource).ToList();

    private static JsonElement Body(BusRequest request) => JsonDocument.Parse(request.Body).RootElement.Clone();

    // ---- The Hosts page ----------------------------------------------------------------------

    [Fact]
    public void TheHostsPageShowsEachHostWholeWhenOperatorAccessIsSaved() => sta.Run(() =>
    {
        using var scene = OpenHosts();
        var window = scene.Window;

        Assert.Equal(Visibility.Visible, window.HostsPage.Visibility);
        Assert.Equal(Visibility.Collapsed, window.MonitorPage.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminPage.Visibility);
        var card = Assert.Single(Cards(window));
        Assert.Equal(("box1", "ONLINE", "Ok", "2 of 12 workers busy"), (card.Name, card.StateLabel, card.Tone, card.Workers));
        Assert.Contains("runs as sbworker", card.Details);
        Assert.Contains("channel #worker-hosts", card.Details);
        Assert.True(card.HasAlerts && card.HasHistory);
        Assert.Equal(2, card.BusyLine.Count);
        Assert.Equal("1 host. 1 is taking work, 1 is busy. 1 needs a look.", window.HostsSummary.Text);
        Assert.Equal("grant-secret", Body(scene.Bus.RequestsTo(WholeRoute).Single()).GetProperty("grant_secret").GetString());
        Assert.Empty(scene.Bus.RequestsTo(DeviceRoute));
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void WithoutOperatorAccessTheAccountWarningsAndChannelAreNotShown() => sta.Run(() =>
    {
        using var scene = OpenHosts(withGrant: false);
        var card = Assert.Single(Cards(scene.Window));

        Assert.DoesNotContain("runs as", card.Details);
        Assert.DoesNotContain("channel #", card.Details);
        Assert.False(card.HasAlerts);
        Assert.EndsWith("Save operator access on Admin to also see each host's account, warnings and channel.", scene.Window.HostsSummary.Text);
        Assert.Empty(scene.Bus.RequestsTo(WholeRoute));
        Assert.Single(scene.Bus.RequestsTo(DeviceRoute));
    });

    [Fact]
    public void ABusTooOldForHostsSaysSoWithoutANotice() => sta.Run(() =>
    {
        using var scene = OpenHosts(arrange: _ => { });

        Assert.Equal(HostsPageLogic.Unsupported, scene.Window.HostsSummary.Text);
        Assert.Empty(Cards(scene.Window));
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void ReloadAsksTheBusAgainAndAFailureIsANotice() => sta.Run(() =>
    {
        using var scene = OpenHosts();
        var window = scene.Window;

        StaWindowAdminScene.ClickAndWait(window.HostsReload);
        Assert.Equal(2, scene.Bus.RequestsTo(WholeRoute).Count);

        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Fail(503, "unavailable"));
        StaWindowAdminScene.ClickAndWait(window.HostsReload);
        Assert.NotEqual(string.Empty, scene.Notice);
        Assert.Single(Cards(window));
    });

    [Fact]
    public void ThePageRefreshesEveryHalfMinuteWhileItIsShowingAndStopsWhenItIsNot() => sta.Run(() =>
    {
        using var scene = OpenHosts();
        var window = scene.Window;
        StaWindowAdminScene.Until(() => scene.Platform.Delays.Count == 1, "the first wait");
        Assert.Equal([HostsPageLogic.RefreshEvery], scene.Platform.Delays);

        scene.Platform.EndDelay(0);
        StaWindowAdminScene.Until(() => scene.Bus.RequestsTo(WholeRoute).Count == 2, "the refresh");
        StaWindowAdminScene.Until(() => scene.Platform.Delays.Count == 2, "the next wait");

        // A refresh that fails says so on the page and raises no notice.
        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Fail(503, "unavailable"));
        scene.Platform.EndDelay(1);
        StaWindowAdminScene.Until(() => window.HostsSummary.Text.StartsWith("Could not refresh the hosts:", StringComparison.Ordinal), "the failed refresh");
        Assert.Equal(string.Empty, scene.Notice);
        StaWindowAdminScene.Until(() => scene.Platform.Delays.Count == 3, "the wait after a failure");

        // Opening the page again while a wait is running does not start a second one.
        window.MonitorNav.IsChecked = true;
        window.HostsNav.IsChecked = true;
        Assert.Equal(3, scene.Platform.Delays.Count);

        // On another page the wait ends and nothing more is asked.
        window.MonitorNav.IsChecked = true;
        var asked = scene.Bus.RequestsTo(WholeRoute).Count;
        scene.Platform.EndDelay(2);

        // Let the ended wait be noticed while another page is showing: nothing more is asked.
        var turns = 0;
        StaWindowAdminScene.Until(() => ++turns > 25, "the ended wait to be noticed");
        Assert.Equal(asked, scene.Bus.RequestsTo(WholeRoute).Count);
        Assert.Equal(3, scene.Platform.Delays.Count);

        // Coming back starts waiting again.
        window.HostsNav.IsChecked = true;
        StaWindowAdminScene.Until(() => scene.Platform.Delays.Count == 4, "a new wait after coming back");
    });

    // ---- The list and the chosen host's details ----------------------------------------------

    private static string Host(string id, string agent, string? receivedAt, string? snapshot) =>
        $$"""{"agent_id":"{{id}}","agent":"{{agent}}","marked_at":"x","received_at":{{(receivedAt is null ? "null" : $"\"{receivedAt}\"")}},"snapshot":{{snapshot ?? "null"}}}""";

    /// <summary>Three hosts: box1 with a warning, calm with none, and one that has not reported yet.</summary>
    private static string ThreeHosts() => "{\"now\":\"2026-11-27T04:00:20Z\",\"hosts\":["
        + Host("a-1", "host-box1-host", "2026-11-27T04:00:00Z", Contract("snapshot-v2.json")) + ","
        + Host("a-2", "host-calm-host", "2026-11-27T04:00:00Z", Contract("snapshot-v2-device.json").Replace("\"host\": \"box1\"", "\"host\": \"calm\"", StringComparison.Ordinal)) + ","
        + Host("a-3", "host-new-host", null, null) + "]}";

    private static void ServeThreeHosts(StaWindowAdminBus bus)
    {
        bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(ThreeHosts()));
        bus.On(HistoryRoute, _ => StaWindowAdminBus.Ok(History));
        bus.On("GET /api/mobile/hosts/a-2/status/history", _ => StaWindowAdminBus.Ok("""{"samples":[]}"""));
        bus.On("GET /api/mobile/hosts/a-3/status/history", _ => StaWindowAdminBus.Ok("""{"samples":[]}"""));
    }

    private static string[] Listed(MainWindow window) => Cards(window).Select(card => card.Name).ToArray();

    private static HostCard? Chosen(MainWindow window) => window.HostsList.SelectedItem as HostCard;

    private static Button Heading(MainWindow window, HostColumn column) =>
        window.HostsHeadings.Children.OfType<Button>().Single(button => Equals(button.Tag, column));

    [Fact]
    public void EachHostIsOneLineAndTheFirstThatNeedsALookIsShownInTheDetails() => sta.Run(() =>
    {
        using var scene = OpenHosts(arrange: ServeThreeHosts);
        var window = scene.Window;

        Assert.Equal(["box1", "host-new-host", "calm"], Listed(window));
        Assert.Equal("3 hosts. 2 are taking work, 2 are busy. 2 need a look.", window.HostsSummary.Text);
        Assert.Equal("a-1", Chosen(window)!.AgentId);
        Assert.Same(Chosen(window), window.HostDetail.DataContext);
        Assert.Equal(Visibility.Visible, window.HostDetail.Visibility);
        Assert.Equal(2, Chosen(window)!.WorkerBlocks.Count);
        Assert.Equal("BUS IDENTITY", Heading(window, HostColumn.Identity).Content);
        Assert.Equal("COMPUTER", Heading(window, HostColumn.Name).Content);
        Assert.Equal("Sort by computer name", System.Windows.Automation.AutomationProperties.GetName(Heading(window, HostColumn.Name)));
        Assert.Equal(("host-box1-host", "box1", "host-box1-host", "Computer: box1"), (Chosen(window)!.IdentityText, Chosen(window)!.ComputerText, Chosen(window)!.DetailHeading, Chosen(window)!.ComputerLine));
        Assert.Equal(string.Empty, window.HostsNoMatch.Text);
    });

    [Fact]
    public void TheOwnersChoiceIsKeptThroughAReloadAndWhileTheFindBoxHidesIt() => sta.Run(() =>
    {
        using var scene = OpenHosts(arrange: ServeThreeHosts);
        var window = scene.Window;

        window.HostsList.SelectedItem = Cards(window).Single(card => card.Name == "calm");
        Assert.Equal("calm", ((HostCard)window.HostDetail.DataContext).Name);

        StaWindowAdminScene.ClickAndWait(window.HostsReload);
        Assert.Equal(2, scene.Bus.RequestsTo(WholeRoute).Count);
        Assert.Equal("a-2", Chosen(window)!.AgentId);

        window.HostsFind.Text = "box";
        Assert.Equal(["box1"], Listed(window));
        Assert.Equal("a-1", Chosen(window)!.AgentId);

        window.HostsFind.Text = "zz";
        Assert.Empty(Cards(window));
        Assert.Equal("No host matches \"zz\".", window.HostsNoMatch.Text);
        Assert.Equal(Visibility.Collapsed, window.HostDetail.Visibility);

        window.HostsFind.Text = "";
        Assert.Equal("a-2", Chosen(window)!.AgentId);
    });

    [Fact]
    public void AHeadingSortsTheListAndSaysSo() => sta.Run(() =>
    {
        using var scene = OpenHosts(arrange: ServeThreeHosts);
        var window = scene.Window;

        window.HostsSort_Click(Heading(window, HostColumn.Identity), new RoutedEventArgs());
        Assert.Equal(["box1", "calm", "host-new-host"], Listed(window));
        Assert.Equal("BUS IDENTITY ▲", Heading(window, HostColumn.Identity).Content);

        window.HostsSort_Click(Heading(window, HostColumn.Identity), new RoutedEventArgs());
        Assert.Equal(["host-new-host", "calm", "box1"], Listed(window));
        // Until the owner chooses, the first host that needs a look in the new order is shown.
        Assert.Equal("a-3", Chosen(window)!.AgentId);

        window.HostsSort_Click(new Button { Tag = "not a column" }, new RoutedEventArgs());
        Assert.Equal(["host-new-host", "calm", "box1"], Listed(window));
    });

    [Fact]
    public void TheKeyboardStaysOnTheListWhenItIsMadeAgain() => sta.Run(() =>
    {
        using var scene = OpenHosts(arrange: ServeThreeHosts);
        var window = scene.Window;
        // Keyboard focus needs a window on screen; the scene's own is never shown.
        window.Show();
        window.Activate();
        window.UpdateLayout();
        ((ListBoxItem)window.HostsList.ItemContainerGenerator.ContainerFromItem(Chosen(window))).Focus();
        Assert.True(window.HostsList.IsKeyboardFocusWithin);

        window.HostsSort_Click(Heading(window, HostColumn.Cpu), new RoutedEventArgs());
        Assert.True(window.HostsList.IsKeyboardFocusWithin);

        // With nothing listed the keyboard stays on the list itself.
        window.HostsList.Focus();
        window.HostsFind.Text = "zz";
        Assert.True(window.HostsList.IsKeyboardFocused);
    });

    [Fact]
    public void OnANarrowPageTheDetailsGoUnderTheList() => sta.Run(() =>
    {
        using var scene = OpenHosts(arrange: ServeThreeHosts);
        var window = scene.Window;

        window.LayOutHosts(HostsListLogic.SideBySideFrom - 1);
        Assert.Equal((0, 1, 0.0), (Grid.GetColumn(window.HostDetail), Grid.GetRow(window.HostDetail), window.HostsDetailColumn.Width.Value));
        Assert.Equal(ScrollBarVisibility.Auto, window.HostsPage.VerticalScrollBarVisibility);

        Assert.Equal((Visibility.Visible, HostsListLogic.VersionWidth), VersionColumn(window));

        window.LayOutHosts(HostsListLogic.SideBySideFrom);
        Assert.Equal((1, 0, HostsListLogic.DetailWidth), (Grid.GetColumn(window.HostDetail), Grid.GetRow(window.HostDetail), window.HostsDetailColumn.Width.Value));
        Assert.Equal(ScrollBarVisibility.Disabled, window.HostsPage.VerticalScrollBarVisibility);
        // Beside the details the list is too narrow for every column: the version gives way.
        Assert.Equal((Visibility.Collapsed, 0.0), VersionColumn(window));
    });

    /// <summary>Whether the version heading is shown, and how wide its column is.</summary>
    private static (Visibility, double) VersionColumn(MainWindow window)
    {
        window.UpdateLayout();
        return (Heading(window, HostColumn.Version).Visibility, window.HostsHeadings.ColumnDefinitions[6].Width.Value);
    }

    // ---- The list's columns never run into each other ------------------------------------------

    private const string LongName = "w01-a-worker-name-of-forty-characters-xx";

    /// <summary>A host's snapshot with these figures in it.</summary>
    private static string Busy(string computer, int busy, int max, string state = "online") => Contract("snapshot-v2.json")
        .Replace("\"host\": \"box1\"", $"\"host\": \"{computer}\"", StringComparison.Ordinal)
        .Replace("\"state\": \"online\"", $"\"state\": \"{state}\"", StringComparison.Ordinal)
        .Replace("\"busy\": 2,", $"\"busy\": {busy},", StringComparison.Ordinal)
        .Replace("\"max\": 12,", $"\"max\": {max},", StringComparison.Ordinal)
        .Replace("\"cpu_pct\": 37.2", "\"cpu_pct\": 100.0", StringComparison.Ordinal)
        .Replace("\"ram_free_gb\": 21.0", "\"ram_free_gb\": 1024.0", StringComparison.Ordinal)
        .Replace("\"version\": \"2026.11.24.2\"", "\"version\": \"2026.11.30.10\"", StringComparison.Ordinal)
        .Replace("\"slot\": \"w01\"", $"\"slot\": \"{LongName}\"", StringComparison.Ordinal)
        .Replace("\"minutes\": 42", "\"minutes\": 1439", StringComparison.Ordinal);

    /// <summary>24 of 24 busy, 256 of 256 busy, the longest state, one not reported, and names far too long to fit.</summary>
    private static void ServeBusyHosts(StaWindowAdminBus bus)
    {
        const string At = "2026-11-27T04:00:00Z";
        var hosts = "{\"now\":\"2026-11-27T04:00:20Z\",\"hosts\":["
            + Host("a-1", "host-a-bus-identity-much-too-long-to-fit-in-its-column-host", At, Busy("a-computer-name-much-too-long-to-fit-in-its-column", 24, 24)) + ","
            + Host("a-2", "host-big-host", At, Busy("big", 256, 256)) + ","
            + Host("a-3", "host-out-host", At, Busy("out", 0, 2, "needs-fleet")) + ","
            + Host("a-4", "host-new-host", null, null) + "]}";
        bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(hosts));
        foreach (var id in new[] { "a-1", "a-2", "a-3", "a-4" })
            bus.On($"GET /api/mobile/hosts/{id}/status/history", _ => StaWindowAdminBus.Ok("""{"samples":[]}"""));
    }

    private static IEnumerable<T> Within<T>(DependencyObject root) where T : DependencyObject
    {
        for (var index = 0; index < VisualTreeHelper.GetChildrenCount(root); index++)
        {
            var child = VisualTreeHelper.GetChild(root, index);
            if (child is T found) yield return found;
            foreach (var deeper in Within<T>(child)) yield return deeper;
        }
    }

    /// <summary>How wide a text block's text is when drawn whole, in its own font.</summary>
    private static double Drawn(TextBlock text) => new FormattedText(text.Text, System.Globalization.CultureInfo.InvariantCulture, FlowDirection.LeftToRight,
        new Typeface(text.FontFamily, text.FontStyle, text.FontWeight, text.FontStretch), text.FontSize, Brushes.Black,
        VisualTreeHelper.GetDpi(text).PixelsPerDip).WidthIncludingTrailingWhitespace;

    private static double Left(FrameworkElement element, Visual to) => element.TranslatePoint(new Point(0, 0), (UIElement)to).X;

    private const double Px = 0.5;

    /// <summary>Lays the page out this wide. Windows keeps a window within the screen, so the page is sized, not the window.</summary>
    private static void PageWidth(MainWindow window, double width)
    {
        window.HostsPage.Width = width;
        window.UpdateLayout();
        Assert.Equal(width, window.HostsPage.ActualWidth, 1);
    }

    /// <summary>
    /// Every cell of every line sits inside its column with the gap clear after it, its text drawn
    /// whole unless it is a name or state cut with an ellipsis; and each heading sits over its column.
    /// </summary>
    private static void AssertColumnsClear(MainWindow window)
    {
        window.UpdateLayout();
        var shown = HostsListLogic.Shown(window.HostsPage.ActualWidth);
        Assert.Equal(shown.Version, Heading(window, HostColumn.Version).IsVisible);
        Assert.Equal(shown.Memory, Heading(window, HostColumn.Memory).IsVisible);
        Assert.Equal(shown.Computer, Heading(window, HostColumn.Name).IsVisible);
        foreach (var card in Cards(window))
        {
            var item = (ListBoxItem)window.HostsList.ItemContainerGenerator.ContainerFromItem(card);
            var line = Within<Grid>(item).First();
            var cells = LogicalTreeHelper.GetChildren(line).OfType<FrameworkElement>().Where(cell => cell.IsVisible).OrderBy(Grid.GetColumn).ToList();
            // Bus identity, state, workers and processor always; computer, memory and version while they fit.
            Assert.Equal(4 + new[] { shown.Computer, shown.Memory, shown.Version }.Count(shows => shows), cells.Count);
            var lastRight = double.NegativeInfinity;
            foreach (var cell in cells)
            {
                var column = line.ColumnDefinitions[Grid.GetColumn(cell)];
                // A cell runs from its left edge to the right edge of its text: the workers' bar, then its figure.
                var last = cell as TextBlock ?? Within<TextBlock>(cell).Last();
                var (left, right) = (Left(cell, line), Left(last, line) + last.ActualWidth);
                Assert.True(left >= column.Offset - Px, $"{card.AgentId} column {Grid.GetColumn(cell)} starts before its column");
                Assert.True(right + HostsListLogic.Gap <= column.Offset + column.ActualWidth + Px, $"{card.AgentId} column {Grid.GetColumn(cell)} leaves no gap");
                Assert.True(left >= lastRight + HostsListLogic.Gap - Px, $"{card.AgentId} column {Grid.GetColumn(cell)} touches the one before");
                lastRight = right;
                var texts = cell is TextBlock own ? [own] : Within<TextBlock>(cell).ToList();
                foreach (var text in texts.Where(text => text.TextTrimming == TextTrimming.None))
                    Assert.True(Drawn(text) <= text.ActualWidth + Px, $"{card.AgentId} \"{text.Text}\" is wider than its cell");
            }

            // The workers' figure never runs onto the bar.
            var workers = (DockPanel)cells.Single(cell => Grid.GetColumn(cell) == 3);
            var bar = workers.Children.OfType<Border>().Single();
            var figure = workers.Children.OfType<TextBlock>().Single();
            Assert.Equal(HostsListLogic.BarLength, bar.ActualWidth);
            Assert.True(Left(figure, workers) + figure.ActualWidth - Drawn(figure) >= Left(bar, workers) + bar.ActualWidth + HostsListLogic.BarGap - Px);

            // A name or state cut short says the whole in its tooltip.
            foreach (var name in cells.OfType<TextBlock>().Where(text => text.TextTrimming != TextTrimming.None && text.Text.Length > 0))
                Assert.Equal(name.Text, name.ToolTip);

            // Each heading over its column: names, state and version from its left, figures to its right.
            foreach (var heading in window.HostsHeadings.Children.OfType<Button>().Where(heading => heading.IsVisible))
            {
                var index = Grid.GetColumn(heading);
                var headingColumn = window.HostsHeadings.ColumnDefinitions[index];
                Assert.Equal(line.ColumnDefinitions[index].Offset + Left(line, window), headingColumn.Offset + Left(window.HostsHeadings, window), 1);
                Assert.Equal(line.ColumnDefinitions[index].ActualWidth, headingColumn.ActualWidth, 1);
                Assert.True(heading.ActualWidth + HostsListLogic.Gap <= headingColumn.ActualWidth + Px, $"heading {heading.Content} does not fit");
                var under = cells.Single(cell => Grid.GetColumn(cell) == index);
                var value = under is DockPanel ? figure : under;
                if (index is 3 or 4 or 5)
                    Assert.Equal(Left(value, window) + value.ActualWidth, Left(heading, window) + heading.ActualWidth, 1);
                else
                    Assert.Equal(Left(value, window), Left(heading, window), 1);
            }
        }
    }

    [Fact]
    public void TheColumnsNeverRunIntoEachOtherHoweverLongTheFigures() => sta.Run(() =>
    {
        using var scene = OpenHosts(arrange: ServeBusyHosts);
        var window = scene.Window;
        window.Show();
        StaWindowAdminScene.Until(() => Cards(window).Count == 4, "the hosts");
        var busy = Cards(window).ToDictionary(card => card.AgentId);
        Assert.Equal(("24 / 24", "100%", "1024.0 GB", "2026.11.30.10"), (busy["a-1"].BusyText, busy["a-1"].CpuText, busy["a-1"].MemoryText, busy["a-1"].VersionText));
        Assert.Equal("256 / 256", busy["a-2"].BusyText);
        Assert.Equal(HostsListLogic.LongestState, busy["a-3"].StateLabel);
        Assert.Equal("n/a", busy["a-4"].CpuText);

        // At the window's own width, and with each heading carrying its sort arrow.
        AssertColumnsClear(window);
        foreach (var column in new[] { HostColumn.Workers, HostColumn.Cpu, HostColumn.Memory, HostColumn.Version, HostColumn.State })
        {
            window.HostsSort_Click(Heading(window, column), new RoutedEventArgs());
            window.HostsSort_Click(Heading(window, column), new RoutedEventArgs());
            Assert.EndsWith("▼", (string)Heading(window, column).Content, StringComparison.Ordinal);
            AssertColumnsClear(window);
        }

        // Side by side at the narrowest, where the details move under the list, and narrower still,
        // down to where the computer name gives way.
        foreach (var width in new[] { HostsListLogic.SideBySideFrom, 1204, HostsListLogic.SideBySideFrom - 1, 850, 849, 740, 739, 631, 630 })
        {
            PageWidth(window, width);
            AssertColumnsClear(window);
        }

        // A page too short for every line: the list shows its scroll bar, and the headings still sit over their columns.
        window.HostsPage.Height = 300;
        PageWidth(window, 1300);
        Assert.Equal(Visibility.Visible, Within<ScrollViewer>(window.HostsList).First().ComputedVerticalScrollBarVisibility);
        AssertColumnsClear(window);
    });

    [Fact]
    public void AWorkersLongNameIsCutShortOfHowLongItHasRun() => sta.Run(() =>
    {
        using var scene = OpenHosts(arrange: ServeBusyHosts);
        var window = scene.Window;
        window.Show();
        StaWindowAdminScene.Until(() => Cards(window).Count == 4, "the hosts");
        window.HostsList.SelectedItem = Cards(window).Single(card => card.AgentId == "a-1");
        PageWidth(window, HostsListLogic.SideBySideFrom);

        var name = Within<TextBlock>(window.HostDetail).Single(text => text.Text == LongName);
        var running = Within<TextBlock>(VisualTreeHelper.GetParent(name)).Single(text => text.Text.StartsWith("running ", StringComparison.Ordinal));
        Assert.Equal("running 23 h 59 min", running.Text);
        Assert.True(Drawn(running) <= running.ActualWidth + Px);
        Assert.True(Left(name, window) + name.ActualWidth + HostsListLogic.Gap <= Left(running, window) + running.ActualWidth - Drawn(running) + Px);
        Assert.True(Drawn(name) > name.ActualWidth, "the name should not fit beside the time at this width");
        Assert.Equal(LongName, name.ToolTip);
    });

    [Fact]
    public void AddAHostOpensItOnAdmin() => sta.Run(() =>
    {
        using var scene = OpenHosts(arrange: ServeThreeHosts);
        var window = scene.Window;

        window.HostsAddHost_Click(window.HostsAddHost, new RoutedEventArgs());

        Assert.True(window.AdminNav.IsChecked == true && window.ChosenAdminPlace == AdminPlace.AddHost);
        Assert.Equal(Visibility.Visible, window.AdminAddHostPanel.Visibility);
    });

    [Fact]
    public void AnUnenrolledPcCannotOpenHosts() => sta.Run(() =>
    {
        using var scene = new StaWindowAdminScene().Open();

        Assert.False(scene.Window.HostsNav.IsEnabled);
    });

    // ---- Marking a host on Admin, Worker hosts -----------------------------------------------

    private const string Agents = """[{"id":"a1","name":"host-office1-host","description":"","host":"office1","last_seen_at":null}]""";

    private static StaWindowAdminScene OpenWorkerHosts(string marked, bool withGrant = true, bool modernBus = true)
    {
        var scene = new StaWindowAdminScene().Enroll(withGrant);
        try
        {
            scene.Bus.AgentsJson = Agents;
            scene.Bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok("[]"));
            scene.Bus.On("GET /api/mobile/admin/devices", _ => StaWindowAdminBus.Ok("[]"));
            scene.Bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok("[]"));
            if (modernBus) scene.Bus.On(DeviceRoute, _ => StaWindowAdminBus.Ok($$"""{"now":"2026-11-27T04:00:20Z","hosts":[{{marked}}]}"""));
            scene.Bus.On(MarkRoute, _ => StaWindowAdminBus.Ok("""{"applied":true,"detail":"Agent is now a worker host.","target_label":"host-office1-host","state":"a worker host","secret":null}"""));
            scene.Open();
            scene.Window.AdminNav.IsChecked = true;
            scene.Window.ShowAdminPlace(AdminPlace.Hosts);
            StaWindowAdminScene.Until(() => scene.Window.AdminHostsSummary.Text.Length > 0, "the worker hosts");
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    private const string MarkedHost = """{"agent_id":"a1","agent":"host-office1-host","marked_at":"x","received_at":null,"snapshot":null}""";

    private static HostRow Row(MainWindow window) => Assert.Single((IEnumerable<HostRow>)window.AdminHostList.ItemsSource);

    private static void PressMark(MainWindow window)
    {
        var button = new Button { Tag = Row(window) };
        window.HostMark_Click(button, new RoutedEventArgs());
        StaWindowAdminScene.WaitFor(button);
    }

    [Fact]
    public void MarkingAHostIsReviewedConfirmedWithHelloAndThenSent() => sta.Run(() =>
    {
        using var scene = OpenWorkerHosts(marked: string.Empty);
        var window = scene.Window;
        Assert.Equal((true, "Mark as host"), (Row(window).CanMark, Row(window).MarkLabel));

        PressMark(window);

        Assert.Equal(string.Empty, scene.Notice);
        Assert.Equal((HostsPageLogic.MarkReview("host-office1-host", mark: true), "Review operator action"), scene.Platform.Confirmations.Single());
        Assert.Equal(["Mark host-office1-host as a worker host"], scene.Platform.HelloPrompts);
        var sent = Body(scene.Bus.RequestsTo(MarkRoute).Single());
        Assert.Equal(
            ("mark", "host-office1-host", "marked as a worker host from the Windows app", "grant-secret"),
            (sent.GetProperty("action").GetString(), sent.GetProperty("expected_name").GetString(), sent.GetProperty("reason").GetString(), sent.GetProperty("grant_secret").GetString()));
        Assert.Equal("host-office1-host: Agent is now a worker host.", window.AdminResult.Text);
        Assert.Equal(2, scene.Bus.RequestsTo(DeviceRoute).Count);
    });

    [Fact]
    public void AMarkedHostIsOfferedTheWayBack() => sta.Run(() =>
    {
        using var scene = OpenWorkerHosts(marked: MarkedHost);
        var window = scene.Window;
        Assert.Equal("No longer a host", Row(window).MarkLabel);

        PressMark(window);

        Assert.Equal("unmark", Body(scene.Bus.RequestsTo(MarkRoute).Single()).GetProperty("action").GetString());
        Assert.Equal(["Unmark host-office1-host as a worker host"], scene.Platform.HelloPrompts);
    });

    [Fact]
    public void NothingIsSentWithoutTheGrantTheReviewOrWindowsHello() => sta.Run(() =>
    {
        using (var scene = OpenWorkerHosts(marked: string.Empty, withGrant: false))
        {
            PressMark(scene.Window);
            Assert.Equal(AdminFlow.GrantNeeded, scene.Notice);
            Assert.Empty(scene.Platform.Confirmations);
            Assert.Empty(scene.Bus.RequestsTo(MarkRoute));
        }
        using (var scene = OpenWorkerHosts(marked: string.Empty))
        {
            scene.Platform.ConfirmAnswer = false;
            PressMark(scene.Window);
            Assert.Empty(scene.Platform.HelloPrompts);
            Assert.Empty(scene.Bus.RequestsTo(MarkRoute));
        }
        using (var scene = OpenWorkerHosts(marked: string.Empty))
        {
            scene.Platform.HelloAnswer = false;
            PressMark(scene.Window);
            Assert.Equal(AdminFlow.HelloNotCompleted, scene.Notice);
            Assert.Empty(scene.Bus.RequestsTo(MarkRoute));
        }
    });

    [Fact]
    public void ABusTooOldToMarkHostsOffersNoButton() => sta.Run(() =>
    {
        using var scene = OpenWorkerHosts(marked: string.Empty, modernBus: false);

        Assert.False(Row(scene.Window).CanMark);
        scene.Window.HostMark_Click(new Button { Tag = "not a row" }, new RoutedEventArgs());
        Assert.Empty(scene.Platform.Confirmations);
    });

    // ---- The whole bus log -------------------------------------------------------------------

    private const string OrdinaryLog = """{"version":"0.2.74","started_at":null,"entries":[{"ts":"2030-01-01T00:01:00Z","source":"update","level":"info","event":"update-applied","subject":"0.2.74","detail":"version=0.2.74"}]}""";
    private const string WholeLog = """{"version":"0.2.74","started_at":null,"entries":[{"ts":"2030-01-01T00:02:00Z","source":"host","level":"error","event":"fatal","subject":"host-box1-host","detail":"error=KeyError"},{"ts":"2030-01-01T00:01:00Z","source":"update","level":"info","event":"update-applied","subject":"0.2.74","detail":"version=0.2.74"}]}""";

    private static List<string> LogEvents(bool withGrant, Func<BusRequest, BusReply>? whole, out StaWindowAdminScene opened)
    {
        var scene = new StaWindowAdminScene().Enroll(withGrant);
        opened = scene;
        scene.Bus.On("GET /api/mobile/admin/logs", _ => StaWindowAdminBus.Ok(OrdinaryLog));
        if (whole is not null) scene.Bus.On(FullLogRoute, whole);
        scene.Open();
        scene.Window.SettingsNav.IsChecked = true;
        scene.Window.SettingsTabLogs.IsChecked = true;
        StaWindowAdminScene.Until(() => scene.Window.BusLogStatus.Text.Length > 0, "the bus log");
        return ((IEnumerable<BusLogEntry>)scene.Window.BusLogList.ItemsSource).Select(entry => entry.Event).ToList();
    }

    [Fact]
    public void WithOperatorAccessTheLogsTabShowsTheWholeLog() => sta.Run(() =>
    {
        var events = LogEvents(withGrant: true, _ => StaWindowAdminBus.Ok(WholeLog), out var scene);
        using (scene)
        {
            Assert.Equal(["fatal", "update-applied"], events);
            var sent = Body(scene.Bus.RequestsTo(FullLogRoute).Last());
            Assert.Equal(("grant-secret", 500), (sent.GetProperty("grant_secret").GetString(), sent.GetProperty("limit").GetInt32()));
        }
    });

    [Theory]
    [InlineData(404)]
    [InlineData(401)]
    public void ABusWithoutTheWholeLogOrAccessItNoLongerAcceptsFallsBackToTheOrdinaryOne(int status) => sta.Run(() =>
    {
        var events = LogEvents(withGrant: true, _ => StaWindowAdminBus.Fail(status, "no"), out var scene);
        using (scene)
        {
            Assert.Equal(["update-applied"], events);
            Assert.DoesNotContain("Could not load", scene.Window.BusLogStatus.Text);
        }
    });

    [Fact]
    public void WithoutOperatorAccessOnlyTheOrdinaryLogIsAskedFor() => sta.Run(() =>
    {
        var events = LogEvents(withGrant: false, _ => StaWindowAdminBus.Ok(WholeLog), out var scene);
        using (scene)
        {
            Assert.Equal(["update-applied"], events);
            Assert.Empty(scene.Bus.RequestsTo(FullLogRoute));
        }
    });

    [Fact]
    public void TheBusLogReloadsEveryHalfMinuteWhileItsTabIsShowingAndStopsWhenItIsNot() => sta.Run(() =>
    {
        LogEvents(withGrant: false, whole: null, out var scene);
        using (scene)
        {
            var window = scene.Window;
            const string route = "GET /api/mobile/admin/logs";
            StaWindowAdminScene.Until(() => scene.Platform.Delays.Count == 1, "the first wait");
            Assert.Equal([SettingsLogic.BusLogRefreshEvery], scene.Platform.Delays);
            var asked = scene.Bus.RequestsTo(route).Count;

            scene.Platform.EndDelay(0);
            StaWindowAdminScene.Until(() => scene.Bus.RequestsTo(route).Count == asked + 1, "the reload");
            StaWindowAdminScene.Until(() => scene.Platform.Delays.Count == 2, "the next wait");

            // Showing the tab again while a wait is running does not start a second one.
            window.SettingsTabGeneral.IsChecked = true;
            window.SettingsTabLogs.IsChecked = true;
            StaWindowAdminScene.Until(() => scene.Bus.RequestsTo(route).Count == asked + 2, "the load on showing the tab");
            Assert.Equal(2, scene.Platform.Delays.Count);

            // Away from the tab, the wait ends and nothing more is asked.
            window.SettingsTabGeneral.IsChecked = true;
            scene.Platform.EndDelay(1);
            var turns = 0;
            StaWindowAdminScene.Until(() => ++turns > 25, "the ended wait to be noticed");
            Assert.Equal(asked + 2, scene.Bus.RequestsTo(route).Count);
            Assert.Equal(2, scene.Platform.Delays.Count);
        }
    });

    [Fact]
    public void AnyOtherFailureOfTheWholeLogIsSaid() => sta.Run(() =>
    {
        LogEvents(withGrant: true, _ => StaWindowAdminBus.Fail(503, "unavailable"), out var scene);
        using (scene) Assert.StartsWith("Could not load the bus log:", scene.Window.BusLogStatus.Text);
    });
}
