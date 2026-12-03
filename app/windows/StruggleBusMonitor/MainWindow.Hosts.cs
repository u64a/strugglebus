using System.Collections.ObjectModel;
using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor;

/// <summary>
/// The Hosts page: one line per worker host, and the chosen host's details, last twelve hours and
/// buttons beside the list. What is listed, in what order, and which host is chosen are decided by
/// <see cref="HostsListLogic"/>; this only shows what it returns.
/// </summary>
public partial class MainWindow
{
    /// <summary>The hosts listed now: those matching the find box, in the order chosen.</summary>
    private readonly ObservableCollection<HostCard> _hostCards = [];

    /// <summary>Every host the bus last sent, listed or not.</summary>
    private IReadOnlyList<HostCard> _allHostCards = [];
    private HostSort _hostsSort = HostSort.Default;

    /// <summary>The host the owner chose, by agent id. Null until the owner chooses one.</summary>
    private string? _hostChosenId;

    /// <summary>Set while the page itself changes the list or the choice, so that is not taken as the owner's choice.</summary>
    private bool _hostsArranging;

    /// <summary>When the page was last filled from the bus. Null until it has been, and after a new enrollment.</summary>
    private DateTimeOffset? _hostsLoadedAt;
    private bool _hostsRefreshing;

    private void InitializeHosts()
    {
        HostsList.ItemsSource = _hostCards;
        ShowHostHeadings();
        ClaudeTokenHowTo.Text = ClaudeTokenLogic.HowToMake;
        ClaudeTokenClipboard.Text = ClaudeTokenLogic.ClearClipboard;
        GitHubTokenHowTo.Text = GitHubTokenLogic.HowToMake;
        GitHubTokenClipboard.Text = GitHubTokenLogic.ClearClipboard;
    }

    private void OnHostsPageShown()
    {
        if (HostsPageLogic.IsStale(_hostsLoadedAt, DateTimeOffset.Now)) _ = RunBusy(LoadHostsPageAsync);
        _ = KeepHostsFreshAsync();
    }

    internal async void HostsReload_Click(object sender, RoutedEventArgs e) => await RunBusy(LoadHostsPageAsync, sender);

    private bool HostsPageShowing => !_shutdownStarted && HostsPage.Visibility == Visibility.Visible && WorkspacePanel.Visibility == Visibility.Visible;

    /// <summary>
    /// Reloads the page every half minute for as long as it is the page showing. It stops by itself
    /// when another page is opened, and starts again the next time this one is.
    /// </summary>
    private async Task KeepHostsFreshAsync()
    {
        if (_hostsRefreshing) return;
        _hostsRefreshing = true;
        await WindowLogic.RepeatAsync(
            _platform.Delay, HostsPageLogic.RefreshEvery, HostsPageLogic.RefreshEvery, () => !HostsPageShowing, RefreshHostsQuietlyAsync);
        _hostsRefreshing = false;
    }

    /// <summary>A refresh nobody asked for must not raise a notice: what went wrong is said on the page itself.</summary>
    private async Task RefreshHostsQuietlyAsync()
    {
        try { await LoadHostsPageAsync(); }
        catch (Exception error) { HostsSummary.Text = $"Could not refresh the hosts: {error.Message}"; }
    }

    /// <summary>
    /// Every marked host with its last report and history. With operator access saved the bus sends
    /// each report whole; without it the account, warnings and channel are left out,
    /// and so are the signed commands, which need both.
    /// </summary>
    private async Task LoadHostsPageAsync()
    {
        if (_api.Session is null) return;
        var whole = _api.HasOperatorGrant();
        HostsStatus status;
        try
        {
            status = await _api.GetHostsStatusAsync(whole, CancellationToken.None);
        }
        catch (BusApiException error) when (AdminFlow.IsLegacyBus(error))
        {
            ShowHosts([], HostsPageLogic.Unsupported);
            return;
        }
        var cards = status.Hosts.Select(host => HostsPageLogic.Card(host, status.Now, whole)).ToList();
        foreach (var card in cards)
            HostsPageLogic.Draw(card, await _api.GetHostHistoryAsync(card.AgentId, CancellationToken.None), status.Now);
        OfferToCards(cards, whole);
        ShowDeviceSignIns(cards);
        ShowStops(cards);
        ShowHosts(cards, HostsPageLogic.Summary(cards, whole));
        _hostsLoadedAt = DateTimeOffset.Now;
    }

    /// <summary>The commands each card offers, and, without the operator's grant, why its tools are not shown.</summary>
    private void OfferToCards(IReadOnlyList<HostCard> cards, bool whole)
    {
        foreach (var card in cards)
        {
            HostCommandLogic.Offer(card, whole, _hostCommands.GetValueOrDefault(card.AgentId), DateTimeOffset.UtcNow);
            if (!whole) card.ToolsText = HostToolsLogic.NeedsOperator;
        }
    }

    private void ShowHosts(IReadOnlyList<HostCard> cards, string summary)
    {
        _allHostCards = cards;
        HostsSummary.Text = summary;
        ArrangeHosts();
    }

    /// <summary>
    /// Lists the hosts that match the find box in the order chosen, and chooses one. The lines are
    /// made again, so what a command changed on a card is shown; the keyboard stays on the list.
    /// </summary>
    private void ArrangeHosts()
    {
        var listFocused = HostsList.IsKeyboardFocusWithin;
        var shown = HostsListLogic.Arrange(_allHostCards, HostsFind.Text, _hostsSort);
        _hostsArranging = true;
        _hostCards.Clear();
        foreach (var card in shown) _hostCards.Add(card);
        HostsList.SelectedItem = HostsListLogic.Choose(shown, _hostChosenId);
        _hostsArranging = false;
        HostsNoMatch.Text = HostsListLogic.NoMatch(_allHostCards.Count, shown.Count, HostsFind.Text);
        HostsListCard.Visibility = VisibleWhen(_allHostCards.Count > 0);
        ShowChosenHost();
        if (listFocused) FocusChosenHost();
    }

    /// <summary>The details show the chosen host, read afresh: the cards do not announce their own changes.</summary>
    private void ShowChosenHost()
    {
        HostDetail.DataContext = null;
        HostDetail.DataContext = HostsList.SelectedItem;
        HostDetail.Visibility = VisibleWhen(HostsList.SelectedItem is not null);
    }

    private void FocusChosenHost()
    {
        HostsList.UpdateLayout();
        if (HostsList.ItemContainerGenerator.ContainerFromItem(HostsList.SelectedItem) is ListBoxItem line) line.Focus();
        else HostsList.Focus();
    }

    internal void HostsList_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_hostsArranging) return;
        if (HostsList.SelectedItem is HostCard card) _hostChosenId = card.AgentId;
        ShowChosenHost();
    }

    internal void HostsFind_TextChanged(object sender, TextChangedEventArgs e) => ArrangeHosts();

    internal void HostsSort_Click(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.Tag is not HostColumn column) return;
        _hostsSort = HostsListLogic.NextSort(_hostsSort, column);
        ShowHostHeadings();
        ArrangeHosts();
    }

    /// <summary>Each heading says its column, and which way the list is sorted by it.</summary>
    private void ShowHostHeadings()
    {
        foreach (var heading in HostsHeadings.Children.OfType<Button>())
        {
            var column = (HostColumn)heading.Tag;
            heading.Content = HostsListLogic.Heading(column, _hostsSort);
            System.Windows.Automation.AutomationProperties.SetName(heading, HostsListLogic.HeadingName(column, _hostsSort));
        }
    }

    /// <summary>Adding a host is done on Admin; this opens it there.</summary>
    internal void HostsAddHost_Click(object sender, RoutedEventArgs e)
    {
        AdminNav.IsChecked = true;
        ShowAdminPlace(AdminPlace.AddHost);
    }

    internal void HostsPage_SizeChanged(object sender, SizeChangedEventArgs e) => LayOutHosts(e.NewSize.Width);

    /// <summary>
    /// Wide enough, the details sit beside the list and each scrolls on its own. Narrower, they go
    /// under the list and the whole page scrolls.
    /// </summary>
    internal void LayOutHosts(double width)
    {
        var stacked = HostsListLogic.Stacked(width);
        HostsPage.VerticalScrollBarVisibility = stacked ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled;
        HostsDetailColumn.Width = new GridLength(stacked ? 0 : HostsListLogic.DetailWidth);
        Grid.SetColumn(HostDetail, stacked ? 0 : 1);
        Grid.SetRow(HostDetail, stacked ? 1 : 0);
        HostDetail.Margin = stacked ? new Thickness(0, 0, 0, 14) : new Thickness(14, 0, 0, 14);
        ShowHostColumns(HostsListLogic.Shown(width));
    }

    /// <summary>
    /// The list's one set of column widths, read by the headings and by every line. On a list too
    /// narrow for every column the version gives way first, then memory free, then the computer
    /// name; the details still show each of them.
    /// </summary>
    private void ShowHostColumns(HostsListLogic.ColumnsShown shown)
    {
        var columns = HostsListCard.Resources;
        columns["HostsIdentityWidth"] = new GridLength(3, GridUnitType.Star);
        columns["HostsComputerWidth"] = shown.Computer ? new GridLength(2, GridUnitType.Star) : new GridLength(0);
        columns["HostsStateWidth"] = new GridLength(HostsListLogic.StateWidth);
        columns["HostsWorkersWidth"] = new GridLength(HostsListLogic.WorkersWidth);
        columns["HostsCpuWidth"] = new GridLength(HostsListLogic.CpuWidth);
        columns["HostsMemoryWidth"] = new GridLength(shown.Memory ? HostsListLogic.MemoryWidth : 0);
        columns["HostsVersionWidth"] = new GridLength(shown.Version ? HostsListLogic.VersionWidth : 0);
        columns["HostsComputerShown"] = VisibleWhen(shown.Computer);
        columns["HostsMemoryShown"] = VisibleWhen(shown.Memory);
        columns["HostsVersionShown"] = VisibleWhen(shown.Version);
    }

    /// <summary>
    /// The headings sit over the lines exactly: when the list shows its scroll bar the lines are
    /// narrower by it, and so is the heading row.
    /// </summary>
    internal void HostsList_ScrollChanged(object sender, ScrollChangedEventArgs e)
    {
        if (e.OriginalSource is not ScrollViewer lines || HostsHeadings.Parent is not FrameworkElement row) return;
        var at = lines.TranslatePoint(new Point(0, 0), row);
        HostsHeadings.Margin = new Thickness(at.X + HostsListLogic.Gap, 0, Math.Max(0, row.ActualWidth - at.X - lines.ViewportWidth) + HostsListLogic.Gap, 4);
    }
}
