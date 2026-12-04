using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;

namespace StruggleBusMonitor.Tests;

/// <summary>The Admin page of the real window, against a loopback bus and a fake Windows.</summary>
[Collection(StaWindowAdminCollection.Name)]
public class AdminWindowTests(StaWindowAdminFixture sta)
{
    private const string AgentsJson = """
        [{"id":"a1","name":"prox-manager","description":"Looks after the host","host":"pve1","state":"enabled",
          "credential_epoch":3,"last_seen_at":null,
          "actions":[{"action":"block","effect":"Block this agent."},{"action":"retire","effect":"Retire this agent permanently."}]},
         {"id":"a2","name":"old-runner","description":"","host":"","state":"retired","credential_epoch":9,"last_seen_at":null,"actions":[]}]
        """;

    private const string DevicesJson = """
        [{"id":"device-1","label":"test-pc","status":"enabled","last_seen_at":null,"has_write_grant":true,"this_device":true,
          "actions":[{"action":"revoke-device","effect":"Permanently revoke this device."}]},
         {"id":"d2","label":"old-phone","status":"enabled","last_seen_at":null,"has_write_grant":false,"this_device":false,
          "actions":[{"action":"revoke-device","effect":"Permanently revoke this device."}]}]
        """;

    private const string PrincipalsJson = """
        [{"id":"s1","name":"nightly-audit","agent_name_prefix":"audit-worker","status":"enabled","version":4,
          "actions":[{"action":"block","effect":"Block."},{"action":"rotate","effect":"Issue a new secret."}]}]
        """;

    private const string HelloNotCompleted = "Windows Hello verification was not completed.";

    private static void ServeManagementLists(StaWindowAdminBus bus)
    {
        bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok(AgentsJson));
        bus.On("POST /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok(AgentsJson));
        bus.On("GET /api/mobile/admin/devices", _ => StaWindowAdminBus.Ok(DevicesJson));
        bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok(PrincipalsJson));
    }

    /// <summary>An enrolled window with the Admin page open and its lists loaded.</summary>
    private static StaWindowAdminScene OpenAdmin(bool withGrant = true, bool modernBus = true, Action<StaWindowAdminBus>? arrange = null)
    {
        var scene = new StaWindowAdminScene().Enroll(withGrant);
        try
        {
            if (modernBus) ServeManagementLists(scene.Bus);
            arrange?.Invoke(scene.Bus);
            scene.Open();
            scene.Window.AdminNav.IsChecked = true;
            StaWindowAdminScene.Until(() => scene.Window.AdminDevicesSummary.Text.Length > 0, "the Admin lists");
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    /// <summary>Every fetch of the agents list, by either route: the operator's POST or the plain GET.</summary>
    private static List<BusRequest> AgentListRequests(StaWindowAdminScene scene) =>
        [.. scene.Bus.RequestsTo("POST /api/mobile/admin/agents"), .. scene.Bus.RequestsTo("GET /api/mobile/admin/agents")];

    private static AdminNavItem NavItem(MainWindow window, AdminPlace place) =>
        ((System.Collections.IEnumerable)window.AdminNavList.ItemsSource).Cast<AdminNavItem>().Single(item => item.Place == place);

    private static List<AdminRow> Rows(ItemsControl list) => ((IEnumerable<AdminRow>)list.ItemsSource).ToList();

    private static AdminRowAction ActionOn(ItemsControl list, string name, string action) =>
        Rows(list).Single(row => row.Name == name).Actions.Single(option => option.Action == action);

    /// <summary>Presses a row's action button and waits for everything behind it to finish.</summary>
    private static void Press(MainWindow window, AdminRowAction action)
    {
        var button = new Button { Tag = action };
        window.AdminRowAction_Click(button, new RoutedEventArgs());
        StaWindowAdminScene.WaitFor(button);
    }

    private static void Press(Action<object, RoutedEventArgs> handler)
    {
        var button = new Button();
        handler(button, new RoutedEventArgs());
        StaWindowAdminScene.WaitFor(button);
    }

    private static JsonElement Body(BusRequest request) => JsonDocument.Parse(request.Body).RootElement;

    private static string Text(JsonElement body, string name) => body.GetProperty(name).GetString()!;

    private static void AnswerControl(StaWindowAdminBus bus, string route, string label, string? secret = null) =>
        bus.On(route, _ => StaWindowAdminBus.Ok(JsonSerializer.Serialize(
            new { applied = true, detail = "Done.", target_label = label, state = "blocked", secret })));

    private static void AnswerContainment(StaWindowAdminBus bus, string label, bool applied = true)
    {
        bus.On("POST /api/mobile/confirmations", request => StaWindowAdminBus.Ok(JsonSerializer.Serialize(new
        {
            confirmation_id = "confirm-1",
            action = Text(Body(request), "action"),
            target_id = Text(Body(request), "target_id"),
            target_label = label,
            effect = $"Contain {label}."
        })));
        bus.On("POST /api/mobile/actions", _ => StaWindowAdminBus.Ok(JsonSerializer.Serialize(
            new { applied, detail = applied ? "Contained." : "Nothing to do.", target_label = label })));
    }

    // ---- Lists and tabs ----------------------------------------------------------------------

    [Fact]
    public void TheListsShowWhatTheBusManages() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;

        Assert.Equal(["prox-manager", "old-runner"], Rows(window.AdminAgentList).Select(row => row.Name));
        Assert.Equal("2 agents, 1 no longer active. 0 made by service principals, 2 enrolled by an operator.", window.AdminAgentsSummary.Text);
        Assert.Equal(["old-phone", "test-pc"], Rows(window.AdminDeviceList).Select(row => row.Name));
        Assert.Equal("2 devices.", window.AdminDevicesSummary.Text);
        Assert.Equal(["nightly-audit"], Rows(window.AdminSpnList).Select(row => row.Name));
        Assert.Equal("1 service principal.", window.AdminSpnSummary.Text);
        Assert.Equal(Visibility.Visible, window.AdminShowRetired.Visibility);
        Assert.Equal("Operator access is saved on this PC, protected for your Windows account. Saving again replaces it.", window.GrantStatusText.Text);
        var list = AgentListRequests(scene).Single();
        Assert.Equal(("POST", "state=managed&limit=200", "grant-secret"), (list.Method, list.Query, Text(Body(list), "grant_secret")));
    });

    [Fact]
    public void TheWorkerHostsTabListsEachHostFromItsOwnLatestStatus() => sta.Run(() =>
    {
        var seen = DateTimeOffset.UtcNow.ToString("O");
        using var scene = OpenAdmin(arrange: bus =>
        {
            bus.AgentsJson = $$"""
                [{"id":"a1","name":"host-office1-host","description":"","host":"office1","last_seen_at":"{{seen}}"},
                 {"id":"a2","name":"host-lab2-host","description":"","host":"lab2","last_seen_at":null},
                 {"id":"a3","name":"prox-manager","description":"","host":"pve1","last_seen_at":"{{seen}}"}]
                """;
            bus.On("GET /api/mobile/snapshot", request => StaWindowAdminBus.Ok(request.Query.Contains("agent=host-office1-host")
                ? """
                  [{"seq":7,"channel":"worker-hosts","agent_name":"host-office1-host","body":"host=office1 busy=1/2","kind":"status","created_at":"2026-11-24T10:00:00Z","reply_to":null,
                    "metadata":{"sb_host_status":{"v":1,"host":"office1","agent":"host-office1-host","version":"1.4.0","state":"online","account":"sbworker",
                      "engines":[{"name":"claude","signed_in":true}],"workers":{"busy":1,"max":2},"warnings":["not-dedicated"]}}}]
                  """
                : "[]"));
        });
        var window = scene.Window;
        Assert.Equal(Visibility.Collapsed, window.AdminHostsPanel.Visibility);

        window.ShowAdminPlace(AdminPlace.Hosts);
        StaWindowAdminScene.Until(() => window.AdminHostsSummary.Text.Length > 0, "the worker hosts");

        Assert.Equal(Visibility.Visible, window.AdminHostsPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminReasonCard.Visibility);
        var rows = ((IEnumerable<HostRow>)window.AdminHostList.ItemsSource).ToList();
        Assert.Equal(["lab2", "office1"], rows.Select(row => row.Name));
        Assert.Equal(["NOT RESPONDING", "ONLINE"], rows.Select(row => row.StateLabel));
        Assert.Equal("1 of 2 workers busy  ·  version 1.4.0  ·  claude signed in  ·  runs as sbworker", rows[1].Meta);
        Assert.Equal(HostsLogic.WarningText("not-dedicated"), rows[1].Alerts);
        Assert.Equal("2 hosts, 1 not responding, 1 needing attention.", window.AdminHostsSummary.Text);
        Assert.Equal(("2 need a look", true), (NavItem(window, AdminPlace.Hosts).Figure, NavItem(window, AdminPlace.Hosts).IsWarning));
        Assert.All(rows, row => Assert.False(row.HasJoined));
        Assert.Contains(scene.Bus.RequestsTo("GET /api/mobile/snapshot"), request => request.Query == "limit=20&agent=host-lab2-host");

        scene.Bus.AgentsJson = "[]";
        StaWindowAdminScene.ClickAndWait(window.AdminHostsReload);
        Assert.Equal("No worker hosts yet. A host appears here once it has joined the bus.", window.AdminHostsSummary.Text);
        Assert.Equal(("0", false), (NavItem(window, AdminPlace.Hosts).Figure, NavItem(window, AdminPlace.Hosts).IsWarning));
    });

    [Fact]
    public void AHostThatJoinedWithACodeShowsTheCodeToCompare() => sta.Run(() =>
    {
        using var scene = OpenAdmin(arrange: bus =>
        {
            bus.AgentsJson = """[{"id":"3b283d99-7521-4216-aceb-d39e6b5d5402","name":"host-office1-host","description":"","host":"office1","last_seen_at":null}]""";
            bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok(
                """[{"id":"s1","name":"host-office1","agent_name_prefix":"host-office1","status":"enabled","version":1,"actions":[],"host_redeem_request_id":"11111111-2222-4333-8444-555555555555","host_redeemed_from":"10.0.0.5","host_redeemed_at":"2026-11-24T10:00:00Z"}]"""));
        });
        var window = scene.Window;

        window.ShowAdminPlace(AdminPlace.Hosts);
        StaWindowAdminScene.Until(() => window.AdminHostsSummary.Text.Length > 0, "the worker hosts");

        var row = Assert.Single((IEnumerable<HostRow>)window.AdminHostList.ItemsSource);
        Assert.Equal("Confirmation code 6be98e36, redeemed from 10.0.0.5. It must match the code the installer printed on that PC.", row.Joined);
    });

    [Fact]
    public void AnOlderBusStillListsHostsWithoutConfirmationCodes() => sta.Run(() =>
    {
        using var scene = OpenAdmin(modernBus: false, arrange: bus =>
            bus.AgentsJson = """[{"id":"a1","name":"host-office1-host","description":"","host":"office1","last_seen_at":null}]""");
        var window = scene.Window;

        window.ShowAdminPlace(AdminPlace.Hosts);
        StaWindowAdminScene.Until(() => window.AdminHostsSummary.Text.Length > 0, "the worker hosts");

        var row = Assert.Single((IEnumerable<HostRow>)window.AdminHostList.ItemsSource);
        Assert.Equal(("office1", false), (row.Name, row.HasJoined));
    });

    /// <summary>
    /// Three hosts: office1 is well and in the fleet; lab2 is marked but silent; new3 answers, is not
    /// marked yet and joined with a host code, so it waits to be added to the fleet.
    /// </summary>
    private static StaWindowAdminScene OpenThreeHosts()
    {
        var seen = DateTimeOffset.UtcNow.ToString("O");
        var scene = OpenAdmin(arrange: bus =>
        {
            bus.AgentsJson = $$"""
                [{"id":"a1","name":"host-office1-host","description":"","host":"office1","last_seen_at":"{{seen}}"},
                 {"id":"a2","name":"host-lab2-host","description":"","host":"lab2","last_seen_at":null},
                 {"id":"a3","name":"host-new3-host","description":"","host":"new3","last_seen_at":"{{seen}}"}]
                """;
            bus.On("GET /api/mobile/hosts/status", _ => StaWindowAdminBus.Ok("""
                {"now":"2026-12-04T10:00:00Z","hosts":[
                  {"agent_id":"a1","agent":"host-office1-host","marked_at":"x","received_at":null,"snapshot":null},
                  {"agent_id":"a2","agent":"host-lab2-host","marked_at":"x","received_at":null,"snapshot":null}]}
                """));
            bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok(
                """[{"id":"s3","name":"host-new3","agent_name_prefix":"host-new3","status":"enabled","version":1,"actions":[],"host_redeem_request_id":"11111111-2222-4333-8444-555555555555","host_redeemed_from":"10.0.0.7","host_redeemed_at":"2026-12-04T09:00:00Z"}]"""));
            bus.On("GET /api/mobile/snapshot", request => StaWindowAdminBus.Ok(
                request.Query.Contains("agent=host-office1-host") ? HostStatusMessage("host-office1-host", "office1", "online", ""","fleet":{"serial":5}""")
                : request.Query.Contains("agent=host-new3-host") ? HostStatusMessage("host-new3-host", "new3", "needs-fleet", string.Empty)
                : "[]"));
        });
        scene.Window.ShowAdminPlace(AdminPlace.Hosts);
        StaWindowAdminScene.Until(() => scene.Window.AdminHostsSummary.Text.Length > 0, "the worker hosts");
        return scene;
    }

    private static string HostStatusMessage(string agent, string host, string state, string more) =>
        $$"""[{"seq":7,"channel":"worker-hosts","agent_name":"{{agent}}","body":"host={{host}}","kind":"status","created_at":"2026-12-04T10:00:00Z","reply_to":null,"metadata":{"sb_host_status":{"v":1,"host":"{{host}}","agent":"{{agent}}","version":"1.4.0","state":"{{state}}","account":"sbworker","engines":[{"name":"claude","signed_in":true}],"workers":{"busy":1,"max":2}"""
        + more + "}}}]";

    private static List<HostRow> ShownHosts(MainWindow window) => ((IEnumerable<HostRow>)window.AdminHostList.ItemsSource).ToList();

    private static HostRow ChosenHost(MainWindow window) => Assert.IsType<HostRow>(window.AdminHostDetail.DataContext);

    private static Visibility Shown(FrameworkElement action) => ((FrameworkElement)action.Parent).Visibility;

    [Fact]
    public void TheHostsThatNeedALookComeFirstEachOnOneLine() => sta.Run(() =>
    {
        using var scene = OpenThreeHosts();
        var window = scene.Window;

        Assert.Equal(["lab2", "new3", "office1"], ShownHosts(window).Select(row => row.Name));
        var groups = CollectionViewSource.GetDefaultView(window.AdminHostList.ItemsSource).Groups.Cast<CollectionViewGroup>();
        Assert.Equal([("Needs a look", 2), ("All well", 1)], groups.Select(group => ((string)group.Name, group.ItemCount)));
        Assert.Equal("1 of 2 workers busy  ·  in the fleet, serial 5", ShownHosts(window)[2].Brief);
        Assert.Equal("not marked as a host  ·  waiting to join the fleet", ShownHosts(window)[1].Brief);
        Assert.Equal("office1, ONLINE, 1 of 2 workers busy  ·  in the fleet, serial 5", ShownHosts(window)[2].AutomationName);
        Assert.Equal(("2 need a look", true), (NavItem(window, AdminPlace.Hosts).Figure, NavItem(window, AdminPlace.Hosts).IsWarning));

        // The find box keeps a host while every word typed is somewhere in what it reported.
        window.AdminHostsFind.Text = "SERIAL 5";
        Assert.Equal(["office1"], ShownHosts(window).Select(row => row.Name));
        Assert.Equal(string.Empty, window.AdminHostsNoMatch.Text);
        window.AdminHostsFind.Text = "nowhere";
        Assert.Empty(ShownHosts(window));
        Assert.Equal(HostsListLogic.NoMatch(3, 0, "nowhere"), window.AdminHostsNoMatch.Text);
        Assert.Equal(Visibility.Collapsed, window.AdminHostDetail.Visibility);
        window.AdminHostsFind.Text = string.Empty;
        Assert.Equal(3, ShownHosts(window).Count);
    });

    [Fact]
    public void ChoosingAHostShowsItsDetailsAndOnlyTheActionsThatApply() => sta.Run(() =>
    {
        using var scene = OpenThreeHosts();
        var window = scene.Window;

        // The first that needs a look is chosen to begin with: lab2 is marked and joined no other way.
        Assert.Equal(Visibility.Visible, window.AdminHostDetail.Visibility);
        Assert.Equal("lab2", ChosenHost(window).Name);
        StaWindowAdminScene.Until(() => Shown(window.AdminHostJoinButton) == Visibility.Collapsed, "lab2's actions");
        Assert.Equal((Visibility.Visible, "No longer a host"), (Shown(window.AdminHostMarkButton), window.AdminHostMarkButton.Content));

        window.AdminHostList.SelectedItem = ShownHosts(window).Single(row => row.Name == "new3");
        Assert.Equal("new3", ChosenHost(window).Name);
        StaWindowAdminScene.Until(() => Shown(window.AdminHostJoinButton) == Visibility.Visible, "new3's actions");
        Assert.Equal((Visibility.Visible, "Mark as host"), (Shown(window.AdminHostMarkButton), window.AdminHostMarkButton.Content));
        Assert.Same(ChosenHost(window), window.AdminHostJoinButton.Tag);
        Assert.StartsWith("Confirmation code ", ChosenHost(window).Joined);
        Assert.Contains(new HostFact("Marked as host", "no"), ChosenHost(window).Facts);

        window.AdminHostList.SelectedItem = ShownHosts(window).Single(row => row.Name == "office1");
        Assert.Equal(
            [new("Bus name", "host-office1-host"), new("Marked as host", "yes"), new("Workers", "1 of 2 busy"), new("Version", "1.4.0"),
             new("Agent programs", "claude signed in"), new("Runs as", "sbworker"), new("Fleet serial", "5")],
            ChosenHost(window).Facts);
        StaWindowAdminScene.Until(() => Shown(window.AdminHostJoinButton) == Visibility.Collapsed, "office1's actions");
        Assert.Equal(Visibility.Visible, Shown(window.AdminHostMarkButton));
        // Neither action takes the typed audit reason, so the shared reason card stays away from Hosts.
        Assert.Equal(Visibility.Collapsed, window.AdminReasonCard.Visibility);

        // The owner's choice survives a reload.
        StaWindowAdminScene.ClickAndWait(window.AdminHostsReload);
        Assert.Equal("office1", ChosenHost(window).Name);

        window.ShowAdminPlace(AdminPlace.Agents);
        Assert.Equal(Visibility.Visible, window.AdminReasonCard.Visibility);
    });

    [Fact]
    public void TheDetailsSitBesideTheListWhenThereIsRoomAndUnderItWhenNot() => sta.Run(() =>
    {
        using var scene = OpenThreeHosts();
        var window = scene.Window;

        window.LayOutAdminHosts(HostsLogic.SideBySideFrom - 1);
        Assert.Equal((0, 1, 0d), (Grid.GetColumn(window.AdminHostDetail), Grid.GetRow(window.AdminHostDetail), window.AdminHostsDetailColumn.Width.Value));

        window.LayOutAdminHosts(HostsLogic.SideBySideFrom);
        Assert.Equal((1, 0, HostsListLogic.DetailWidth), (Grid.GetColumn(window.AdminHostDetail), Grid.GetRow(window.AdminHostDetail), window.AdminHostsDetailColumn.Width.Value));
    });

    private const string HostSignerLines =
        "owner namespaces=\"strugglebus-fleet,strugglebus-host-command\" sk-ssh-ed25519@openssh.com AAAAC3NzaC1lZDI1NTE5AAAAIGtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtl key-a\n" +
        "backup namespaces=\"strugglebus-fleet,strugglebus-host-command\" sk-ssh-ed25519@openssh.com AAAAC3NzaC1lZDI1NTE5AAAAIGtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtl key-b";
    private const string HostCode = "sbhe1_A1b2C3d4E5f6G7h8I9j0K-_zzzzzzzzzzzzzzzzzzzzY_x-W9v8u7t6s5r4q3p2onm";

    private static void FillAddHost(MainWindow window)
    {
        window.ShowAdminPlace(AdminPlace.AddHost);
        window.HostName.Text = "Office1";
        window.HostSigners.Text = HostSignerLines;
        window.HostRemotes.Text = "https://github.com/acme/";
        window.HostReason.Text = "new worker host";
    }

    [Fact]
    public void AddingAHostMintsACodeAndSavesTheDataFileTheInstallerReads() => sta.Run(() =>
    {
        var path = Path.Combine(Path.GetTempPath(), $"sbhost-{Guid.NewGuid():N}.json");
        try
        {
            using var scene = OpenAdmin();
            var window = scene.Window;
            scene.Platform.HostFilePath = path;
            scene.Bus.On("POST /api/mobile/enrollments/hosts", _ => StaWindowAdminBus.Ok(
                "{\"host_prefix\":\"host-office1\",\"expires_at\":\"2099-01-01T00:00:00Z\",\"code_issued\":true,\"code\":\"" + HostCode + "\"}"));
            FillAddHost(window);
            Assert.Equal(Visibility.Visible, window.AdminAddHostPanel.Visibility);
            Assert.Equal("It will join the bus as host-office1", window.HostNameFeedback.Text);
            // The labels sit clear of their boxes and use the normal text colour.
            foreach (var box in new[] { window.HostEngineClaude, window.HostEngineCopilot, window.HostDedicated })
            {
                Assert.NotNull(box.ContentTemplate);
                Assert.Same(window.FindResource("Fg"), box.Foreground);
            }

            StaWindowAdminScene.ClickAndWait(window.HostCreateButton);

            Assert.Equal(["Create a one-time code for worker host host-office1"], scene.Platform.HelloPrompts);
            Assert.Equal([HostEnrolFile.FileName], scene.Platform.SuggestedHostFileNames);
            var request = scene.Bus.RequestsTo("POST /api/mobile/enrollments/hosts").Single();
            Assert.Equal("host-office1", Text(Body(request), "host_prefix"));
            Assert.Equal("new worker host", Text(Body(request), "reason"));

            var file = File.ReadAllBytes(path);
            var text = System.Text.Encoding.ASCII.GetString(file);
            Assert.StartsWith("{\"v\":1,\"written_at\":\"", text);
            Assert.Contains("\"device\":\"" + StaWindowAdminBus.DeviceLabel + "\"", text);
            Assert.Contains("\"host_prefix\":\"host-office1\",\"enrol_code\":\"" + HostCode + "\",\"engines\":[\"claude\"],\"dedicated\":true,", text);
            Assert.EndsWith("\"fleet_source\":\"bus\",\"remotes\":[\"https://github.com/acme/\"]}\n", text);

            // The installer is saved beside the data file, unchanged.
            var bootstrapPath = Path.Combine(Path.GetDirectoryName(path)!, AddHostLogic.BootstrapFileName);
            Assert.Equal(AddHostLogic.Bootstrap(), File.ReadAllBytes(bootstrapPath));
            File.Delete(bootstrapPath);
            Assert.Contains(HostEnrolFile.Sha256(AddHostLogic.Bootstrap()), window.HostResult.Text);

            Assert.Equal(Visibility.Visible, window.HostResultPanel.Visibility);
            Assert.Contains($"Data file digest:  {HostEnrolFile.Digest(file)}", window.HostResult.Text);
            Assert.DoesNotContain(HostCode, window.HostResult.Text);
            Assert.Equal("", window.HostName.Text);
        }
        finally
        {
            File.Delete(path);
        }
    });

    [Fact]
    public void ABadAddHostFormIsRefusedBeforeAnythingIsAskedOfTheBus() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        scene.Platform.HostFilePath = Path.Combine(Path.GetTempPath(), "never-written.json");
        FillAddHost(window);
        window.HostSigners.Text = string.Empty;

        StaWindowAdminScene.ClickAndWait(window.HostCreateButton);

        Assert.Contains("needs a hardware key registered", scene.Notice);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Platform.SuggestedHostFileNames);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/enrollments/hosts"));
        Assert.Equal(Visibility.Collapsed, window.HostResultPanel.Visibility);
    });

    [Fact]
    public void ATakenHostNameIsCheckedWithTheBusAndTheFreeNameAcceptedWithOneClick() => sta.Run(() =>
    {
        using var scene = OpenAdmin(arrange: bus => bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok("""
            [{"id":"h1","name":"host-office1-host","description":"","host":"","state":"retired","credential_epoch":2,
              "last_seen_at":null,"retired_at":"2026-12-02T12:00:00Z","actions":[]}]
            """)));
        var window = scene.Window;
        FillAddHost(window);
        StaWindowAdminScene.Until(() => window.HostNameOffer.Visibility == Visibility.Visible, "the free name to be offered");

        Assert.StartsWith("host-office1 was used before (retired ", window.HostNameFeedback.Text);
        Assert.EndsWith("Names can't be reused, so this host can be host-office1-2.", window.HostNameFeedback.Text);
        Assert.Equal("Use host-office1-2", window.HostNameOffer.Content);

        window.HostNameOffer_Click(window.HostNameOffer, new RoutedEventArgs());

        Assert.Equal("host-office1-2", window.HostName.Text);
        StaWindowAdminScene.Until(() => window.HostNameOffer.Visibility == Visibility.Collapsed, "the offer to go");
        Assert.Equal("It will join the bus as host-office1-2", window.HostNameFeedback.Text);
    });

    [Fact]
    public void AHostNameTheBusCannotCheckIsSaidAndTheFormStillWorks() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        scene.Bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Fail(503, "unavailable"));
        scene.Bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Fail(503, "unavailable"));
        var window = scene.Window;
        FillAddHost(window);
        StaWindowAdminScene.Until(() => window.HostNameFeedback.Text.EndsWith(AddHostLogic.CouldNotCheck, StringComparison.Ordinal), "the name check");

        Assert.Equal(Visibility.Collapsed, window.HostNameOffer.Visibility);
        // The names are read again only when asked; a list still unreadable is said so.
        var reads = scene.Bus.RequestsTo("GET /api/mobile/admin/agents").Count;
        scene.Bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok("[]"));
        window.HostNameRecheck_Click(window.HostNameRecheck, new RoutedEventArgs());
        StaWindowAdminScene.Until(() => window.HostNameFeedback.Text.EndsWith(AddHostLogic.CouldNotFullyCheck, StringComparison.Ordinal), "the name to be checked again");
        Assert.Equal(reads + 1, scene.Bus.RequestsTo("GET /api/mobile/admin/agents").Count);

        scene.Platform.HostFilePath = null;
        StaWindowAdminScene.ClickAndWait(window.HostCreateButton);
        Assert.Equal([HostEnrolFile.FileName], scene.Platform.SuggestedHostFileNames);
    });

    [Fact]
    public void CancellingTheSaveOrABusWithoutHostCodesLeavesNothingBehind() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        FillAddHost(window);
        window.HostFleetEither.IsChecked = true;

        // The operator cancels the save dialog: no Windows Hello, no code.
        StaWindowAdminScene.ClickAndWait(window.HostCreateButton);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/enrollments/hosts"));

        // A bus that predates host codes answers 404.
        var path = Path.Combine(Path.GetTempPath(), $"sbhost-{Guid.NewGuid():N}.json");
        scene.Platform.HostFilePath = path;
        StaWindowAdminScene.ClickAndWait(window.HostCreateButton);

        Assert.Equal(AddHostLogic.BusTooOld, scene.Notice);
        Assert.False(File.Exists(path));
        Assert.Equal(Visibility.Collapsed, window.HostResultPanel.Visibility);
    });

    [Fact]
    public void AnOlderBusOnlyOffersContainmentFromTheLiveRoster() => sta.Run(() =>
    {
        using var scene = OpenAdmin(modernBus: false, arrange: bus =>
            bus.AgentsJson = """[{"id":"a1","name":"prox-manager","description":"","host":"pve1","last_seen_at":null}]""");
        var window = scene.Window;

        Assert.Equal(AdminFlow.LegacyAgents, window.AdminAgentsSummary.Text);
        Assert.Equal(AdminFlow.LegacyLists, window.AdminDevicesSummary.Text);
        Assert.Equal(AdminFlow.LegacyLists, window.AdminSpnSummary.Text);
        Assert.Equal(Visibility.Collapsed, window.AdminShowRetired.Visibility);
        var agent = Assert.Single(Rows(window.AdminAgentList));
        Assert.Equal(("prox-manager", true, "block-agent"), (agent.Name, agent.Legacy, agent.Actions.Single().Action));
        var device = Assert.Single(Rows(window.AdminDeviceList));
        Assert.Equal((StaWindowAdminBus.DeviceLabel, true, "revoke-device"), (device.Name, device.IsThisDevice, device.Actions.Single().Action));
        Assert.Empty(Rows(window.AdminSpnList));
    });

    [Fact]
    public void TypingInTheAgentFilterNarrowsTheListAndSaysSo() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;

        window.AdminAgentFilter.Text = "retired";

        Assert.Equal(["old-runner"], Rows(window.AdminAgentList).Select(row => row.Name));
        Assert.Equal("1 of 2 agents match. Of all 2: 0 made by service principals, 2 enrolled by an operator.", window.AdminAgentsSummary.Text);
    });

    [Fact]
    public void ShowRetiredAsksTheBusForEveryAgent() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;

        window.AdminShowRetired.IsChecked = true;
        StaWindowAdminScene.Until(() => scene.Bus.RequestsTo("GET /api/mobile/admin/service-principals").Count == 2, "the lists to reload");

        Assert.Equal("state=all&limit=200", scene.Bus.RequestsTo("POST /api/mobile/admin/agents")[^1].Query);
    });

    [Fact]
    public void ReloadFetchesTheListsAgain() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        scene.Bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok("[]"));

        Press(scene.Window.AdminReload_Click);

        Assert.Equal("No service principals. Create one on Enroll someone new.", scene.Window.AdminSpnSummary.Text);
        Assert.Equal(2, AgentListRequests(scene).Count);
    });

    [Fact]
    public void EachTabShowsItsOwnPanelAndOnlySomeShareTheAuditReason() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        (AdminPlace Place, FrameworkElement Panel, bool SharesReason)[] tabs =
        [
            (AdminPlace.Devices, window.AdminDevicesPanel, true),
            (AdminPlace.ServicePrincipals, window.AdminSpnPanel, true),
            (AdminPlace.Enroll, window.AdminEnrollPanel, false),
            (AdminPlace.Access, window.AdminAccessPanel, true),
            (AdminPlace.Export, window.AdminExportPanel, false),
            (AdminPlace.Agents, window.AdminAgentsPanel, true)
        ];

        foreach (var (place, panel, sharesReason) in tabs)
        {
            window.ShowAdminPlace(place);

            Assert.All(tabs, other => Assert.Equal(other.Panel == panel ? Visibility.Visible : Visibility.Collapsed, other.Panel.Visibility));
            Assert.Equal(sharesReason ? Visibility.Visible : Visibility.Collapsed, window.AdminReasonCard.Visibility);
        }
        Assert.Single(AgentListRequests(scene));
    });

    // ---- Who created each agent --------------------------------------------------------------

    private const string AgentsWithCreatorsJson = """
        [{"id":"a1","name":"prox-manager","description":"","host":"pve1","state":"enabled","credential_epoch":3,"last_seen_at":null,
          "actions":[],"creator_principal_type":"spn","creator_principal_id":"s1"},
         {"id":"a2","name":"old-runner","description":"","host":"","state":"retired","credential_epoch":9,"last_seen_at":null,
          "actions":[],"creator_principal_type":null,"creator_principal_id":null},
         {"id":"a3","name":"desk-agent","description":"","host":"","state":"enabled","credential_epoch":1,"last_seen_at":null,
          "actions":[],"creator_principal_type":"remote-admin","creator_principal_id":"device-1"}]
        """;

    private static (string Name, string CreatedBy, string Detail)[] Creators(MainWindow window) =>
        Rows(window.AdminAgentList).Select(row => (row.Name, row.CreatedBy, row.CreatedByDetail)).ToArray();

    [Fact]
    public void WithOperatorAccessEachAgentSaysWhoCreatedIt() => sta.Run(() =>
    {
        using var scene = OpenAdmin(arrange: bus => bus.On("POST /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok(AgentsWithCreatorsJson)));
        var window = scene.Window;

        Assert.Equal(
            [("desk-agent", "Operator enrollment", "An operator enrolled this agent from another computer or device (remote admin)."),
             ("prox-manager", "Service principal: nightly-audit", "The service principal nightly-audit created this agent. Its id is s1."),
             ("old-runner", "Not recorded", "The bus holds no record of who created this agent.")],
            Creators(window));
        Assert.All(Rows(window.AdminAgentList), row => Assert.True(row.HasCreatedBy));
        Assert.Equal("3 agents, 1 no longer active. 1 made by a service principal, 2 enrolled by an operator.", window.AdminAgentsSummary.Text);
        Assert.Equal(Visibility.Visible, window.AdminCreatorFilter.Visibility);
        Assert.Equal("2", NavItem(window, AdminPlace.Agents).Figure);
        Assert.Empty(scene.Bus.RequestsTo("GET /api/mobile/admin/agents"));
        Assert.Equal(string.Empty, scene.Notice);
        Assert.DoesNotContain("grant-secret", window.AdminAgentsSummary.Text + string.Concat(Creators(window).Select(row => row.Detail)));

        window.AdminAgentFilter.Text = "service principal";

        Assert.Equal(["prox-manager"], Rows(window.AdminAgentList).Select(row => row.Name));
    });

    [Fact]
    public void TheCreatorFilterCombinesWithTheFindBoxAndSaysHowManyAreShown() => sta.Run(() =>
    {
        using var scene = OpenAdmin(arrange: bus => bus.On("POST /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok(AgentsWithCreatorsJson)));
        var window = scene.Window;
        Assert.Equal(["All", "Made by a service principal", "Enrolled by an operator"],
            window.AdminCreatorFilter.Items.Cast<CreatorFilterChoice>().Select(choice => choice.Label));

        window.AdminCreatorFilter.SelectedIndex = 1;

        Assert.Equal(["prox-manager"], Rows(window.AdminAgentList).Select(row => row.Name));
        Assert.Equal("1 of 3 agents match. Of all 3: 1 made by a service principal, 2 enrolled by an operator.", window.AdminAgentsSummary.Text);

        window.AdminCreatorFilter.SelectedIndex = 2;

        Assert.Equal(["desk-agent", "old-runner"], Rows(window.AdminAgentList).Select(row => row.Name));

        window.AdminAgentFilter.Text = "operator";

        Assert.Equal(["desk-agent"], Rows(window.AdminAgentList).Select(row => row.Name));

        window.AdminCreatorFilter.SelectedIndex = 0;
        window.AdminAgentFilter.Text = "nightly-audit";

        Assert.Equal(["prox-manager"], Rows(window.AdminAgentList).Select(row => row.Name));
    });

    [Fact]
    public void AnOlderBusIsAskedWithTheGetForTheRestOfTheSessionAndSaysSoOnce() => sta.Run(() =>
    {
        using var scene = OpenAdmin(arrange: bus => bus.On("POST /api/mobile/admin/agents", _ => StaWindowAdminBus.UnknownRoute()));
        var window = scene.Window;

        Assert.Equal("2 agents, 1 no longer active. Created by: Needs bus 0.2.79.", window.AdminAgentsSummary.Text);
        Assert.Equal(Visibility.Collapsed, window.AdminCreatorFilter.Visibility);
        Assert.All(Rows(window.AdminAgentList), row => Assert.False(row.HasCreatedBy));
        Assert.Equal(["prox-manager", "old-runner"], Rows(window.AdminAgentList).Select(row => row.Name));
        Assert.Equal(string.Empty, scene.Notice);

        Press(window.AdminReload_Click);

        Assert.Single(scene.Bus.RequestsTo("POST /api/mobile/admin/agents"));
        Assert.Equal(2, scene.Bus.RequestsTo("GET /api/mobile/admin/agents").Count);
        Assert.Equal("2 agents, 1 no longer active. Created by: Needs bus 0.2.79.", window.AdminAgentsSummary.Text);
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void WithoutOperatorAccessTheGetIsUsedAndNoCreatorIsShown() => sta.Run(() =>
    {
        using var scene = OpenAdmin(withGrant: false);
        var window = scene.Window;

        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/admin/agents"));
        Assert.Single(scene.Bus.RequestsTo("GET /api/mobile/admin/agents"));
        Assert.All(Rows(window.AdminAgentList), row => Assert.Equal((false, ""), (row.HasCreatedBy, row.CreatedBy)));
        Assert.Equal("2 agents, 1 no longer active.", window.AdminAgentsSummary.Text);
        Assert.Equal(Visibility.Collapsed, window.AdminCreatorFilter.Visibility);
    });

    // ---- The list down the side ---------------------------------------------------------------

    [Fact]
    public void TheListShowsTheGroupsInOrderWithWhatTheAppAlreadyKnows() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        var view = (System.ComponentModel.ICollectionView)window.AdminNavList.ItemsSource;

        Assert.Equal(AdminNavLogic.Groups(), view.Groups.Cast<CollectionViewGroup>().Select(group => (string)group.Name));
        Assert.Equal(KeyboardNavigationMode.Once, KeyboardNavigation.GetTabNavigation(window.AdminNavList));
        Assert.Equal(AdminPlace.Agents, window.ChosenAdminPlace);
        Assert.Equal("Admin > Who is on the bus", window.AdminWhere.Text);
        Assert.Equal("Agents", window.AdminPlaceTitle.Text);
        // One agent is enabled and one retired; both devices and the one service principal are listed.
        Assert.Equal("1", NavItem(window, AdminPlace.Agents).Figure);
        Assert.Equal("Devices, 2", NavItem(window, AdminPlace.Devices).AutomationName);
        Assert.Equal("1", NavItem(window, AdminPlace.ServicePrincipals).Figure);
        Assert.Equal(FleetPublishLogic.Signers(window.HostSigners.Text).Count.ToString(), NavItem(window, AdminPlace.SigningKeys).Figure);
        // Nothing is known yet about the hosts, so they show nothing rather than a zero.
        Assert.Equal("", NavItem(window, AdminPlace.Hosts).Figure);
        Assert.Equal("", NavItem(window, AdminPlace.Enroll).Figure);
    });

    [Fact]
    public void ChoosingAnItemOpensItsPanelAndTheDropDownFollows() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;

        window.AdminNavList.SelectedItem = NavItem(window, AdminPlace.Export);

        Assert.Equal(AdminPlace.Export, window.ChosenAdminPlace);
        Assert.Equal(Visibility.Visible, window.AdminExportPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminAgentsPanel.Visibility);
        Assert.Equal("Admin > Records", window.AdminWhere.Text);
        Assert.Same(NavItem(window, AdminPlace.Export), window.AdminNavDrop.SelectedItem);

        // Choosing the same item again changes nothing; the choice stays while the app runs.
        window.AdminNav_SelectionChanged(window.AdminNavList, null!);
        window.AdminNav_SelectionChanged(new Button(), null!);
        window.MonitorNav.IsChecked = true;
        window.AdminNav.IsChecked = true;
        Assert.Equal(AdminPlace.Export, window.ChosenAdminPlace);
    });

    [Fact]
    public void ANarrowPageSwapsTheListForADropDownThatWorksTheSame() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;

        window.ShowAdminNavFor(AdminNavLogic.DropDownBelow - 1);
        Assert.Equal(Visibility.Collapsed, window.AdminNavSide.Visibility);
        Assert.Equal(Visibility.Visible, window.AdminNavDrop.Visibility);

        window.AdminNavDrop.SelectedItem = NavItem(window, AdminPlace.SigningKeys);
        Assert.Equal(AdminPlace.SigningKeys, window.ChosenAdminPlace);
        Assert.Equal(Visibility.Visible, window.AdminSecurityPanel.Visibility);
        Assert.Equal("Admin > Keeping it safe", window.AdminWhere.Text);
        Assert.Same(NavItem(window, AdminPlace.SigningKeys), window.AdminNavList.SelectedItem);

        window.ShowAdminNavFor(AdminNavLogic.DropDownBelow);
        Assert.Equal(Visibility.Visible, window.AdminNavSide.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminNavDrop.Visibility);
    });

    [Fact]
    public void ATabOpenedBeforeTheListsLoadedLoadsThem() => sta.Run(() =>
    {
        using var scene = new StaWindowAdminScene().Enroll();
        ServeManagementLists(scene.Bus);
        scene.Open();
        var window = scene.Window;

        window.ShowAdminPlace(AdminPlace.Devices);
        StaWindowAdminScene.Until(() => window.AdminDevicesSummary.Text.Length > 0, "the Admin lists");

        Assert.Equal("2 devices.", window.AdminDevicesSummary.Text);
    });

    // ---- Direct row actions ------------------------------------------------------------------

    [Fact]
    public void BlockingAnAgentIsReviewedConfirmedWithHelloAndThenSent() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        AnswerControl(scene.Bus, "POST /api/mobile/admin/agents/a1/control", "prox-manager");
        window.ActionReason.Text = "  incident 12  ";

        Press(window, ActionOn(window.AdminAgentList, "prox-manager", "block"));

        Assert.Equal(string.Empty, scene.Notice);
        Assert.Equal(("TARGET\nagent prox-manager\n\nACTION\nBlock\n\nEFFECT\nBlock this agent.\n\nContinue to Windows Hello?", "Review operator action"),
            scene.Platform.Confirmations.Single());
        Assert.Equal(["Block agent prox-manager"], scene.Platform.HelloPrompts);
        var sent = Body(scene.Bus.RequestsTo("POST /api/mobile/admin/agents/a1/control").Single());
        Assert.Equal(("block", "prox-manager", 3, "incident 12", "grant-secret"),
            (Text(sent, "action"), Text(sent, "expected_name"), sent.GetProperty("expected_credential_epoch").GetInt32(), Text(sent, "reason"), Text(sent, "grant_secret")));
        Assert.Equal("prox-manager: Done.", window.AdminResult.Text);
        Assert.Equal(Visibility.Visible, window.AdminResultPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.EnrollResultPanel.Visibility);
        Assert.Equal(2, AgentListRequests(scene).Count);
    });

    [Fact]
    public void RetiringAnAgentThatIsNotAHostIsTheUsualReviewAndLeavesTheFleetAlone() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        AnswerControl(scene.Bus, "POST /api/mobile/admin/agents/a1/control", "prox-manager");
        window.ActionReason.Text = "decommissioned";

        Press(window, ActionOn(window.AdminAgentList, "prox-manager", "retire"));

        Assert.Empty(scene.Platform.Choices);
        Assert.Equal("Review operator action", scene.Platform.Confirmations.Single().Caption);
        Assert.DoesNotContain(AdminFlow.HostInFleet, scene.Platform.Confirmations.Single().Message);
        Assert.Equal("retire", Text(Body(scene.Bus.RequestsTo("POST /api/mobile/admin/agents/a1/control").Single()), "action"));
        Assert.Equal("prox-manager: Done.", window.AdminResult.Text);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/site-documents/fleet"));
        Assert.Equal(2, AgentListRequests(scene).Count);
    });

    [Fact]
    public void RotatingAServicePrincipalShowsItsNewSecretOnce() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        AnswerControl(scene.Bus, "POST /api/mobile/admin/service-principals/s1/control", "nightly-audit", secret: "new-secret-value");
        window.ActionReason.Text = "scheduled rotation";

        Press(window, ActionOn(window.AdminSpnList, "nightly-audit", "rotate"));

        Assert.Equal(["Rotate secret service principal nightly-audit"], scene.Platform.HelloPrompts);
        var sent = Body(scene.Bus.RequestsTo("POST /api/mobile/admin/service-principals/s1/control").Single());
        Assert.Equal(("rotate", "nightly-audit", 4), (Text(sent, "action"), Text(sent, "expected_name"), sent.GetProperty("expected_version").GetInt32()));
        Assert.Equal(Visibility.Visible, window.EnrollResultPanel.Visibility);
        Assert.Equal("New credential for nightly-audit", window.EnrollResultTitle.Text);
        Assert.Equal("Shown once and not saved on this PC. The previous secret no longer works.", window.EnrollResultDetail.Text);
        Assert.Equal("new-secret-value", window.EnrollResultSecret.Text);
        Assert.Equal(Visibility.Visible, window.EnrollCopyButton.Visibility);
    });

    [Fact]
    public void ADirectActionWithoutAnAuditReasonGoesNowhere() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;

        Press(window, ActionOn(window.AdminAgentList, "prox-manager", "block"));

        Assert.Equal("Enter an audit reason before requesting an action.", scene.Notice);
        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/admin/agents/a1/control"));
    });

    [Fact]
    public void ADirectActionWithoutOperatorAccessGoesNowhere() => sta.Run(() =>
    {
        using var scene = OpenAdmin(withGrant: false);
        var window = scene.Window;
        window.ActionReason.Text = "incident 12";

        Press(window, ActionOn(window.AdminAgentList, "prox-manager", "block"));

        Assert.Equal("Save operator access on Access and freeze first.", scene.Notice);
        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/admin/agents/a1/control"));
    });

    [Fact]
    public void DecliningTheReviewStopsBeforeWindowsHello() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        window.ActionReason.Text = "incident 12";
        scene.Platform.ConfirmAnswer = false;

        Press(window, ActionOn(window.AdminAgentList, "prox-manager", "block"));

        Assert.Single(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/admin/agents/a1/control"));
        Assert.Equal(string.Empty, scene.Notice);
        Assert.Equal(Visibility.Collapsed, window.AdminResultPanel.Visibility);
    });

    [Fact]
    public void WithoutWindowsHelloNothingIsSent() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        window.ActionReason.Text = "incident 12";
        scene.Platform.HelloAnswer = false;

        Press(window, ActionOn(window.AdminAgentList, "prox-manager", "block"));

        Assert.Equal(HelloNotCompleted, scene.Notice);
        Assert.Single(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/admin/agents/a1/control"));
        Assert.Equal(Visibility.Collapsed, window.AdminResultPanel.Visibility);
    });

    [Fact]
    public void ATargetThatChangedFirstIsRefusedAndTheListsAreReloaded() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        scene.Bus.On("POST /api/mobile/admin/agents/a1/control", _ => StaWindowAdminBus.Fail(409, "Agent changed."));
        window.ActionReason.Text = "incident 12";

        Press(window, ActionOn(window.AdminAgentList, "prox-manager", "block"));

        Assert.Equal("prox-manager changed before this ran, so nothing was done. The list has been reloaded.", scene.Notice);
        Assert.Equal(2, AgentListRequests(scene).Count);
        Assert.Equal(Visibility.Collapsed, window.AdminResultPanel.Visibility);
    });

    [Fact]
    public void AnyOtherRefusalIsReportedAsTheBusWordedIt() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        scene.Bus.On("POST /api/mobile/admin/agents/a1/control", _ => StaWindowAdminBus.Fail(403, "Operator grant was revoked."));
        window.ActionReason.Text = "incident 12";

        Press(window, ActionOn(window.AdminAgentList, "prox-manager", "block"));

        Assert.Equal("StruggleBus said: Operator grant was revoked.", scene.Notice);
        Assert.Single(AgentListRequests(scene));
    });

    [Fact]
    public void AClickThatCarriesNoRowActionDoesNothing() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var before = scene.Bus.Requests.Count;

        scene.Window.AdminRowAction_Click(new Button { Tag = "not an action" }, new RoutedEventArgs());
        scene.Window.AdminRowAction_Click(scene.Window, new RoutedEventArgs());
        StaWindowAdminFixture.Drain();

        Assert.Equal(string.Empty, scene.Notice);
        Assert.Empty(scene.Platform.Confirmations);
        Assert.Equal(before, scene.Bus.Requests.Count);
    });

    // ---- Server-confirmed containment --------------------------------------------------------

    [Fact]
    public void RevokingAnotherDeviceUsesTheBusConfirmationThenWindowsHello() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        AnswerContainment(scene.Bus, "old-phone");
        window.ActionReason.Text = " lost phone ";

        Press(window, ActionOn(window.AdminDeviceList, "old-phone", "revoke-device"));

        var asked = Body(scene.Bus.RequestsTo("POST /api/mobile/confirmations").Single());
        Assert.Equal(("revoke-device", "d2"), (Text(asked, "action"), Text(asked, "target_id")));
        Assert.Equal(("TARGET\nold-phone\n\nEFFECT\nContain old-phone.\n\nContinue to Windows Hello?", "Review containment action"),
            scene.Platform.Confirmations.Single());
        Assert.Equal(["Authorize: Contain old-phone."], scene.Platform.HelloPrompts);
        var sent = Body(scene.Bus.RequestsTo("POST /api/mobile/actions").Single());
        Assert.Equal(("confirm-1", "revoke-device", "d2", "grant-secret", "lost phone"),
            (Text(sent, "confirmation_id"), Text(sent, "action"), Text(sent, "target_id"), Text(sent, "grant_secret"), Text(sent, "reason")));
        Assert.Equal("Applied: Contained.", window.AdminResult.Text);
        Assert.Equal("LIVE", window.StatusText.Text);
        Assert.Equal(2, scene.Bus.RequestsTo("GET /api/mobile/admin/devices").Count);
    });

    [Fact]
    public void RevokingThisPcForgetsItsEnrollment() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        AnswerContainment(scene.Bus, "test-pc");
        window.ActionReason.Text = "retiring this PC";

        Press(window, ActionOn(window.AdminDeviceList, "test-pc", "revoke-device"));
        StaWindowAdminScene.Until(() => window.StatusText.Text == "NOT ENROLLED", "the PC to be forgotten");

        Assert.Equal("Applied: Contained.", window.AdminResult.Text);
        Assert.False(File.Exists(AppPaths.File("session.bin")));
        Assert.False(File.Exists(AppPaths.File("operator-grant.bin")));
        Assert.Equal(Visibility.Visible, window.EnrollmentPanel.Visibility);
        Assert.False(window.AdminNav.IsEnabled);
        Assert.Single(scene.Bus.RequestsTo("GET /api/mobile/admin/devices"));
    });

    [Fact]
    public void OnAnOlderBusBlockingAnAgentIsConfirmedByTheBusAndTheRosterIsFollowed() => sta.Run(() =>
    {
        using var scene = OpenAdmin(modernBus: false, arrange: bus =>
            bus.AgentsJson = """[{"id":"a1","name":"prox-manager","description":"","host":"pve1","last_seen_at":null}]""");
        var window = scene.Window;
        AnswerContainment(scene.Bus, "prox-manager");
        window.ActionReason.Text = "runaway";
        // Once blocked, the bus no longer lists the agent.
        scene.Bus.AgentsJson = "[]";

        Press(window, ActionOn(window.AdminAgentList, "prox-manager", "block-agent"));

        var asked = Body(scene.Bus.RequestsTo("POST /api/mobile/confirmations").Single());
        Assert.Equal(("block-agent", "a1"), (Text(asked, "action"), Text(asked, "target_id")));
        Assert.Equal("Applied: Contained.", window.AdminResult.Text);
        Assert.Empty(Rows(window.AdminAgentList));
        Assert.Equal(AdminFlow.LegacyAgents, window.AdminAgentsSummary.Text);
    });

    [Fact]
    public void ContainmentNeedsAnAuditReasonBeforeTheBusIsAsked() => sta.Run(() =>
    {
        using var scene = OpenAdmin();

        Press(scene.Window.Freeze_Click);

        Assert.Equal("Enter an audit reason before requesting an action.", scene.Notice);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/confirmations"));
    });

    [Fact]
    public void FreezingIsNotPerformedWhenTheReviewIsDeclinedOrHelloFails() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        AnswerContainment(scene.Bus, "all agents");
        window.ActionReason.Text = "incident 12";

        scene.Platform.ConfirmAnswer = false;
        Press(window.Freeze_Click);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Equal(string.Empty, scene.Notice);

        scene.Platform.ConfirmAnswer = true;
        scene.Platform.HelloAnswer = false;
        Press(window.Freeze_Click);
        Assert.Equal(HelloNotCompleted, scene.Notice);

        Assert.Equal(2, scene.Bus.RequestsTo("POST /api/mobile/confirmations").Count);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/actions"));
        Assert.Equal(Visibility.Collapsed, window.AdminResultPanel.Visibility);
    });

    [Fact]
    public void FreezeAndClearFreezeActOnTheWholeBus() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        window.ActionReason.Text = "incident 12";

        AnswerContainment(scene.Bus, "all agents");
        Press(window.Freeze_Click);
        Assert.Equal("Applied: Contained.", window.AdminResult.Text);

        AnswerContainment(scene.Bus, "all agents", applied: false);
        Press(window.ClearFreeze_Click);
        Assert.Equal("Not applied: Nothing to do.", window.AdminResult.Text);

        var asked = scene.Bus.RequestsTo("POST /api/mobile/confirmations").Select(Body).ToList();
        Assert.Equal([("activate-freeze", "global"), ("clear-freeze", "global")], asked.Select(body => (Text(body, "action"), Text(body, "target_id"))));
        Assert.Equal(2, scene.Platform.HelloPrompts.Count);
    });

    // ---- Operator access ---------------------------------------------------------------------

    [Fact]
    public void SavingOperatorAccessExchangesThePasswordForAGrant() => sta.Run(() =>
    {
        using var scene = OpenAdmin(withGrant: false);
        var window = scene.Window;
        scene.Bus.On("POST /api/mobile/grants", _ => StaWindowAdminBus.Ok("""{"grant_secret":"issued-grant"}"""));
        Assert.StartsWith("Not set up yet.", window.GrantStatusText.Text);
        window.OperatorPassword.Password = "correct horse";
        window.GrantReason.Text = " first setup ";

        Press(window.Grant_Click);

        var sent = Body(scene.Bus.RequestsTo("POST /api/mobile/grants").Single());
        Assert.Equal(("correct horse", "first setup"), (Text(sent, "operator_password"), Text(sent, "reason")));
        Assert.Equal(string.Empty, window.OperatorPassword.Password);
        Assert.Equal("Operator access saved for your Windows account on this PC.", window.AdminResult.Text);
        Assert.StartsWith("Operator access is saved on this PC", window.GrantStatusText.Text);
        Assert.Equal("issued-grant", BusApi.GrantStore.Load(StaWindowAdminBus.DeviceId, out _));
    });

    [Theory]
    [InlineData("", "first setup")]
    [InlineData("correct horse", "  ")]
    public void OperatorAccessNeedsAPasswordAndAReason(string password, string reason) => sta.Run(() =>
    {
        using var scene = OpenAdmin(withGrant: false);
        var window = scene.Window;
        window.OperatorPassword.Password = password;
        window.GrantReason.Text = reason;

        Press(window.Grant_Click);

        Assert.Equal("Enter the operator password and an audit reason.", scene.Notice);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/grants"));
    });

    // ---- Enrollment --------------------------------------------------------------------------

    [Fact]
    public void TheEnrollFormFollowsTheKindOfEnrollment() => sta.Run(() =>
    {
        using var scene = new StaWindowAdminScene().Open();
        var window = scene.Window;
        Assert.Equal(("Agent name", "Description (optional)", "Create onboarding package"),
            (window.EnrollNameLabel.Text, window.EnrollSecondLabel.Text, window.EnrollCreateButton.Content));
        Assert.Equal(window.FontFamily, window.EnrollSecond.FontFamily);

        window.EnrollKindSpn.IsChecked = true;
        Assert.Equal(("Service principal name", "Agent name prefix", "Create service principal"),
            (window.EnrollNameLabel.Text, window.EnrollSecondLabel.Text, window.EnrollCreateButton.Content));
        Assert.Equal(Visibility.Visible, window.EnrollSecondPanel.Visibility);
        Assert.Same(window.FindResource("Mono"), window.EnrollSecond.FontFamily);
        Assert.Equal(AdminFlow.Form(EnrollmentKind.ServicePrincipal).Hint, window.EnrollHint.Text);

        window.EnrollKindDevice.IsChecked = true;
        Assert.Equal(("Device label", "Create device enrollment"), (window.EnrollNameLabel.Text, window.EnrollCreateButton.Content));
        Assert.Equal(Visibility.Collapsed, window.EnrollSecondPanel.Visibility);

        window.EnrollKindAgent.IsChecked = true;
        Assert.Equal("Agent name", window.EnrollNameLabel.Text);
        Assert.Equal(Visibility.Visible, window.EnrollSecondPanel.Visibility);
    });

    [Fact]
    public void CreatingAnAgentEnrollmentShowsItsPackageOnce() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        scene.Bus.On("POST /api/mobile/enrollments/agents", _ => StaWindowAdminBus.Ok(
            """{"enrollment_id":"e1","agent_name":"adlab-cli-win","expires_at":"2099-01-01T00:00:00Z","package":"PACKAGE-TEXT"}"""));
        window.EnrollName.Text = " adlab-cli-win ";
        window.EnrollSecond.Text = " Lab CLI ";
        window.EnrollReason.Text = " new agent ";

        StaWindowAdminScene.ClickAndWait(window.EnrollCreateButton);

        Assert.Equal(string.Empty, scene.Notice);
        Assert.Equal(["Create an enrollment for agent adlab-cli-win"], scene.Platform.HelloPrompts);
        var sent = Body(scene.Bus.RequestsTo("POST /api/mobile/enrollments/agents").Single());
        Assert.Equal(("adlab-cli-win", "Lab CLI", "new agent", "grant-secret"),
            (Text(sent, "name"), Text(sent, "description"), Text(sent, "reason"), Text(sent, "grant_secret")));
        Assert.Equal("Onboarding package for adlab-cli-win", window.EnrollResultTitle.Text);
        Assert.Equal("PACKAGE-TEXT", window.EnrollResultSecret.Text);
        Assert.Equal(Visibility.Visible, window.EnrollResultPanel.Visibility);
        Assert.Equal((string.Empty, string.Empty), (window.EnrollName.Text, window.EnrollSecond.Text));
    });

    [Fact]
    public void AServicePrincipalTheBusAlreadyHasComesBackWithoutASecret() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        scene.Bus.On("POST /api/mobile/enrollments/service-principals", _ => StaWindowAdminBus.Ok(
            """{"name":"nightly-audit","agent_name_prefix":"audit-worker","credential_secret":null}"""));
        window.EnrollKindSpn.IsChecked = true;
        window.EnrollName.Text = "nightly-audit";
        window.EnrollSecond.Text = "audit-worker";
        window.EnrollReason.Text = "automation";

        StaWindowAdminScene.ClickAndWait(window.EnrollCreateButton);

        Assert.Equal(["Create an enrollment for service principal nightly-audit"], scene.Platform.HelloPrompts);
        var sent = Body(scene.Bus.RequestsTo("POST /api/mobile/enrollments/service-principals").Single());
        Assert.Equal(("nightly-audit", "audit-worker"), (Text(sent, "name"), Text(sent, "agent_name_prefix")));
        Assert.Equal("Service principal nightly-audit", window.EnrollResultTitle.Text);
        Assert.Equal(Visibility.Visible, window.EnrollResultPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.EnrollResultSecret.Visibility);
        Assert.Equal(Visibility.Collapsed, window.EnrollCopyButton.Visibility);
    });

    [Fact]
    public void CreatingADeviceEnrollmentShowsThePayloadToPaste() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        scene.Bus.On("POST /api/mobile/enrollments/devices", _ => StaWindowAdminBus.Ok(
            """{"device_label":"spare-laptop","expires_at":"2099-01-01T00:00:00Z","payload":"{\"version\":1}"}"""));
        window.EnrollKindDevice.IsChecked = true;
        window.EnrollName.Text = "spare-laptop";
        window.EnrollReason.Text = "second PC";

        StaWindowAdminScene.ClickAndWait(window.EnrollCreateButton);

        Assert.Equal(["Create an enrollment for device spare-laptop"], scene.Platform.HelloPrompts);
        Assert.Equal("spare-laptop", Text(Body(scene.Bus.RequestsTo("POST /api/mobile/enrollments/devices").Single()), "label"));
        Assert.Equal("Enrollment for spare-laptop", window.EnrollResultTitle.Text);
        Assert.Equal("{\"version\":1}", window.EnrollResultSecret.Text);
    });

    [Fact]
    public void AnIncompleteEnrollmentFormIsRefusedBeforeWindowsHello() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        window.EnrollReason.Text = "new agent";

        StaWindowAdminScene.ClickAndWait(window.EnrollCreateButton);

        Assert.Equal("Enter the agent name.", scene.Notice);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Equal(Visibility.Collapsed, window.EnrollResultPanel.Visibility);
    });

    [Fact]
    public void ABadNameIsExplainedWhileTypingAndRefusedBeforeWindowsHello() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        Assert.Equal(Visibility.Collapsed, window.EnrollNameFeedback.Visibility);

        window.EnrollName.Text = "buildagent";
        window.EnrollReason.Text = "new agent";

        const string problem = "Agent names need at least one hyphen, joining a project and a platform, for example adlab-cli-win.";
        Assert.Equal(Visibility.Visible, window.EnrollNameFeedback.Visibility);
        Assert.Equal(problem, window.EnrollNameFeedback.Text);

        StaWindowAdminScene.ClickAndWait(window.EnrollCreateButton);

        Assert.Equal(problem, scene.Notice);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Equal(Visibility.Collapsed, window.EnrollResultPanel.Visibility);

        window.EnrollName.Text = "build-agent";
        Assert.Equal(Visibility.Collapsed, window.EnrollNameFeedback.Visibility);
        window.EnrollName.Text = "Build Agent";
        Assert.Equal("Will be created as build-agent", window.EnrollNameFeedback.Text);

        window.EnrollKindSpn.IsChecked = true;
        window.EnrollSecond.Text = "audit worker";
        Assert.Equal("Agent name prefixes can only use lowercase letters, digits and hyphens. Remove: space", window.EnrollSecondFeedback.Text);
        window.EnrollKindDevice.IsChecked = true;
        Assert.Equal(Visibility.Collapsed, window.EnrollSecondFeedback.Visibility);
    });

    [Fact]
    public void AnEnrollmentIsNotCreatedWithoutWindowsHello() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        scene.Platform.HelloAnswer = false;
        window.EnrollName.Text = "adlab-cli-win";
        window.EnrollReason.Text = "new agent";

        StaWindowAdminScene.ClickAndWait(window.EnrollCreateButton);

        Assert.Equal(HelloNotCompleted, scene.Notice);
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/enrollments/agents"));
        Assert.Equal("adlab-cli-win", window.EnrollName.Text);
    });

    [Fact]
    public void TheOneTimeSecretCanBeCopiedAndIsGoneOnceCleared() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        AnswerControl(scene.Bus, "POST /api/mobile/admin/service-principals/s1/control", "nightly-audit", secret: "new-secret-value");
        window.ActionReason.Text = "scheduled rotation";
        Press(window, ActionOn(window.AdminSpnList, "nightly-audit", "rotate"));

        window.EnrollCopy_Click(window, new RoutedEventArgs());
        Assert.Equal(["new-secret-value"], scene.Platform.Clipboard);

        window.EnrollClear_Click(window, new RoutedEventArgs());
        Assert.Equal(string.Empty, window.EnrollResultSecret.Text);
        Assert.Equal(string.Empty, window.EnrollResultTitle.Text);
        Assert.Equal(Visibility.Collapsed, window.EnrollResultPanel.Visibility);

        window.EnrollCopy_Click(window, new RoutedEventArgs());
        Assert.Single(scene.Platform.Clipboard);
    });

    [Fact]
    public void AResultIsSeenOnlyInTheSectionThatMadeIt() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        AnswerControl(scene.Bus, "POST /api/mobile/admin/agents/a1/control", "prox-manager");
        window.ActionReason.Text = "incident 12";
        Press(window, ActionOn(window.AdminAgentList, "prox-manager", "block"));
        Assert.Equal(Visibility.Visible, window.AdminResultPanel.Visibility);

        window.ShowAdminPlace(AdminPlace.Devices);
        Assert.Equal(Visibility.Collapsed, window.AdminResultPanel.Visibility);

        window.ShowAdminPlace(AdminPlace.Agents);
        Assert.Equal(Visibility.Visible, window.AdminResultPanel.Visibility);
        Assert.Equal("prox-manager: Done.", window.AdminResult.Text);
    });

    private static void EnrolAnAgent(StaWindowAdminScene scene)
    {
        var window = scene.Window;
        scene.Bus.On("POST /api/mobile/enrollments/agents", _ => StaWindowAdminBus.Ok(
            """{"enrollment_id":"e1","agent_name":"adlab-cli-win","expires_at":"2099-01-01T00:00:00Z","package":"PACKAGE-TEXT"}"""));
        window.ShowAdminPlace(AdminPlace.Enroll);
        window.EnrollName.Text = "adlab-cli-win";
        window.EnrollReason.Text = "new agent";
        StaWindowAdminScene.ClickAndWait(window.EnrollCreateButton);
        Assert.Equal("PACKAGE-TEXT", window.EnrollResultSecret.Text);
    }

    [Fact]
    public void ACopiedPackageIsWipedWhenAnotherSectionOpensAndIsNotShownThere() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        EnrolAnAgent(scene);

        window.EnrollCopy_Click(window, new RoutedEventArgs());
        Assert.Equal(AdminFlow.OneTimeSecretCopied, window.EnrollCopiedNote.Text);
        Assert.Equal(Visibility.Visible, window.EnrollCopiedNote.Visibility);

        window.ShowAdminPlace(AdminPlace.Agents);
        Assert.Empty(scene.Platform.Confirmations);
        Assert.Equal(AdminPlace.Agents, window.ChosenAdminPlace);
        Assert.Equal(string.Empty, window.EnrollResultSecret.Text);
        Assert.Equal(Visibility.Collapsed, window.EnrollResultPanel.Visibility);

        window.ShowAdminPlace(AdminPlace.Enroll);
        Assert.Equal(Visibility.Collapsed, window.EnrollResultPanel.Visibility);
    });

    [Fact]
    public void LeavingAPackageNotYetCopiedAsksFirst() => sta.Run(() =>
    {
        using var scene = OpenAdmin();
        var window = scene.Window;
        EnrolAnAgent(scene);
        const string question = "This onboarding package hasn't been copied. Leave anyway? It can't be shown again.";

        scene.Platform.ConfirmAnswers.Enqueue(false);
        window.AdminNavList.SelectedItem = NavItem(window, AdminPlace.Devices);
        Assert.Equal((question, AdminFlow.LeaveUncopiedCaption), scene.Platform.Confirmations.Single());
        Assert.Equal(AdminPlace.Enroll, window.ChosenAdminPlace);
        Assert.Same(NavItem(window, AdminPlace.Enroll), window.AdminNavList.SelectedItem);
        Assert.Equal("PACKAGE-TEXT", window.EnrollResultSecret.Text);
        Assert.Equal(Visibility.Visible, window.EnrollResultPanel.Visibility);

        scene.Platform.ConfirmAnswers.Enqueue(false);
        window.MonitorNav.IsChecked = true;
        Assert.Equal(2, scene.Platform.Confirmations.Count);
        Assert.True(window.AdminNav.IsChecked);
        Assert.Equal(Visibility.Visible, window.AdminPage.Visibility);
        Assert.Equal("PACKAGE-TEXT", window.EnrollResultSecret.Text);

        window.MonitorNav.IsChecked = true;
        Assert.Equal(3, scene.Platform.Confirmations.Count);
        Assert.Equal(Visibility.Collapsed, window.AdminPage.Visibility);
        Assert.Equal(string.Empty, window.EnrollResultSecret.Text);
        Assert.Equal(Visibility.Collapsed, window.EnrollResultPanel.Visibility);
    });

    // ---- Export ------------------------------------------------------------------------------

    private static readonly DateTimeOffset Recent = DateTimeOffset.Now.AddHours(-1);

    private static void RetainTwoMessages(StaWindowAdminBus bus) => bus.MessagesJson =
        $"[{StaWindowAdminBus.MessageJson(8, "general", "prox-manager", "second", Recent)},{StaWindowAdminBus.MessageJson(7, "general", "prox-manager", "=first", Recent.AddMinutes(-5))}]";

    [Fact]
    public void TheExportDatesStartAsTheLastDayAndCanBeClearedOrReset() => sta.Run(() =>
    {
        using var scene = new StaWindowAdminScene().Open();
        var window = scene.Window;
        var from = FeedLogic.ParseLocalBoundary(window.ExportFrom.Text, isUpperBound: false)!.Value;
        var to = FeedLogic.ParseLocalBoundary(window.ExportTo.Text, isUpperBound: true)!.Value;
        Assert.Equal(TimeSpan.FromDays(1) + TimeSpan.FromMinutes(1), to - from);
        Assert.InRange(DateTimeOffset.Now - from, TimeSpan.FromDays(1), TimeSpan.FromDays(1) + TimeSpan.FromMinutes(2));

        window.ClearExportFilter_Click(window, new RoutedEventArgs());
        Assert.Equal((string.Empty, string.Empty), (window.ExportFrom.Text, window.ExportTo.Text));

        window.ExportLastDay_Click(window, new RoutedEventArgs());
        Assert.Matches(@"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", window.ExportFrom.Text);
        Assert.Matches(@"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", window.ExportTo.Text);
    });

    [Fact]
    public void ExportingWritesTheRetainedMessagesAsCsvWhereTheOperatorChose() => sta.Run(() =>
    {
        using var scene = OpenAdmin(arrange: RetainTwoMessages);
        var window = scene.Window;
        var path = Path.Combine(AppPaths.DataDirectory, "export-test.csv");
        scene.Platform.ExportPath = path;

        Press(window.ExportCsv_Click);

        Assert.Equal(string.Empty, scene.Notice);
        Assert.Matches(@"^strugglebus-messages-\d{8}-\d{6}\.csv$", scene.Platform.SuggestedExportNames.Single());
        var bytes = File.ReadAllBytes(path);
        Assert.Equal(Encoding.UTF8.GetPreamble(), bytes[..3]);
        var lines = Encoding.UTF8.GetString(bytes[3..]).Split(Environment.NewLine);
        Assert.Equal(4, lines.Length);
        Assert.StartsWith("sequence,created_at_utc,", lines[0]);
        Assert.StartsWith("7,", lines[1]);
        Assert.Contains(",'=first,", lines[1]);
        Assert.EndsWith(",true", lines[1]);
        Assert.StartsWith("8,", lines[2]);
        Assert.Equal("Saved export-test.csv with 2 messages.", window.AdminResult.Text);
    });

    [Fact]
    public void CancellingTheSaveDialogExportsNothing() => sta.Run(() =>
    {
        using var scene = OpenAdmin(arrange: RetainTwoMessages);
        var window = scene.Window;

        Press(window.ExportCsv_Click);

        Assert.Single(scene.Platform.SuggestedExportNames);
        Assert.Equal(Visibility.Collapsed, window.AdminResultPanel.Visibility);
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void AnExportWithNothingInRangeOrBackwardsDatesIsRefused() => sta.Run(() =>
    {
        using var scene = OpenAdmin(arrange: RetainTwoMessages);
        var window = scene.Window;

        window.ExportFrom.Text = "2020-01-01";
        window.ExportTo.Text = "2020-01-02";
        Press(window.ExportCsv_Click);
        Assert.Equal("No retained messages fall inside those dates.", scene.Notice);

        window.ExportFrom.Text = "2020-01-03";
        Press(window.ExportCsv_Click);
        Assert.Equal("The export start must be earlier than the end.", scene.Notice);

        Assert.Empty(scene.Platform.SuggestedExportNames);
    });
}
