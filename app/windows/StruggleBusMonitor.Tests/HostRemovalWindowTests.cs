using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor.Tests;

/// <summary>"Remove this host…" in the real window: the start, each step's post, the finish, and reopening a record.</summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class HostRemovalWindowTests(StaWindowAdminFixture sta)
{
    private const string HostId = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
    private const string WorkerId = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
    private const string StartRoute = "POST /api/mobile/offboarding";
    private const string RecordsRoute = "POST /api/mobile/offboarding/records";
    private const string StepRoute = "POST /api/mobile/offboarding/rec-1/steps";
    private const string FinishRoute = "POST /api/mobile/offboarding/rec-1/finish";
    private const string TrailRoute = "POST /api/mobile/offboarding/rec-1/trail";
    private const string FleetRoute = "GET /api/mobile/site-documents/fleet";
    private const string PublishRoute = "POST /api/mobile/site-documents/fleet";
    private const string StatusRoute = "POST /api/mobile/admin/hosts/status";
    private const string SpnRoute = "POST /api/mobile/admin/service-principals/s2/control";
    private const string KeyFile = @"C:\keys\id_ed25519_sk_test";
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly string Vectors = Path.Combine(AppContext.BaseDirectory, "Contracts", "fleet", "compose");

    private static string Agents(string state) => $$"""
        [{"id":"{{HostId}}","name":"host-office2-host","description":"","host":"office2","state":"{{state}}","credential_epoch":1,"last_seen_at":null,"actions":[]},
         {"id":"{{WorkerId}}","name":"host-office2-w1","description":"","host":"office2","state":"{{state}}","credential_epoch":4,"last_seen_at":null,"actions":[]},
         {"id":"dddddddd-dddd-4ddd-8ddd-dddddddddddd","name":"coord-docs","description":"","host":"","state":"enabled","credential_epoch":1,"last_seen_at":null,"actions":[]}]
        """;

    private static string Principals(string status) =>
        $$"""[{"id":"s2","name":"host-office2","agent_name_prefix":"host-office2","status":"{{status}}","version":3,"actions":[]}]""";

    private static readonly HostRow Row = new() { Name = "host-office2", StateLabel = "online", Tone = "Ok", AgentId = HostId, AgentName = "host-office2-host" };

    private static string Stored(string vector, long serial) => JsonSerializer.Serialize(new
    {
        name = "fleet", serial, body = Convert.ToBase64String(File.ReadAllBytes(Path.Combine(Vectors, vector))),
        signature = SshSignatureMaker.File(Key), signer_fingerprint = "SHA256:x", stored_at = "2030-01-02T03:04:05Z"
    });

    private static string HostsStatus(string state, int busy) =>
        "{\"now\":\"2026-11-27T04:00:20Z\",\"hosts\":[{\"agent_id\":\"" + HostId + "\",\"agent\":\"host-office2-host\",\"marked_at\":\"x\",\"received_at\":\"2026-11-27T04:00:00Z\",\"snapshot\":"
        + File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", "snapshot-v2.json"))
            .Replace("host-box1-host", "host-office2-host").Replace("\"state\": \"online\"", $"\"state\": \"{state}\"").Replace("\"busy\": 2", $"\"busy\": {busy}")
        + "}]}";

    private const string Started =
        """{"seq":101,"type":"offboarding-started","recorded_at":"2030-12-01T10:00:00Z","actor":"chris","fields":{"record":"rec-1","host_name":"host-office2","spn":"host-office2","agent_ids":[],"mode":"normal","by":"chris","via":"app"}}""";

    private static string Trail(params string[] more)
    {
        var steps = string.Join("", more.Select((entry, n) => "," + entry.Replace("#", (102 + n).ToString())));
        return "{\"record\":{\"record\":\"rec-1\"},\"trail\":[" + Started + steps + "]}";
    }

    private static string StepEntry(string step, string outcome) =>
        "{\"seq\":#,\"type\":\"offboarding-step\",\"recorded_at\":\"2030-12-01T10:05:00Z\",\"actor\":\"chris\",\"fields\":{\"record\":\"rec-1\",\"step\":\""
        + step + "\",\"outcome\":\"" + outcome + "\"}}";

    private const string FinishedEntry =
        """{"seq":#,"type":"offboarding-finished","recorded_at":"2030-12-01T11:00:00Z","actor":"chris","fields":{"record":"rec-1","confirmation":"NONE","left":["local-not-removed"]}}""";

    /// <summary>Admin, Worker hosts, with host-office2 in the fleet, then its removal page opened from its details.</summary>
    private static StaWindowAdminScene OpenRemoval(string records = """{"records":[]}""")
    {
        var scene = new StaWindowAdminScene().WithSettings(settings => settings.SignerKeyFiles[Convert.ToBase64String(Key)] = KeyFile).Enroll();
        try
        {
            var bus = scene.Bus;
            bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok(Agents("enabled")));
            bus.On("GET /api/mobile/admin/devices", _ => StaWindowAdminBus.Ok("[]"));
            bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok(Principals("enabled")));
            bus.On(FleetRoute, _ => StaWindowAdminBus.Ok(Stored("two-each.toml", 7)));
            bus.On(PublishRoute, _ =>
            {
                bus.On(FleetRoute, _ => StaWindowAdminBus.Ok(Stored("remove-host-after.toml", 8)));
                return StaWindowAdminBus.Ok(Stored("remove-host-after.toml", 8));
            });
            bus.On(RecordsRoute, _ => StaWindowAdminBus.Ok(records));
            bus.On(StartRoute, _ => StaWindowAdminBus.Ok("""{"record":"rec-1"}"""));
            bus.On(StepRoute, _ => StaWindowAdminBus.Ok("""{"seq":200}"""));
            bus.On(FinishRoute, _ => StaWindowAdminBus.Ok("""{"seq":300}"""));
            bus.On(TrailRoute, _ => StaWindowAdminBus.Ok(Trail(FinishedEntry)));
            scene.Platform.KeyFiles.Add(KeyFile);
            scene.Platform.HardwareKey = _ => SshSignatureMaker.File(Key);
            scene.Open();
            var window = scene.Window;
            window.HostSigners.Text = SshSignatureMaker.SignerLine(Key);
            window.AdminNav.IsChecked = true;
            window.ShowAdminPlace(AdminPlace.Hosts);
            Press(scene, button => window.RemoveHost_Click(button, new RoutedEventArgs()), Row);
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    private static void Press(StaWindowAdminScene scene, Action<Button> handler, object tag, string? parameter = null)
    {
        var button = new Button { Tag = tag, CommandParameter = parameter };
        handler(button);
        StaWindowAdminScene.WaitFor(button);
        _ = scene;
    }

    private static void Start(StaWindowAdminScene scene)
    {
        scene.Window.RemovalLeafSan.Text = "office2.example.lan";
        var button = new Button();
        scene.Window.RemovalStart_Click(button, new RoutedEventArgs());
        StaWindowAdminScene.WaitFor(button);
    }

    private static RemovalRow RowFor(StaWindowAdminScene scene, string code) => scene.Window.RemovalRows.Single(row => row.Code == code);

    private static void Act(StaWindowAdminScene scene, string code, string action) =>
        Press(scene, button => scene.Window.RemovalStep_Click(button, new RoutedEventArgs()), RowFor(scene, code), action);

    private static List<string> Posted(StaWindowAdminScene scene, string route = StepRoute) =>
        scene.Bus.RequestsTo(route).Select(request => JsonDocument.Parse(request.Body).RootElement.GetProperty("event").GetRawText()).ToList();

    [Fact]
    public void StartingAsksWindowsHelloThenRecordsWhatTheBusKnowsAboutTheHost() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        var window = scene.Window;
        Assert.Equal(Visibility.Visible, window.AdminRemoveHostPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminHostsPanel.Visibility);
        Assert.Equal(Visibility.Visible, window.RemovalStartCard.Visibility);
        Assert.Equal(Visibility.Visible, window.RemovalNoRecords.Visibility);
        Assert.Equal("host-office2", JsonDocument.Parse(Assert.Single(scene.Bus.RequestsTo(RecordsRoute)).Body).RootElement.GetProperty("host").GetString());
        Assert.StartsWith("The PC is here.", window.RemovalEffects.Text);
        window.RemovalModeLost.IsChecked = true;
        Assert.StartsWith("The PC is lost", window.RemovalEffects.Text);
        window.RemovalModeNormal.IsChecked = true;

        scene.Platform.HelloAnswer = false;
        Start(scene);
        Assert.Equal(["Start removing worker host host-office2 (the PC is here)"], scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo(StartRoute));
        Assert.Null(window.OpenRemoval);

        scene.Platform.HelloAnswer = true;
        Start(scene);
        Assert.Equal(
            $$"""{"host_name":"host-office2","spn":"host-office2","agent_ids":["{{HostId}}","{{WorkerId}}"],"leaf_san":"office2.example.lan","leaf_serials":[],"ca_serials":[],"mode":"normal"}""",
            Assert.Single(Posted(scene, StartRoute)));
        Assert.Equal("rec-1", window.OpenRemoval!.Id);
        Assert.Equal(13, window.RemovalRows.Count);
        Assert.Equal(Visibility.Visible, window.RemovalChecklistCard.Visibility);
        Assert.Equal(Visibility.Visible, window.RemovalFinishCard.Visibility);
        Assert.False(window.RemovalImportButton.IsEnabled);
        Assert.True(window.RemovalLeftTicks.Single(tick => tick.Code == "local-not-removed") is { IsChecked: true, CanChange: false });
    });

    [Fact]
    public void AWrongLeafNameOrAMissingPrincipalStartsNothing() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        scene.Window.RemovalLeafSan.Text = "Not A Name";
        var button = new Button();
        scene.Window.RemovalStart_Click(button, new RoutedEventArgs());
        StaWindowAdminScene.WaitFor(button);

        Assert.Contains("leaf certificate name", scene.Notice);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo(StartRoute));
    });

    [Fact]
    public void StepsNotAvailableYetAndOwnersTicksPostExactlyWhatTheBusAccepts() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        Start(scene);
        Assert.True(RowFor(scene, "unsaved-work") is { State: RemovalState.NotAvailable, Note: HostRemovalLogic.HostSideNotYet });

        Act(scene, "unsaved-work", "skip");
        Act(scene, "host-tidy", "skip");
        Act(scene, "local-removal", "skip");
        Act(scene, "leftovers-check", "skip");
        RowFor(scene, "openbao-revoked").ProofText = "35640";
        Act(scene, "openbao-revoked", "done");
        Act(scene, "old-leaf-refused", "failed");
        var ca = RowFor(scene, "ca-revoked");
        (ca.CaSerials, ca.CaBackup, ca.ProvisionerAbsent, ca.TokenMintRefused, ca.HealthOk, ca.ProofText) = ("2", "ca-backup-1", true, true, true, "35641");
        Act(scene, "ca-revoked", "done");
        foreach (var tick in RowFor(scene, "outside-services").Outside) tick.IsChecked = true;
        Act(scene, "outside-services", "done");
        Act(scene, "device-revoked", "device");

        var posted = Posted(scene);
        Assert.Equal("""{"step":"unsaved-work","outcome":"skipped"}""", posted[0]);
        Assert.Equal("""{"step":"host-tidy","outcome":"skipped"}""", posted[1]);
        Assert.Equal(HostRemovalLogic.LocalRemoval.Select(part => $$"""{"step":"local-removal","outcome":"skipped","detail":"{{part}}"}"""), posted[2..10]);
        Assert.Equal("""{"step":"leftovers-check","outcome":"skipped"}""", posted[10]);
        Assert.Equal("""{"step":"openbao-revoked","outcome":"done","detail":{"proof":"seq-35640"}}""", posted[11]);
        Assert.Equal("""{"step":"old-leaf-refused","outcome":"failed"}""", posted[12]);
        Assert.Equal("""{"step":"ca-revoked","outcome":"done","detail":{"serials":2,"backup":"ca-backup-1","provisioner_absent":true,"token_mint_refused":true,"health_ok":true,"proof":"seq-35641"}}""", posted[13]);
        Assert.Equal("""{"step":"outside-services","outcome":"done"}""", posted[14]);
        Assert.Equal("""{"step":"device-revoked","outcome":"skipped"}""", posted[15]);
        Assert.Equal(16, posted.Count);
        Assert.Equal(RemovalState.Skipped, RowFor(scene, "local-removal").State);
        Assert.Equal(RemovalState.Done, RowFor(scene, "ca-revoked").State);
        Assert.Equal(RemovalState.Failed, RowFor(scene, "old-leaf-refused").State);
    });

    [Fact]
    public void TheCaRemovalIsRefusedAsDoneUnlessAllThreeChecksAreYes() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        Start(scene);
        var ca = RowFor(scene, "ca-revoked");
        (ca.CaSerials, ca.CaBackup, ca.ProvisionerAbsent, ca.TokenMintRefused, ca.ProofText) = ("2", "ca-backup-1", true, true, "35641");
        Assert.False(ca.CanMarkDone);

        Act(scene, "ca-revoked", "done");

        Assert.Equal("The CA removal is done only when all three checks are yes.", scene.Notice);
        Assert.Empty(scene.Bus.RequestsTo(StepRoute));
    });

    [Fact]
    public void TakingItOutOfTheFleetIsDoneOnlyOnceTheFleetNoLongerListsIt() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        Start(scene);

        Act(scene, "out-of-fleet", "fleet");

        Assert.StartsWith("Remove worker host host-office2-host from",
            scene.Platform.Confirmations.First(asked => asked.Caption == FleetAccessLogic.RemoveCaption).Message);
        Assert.Single(scene.Bus.RequestsTo(PublishRoute));
        Assert.Equal("""{"step":"out-of-fleet","outcome":"done"}""", Assert.Single(Posted(scene)));
        Assert.Equal(RemovalState.Done, RowFor(scene, "out-of-fleet").State);
    });

    [Fact]
    public void RetiringAndRevokingAreReadBackBeforeTheyAreDone() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        Start(scene);
        var bus = scene.Bus;
        string Control(string state) => JsonSerializer.Serialize(new { applied = true, detail = "Done.", target_label = "x", state });
        bus.On($"POST /api/mobile/admin/agents/{HostId}/control", _ => StaWindowAdminBus.Ok(Control("retired")));
        bus.On($"POST /api/mobile/admin/agents/{WorkerId}/control", _ => StaWindowAdminBus.Ok(Control("retired")));
        bus.On(SpnRoute, _ =>
        {
            bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok(Agents("retired")));
            bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok(Principals("revoked")));
            return StaWindowAdminBus.Ok(Control("revoked"));
        });

        Act(scene, "bus-revoked", "bus");

        Assert.Contains("Retired, permanently: host-office2-host, host-office2-w1.", scene.Platform.Confirmations[^1].Message);
        Assert.Equal("Retire host-office2's agents and revoke its service principal", scene.Platform.HelloPrompts[^1]);
        Assert.Equal("retire", JsonDocument.Parse(Assert.Single(bus.RequestsTo($"POST /api/mobile/admin/agents/{WorkerId}/control")).Body).RootElement.GetProperty("action").GetString());
        Assert.Equal("revoke", JsonDocument.Parse(Assert.Single(bus.RequestsTo(SpnRoute)).Body).RootElement.GetProperty("action").GetString());
        Assert.Equal("""{"step":"bus-revoked","outcome":"done"}""", Assert.Single(Posted(scene)));
    });

    [Fact]
    public void ARelayedRetireThatDoesNotReadBackIsRecordedAsFailed() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        Start(scene);
        var reply = JsonSerializer.Serialize(new { applied = true, detail = "Done.", target_label = "x", state = "retired" });
        scene.Bus.On($"POST /api/mobile/admin/agents/{HostId}/control", _ => StaWindowAdminBus.Ok(reply));
        scene.Bus.On($"POST /api/mobile/admin/agents/{WorkerId}/control", _ => StaWindowAdminBus.Ok(reply));
        scene.Bus.On(SpnRoute, _ => StaWindowAdminBus.Ok(reply));

        Act(scene, "bus-revoked", "bus");

        Assert.Equal("""{"step":"bus-revoked","outcome":"failed"}""", Assert.Single(Posted(scene)));
        Assert.Contains("agent host-office2-w1 does not read retired", RowFor(scene, "bus-revoked").Note);
        Assert.Contains("does not read revoked", RowFor(scene, "bus-revoked").Note);
    });

    [Fact]
    public void TheHostsOwnDevicesAreRevokedAndReadBack() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        Start(scene);
        var bus = scene.Bus;
        bus.On("GET /api/mobile/admin/devices", _ => StaWindowAdminBus.Ok(
            """[{"id":"d9","label":"host-office2","status":"enabled","last_seen_at":null,"has_write_grant":false,"this_device":false,"actions":[]}]"""));
        bus.On("POST /api/mobile/confirmations", _ => StaWindowAdminBus.Ok(
            """{"confirmation_id":"c1","action":"revoke-device","target_id":"d9","target_label":"host-office2","effect":"Revoke."}"""));
        bus.On("POST /api/mobile/actions", _ =>
        {
            bus.On("GET /api/mobile/admin/devices", _ => StaWindowAdminBus.Ok(
                """[{"id":"d9","label":"host-office2","status":"revoked","last_seen_at":null,"has_write_grant":false,"this_device":false,"actions":[]}]"""));
            return StaWindowAdminBus.Ok("""{"applied":true,"detail":"Revoked.","target_label":"host-office2"}""");
        });

        Act(scene, "device-revoked", "device");

        Assert.Equal("Revoke host-office2's devices", scene.Platform.HelloPrompts[^1]);
        Assert.Equal("""{"step":"device-revoked","outcome":"done"}""", Assert.Single(Posted(scene)));
    });

    [Fact]
    public void DrainingWaitsUntilTheHostSaysItIsDrainedWithNoWorkerBusy() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        Start(scene);
        scene.Bus.On(StatusRoute, _ => StaWindowAdminBus.Ok(HostsStatus("online", 2)));
        scene.Bus.On("POST /api/mobile/hosts/commands", _ => StaWindowAdminBus.Ok(
            """{"seq":41,"channel":"worker-hosts","agent_name":"human:operator","body":"signed host command; see metadata","kind":"question","created_at":"2026-11-27T04:00:21Z"}"""));
        scene.Platform.HardwareKey = _ => SshSignatureMaker.File(Key, purpose: HostCommandLogic.Namespace);
        scene.Bus.On("GET /api/mobile/hosts/status", _ => StaWindowAdminBus.Ok("""{"now":"2026-11-27T04:00:20Z","hosts":[]}"""));
        scene.Bus.On($"GET /api/mobile/hosts/{HostId}/status/history", _ => StaWindowAdminBus.Ok("""{"samples":[]}"""));

        scene.Platform.ConfirmAnswer = false;
        Act(scene, "drain", "drain");
        Assert.Empty(scene.Bus.RequestsTo("POST /api/mobile/hosts/commands"));
        Assert.Equal(RemovalState.ToDo, RowFor(scene, "drain").State);

        scene.Platform.ConfirmAnswer = true;
        Act(scene, "drain", "drain");
        Assert.Equal(string.Empty, scene.Notice);
        var signed = JsonDocument.Parse(Assert.Single(scene.Platform.Signed).Document).RootElement;
        Assert.Equal(("host-office2-host", "drain"), (signed.GetProperty("host").GetString(), signed.GetProperty("verb").GetString()));
        Assert.Single(scene.Bus.RequestsTo("POST /api/mobile/hosts/commands"));
        Assert.True(RowFor(scene, "drain") is { State: RemovalState.Waiting, ShowsDrainCheck: true });
        Assert.Contains("online with 2 workers busy", RowFor(scene, "drain").Note);
        Assert.Empty(scene.Bus.RequestsTo(StepRoute));

        scene.Bus.On(StatusRoute, _ => StaWindowAdminBus.Ok(HostsStatus("draining", 1)));

        Act(scene, "drain", "drain-check");
        Assert.Contains("draining with 1 worker busy", RowFor(scene, "drain").Note);
        Assert.Empty(scene.Bus.RequestsTo(StepRoute));

        scene.Bus.On(StatusRoute, _ => StaWindowAdminBus.Ok(HostsStatus("draining", 0)));
        Act(scene, "drain", "drain");
        Assert.Equal("""{"step":"drain","outcome":"done"}""", Assert.Single(Posted(scene)));
        Assert.Equal("", RowFor(scene, "drain").Note);

        scene.Bus.On(StatusRoute, _ => StaWindowAdminBus.Ok("""{"now":"2026-11-27T04:00:20Z","hosts":[]}"""));
        RowFor(scene, "drain").State = RemovalState.ToDo;
        Act(scene, "drain", "drain");
        Assert.Equal(HostRemovalLogic.NoStatus("host-office2-host"), scene.Notice);
    });

    [Fact]
    public void FinishingWithoutTheReportAsksWindowsHelloAgainAndSaysThePcStillHoldsTheHost() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        Start(scene);
        var window = scene.Window;

        scene.Platform.HelloAnswer = false;
        Press(scene, button => window.RemovalFinishNoReport_Click(button, new RoutedEventArgs()), "");
        Assert.Equal(HostRemovalLogic.NoReportHelloPrompt("host-office2"), scene.Platform.HelloPrompts[^1]);
        Assert.Empty(scene.Bus.RequestsTo(FinishRoute));

        scene.Platform.HelloAnswer = true;
        Press(scene, button => window.RemovalFinishNoReport_Click(button, new RoutedEventArgs()), "");

        Assert.Contains(HostRemovalLogic.StillOnThePc, scene.Platform.Confirmations[^1].Message);
        Assert.Equal("""{"confirmation":"NONE","left":["local-not-removed"]}""", Assert.Single(Posted(scene, FinishRoute)));
        Assert.True(window.OpenRemoval!.IsFinished);
        Assert.Equal(Visibility.Visible, window.RemovalStillOnPc.Visibility);
        Assert.Equal(Visibility.Collapsed, window.RemovalFinishCard.Visibility);
        Assert.Equal(Visibility.Visible, window.RemovalTrailCard.Visibility);
        Assert.Contains("finished, code NONE, left: local-not-removed", window.RemovalTrail.Text);
        Assert.All(window.RemovalRows, row => Assert.False(row.IsOpen || row.ShowsSkip));
    });

    [Fact]
    public void FinishingWithTheReportsCodeSendsItInUpperCase() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        Start(scene);
        var window = scene.Window;
        window.RemovalCode.Text = "not a code";
        Press(scene, button => window.RemovalFinish_Click(button, new RoutedEventArgs()), "");
        Assert.Equal(HostRemovalLogic.CodeNeeded, scene.Notice);

        window.RemovalCode.Text = "0a1b2c3d";
        var hellos = scene.Platform.HelloPrompts.Count;
        Press(scene, button => window.RemovalFinish_Click(button, new RoutedEventArgs()), "");

        Assert.Equal("0A1B2C3D", JsonDocument.Parse(Assert.Single(Posted(scene, FinishRoute))).RootElement.GetProperty("confirmation").GetString());
        Assert.Equal(hellos, scene.Platform.HelloPrompts.Count);
    });

    [Fact]
    public void AnUnfinishedRecordReopensWhereItStopped() => sta.Run(() =>
    {
        using var scene = OpenRemoval("""{"records":[{"record":"rec-1","host_name":"host-office2","mode":"normal","started_at":"2030-12-01","finished_at":null,"truncated":false}]}""");
        scene.Bus.On(TrailRoute, _ => StaWindowAdminBus.Ok(Trail(StepEntry("out-of-fleet", "done"), StepEntry("drain", "failed"))));
        var window = scene.Window;
        var listed = Assert.Single((IEnumerable<RemovalListed>)window.RemovalRecordsList.ItemsSource);

        Press(scene, button => window.RemovalOpen_Click(button, new RoutedEventArgs()), listed);

        Assert.Equal(Visibility.Collapsed, window.RemovalStartCard.Visibility);
        Assert.Equal(Visibility.Visible, window.RemovalFinishCard.Visibility);
        Assert.Equal(RemovalState.Done, RowFor(scene, "out-of-fleet").State);
        Assert.True(RowFor(scene, "drain") is { State: RemovalState.Failed, ShowsDrain: true });
        Assert.Equal(RemovalState.ToDo, RowFor(scene, "bus-revoked").State);
        Assert.StartsWith("Removing host-office2 (way A, the PC is here), record rec-1", window.RemovalRecordTitle.Text);
        window.RemovalCopy_Click(new Button(), new RoutedEventArgs());
        Assert.Contains(" 2. [failed] Drain it (drain)", Assert.Single(scene.Platform.Clipboard));
    });

    [Fact]
    public void AFinishedRecordIsReadOnly() => sta.Run(() =>
    {
        using var scene = OpenRemoval("""{"records":[{"record":"rec-1","host_name":"host-office2","mode":"normal","started_at":"2030-12-01","finished_at":"2030-12-01","truncated":false}]}""");
        var window = scene.Window;
        Press(scene, button => window.RemovalOpen_Click(button, new RoutedEventArgs()), Assert.Single((IEnumerable<RemovalListed>)window.RemovalRecordsList.ItemsSource));

        Assert.Equal(Visibility.Collapsed, window.RemovalFinishCard.Visibility);
        Assert.All(window.RemovalRows, row => Assert.True(row.ReadOnly));
        Act(scene, "host-tidy", "skip");
        Press(scene, button => window.RemovalFinishNoReport_Click(button, new RoutedEventArgs()), "");

        Assert.Equal(HostRemovalLogic.RecordFinished, scene.Notice);
        Assert.Empty(scene.Bus.RequestsTo(StepRoute));
        Assert.Empty(scene.Bus.RequestsTo(FinishRoute));
    });

    [Fact]
    public void TheHostsReportCannotBeImportedYetAndBackReturnsToHosts() => sta.Run(() =>
    {
        using var scene = OpenRemoval();
        var window = scene.Window;
        window.RemovalImport_Click(window.RemovalImportButton, new RoutedEventArgs());
        StaWindowAdminScene.Until(() => scene.Notice.Length > 0, "the import's answer");
        Assert.Equal(HostRemovalLogic.ImportNotYet + ".", scene.Notice);

        window.RemovalBack_Click(new Button(), new RoutedEventArgs());
        Assert.Equal(Visibility.Visible, window.AdminHostsPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminRemoveHostPanel.Visibility);
    });
}
