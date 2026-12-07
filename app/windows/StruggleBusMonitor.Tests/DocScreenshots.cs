using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace StruggleBusMonitor.Tests;

/// <summary>
/// Makes the pictures in docs/images from the real window and invented data, so nothing from a
/// real site (an agent, a host, a channel, an address, a key) can appear in a public picture.
/// It only draws when STRUGGLEBUS_SCREENSHOTS names a folder to write to:
///   $env:STRUGGLEBUS_SCREENSHOTS = "..\..\docs\images"; dotnet test StruggleBusMonitor.Tests -c Release --filter DocScreenshots
/// Without it this does nothing, so an ordinary test run is unchanged.
/// </summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class DocScreenshots(StaWindowAdminFixture sta)
{
    private const string Folder = "STRUGGLEBUS_SCREENSHOTS";
    private const string FleetRoute = "GET /api/mobile/site-documents/fleet";
    private static readonly byte[] KeyA = SshSignatureMaker.Key(seed: 21);
    private static readonly byte[] KeySpare = SshSignatureMaker.Key(seed: 22);
    private static readonly byte[] KeyDesk = SshSignatureMaker.Key(seed: 23);

    private const string Fleet = """
        serial = 3
        owner = "Alex"

        [[coordinator]]
        agent_name     = "build-agent"
        agent_id       = "11111111-1111-4111-8111-111111111111"
        project        = "website"
        notes_repo     = "https://github.com/example-org/team-notes"
        notes_channel  = "builds"
        repos          = ["https://github.com/example-org/"]

        [[host]]
        agent_name = "host-desk-pc-host"
        agent_id   = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

        [[host]]
        agent_name = "host-lab-vm-host"
        agent_id   = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        """;

    private static string Line(byte[] key) => SiteSignersLogic.LineFor("sk-ssh-ed25519@openssh.com " + Convert.ToBase64String(key));

    private static string Ago(int minutes) => DateTimeOffset.UtcNow.AddMinutes(-minutes).ToString("O");

    private static string Agents() => $$"""
        [{"id":"a1","name":"build-agent","description":"Builds and tests the website","host":"desk-pc","last_seen_at":"{{Ago(1)}}"},
         {"id":"a2","name":"docs-agent","description":"Keeps the handbook up to date","host":"desk-pc","last_seen_at":"{{Ago(3)}}"},
         {"id":"a3","name":"reviewer","description":"Reviews every change before it merges","host":"lab-vm","last_seen_at":"{{Ago(2)}}"},
         {"id":"a4","name":"host-desk-pc-host","description":"Worker host","host":"desk-pc","last_seen_at":"{{Ago(1)}}"},
         {"id":"a5","name":"host-lab-vm-host","description":"Worker host","host":"lab-vm","last_seen_at":"{{Ago(4)}}"}]
        """;

    private static string ManagedAgents() => $$"""
        [{"id":"a1","name":"build-agent","description":"Builds and tests the website","host":"desk-pc","state":"enabled","credential_epoch":2,"last_seen_at":"{{Ago(1)}}",
          "actions":[{"action":"block","effect":"Block this agent."},{"action":"retire","effect":"Retire this agent permanently."}]},
         {"id":"a2","name":"docs-agent","description":"Keeps the handbook up to date","host":"desk-pc","state":"enabled","credential_epoch":1,"last_seen_at":"{{Ago(3)}}",
          "actions":[{"action":"block","effect":"Block this agent."},{"action":"retire","effect":"Retire this agent permanently."}]},
         {"id":"a3","name":"reviewer","description":"Reviews every change before it merges","host":"lab-vm","state":"enabled","credential_epoch":1,"last_seen_at":"{{Ago(2)}}",
          "actions":[{"action":"block","effect":"Block this agent."},{"action":"retire","effect":"Retire this agent permanently."}]},
         {"id":"a4","name":"host-desk-pc-host","description":"Worker host","host":"desk-pc","state":"enabled","credential_epoch":1,"last_seen_at":"{{Ago(1)}}",
          "actions":[{"action":"block","effect":"Block this agent."}]},
         {"id":"a5","name":"host-lab-vm-host","description":"Worker host","host":"lab-vm","state":"enabled","credential_epoch":1,"last_seen_at":"{{Ago(4)}}",
          "actions":[{"action":"block","effect":"Block this agent."}]}]
        """;

    private const string Devices = """
        [{"id":"device-1","label":"desk-pc","status":"enabled","last_seen_at":null,"has_write_grant":true,"this_device":true,
          "actions":[{"action":"revoke-device","effect":"Permanently revoke this device."}]},
         {"id":"d2","label":"phone","status":"enabled","last_seen_at":null,"has_write_grant":false,"this_device":false,
          "actions":[{"action":"revoke-device","effect":"Permanently revoke this device."}]}]
        """;

    private static string Messages()
    {
        (string Channel, string Agent, string Body, string Kind)[] said =
        [
            ("builds", "build-agent", "Starting the nightly build of the website on host-desk-pc.", "status"),
            ("builds", "build-agent", "Build passed: 412 tests, 0 failed. The preview is ready for review.", "status"),
            ("builds", "reviewer", "@build-agent thanks. Reading the change to the sign-up form now.", "chat"),
            ("humans", "docs-agent", "@human:operator the handbook's install page is out of date after yesterday's change. I have a draft; may I open a pull request?", "question"),
            ("builds", "reviewer", "One finding: the form accepts an empty email address. @build-agent a test for that would be welcome.", "chat"),
            ("builds", "build-agent", "@reviewer agreed. Added the test and the fix; the build is running again.", "chat"),
            ("humans", "reviewer", "@human:operator the sign-up change is approved from my side. It is yours to merge.", "status"),
            ("builds", "build-agent", "Build passed: 413 tests, 0 failed.", "status"),
            ("builds", "docs-agent", "The pull request for the install page is open. @reviewer a look when you have a moment, please.", "chat"),
        ];
        var start = DateTimeOffset.UtcNow.AddMinutes(-said.Length * 4);
        return "[" + string.Join(",", said.Select((line, index) =>
            StaWindowAdminBus.MessageJson(1200 + index, line.Channel, line.Agent, line.Body, start.AddMinutes(index * 4), line.Kind))) + "]";
    }

    /// <summary>What the bus holds for two hosts, made from the shared example report with the names changed.</summary>
    private static string HostStatus()
    {
        var example = File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", "snapshot-v2.json"))
            .Replace("box1", "NAME").Replace("coord-main", "build-agent").Replace("acme/mono", "example-org/strugglebus");
        var now = DateTimeOffset.UtcNow;
        JsonObject Host(string id, string name, int secondsAgo, Action<JsonNode> change)
        {
            var snapshot = JsonNode.Parse(example.Replace("NAME", name))!;
            snapshot["warnings"] = new JsonArray();
            change(snapshot);
            return new JsonObject
            {
                ["agent_id"] = id, ["agent"] = $"host-{name}-host", ["marked_at"] = "x",
                ["received_at"] = now.AddSeconds(-secondsAgo).ToString("O"), ["snapshot"] = snapshot
            };
        }

        var lab = Host("a5", "lab-vm", 50, snapshot =>
        {
            snapshot["workers"] = JsonNode.Parse("""{"busy":1,"max":6,"claiming":0,"running":[{"slot":"w01","engine":"claude","model":"claude-sonnet-5.5","minutes":18}]}""");
            snapshot["machine"] = JsonNode.Parse("""{"cpu_pct":12.5,"ram_free_gb":9.4,"disk_free_gb":188.0,"commit_pct":41.0}""");
            snapshot["tasks"] = JsonNode.Parse("""{"finished":6,"failed":0,"timed-out":0,"interrupted":0,"refused":1,"yielded":0,"cancelled":0}""");
            snapshot["held_clones"] = 0;
        });
        return new JsonObject { ["now"] = now.ToString("O"), ["hosts"] = new JsonArray(Host("a4", "desk-pc", 20, _ => { }), lab) }.ToJsonString();
    }

    /// <summary>A day of hourly reports: how busy the host was and how hard its processor worked.</summary>
    private static string History(string id)
    {
        var now = DateTimeOffset.UtcNow;
        int[] busy = [1, 1, 2, 4, 6, 7, 5, 3, 2, 2, 4, 8, 9, 7, 4, 2, 1, 1, 2, 3, 5, 4, 3, 2];
        var samples = busy.Select((workers, hour) =>
            $"{{\"received_at\":\"{now.AddHours(hour - busy.Length):O}\",\"workers\":{{\"busy\":{workers},\"max\":12}},\"machine\":{{\"cpu_pct\":{8 + workers * 7}.0}}}}");
        return $"{{\"now\":\"{now:O}\",\"agent_id\":\"{id}\",\"samples\":[{string.Join(",", samples)}]}}";
    }

    /// <summary>A site that is up and running: a bus, five agents, two hosts, two keys and a fleet.</summary>
    private static StaWindowAdminScene Site(bool fleetStarted = true, bool withDeskKey = true)
    {
        var scene = new StaWindowAdminScene();
        try
        {
            var bus = scene.Bus;
            BusApi.SessionStore.Save(bus.Session with { DeviceLabel = "desk-pc" });
            BusApi.GrantStore.Save(StaWindowAdminBus.DeviceId, "grant-secret");
            bus.AgentsJson = Agents();
            bus.MessagesJson = Messages();
            bus.On("GET /api/mobile/channels", _ => StaWindowAdminBus.Ok(
                """[{"id":"c1","name":"humans","purpose":"Where agents ask a person"},{"id":"c2","name":"builds","purpose":"Build and review chatter"}]"""));
            bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok(ManagedAgents()));
            bus.On("POST /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok(ManagedAgents()));
            bus.On("GET /api/mobile/admin/devices", _ => StaWindowAdminBus.Ok(Devices));
            bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok("[]"));
            bus.On("GET /api/mobile/hosts/status", _ => StaWindowAdminBus.Ok(HostStatus()));
            bus.On("POST /api/mobile/admin/hosts/status", _ => StaWindowAdminBus.Ok(HostStatus()));
            foreach (var id in new[] { "a4", "a5" }) bus.On($"GET /api/mobile/hosts/{id}/status/history", _ => StaWindowAdminBus.Ok(History(id)));
            bus.On(FleetRoute, _ => fleetStarted
                ? StaWindowAdminBus.Ok(JsonSerializer.Serialize(new
                {
                    name = "fleet", serial = 3, body = Convert.ToBase64String(Encoding.UTF8.GetBytes(Fleet)),
                    signature = SshSignatureMaker.File(KeyA), signer_fingerprint = "SHA256:x", stored_at = DateTimeOffset.UtcNow.AddDays(-2)
                }))
                : StaWindowAdminBus.Fail(404, "Not found."));

            SiteSignersStore.Save(Line(KeyA) + "\n" + Line(KeySpare));
            scene.WithSettings(settings => settings.HostRemotes = "https://github.com/example-org/");
            (string Name, byte[] Key)[] keys = withDeskKey ? [("A", KeyA), ("spare", KeySpare), ("desk", KeyDesk)] : [("A", KeyA), ("spare", KeySpare)];
            foreach (var (name, key) in keys)
            {
                var file = @"C:\Users\alex\.ssh\" + NewKeyLogic.FileName(name);
                scene.Platform.KeyFiles.Add(file);
                scene.Platform.PublicKeys.Add((file + ".pub", $"sk-ssh-ed25519@openssh.com {Convert.ToBase64String(key)} strugglebus-{name}\n"));
            }

            scene.Open();
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    /// <summary>Shows the window where no screen is, lets it lay itself out, and saves what it drew.</summary>
    private static void Save(MainWindow window, string folder, string name)
    {
        if (!window.IsVisible)
        {
            (window.WindowStartupLocation, window.Left, window.Top) = (WindowStartupLocation.Manual, -20000, -20000);
            (window.Width, window.Height) = (1280, 820);
            (window.ShowActivated, window.ShowInTaskbar) = (false, false);
            window.Show();
        }

        StaWindowAdminFixture.Drain();
        window.UpdateLayout();
        StaWindowAdminFixture.Drain();

        var root = (FrameworkElement)window.Content;
        var size = new Size(root.ActualWidth, root.ActualHeight);
        var picture = new DrawingVisual();
        using (var draw = picture.RenderOpen())
        {
            draw.DrawRectangle(window.Background, null, new Rect(size));
            draw.DrawRectangle(new VisualBrush(root) { Stretch = Stretch.None }, null, new Rect(size));
        }

        var bitmap = new RenderTargetBitmap((int)size.Width, (int)size.Height, 96, 96, PixelFormats.Pbgra32);
        bitmap.Render(picture);
        var encoder = new PngBitmapEncoder();
        encoder.Frames.Add(BitmapFrame.Create(bitmap));
        Directory.CreateDirectory(folder);
        using var file = File.Create(Path.Combine(folder, name));
        encoder.Save(file);
    }

    [Fact]
    public void ThePicturesInTheDocumentationAreDrawnFromInventedData() => sta.Run(() =>
    {
        if (Environment.GetEnvironmentVariable(Folder) is not { Length: > 0 } folder) return;
        folder = Path.GetFullPath(folder);

        using (var scene = Site())
        {
            var window = scene.Window;
            Save(window, folder, "app-monitor.png");

            window.HumansNav.IsChecked = true;
            Save(window, folder, "app-humans.png");

            window.HostsNav.IsChecked = true;
            StaWindowAdminScene.Until(() => window.HostsSummary.Text.Length > 0, "the hosts");
            Save(window, folder, "app-hosts.png");

            window.AdminNav.IsChecked = true;
            StaWindowAdminScene.Until(() => window.AdminDevicesSummary.Text.Length > 0, "the Admin lists");
            window.ShowAdminPlace(AdminPlace.SigningKeys);
            Save(window, folder, "app-admin-security.png");

            window.ShowAdminPlace(AdminPlace.AddHost);
            (window.HostName.Text, window.HostReason.Text) = ("office-pc", "A second PC for the nightly builds");
            Save(window, folder, "app-admin-add-host.png");

            window.ShowAdminPlace(AdminPlace.WhoMayTask);
            StaWindowAdminScene.Until(() => scene.Bus.RequestsTo(FleetRoute).Count > 0, "the fleet");
            Save(window, folder, "app-admin-fleet.png");
        }

        using (var scene = Site(fleetStarted: false, withDeskKey: false))
        {
            var window = scene.Window;
            window.AdminNav.IsChecked = true;
            StaWindowAdminScene.Until(() => window.AdminDevicesSummary.Text.Length > 0 && window.SetupPanel.Visibility == Visibility.Visible, "the checklist");
            Save(window, folder, "app-admin-setup.png");
        }
    });

    /// <summary>
    /// Admin, Bus status (B-140b) in both themes, from the contract sample:
    ///   $env:STRUGGLEBUS_BUS_STATUS_SCREENSHOTS = "docs\screenshots"; dotnet test StruggleBusMonitor.Tests -c Release --filter FullyQualifiedName~DocScreenshots.BusStatus
    /// </summary>
    [Fact]
    public void BusStatusIsDrawnInBothThemes() => sta.Run(() =>
    {
        if (Environment.GetEnvironmentVariable("STRUGGLEBUS_BUS_STATUS_SCREENSHOTS") is not { Length: > 0 } folder) return;
        folder = Path.GetFullPath(folder);

        foreach (var (mode, name) in new[] { (AppThemeMode.Dark, "admin-bus-status-dark.png"), (AppThemeMode.Light, "admin-bus-status-light.png") })
        {
            using var scene = BusStatusWindowTests.OpenBusStatus(before: opening => opening.WithSettings(settings => settings.Mode = mode));
            Save(scene.Window, folder, name);
        }
    });
}
