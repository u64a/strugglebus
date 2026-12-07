using System.Windows;

namespace StruggleBusMonitor;

/// <summary>
/// Admin, Bus status (B-140b): the bus's version, start, schema, freeze state and update state,
/// read from the bus when the place is chosen and on Refresh. The words come from
/// <see cref="BusStatusLogic"/>. A bus older than 0.2.90 is not asked: its log gives the version
/// and start, and one line says what full status needs.
/// </summary>
public partial class MainWindow
{
    /// <summary>The status the bus last sent, or null until it has been read.</summary>
    private BusStatus? _busStatus;

    private void LoadBusStatusWhenChosen()
    {
        if (_adminPlace == AdminPlace.BusStatus) _ = RunBusy(LoadBusStatusAsync);
    }

    internal async void BusStatusRefresh_Click(object sender, RoutedEventArgs e) => await RunBusy(LoadBusStatusAsync, sender);

    private async Task LoadBusStatusAsync()
    {
        var bus = ConnectedBusVersion;
        var view = BusStatusLogic.TooOld(bus) is null ? await ReadBusStatusAsync() : await ReadOlderBusAsync(bus!);
        ShowBusStatus(view);
    }

    private async Task<BusStatusView> ReadBusStatusAsync()
    {
        _busStatus = await _api.GetBusStatusAsync(CancellationToken.None);
        return BusStatusLogic.View(_busStatus, DateTimeOffset.Now, TimeZoneInfo.Local);
    }

    private async Task<BusStatusView> ReadOlderBusAsync(BusVersion bus)
    {
        var log = await _api.GetBusLogAsync(1, CancellationToken.None);
        return BusStatusLogic.OlderBus(bus, log, DateTimeOffset.Now, TimeZoneInfo.Local);
    }

    private void ShowBusStatus(BusStatusView view)
    {
        BusStatusAboutList.ItemsSource = view.About;
        BusStatusUpdatesList.ItemsSource = view.Updates;
        BusStatusUpdatesUnavailable.Text = view.UpdatesUnavailable ?? string.Empty;
        BusStatusUpdatesUnavailable.Visibility = VisibleWhen(view.UpdatesUnavailable is not null);
        BusStatusUpdatesCard.Visibility = VisibleWhen(view.TooOld is null);
        BusStatusTooOld.Text = view.TooOld ?? string.Empty;
        BusStatusTooOld.Visibility = VisibleWhen(view.TooOld is not null);
        BusStatusAccessLink.Visibility = VisibleWhen(view.ShowsAccess);
        BusStatusReadAt.Text = BusStatusLogic.ReadAt(DateTimeOffset.Now, TimeZoneInfo.Local);
        ShowAdminFigures();
    }

    /// <summary>The version Bus status shows in the list: the one the bus log gave, else the one the status gave.</summary>
    private string? KnownBusVersion => ConnectedBusVersion?.ToString() ?? _busStatus?.Version;

    internal void BusStatusAccess_Click(object sender, RoutedEventArgs e) => ShowAdminPlace(AdminPlace.Access);

    /// <summary>Opens Settings on its Logs tab, where the bus's own log is.</summary>
    internal void BusStatusLog_Click(object sender, RoutedEventArgs e)
    {
        SettingsTabLogs.IsChecked = true;
        SettingsNav.IsChecked = true;
    }
}
