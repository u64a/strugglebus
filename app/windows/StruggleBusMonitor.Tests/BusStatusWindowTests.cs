using System.Windows;

namespace StruggleBusMonitor.Tests;

/// <summary>Admin, Bus status (B-140b) in the real window, against a loopback bus.</summary>
[Collection(StaWindowAdminCollection.Name)]
public class BusStatusWindowTests(StaWindowAdminFixture sta)
{
    private const string StatusRoute = "GET /api/mobile/admin/bus-status";

    private static string Sample(string name) => File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "BusStatus", name));

    /// <summary>
    /// An enrolled window with Admin, Bus status open. With <paramref name="busVersion"/> the bus's
    /// log says that version and the window has read it first; without, the version is unknown.
    /// </summary>
    internal static StaWindowAdminScene OpenBusStatus(string? busVersion = "0.2.90", string? status = null, Action<StaWindowAdminScene>? before = null)
    {
        var scene = new StaWindowAdminScene().Enroll();
        try
        {
            scene.Bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok("[]"));
            scene.Bus.On("POST /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok("[]"));
            scene.Bus.On("GET /api/mobile/admin/devices", _ => StaWindowAdminBus.Ok("[]"));
            scene.Bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok("[]"));
            scene.Bus.On(StatusRoute, _ => StaWindowAdminBus.Ok(status ?? Sample("sample.json")));
            if (busVersion is not null)
                scene.Bus.On("GET /api/mobile/admin/logs", _ => StaWindowAdminBus.Ok($$"""{"version":"{{busVersion}}","started_at":"2026-12-08T09:00:00Z","entries":[]}"""));
            before?.Invoke(scene);
            scene.Open();
            if (busVersion is not null) StaWindowAdminScene.Until(() => scene.Window.ConnectedBusVersion is not null, "the bus's version");
            scene.Window.AdminNav.IsChecked = true;
            StaWindowAdminScene.Until(() => scene.Window.AdminDevicesSummary.Text.Length > 0, "the Admin lists");
            scene.Window.ShowAdminPlace(AdminPlace.BusStatus);
            StaWindowAdminScene.Until(() => scene.Window.BusStatusReadAt.Text.Length > 0 || scene.Notice.Length > 0, "the bus status");
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    private static List<BusStatusRow> Rows(System.Windows.Controls.ItemsControl list) => list.ItemsSource.Cast<BusStatusRow>().ToList();

    private static AdminNavItem NavItem(MainWindow window, AdminPlace place) =>
        ((System.ComponentModel.ICollectionView)window.AdminNavList.ItemsSource).Cast<AdminNavItem>().Single(item => item.Place == place);

    [Fact]
    public void ANewBusShowsItsStatusInWords() => sta.Run(() =>
    {
        using var scene = OpenBusStatus();
        var window = scene.Window;

        Assert.Equal(Visibility.Visible, window.AdminBusStatusPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminAgentsPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminReasonCard.Visibility);
        Assert.Equal("Admin > This bus", window.AdminWhere.Text);
        Assert.Equal("Bus status", window.AdminPlaceTitle.Text);
        Assert.Equal(["Version", "Running since", "Database schema", "Access"], Rows(window.BusStatusAboutList).Select(row => row.Label));
        Assert.Equal(["0.2.90", "28", "Open"], Rows(window.BusStatusAboutList).Where(row => row.Label != "Running since").Select(row => row.Value));
        Assert.Equal(["On", "None", "None"], Rows(window.BusStatusUpdatesList).Where(row => row.Label is "Automatic updates" or "Newer version" or "Update in progress").Select(row => row.Value));
        Assert.EndsWith("Up to date", Rows(window.BusStatusUpdatesList)[1].Value);
        Assert.Equal(Visibility.Visible, window.BusStatusUpdatesCard.Visibility);
        Assert.Equal(Visibility.Collapsed, window.BusStatusUpdatesUnavailable.Visibility);
        Assert.Equal(Visibility.Collapsed, window.BusStatusTooOld.Visibility);
        Assert.Equal(Visibility.Visible, window.BusStatusAccessLink.Visibility);
        Assert.StartsWith("Read at ", window.BusStatusReadAt.Text);
        Assert.Equal("0.2.90", NavItem(window, AdminPlace.BusStatus).Figure);
    });

    [Fact]
    public void WhenTheUpdaterCannotBeReadOneLineSaysWhy() => sta.Run(() =>
    {
        using var scene = OpenBusStatus(status: Sample("sample-updates-null.json"));
        var window = scene.Window;

        Assert.Empty(Rows(window.BusStatusUpdatesList));
        Assert.Equal(Visibility.Visible, window.BusStatusUpdatesUnavailable.Visibility);
        Assert.Equal("The bus couldn't read its update service right now (the service didn't answer).", window.BusStatusUpdatesUnavailable.Text);
    });

    [Fact]
    public void AnOlderBusIsNotAskedAndShowsWhatItsLogSays() => sta.Run(() =>
    {
        using var scene = OpenBusStatus(busVersion: "0.2.89");
        var window = scene.Window;

        Assert.Empty(scene.Bus.RequestsTo(StatusRoute));
        Assert.Equal(Visibility.Visible, window.BusStatusTooOld.Visibility);
        Assert.Equal("Full status needs bus 0.2.90 or later. This bus is 0.2.89.", window.BusStatusTooOld.Text);
        Assert.Equal(["Version", "Running since"], Rows(window.BusStatusAboutList).Select(row => row.Label));
        Assert.Equal("0.2.89", Rows(window.BusStatusAboutList)[0].Value);
        Assert.StartsWith(BusStatusLogic.When(new DateTimeOffset(2026, 12, 8, 9, 0, 0, TimeSpan.Zero), TimeZoneInfo.Local), Rows(window.BusStatusAboutList)[1].Value);
        Assert.Equal(Visibility.Collapsed, window.BusStatusUpdatesCard.Visibility);
        Assert.Equal(Visibility.Collapsed, window.BusStatusAccessLink.Visibility);
        Assert.Equal("0.2.89", NavItem(window, AdminPlace.BusStatus).Figure);
    });

    [Fact]
    public void AnUnknownVersionTriesTheCall() => sta.Run(() =>
    {
        using var scene = OpenBusStatus(busVersion: null);
        var window = scene.Window;

        Assert.Single(scene.Bus.RequestsTo(StatusRoute));
        Assert.Equal("0.2.90", Rows(window.BusStatusAboutList)[0].Value);
        Assert.Equal("0.2.90", NavItem(window, AdminPlace.BusStatus).Figure);
    });

    [Fact]
    public void RefreshReadsTheStatusAgain() => sta.Run(() =>
    {
        using var scene = OpenBusStatus();
        var window = scene.Window;
        Assert.Single(scene.Bus.RequestsTo(StatusRoute));

        window.BusStatusReadAt.Text = string.Empty;
        window.BusStatusRefresh_Click(window.BusStatusRefresh, new RoutedEventArgs());
        StaWindowAdminScene.Until(() => window.BusStatusReadAt.Text.Length > 0, "the status read again");

        Assert.Equal(2, scene.Bus.RequestsTo(StatusRoute).Count);
    });

    [Fact]
    public void TheLinksOpenAccessAndTheBusLog() => sta.Run(() =>
    {
        using var scene = OpenBusStatus();
        var window = scene.Window;

        window.BusStatusAccess_Click(window.BusStatusAccessLink, new RoutedEventArgs());
        Assert.Equal(AdminPlace.Access, window.ChosenAdminPlace);

        window.BusStatusLog_Click(window.BusStatusLogLink, new RoutedEventArgs());
        Assert.True(window.SettingsNav.IsChecked);
        Assert.True(window.SettingsTabLogs.IsChecked);
    });
}
