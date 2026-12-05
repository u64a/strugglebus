using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor.Tests;

/// <summary>Who may be authorised, and what the operator is told before signing.</summary>
public sealed class FleetAccessLogicTests
{
    private static readonly DateTimeOffset Now = new(2030, 1, 2, 15, 0, 0, TimeSpan.Zero);

    private static ManagedAgent Agent(string id, string name, string state = "enabled") =>
        new(id, name, "writes the docs", "devbox", state, 1, Now.AddMinutes(-2), []);

    [Fact]
    public void OnlyEnabledAgentsThatAreNotHostsAndNotAlreadyListedAreOffered()
    {
        var fleet = new List<FleetAgent> { new("coordinator", "coord-main", "id-main"), new("host", "host-a-host", "id-host") };

        var choices = FleetAccessLogic.Choices(
            [
                Agent("id-docs", "coord-docs"), Agent("id-main", "coord-main"), Agent("id-x", "coord-blocked", "blocked"),
                Agent("id-r", "coord-retired", "retired"), Agent("id-h2", "host-b-host"), Agent("id-main", "renamed"), Agent("id-a", "alpha")
            ],
            fleet, Now);

        Assert.Equal(["alpha", "coord-docs"], choices.Select(choice => choice.Name));
        Assert.Equal("bare  ·  id id-b  ·  enabled  ·  never seen", FleetAccessLogic.Identity(new ManagedAgent("id-b", "bare", "", "", "enabled", 1, null, []), Now));
        Assert.Equal("coord-docs  ·  id id-docs  ·  enabled  ·  active 2m ago  ·  in its own words, not checked: runs on devbox; writes the docs", choices[1].Identity);
    }

    [Fact]
    public void ABusWithHundredsOfAgentsShowsOnlyTheFewThatMatchWhatWasTyped()
    {
        var all = Enumerable.Range(0, 900).Select(number => new AgentChoice { Id = $"id-{number}", Name = $"agent-{number:000}" })
            .Append(new AgentChoice { Id = "id-docs", Name = "coord-docs" })
            .Append(new AgentChoice { Id = "id-mydocs", Name = "my-docs-helper" })
            .Append(new AgentChoice { Id = "id-docsy", Name = "docs-writer" })
            .ToList();

        Assert.Empty(FleetAccessLogic.Matching(all, ""));
        Assert.Empty(FleetAccessLogic.Matching(all, "   "));
        Assert.Equal(["docs-writer", "coord-docs", "my-docs-helper"], FleetAccessLogic.Matching(all, " DOCS ").Select(choice => choice.Name));
        Assert.Equal(FleetAccessLogic.ShownMatches, FleetAccessLogic.Matching(all, "agent").Count);
        Assert.Equal("agent-000", FleetAccessLogic.Matching(all, "agent")[0].Name);

        Assert.Equal(FleetAccessLogic.SearchHint + " 903 enabled agents can be authorised.", FleetAccessLogic.SearchText(all, ""));
        Assert.Equal("Showing 8 of 900 matches. Keep typing to narrow them.", FleetAccessLogic.SearchText(all, "agent-"));
        Assert.Equal("3 matches. Choose one.", FleetAccessLogic.SearchText(all, "docs"));
        Assert.Equal("1 match. Choose one.", FleetAccessLogic.SearchText(all, "agent-042"));
        Assert.StartsWith("No enabled agent has \"zzz\" in its name.", FleetAccessLogic.SearchText(all, "zzz"));
    }

    [Fact]
    public void TheFleetIsListedWithWhatEachEntryIs()
    {
        var rows = FleetAccessLogic.Rows([new("coordinator", "coord-main", "1"), new("host", "host-a-host", "2"), new("host", null, "3")]);

        Assert.Equal(
            [("coord-main", "MAY TASK THE HOSTS", "Take this away"), ("host-a-host", "WORKER HOST", "Remove from the fleet")],
            rows.Select(row => (row.Name, row.KindLabel, row.RemoveLabel)));
    }

    private static readonly AgentChoice Chosen = new() { Id = "22222222-2222-4222-8222-222222222222", Name = "coord-docs", Identity = "coord-docs  ·  enabled" };

    [Fact]
    public void TheFormBecomesAFleetEntryWithTheAgentTakenFromTheBusNeverTyped()
    {
        var entry = FleetAccessLogic.Entry(new AccessForm(Chosen, " docs ", " https://github.com/acme/notes ", " docs-notes ", "https://github.com/acme/a\r\n\r\nhttps://github.com/acme/b\n"));

        Assert.Equal((Chosen.Name, Chosen.Id, "docs", "https://github.com/acme/notes", "docs-notes"),
            (entry.AgentName, entry.AgentId, entry.Project, entry.NotesRepo, entry.NotesChannel));
        Assert.Null(entry.DefaultEngine);
        Assert.Equal(["https://github.com/acme/a", "https://github.com/acme/b"], entry.Repos);
        Assert.Equal(FleetAccessLogic.ChooseAgent, Assert.Throws<InvalidOperationException>(() => FleetAccessLogic.Entry(new AccessForm(null, "", "", "", ""))).Message);
    }

    [Fact]
    public void TheConfirmationSaysAllHostsWhereAndCallsOutAWholeOwner()
    {
        var entry = new CoordinatorEntry(Chosen.Name, Chosen.Id, "docs", "https://github.com/acme/notes", "docs-notes", ["https://github.com/acme/", "https://github.com/acme/handbook"], "claude");

        var text = FleetAccessLogic.AuthoriseText(entry, Chosen, 2, ["https://github.com/acme/"]);

        Assert.StartsWith("Authorise coord-docs to task the worker hosts?", text);
        Assert.Contains("On the bus:  coord-docs  ·  enabled", text);
        Assert.Contains("will be able to have ALL 2 worker hosts in the fleet run agent workers, which run code, in:", text);
        Assert.Contains("  https://github.com/acme/   <<< WARNING: every repository under this, now and later", text);
        Assert.Contains("  https://github.com/acme/handbook\n", text);
        Assert.Contains(FleetAccessLogic.NotInstant, text);
        Assert.DoesNotContain("Engine:", text);
        Assert.Contains("chosen by each task, or by the host", text);
        Assert.Contains("ALL 1 worker host in the fleet", FleetAccessLogic.AuthoriseText(entry, Chosen, 1, []));
    }

    [Fact]
    public void RemovingSaysItIsNotInstantAndNamesTheLeversThatAre()
    {
        var coordinator = new FleetEntryRow { Kind = "coordinator", Name = "coord-docs" };
        var host = new FleetEntryRow { Kind = "host", Name = "host-a-host" };

        Assert.StartsWith("Take away coord-docs's authority to task the worker hosts?", FleetAccessLogic.RemoveText(coordinator));
        Assert.StartsWith("Remove worker host host-a-host from the fleet?", FleetAccessLogic.RemoveText(host));
        Assert.Contains("block or retire it on Admin, Agents, or freeze all agent access", FleetAccessLogic.RemoveText(coordinator));
        Assert.Equal("takes away coord-docs's authority to task the hosts", FleetAccessLogic.Removes(coordinator));
        Assert.Equal("removes worker host host-a-host", FleetAccessLogic.Removes(host));
        Assert.Equal("authorises coord-docs to task the hosts", FleetAccessLogic.Authorises("coord-docs"));
        Assert.Equal("starts this site's fleet, empty", FleetAccessLogic.Starts("  "));
        Assert.Equal("starts this site's fleet, empty, owned by Alex", FleetAccessLogic.Starts(" Alex "));
        Assert.Contains("serial 1, listing no hosts and no agents yet", FleetAccessLogic.StartText);
    }

    [Fact]
    public void ACoordinatorsRowCarriesItsValuesAndOnlyItCanBeChanged()
    {
        var read = FleetCompose.Agents(
            "serial = 1\n[[coordinator]]\nagent_name = \"coord-docs\"\nproject = \"docs\"\nnotes_repo = \"https://github.com/acme/n\"\nnotes_channel = \"docs-notes\"\nrepos = [\"https://github.com/acme/a\", \"https://github.com/acme/b\"]\n[[host]]\nagent_name = \"host-a-host\"\n");

        var rows = FleetAccessLogic.Rows(read);

        Assert.Equal([true, false], rows.Select(row => row.CanChange));
        Assert.Equal(("docs", "https://github.com/acme/n", "docs-notes"), (rows[0].Project, rows[0].NotesRepo, rows[0].NotesChannel));
        var form = FleetAccessLogic.FormFor(rows[0]);
        Assert.Null(form.Agent);
        Assert.Equal("https://github.com/acme/a" + Environment.NewLine + "https://github.com/acme/b", form.Repos);
        var values = FleetAccessLogic.Values(form with { Project = " docs " });
        Assert.Equal(("docs", "https://github.com/acme/n", "docs-notes"), (values.Project, values.NotesRepo, values.NotesChannel));
        Assert.Equal(rows[0].Repos, values.Repos);
        Assert.Equal("changes what coord-docs may work in", FleetAccessLogic.Changes("coord-docs"));
        Assert.StartsWith("Changing what coord-docs may work in.", FleetAccessLogic.Changing("coord-docs"));
    }

    private static readonly CoordinatorValues Before = new("docs", "https://github.com/acme/notes", "docs-notes", ["https://github.com/acme/handbook", "https://github.com/acme/old"]);

    [Fact]
    public void TheQuestionBeforeAChangeSaysWhatChangesOldThenNewAndWarnsAsAuthorisingDoes()
    {
        var after = new CoordinatorValues("handbook", "https://github.com/acme/notes2", "docs-chat", ["https://github.com/acme/handbook", "https://github.com/acme/"]);

        var text = FleetAccessLogic.ChangeText("coord-docs", Before, after, 2, ["https://github.com/acme/"]);

        Assert.StartsWith("Change what coord-docs may work in?\n\n", text);
        Assert.Contains("Project: from docs to handbook.", text);
        Assert.Contains("Notes repository: from https://github.com/acme/notes to https://github.com/acme/notes2.", text);
        Assert.Contains("Notes channel: from docs-notes to docs-chat.", text);
        Assert.Contains("before the change:\n  https://github.com/acme/handbook\n  https://github.com/acme/old\n", text);
        Assert.Contains("After the change, coord-docs will be able to have ALL 2 worker hosts in the fleet run agent workers, which run code, in:\n  https://github.com/acme/handbook\n", text);
        Assert.Contains("  https://github.com/acme/   <<< WARNING: every repository under this, now and later", text);
        Assert.Contains("Taken away: https://github.com/acme/old.", text);
        Assert.EndsWith(FleetAccessLogic.NotInstant, text);
    }

    [Fact]
    public void AChangeThatTakesNoLocationAwaySaysOnlyWhatChanges()
    {
        var text = FleetAccessLogic.ChangeText("coord-docs", Before, Before with { NotesChannel = "docs-chat" }, 1, []);

        Assert.Contains("Notes channel: from docs-notes to docs-chat.", text);
        Assert.DoesNotContain("Project:", text);
        Assert.DoesNotContain("Notes repository:", text);
        Assert.DoesNotContain("before the change", text);
        Assert.Contains("ALL 1 worker host in the fleet", text);
        Assert.DoesNotContain("WARNING", text);
        Assert.DoesNotContain(FleetAccessLogic.NotInstant, text);
        Assert.Contains("Taken away", FleetAccessLogic.ChangeText("coord-docs", Before, Before with { Repos = ["https://github.com/acme/handbook"] }, 1, []));
    }

    [Fact]
    public void ARefusalIsNeverADeadEnd()
    {
        Assert.EndsWith("Or ask for help on #humans.", FleetAccessLogic.RefusalText(new FleetRefusedException(FleetRefusal.HandEdited, "Hand edited.")));
        Assert.Equal("Not there.", FleetAccessLogic.RefusalText(new FleetRefusedException(FleetRefusal.NotListed, "Not there.")));
        Assert.Contains(@"-Signers ""C:\w\fleet.toml.signers""", FleetAccessLogic.SavedText(@"C:\w\fleet.toml", 8, "removes worker host x"));
    }
}

/// <summary>Authorising and removing from the real window, ending in a signed, published fleet.</summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class FleetAccessWindowTests(StaWindowAdminFixture sta)
{
    private const string FleetRoute = "GET /api/mobile/site-documents/fleet";
    private const string PublishRoute = "POST /api/mobile/site-documents/fleet";
    private const string KeyFile = @"C:\keys\id_ed25519_sk_test";
    private const string DocsId = "22222222-2222-4222-8222-222222222222";
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly string Vectors = Path.Combine(AppContext.BaseDirectory, "Contracts", "fleet", "compose");

    private static byte[] Vector(string name) => File.ReadAllBytes(Path.Combine(Vectors, name));

    private static readonly string Managed =
        $$"""
        [{"id":"{{DocsId}}","name":"coord-docs","description":"writes the docs","host":"devbox","state":"enabled","credential_epoch":1,"last_seen_at":null,"actions":[]},
         {"id":"99999999-9999-4999-8999-999999999999","name":"coord-old","description":"","host":"","state":"blocked","credential_epoch":1,"last_seen_at":null,"actions":[]}]
        """;

    private static string Stored(byte[] body, long serial) => JsonSerializer.Serialize(new
    {
        name = "fleet", serial, body = Convert.ToBase64String(body), signature = SshSignatureMaker.File(Key), signer_fingerprint = "SHA256:x", stored_at = "2030-01-02T03:04:05Z"
    });

    /// <summary>Admin, Worker hosts, with a fleet on the bus and, unless told otherwise, a key the app can ask to sign.</summary>
    private static StaWindowAdminScene Open(string? fleet, long serial, bool canSign = true, bool withGrant = true, string? managed = null)
    {
        var scene = new StaWindowAdminScene().WithSettings(settings => settings.SignerKeyFiles[Convert.ToBase64String(Key)] = KeyFile).Enroll(withGrant);
        try
        {
            var bus = scene.Bus;
            bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok(managed ?? Managed));
            bus.On("GET /api/mobile/admin/devices", _ => StaWindowAdminBus.Ok("[]"));
            bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok("[]"));
            bus.On(FleetRoute, _ => fleet is null ? StaWindowAdminBus.Fail(404, "Not found.") : StaWindowAdminBus.Ok(Stored(Vector(fleet), serial)));
            bus.On(PublishRoute, _ => StaWindowAdminBus.Ok(Stored(Vector(fleet ?? "before.toml"), serial + 1)));
            if (canSign) scene.Platform.KeyFiles.Add(KeyFile);
            scene.Platform.HardwareKey = _ => SshSignatureMaker.File(Key);
            scene.Open();
            var window = scene.Window;
            window.HostSigners.Text = SshSignatureMaker.SignerLine(Key);
            window.HostRemotes.Text = "https://github.com/acme/";
            window.AdminNav.IsChecked = true;
            window.ShowAdminPlace(AdminPlace.Hosts);
            StaWindowAdminScene.Until(() => window.FleetAccessSummary.Text.Length > 0, "the fleet's entries");
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    private static void FillDocs(MainWindow window)
    {
        window.AccessAgentSearch.Text = "docs";
        var choice = ((IEnumerable<AgentChoice>)window.AccessAgentsList.ItemsSource).Single();
        window.AccessAgent_Click(new Button { Tag = choice }, new RoutedEventArgs());
        window.AccessProject.Text = "docs";
        window.AccessNotesRepo.Text = "https://github.com/acme/docs-notes";
        window.AccessNotesChannel.Text = "docs-notes";
        window.AccessRepos.Text = "https://github.com/acme/handbook";
    }

    private static void Wait(StaWindowAdminScene scene) =>
        StaWindowAdminScene.Until(() => scene.Window.FleetResultPanel.Visibility == Visibility.Visible || scene.Notice.Length > 0, "the outcome");

    private static JsonElement Published(StaWindowAdminScene scene) => JsonDocument.Parse(Assert.Single(scene.Bus.RequestsTo(PublishRoute)).Body).RootElement;

    [Fact]
    public void TheFleetAndTheAgentsThatCanBeAuthorisedAreShown() => sta.Run(() =>
    {
        using var scene = Open("before.toml", 5);
        var window = scene.Window;

        // The Worker hosts tab shows the hosts; the fleet and the hardware keys each have a tab of their own.
        Assert.Equal(Visibility.Visible, window.AdminHostsPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminFleetAccessPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminAddHostPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminSecurityPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminReasonCard.Visibility);

        window.ShowAdminPlace(AdminPlace.SigningKeys);
        Assert.Equal(Visibility.Visible, window.AdminSecurityPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminHostsPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminReasonCard.Visibility);

        window.ShowAdminPlace(AdminPlace.AddHost);
        Assert.Equal(Visibility.Visible, window.AdminAddHostPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminSecurityPanel.Visibility);

        window.ShowAdminPlace(AdminPlace.WhoMayTask);
        Assert.Equal(Visibility.Visible, window.AdminFleetAccessPanel.Visibility);
        // Publishing a fleet signed elsewhere is a recovery path: closed at the foot of this place until opened.
        Assert.True(window.AdminFleetAccessPanel.IsAncestorOf(window.FleetPublishButton));
        Assert.False(window.AdminHostsPanel.IsAncestorOf(window.FleetPublishButton));
        Assert.Equal(Visibility.Collapsed, window.AdminFleetPanel.Visibility);
        Assert.Equal("▸ " + FleetPublishLogic.Advanced, window.FleetAdvancedToggle.Content);
        window.FleetAdvancedToggle.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent));
        Assert.Equal(Visibility.Visible, window.AdminFleetPanel.Visibility);
        Assert.Equal("▾ " + FleetPublishLogic.Advanced, window.FleetAdvancedToggle.Content);
        window.FleetAdvancedToggle.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent));
        Assert.Equal(Visibility.Collapsed, window.AdminFleetPanel.Visibility);
        Assert.Equal(Visibility.Collapsed, window.AdminAddHostPanel.Visibility);
        Assert.Equal(["coord-main", "host-office1-host"], ((IEnumerable<FleetEntryRow>)window.FleetEntriesList.ItemsSource).Select(row => row.Name));
        Assert.Equal("The fleet on the bus lists 1 agent(s) that may task the hosts and 1 worker host(s).", window.FleetAccessSummary.Text);
        Assert.StartsWith("No agent chosen", window.AccessAgentText.Text);

        // No agent is listed until the operator searches: a bus can hold hundreds.
        Assert.Empty((IEnumerable<AgentChoice>)window.AccessAgentsList.ItemsSource);
        Assert.Equal(FleetAccessLogic.SearchHint + " 1 enabled agent can be authorised.", window.AccessAgentSearchText.Text);

        window.AccessAgentSearch.Text = "DOC";
        Assert.Equal(["coord-docs"], ((IEnumerable<AgentChoice>)window.AccessAgentsList.ItemsSource).Select(choice => choice.Name));
        Assert.Equal("1 match. Choose one.", window.AccessAgentSearchText.Text);

        window.AccessAgentSearch.Text = "old";
        Assert.Empty((IEnumerable<AgentChoice>)window.AccessAgentsList.ItemsSource);
        Assert.StartsWith("No enabled agent has \"old\" in its name.", window.AccessAgentSearchText.Text);
    });

    [Fact]
    public void TheSitesRepositoryLocationsAreKeptAsSoonAsTheBoxIsLeft() => sta.Run(() =>
    {
        using var scene = Open("before.toml", 5);
        var window = scene.Window;
        Assert.Equal(string.Empty, AppSettings.Load().HostRemotes);

        window.HostRemotes_LostFocus(window.HostRemotes, new RoutedEventArgs());
        Assert.Equal("https://github.com/acme/", AppSettings.Load().HostRemotes);

        window.HostRemotes.Text = "https://github.com/acme/\nhttps://github.com/other/";
        window.HostRemotes_LostFocus(window.HostRemotes, new RoutedEventArgs());
        Assert.Equal(window.HostRemotes.Text, AppSettings.Load().HostRemotes);
    });

    [Fact]
    public void AuthorisingAnAgentEndsInASignedPublishedFleet() => sta.Run(() =>
    {
        using var scene = Open("before.toml", 5);
        var window = scene.Window;
        FillDocs(window);
        Assert.StartsWith("Chosen:  coord-docs", window.AccessAgentText.Text);

        StaWindowAdminScene.ClickAndWait(window.AccessAuthoriseButton);
        Wait(scene);

        Assert.Equal([FleetAccessLogic.AuthoriseCaption, "Sign the fleet"], scene.Platform.Confirmations.Select(asked => asked.Item2));
        Assert.Contains("ALL 1 worker host in the fleet", scene.Platform.Confirmations[0].Item1);
        Assert.Contains("Change:   authorises coord-docs to task the hosts", scene.Platform.Confirmations[1].Item1);
        // The app asks for no engine and writes none: hosts never use a coordinator's default to choose one.
        var expected = Vector("add-coordinator-no-engine-after.toml");
        Assert.DoesNotContain("default_engine", Encoding.UTF8.GetString(expected));
        Assert.Equal(expected, Assert.Single(scene.Platform.Signed).Document);
        Assert.Equal("strugglebus-fleet", scene.Platform.Signed[0].Purpose);
        Assert.Equal(Convert.ToBase64String(expected), Published(scene).GetProperty("body").GetString());
        Assert.Equal(6, Published(scene).GetProperty("serial").GetInt64());
        Assert.Contains(FleetPublishLogic.HelloPrompt(6), scene.Platform.HelloPrompts);
        Assert.StartsWith("Published fleet serial 6 at ", window.FleetResult.Text);
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void AWholeOwnerIsCalledOutBeforeSigningAndSayingNoSignsNothing() => sta.Run(() =>
    {
        using var scene = Open("before.toml", 5);
        FillDocs(scene.Window);
        scene.Window.AccessRepos.Text = "https://github.com/acme/";
        scene.Platform.ConfirmAnswer = false;

        StaWindowAdminScene.ClickAndWait(scene.Window.AccessAuthoriseButton);

        Assert.Contains("https://github.com/acme/   <<< WARNING", Assert.Single(scene.Platform.Confirmations).Item1);
        SignReviewAssert.CancelSignedNothing(scene, FleetAccessLogic.AuthoriseCaption);
        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Bus.RequestsTo(PublishRoute));
    });

    [Fact]
    public void ValuesTheHostsWouldRefuseStopBeforeAnyQuestion() => sta.Run(() =>
    {
        using var scene = Open("before.toml", 5);
        var window = scene.Window;

        StaWindowAdminScene.ClickAndWait(window.AccessAuthoriseButton);
        Assert.Equal(FleetAccessLogic.ChooseAgent, scene.Notice);

        FillDocs(window);
        window.AccessRepos.Text = "https://github.com/other/repo";
        StaWindowAdminScene.ClickAndWait(window.AccessAuthoriseButton);
        Assert.Contains("outside the locations this site allows", scene.Notice);

        window.AccessRepos.Text = "https://github.com/acme/handbook";
        window.HostRemotes.Text = string.Empty;
        StaWindowAdminScene.ClickAndWait(window.AccessAuthoriseButton);
        Assert.Equal(FleetAccessLogic.NoRemotes, scene.Notice);
        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.Signed);
    });

    [Fact]
    public void RemovingACoordinatorOrAHostEndsInASignedPublishedFleet() => sta.Run(() =>
    {
        using (var scene = Open("two-each.toml", 7))
        {
            var row = ((IEnumerable<FleetEntryRow>)scene.Window.FleetEntriesList.ItemsSource).Single(entry => entry.Name == "coord-docs");
            scene.Window.FleetEntryRemove_Click(new Button { Tag = "not a row" }, new RoutedEventArgs());
            scene.Window.FleetEntryRemove_Click(new Button { Tag = row }, new RoutedEventArgs());
            Wait(scene);

            Assert.Equal([FleetAccessLogic.RemoveCaption, "Sign the fleet"], scene.Platform.Confirmations.Select(asked => asked.Item2));
            Assert.Contains(FleetAccessLogic.NotInstant, scene.Platform.Confirmations[0].Item1);
            Assert.Equal(Convert.ToBase64String(Vector("remove-coordinator-after.toml")), Published(scene).GetProperty("body").GetString());
            Assert.Contains("takes away coord-docs's authority", Published(scene).GetProperty("reason").GetString());
        }

        using var hosts = Open("two-each.toml", 7);
        var host = ((IEnumerable<FleetEntryRow>)hosts.Window.FleetEntriesList.ItemsSource).Single(entry => entry.Name == "host-office2-host");
        hosts.Window.FleetEntryRemove_Click(new Button { Tag = host }, new RoutedEventArgs());
        Wait(hosts);
        Assert.Equal(Convert.ToBase64String(Vector("remove-host-after.toml")), Published(hosts).GetProperty("body").GetString());
    });

    [Fact]
    public void CancelBeforeARemovalIsSignedSignsNothing() => sta.Run(() =>
    {
        using var scene = Open("two-each.toml", 7);
        scene.Platform.ConfirmAnswer = false;
        scene.Window.FleetEntryRemove_Click(new Button { Tag = RowOf(scene, "coord-docs") }, new RoutedEventArgs());
        StaWindowAdminScene.Until(() => scene.Platform.Reviews.Count > 0 && !scene.Window.Review.View.IsOpen, "the answer");

        SignReviewAssert.CancelSignedNothing(scene, FleetAccessLogic.RemoveCaption);
        Assert.StartsWith("Takes away coord-docs's authority", scene.Platform.Reviews[0].Effect);
        Assert.Empty(scene.Bus.RequestsTo(PublishRoute));
    });

    private const string Office2Retired =
        """
        [{"id":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb","name":"host-office2-host","description":"","host":"OFFICE2","state":"retired","credential_epoch":3,"last_seen_at":null,"actions":[]},
         {"id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","name":"host-office1-host","description":"","host":"OFFICE1","state":"enabled","credential_epoch":1,"last_seen_at":null,"actions":[]}]
        """;

    [Fact]
    public void ARetiredHostIsMarkedAndItsButtonTakesItOutInOneSignedChange() => sta.Run(() =>
    {
        using var scene = Open("two-each.toml", 7, managed: Office2Retired);
        var window = scene.Window;

        Assert.Equal(FleetAccessLogic.RetiredMark, RowOf(scene, "host-office2-host").RetiredLabel);
        Assert.Equal("", RowOf(scene, "host-office1-host").RetiredLabel);
        Assert.EndsWith(FleetAccessLogic.RetiredSummary(1), window.FleetAccessSummary.Text);

        window.FleetEntryRemove_Click(new Button { Tag = RowOf(scene, "host-office2-host") }, new RoutedEventArgs());
        Wait(scene);

        Assert.Equal([FleetAccessLogic.RemoveCaption, "Sign the fleet"], scene.Platform.Confirmations.Select(asked => asked.Item2));
        Assert.Contains(
            "these lines removed:\n[[host]]\nagent_name = \"host-office2-host\"\nagent_id   = \"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb\"\n\nEvery other byte is kept.",
            scene.Platform.Confirmations[0].Item1);
        Assert.Contains("Change:   removes retired worker host host-office2-host", scene.Platform.Confirmations[1].Item1);
        Assert.Equal(Convert.ToBase64String(Vector("remove-host-after.toml")), Published(scene).GetProperty("body").GetString());
    });

    [Fact]
    public void StoppingBeforeARetiredHostsRemovalIsSignedChangesNothing() => sta.Run(() =>
    {
        using var scene = Open("two-each.toml", 7, managed: Office2Retired);
        scene.Platform.ConfirmAnswer = false;
        scene.Window.FleetEntryRemove_Click(new Button { Tag = RowOf(scene, "host-office2-host") }, new RoutedEventArgs());
        Wait(scene);

        Assert.Equal(FleetAccessLogic.RetiredStays("host-office2-host"), scene.Window.FleetResult.Text);
        SignReviewAssert.CancelSignedNothing(scene, FleetAccessLogic.RemoveCaption);
        Assert.Empty(scene.Bus.RequestsTo(PublishRoute));
    });

    // ---- Retiring a host on Admin, Agents ----------------------------------------------------

    private const string Office2Id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
    private const string RetireRoute = "POST /api/mobile/admin/agents/" + Office2Id + "/control";

    private static AdminRowAction Retire(string name, string id) =>
        new(new AdminRow { Kind = AdminRowKind.Agent, Id = id, Name = name, State = "enabled", Version = 3 }, "retire", "Retire this agent permanently.");

    /// <summary>Presses Retire on Admin, Agents for <paramref name="action"/>, with an audit reason, and waits for all of it.</summary>
    private static void PressRetire(StaWindowAdminScene scene, AdminRowAction action)
    {
        scene.Bus.On($"POST /api/mobile/admin/agents/{action.Row.Id}/control", _ =>
            StaWindowAdminBus.Ok(JsonSerializer.Serialize(new { applied = true, detail = "Retired.", target_label = action.Row.Name, state = "retired" })));
        scene.Window.ActionReason.Text = "machine re-enrolled";
        var button = new Button { Tag = action };
        scene.Window.AdminRowAction_Click(button, new RoutedEventArgs());
        StaWindowAdminScene.WaitFor(button);
    }

    [Fact]
    public void RetiringAHostInTheFleetTakesItOutInOneSignedChangeByDefault() => sta.Run(() =>
    {
        using var scene = Open("two-each.toml", 7);

        PressRetire(scene, Retire("host-office2-host", Office2Id));

        var (message, caption) = Assert.Single(scene.Platform.Choices);
        Assert.Equal(AdminFlow.RetireHostCaption, caption);
        Assert.Contains("\n\n" + AdminFlow.HostInFleet + "\n\n", message);
        Assert.Equal("retire", JsonDocument.Parse(Assert.Single(scene.Bus.RequestsTo(RetireRoute)).Body).RootElement.GetProperty("action").GetString());
        Assert.Equal([FleetAccessLogic.RemoveCaption, "Sign the fleet"], scene.Platform.Confirmations.Select(asked => asked.Item2));
        Assert.Contains("these lines removed:\n[[host]]\nagent_name = \"host-office2-host\"", scene.Platform.Confirmations[0].Item1);
        Assert.Equal(Convert.ToBase64String(Vector("remove-host-after.toml")), Published(scene).GetProperty("body").GetString());
        Assert.StartsWith("host-office2-host: Retired.\n\n", scene.Window.AdminResult.Text);
        Assert.Contains("removes retired worker host host-office2-host", scene.Window.AdminResult.Text);
    });

    [Fact]
    public void WhenSigningIsCancelledAfterTheRetireTheRetireStandsAndSaysSo() => sta.Run(() =>
    {
        using var scene = Open("two-each.toml", 7);
        scene.Platform.ConfirmAnswers.Enqueue(true);
        scene.Platform.ConfirmAnswers.Enqueue(false);

        PressRetire(scene, Retire("host-office2-host", Office2Id));

        Assert.Single(scene.Bus.RequestsTo(RetireRoute));
        Assert.Empty(scene.Bus.RequestsTo(PublishRoute));
        SignReviewAssert.CancelSignedNothing(scene, "Sign the fleet");
        Assert.Equal("host-office2-host: Retired.\n\n" + AdminFlow.RetiredStillListed("host-office2-host", AdminFlow.FleetNotSigned), scene.Window.AdminResult.Text);
        Assert.Contains("can take it out later", scene.Window.AdminResult.Text);
    });

    [Fact]
    public void WhenPublishingFailsAfterTheRetireTheRetireStandsAndTheBusWordsAreShown() => sta.Run(() =>
    {
        using var scene = Open("two-each.toml", 7);
        scene.Bus.On(PublishRoute, _ => StaWindowAdminBus.Fail(500, "Store unavailable."));

        PressRetire(scene, Retire("host-office2-host", Office2Id));

        Assert.Single(scene.Bus.RequestsTo(RetireRoute));
        Assert.StartsWith("host-office2-host: Retired.\n\nhost-office2-host is retired, but the fleet was not changed: ", scene.Window.AdminResult.Text);
        Assert.Contains("Store unavailable.", scene.Window.AdminResult.Text);
    });

    [Fact]
    public void RetireOnlyLeavesTheFleetAloneAndCancelDoesNothing() => sta.Run(() =>
    {
        using var scene = Open("two-each.toml", 7);
        scene.Platform.ChoiceAnswer = false;
        PressRetire(scene, Retire("host-office2-host", Office2Id));

        Assert.Single(scene.Bus.RequestsTo(RetireRoute));
        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Bus.RequestsTo(PublishRoute));
        Assert.Equal("host-office2-host: Retired.", scene.Window.AdminResult.Text);

        scene.Platform.ChoiceAnswer = null;
        PressRetire(scene, Retire("host-office2-host", Office2Id));
        Assert.Single(scene.Bus.RequestsTo(RetireRoute));
        Assert.Equal(2, scene.Platform.Choices.Count);
    });

    [Fact]
    public void RetiringAHostTheFleetDoesNotListIsTheUsualReview() => sta.Run(() =>
    {
        using var scene = Open("before.toml", 5);
        PressRetire(scene, Retire("host-office2-host", Office2Id));

        Assert.Empty(scene.Platform.Choices);
        Assert.Equal("Review operator action", Assert.Single(scene.Platform.Confirmations).Item2);
        Assert.DoesNotContain(AdminFlow.HostInFleet, scene.Platform.Confirmations[0].Item1);
        Assert.Single(scene.Bus.RequestsTo(RetireRoute));
        Assert.Empty(scene.Bus.RequestsTo(PublishRoute));
    });

    [Fact]
    public void TheOnlyCoordinatorCannotBeRemovedAndAHandEditedTableIsNotGuessedAt() => sta.Run(() =>
    {
        using (var scene = Open("before.toml", 5))
        {
            var only = ((IEnumerable<FleetEntryRow>)scene.Window.FleetEntriesList.ItemsSource).Single(entry => entry.Kind == "coordinator");
            scene.Window.FleetEntryRemove_Click(new Button { Tag = only }, new RoutedEventArgs());
            Wait(scene);
            Assert.StartsWith("This is the only agent authorised to task the hosts.", scene.Notice);
            Assert.Empty(scene.Platform.Confirmations);
        }

        using var edited = Open("hand-edited.toml", 7);
        var row = ((IEnumerable<FleetEntryRow>)edited.Window.FleetEntriesList.ItemsSource).Single(entry => entry.Name == "coord-docs");
        edited.Window.FleetEntryRemove_Click(new Button { Tag = row }, new RoutedEventArgs());
        Wait(edited);
        Assert.EndsWith("Or ask for help on #humans.", edited.Notice);
        Assert.Empty(edited.Platform.Signed);
    });

    private static FleetEntryRow RowOf(StaWindowAdminScene scene, string name) =>
        ((IEnumerable<FleetEntryRow>)scene.Window.FleetEntriesList.ItemsSource).Single(entry => entry.Name == name);

    [Fact]
    public void ChangingACoordinatorFillsTheFormAndEndsInOneSignedPublishedFleet() => sta.Run(() =>
    {
        using var scene = Open("two-each.toml", 7);
        var window = scene.Window;

        window.FleetEntryChange_Click(new Button { Tag = RowOf(scene, "coord-docs") }, new RoutedEventArgs());

        Assert.Equal(("docs", "https://github.com/acme/docs-notes", "docs-notes", "https://github.com/acme/handbook"),
            (window.AccessProject.Text, window.AccessNotesRepo.Text, window.AccessNotesChannel.Text, window.AccessRepos.Text));
        Assert.Equal(FleetAccessLogic.ChangeButton, window.AccessAuthoriseButton.Content);
        Assert.Equal(Visibility.Visible, window.AccessChangeCancelButton.Visibility);
        Assert.StartsWith("Changing what coord-docs may work in.", window.AccessAgentText.Text);

        window.AccessNotesChannel.Text = "docs-chat";
        window.AccessRepos.Text = "https://github.com/acme/handbook\nhttps://github.com/acme/wiki";
        StaWindowAdminScene.ClickAndWait(window.AccessAuthoriseButton);
        Wait(scene);

        Assert.Equal([FleetAccessLogic.ChangeCaption, "Sign the fleet"], scene.Platform.Confirmations.Select(asked => asked.Item2));
        var question = scene.Platform.Confirmations[0].Item1;
        Assert.Contains("Notes channel: from docs-notes to docs-chat.", question);
        Assert.Contains("before the change:\n  https://github.com/acme/handbook\n", question);
        Assert.Contains("ALL 2 worker hosts in the fleet", question);
        Assert.Contains("  https://github.com/acme/wiki", question);
        Assert.Contains("Change:   changes what coord-docs may work in", scene.Platform.Confirmations[1].Item1);

        var expected = Encoding.UTF8.GetBytes(Encoding.UTF8.GetString(Vector("two-each.toml"))
            .Replace("serial = 7\n", "serial = 8\n")
            .Replace("notes_channel  = \"docs-notes\"\n", "notes_channel  = \"docs-chat\"\n")
            .Replace("repos          = [\"https://github.com/acme/handbook\"]\n", "repos          = [\"https://github.com/acme/handbook\", \"https://github.com/acme/wiki\"]\n"));
        Assert.Equal(expected, Assert.Single(scene.Platform.Signed).Document);
        Assert.Equal("strugglebus-fleet", scene.Platform.Signed[0].Purpose);
        Assert.Equal(Convert.ToBase64String(expected), Published(scene).GetProperty("body").GetString());
        Assert.Equal(8, Published(scene).GetProperty("serial").GetInt64());
        Assert.Contains(FleetPublishLogic.HelloPrompt(8), scene.Platform.HelloPrompts);
        Assert.StartsWith("Published fleet serial 8 at ", window.FleetResult.Text);

        // The form is back to authorising.
        Assert.Equal(FleetAccessLogic.AuthoriseButton, window.AccessAuthoriseButton.Content);
        Assert.Equal(Visibility.Collapsed, window.AccessChangeCancelButton.Visibility);
        Assert.StartsWith("No agent chosen", window.AccessAgentText.Text);
    });

    [Fact]
    public void CancellingAChangePutsTheFormBackAndSayingNoOrChangingNothingSignsNothing() => sta.Run(() =>
    {
        using var scene = Open("before.toml", 5);
        var window = scene.Window;
        FillDocs(window);

        // A host's row and anything that is not a row change nothing.
        window.FleetEntryChange_Click(new Button { Tag = RowOf(scene, "host-office1-host") }, new RoutedEventArgs());
        window.FleetEntryChange_Click(new Button { Tag = "not a row" }, new RoutedEventArgs());
        Assert.Equal("docs", window.AccessProject.Text);

        window.FleetEntryChange_Click(new Button { Tag = RowOf(scene, "coord-main") }, new RoutedEventArgs());
        Assert.Equal(("app", "https://github.com/acme/"), (window.AccessProject.Text, window.AccessRepos.Text));

        // The only coordinator can be changed; saying no keeps the change open and signs nothing.
        scene.Platform.ConfirmAnswer = false;
        window.AccessRepos.Text = "https://github.com/acme/app";
        StaWindowAdminScene.ClickAndWait(window.AccessAuthoriseButton);
        Assert.Contains("Taken away: https://github.com/acme/.", Assert.Single(scene.Platform.Confirmations).Item1);
        SignReviewAssert.CancelSignedNothing(scene, FleetAccessLogic.ChangeCaption);
        Assert.Equal(FleetAccessLogic.ChangeButton, window.AccessAuthoriseButton.Content);

        // Reloading keeps the change open.
        StaWindowAdminScene.ClickAndWait(window.FleetAccessReload);
        Assert.StartsWith("Changing what coord-main may work in.", window.AccessAgentText.Text);

        window.AccessRepos.Text = "https://github.com/acme/";
        StaWindowAdminScene.ClickAndWait(window.AccessAuthoriseButton);
        Assert.StartsWith("Nothing was changed.", scene.Notice);

        window.AccessChangeCancel_Click(window.AccessChangeCancelButton, new RoutedEventArgs());
        Assert.Equal(("docs", "https://github.com/acme/docs-notes", "docs-notes", "https://github.com/acme/handbook"),
            (window.AccessProject.Text, window.AccessNotesRepo.Text, window.AccessNotesChannel.Text, window.AccessRepos.Text));
        Assert.StartsWith("Chosen:  coord-docs", window.AccessAgentText.Text);
        Assert.Equal(FleetAccessLogic.AuthoriseButton, window.AccessAuthoriseButton.Content);
        Assert.Equal(Visibility.Collapsed, window.AccessChangeCancelButton.Visibility);
        window.AccessChangeCancel_Click(window.AccessChangeCancelButton, new RoutedEventArgs());

        // Choosing an agent to authorise ends a change too.
        window.FleetEntryChange_Click(new Button { Tag = RowOf(scene, "coord-main") }, new RoutedEventArgs());
        var choice = ((IEnumerable<AgentChoice>)window.AccessAgentsList.ItemsSource).Single();
        window.AccessAgent_Click(new Button { Tag = choice }, new RoutedEventArgs());
        Assert.Equal(FleetAccessLogic.AuthoriseButton, window.AccessAuthoriseButton.Content);
        Assert.Equal("docs", window.AccessProject.Text);

        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Bus.RequestsTo(PublishRoute));
    });

    [Fact]
    public void WithNoKeyToAskTheChangeIsSavedForSigningElsewhere() => sta.Run(() =>
    {
        var folder = Directory.CreateTempSubdirectory("fleet-access-test-").FullName;
        try
        {
            using var scene = Open("before.toml", 5, canSign: false);
            scene.Platform.FleetSavePath = Path.Combine(folder, "fleet.toml");
            FillDocs(scene.Window);

            StaWindowAdminScene.ClickAndWait(scene.Window.AccessAuthoriseButton);
            Wait(scene);

            Assert.Equal(Vector("add-coordinator-no-engine-after.toml"), File.ReadAllBytes(scene.Platform.FleetSavePath));
            Assert.True(File.Exists(scene.Platform.FleetSavePath + ".signers"));
            Assert.StartsWith("Saved fleet serial 6 (authorises coord-docs to task the hosts) as ", scene.Window.FleetResult.Text);
            Assert.Empty(scene.Bus.RequestsTo(PublishRoute));

            scene.Platform.FleetSavePath = null;
            scene.Window.FleetResultPanel.Visibility = Visibility.Collapsed;
            StaWindowAdminScene.ClickAndWait(scene.Window.AccessAuthoriseButton);
            Wait(scene);
            Assert.Equal(FleetJoinLogic.NothingChanged, scene.Window.FleetResult.Text);
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    });

    [Fact]
    public void ASiteWithNoFleetStartsOneInTheAppWithNoFile() => sta.Run(() =>
    {
        using var scene = Open(fleet: null, serial: 0);
        var window = scene.Window;

        Assert.Equal(Visibility.Visible, window.FleetStartPanel.Visibility);
        Assert.Equal("The bus holds no fleet yet. Start one below.", window.FleetAccessSummary.Text);
        Assert.Empty((IEnumerable<FleetEntryRow>)window.FleetEntriesList.ItemsSource);

        window.FleetOwner.Text = " Alex ";
        StaWindowAdminScene.ClickAndWait(window.FleetStartButton);
        Wait(scene);

        Assert.Equal([FleetAccessLogic.StartCaption, "Sign the fleet"], scene.Platform.Confirmations.Select(asked => asked.Item2));
        Assert.Contains("Change:   starts this site's fleet, empty, owned by Alex", scene.Platform.Confirmations[1].Item1);
        var first = Vector("start-owner.toml");
        Assert.Equal(first, Assert.Single(scene.Platform.Signed).Document);
        Assert.Equal("strugglebus-fleet", scene.Platform.Signed[0].Purpose);
        Assert.Equal(1, Published(scene).GetProperty("serial").GetInt64());
        Assert.Equal(Convert.ToBase64String(first), Published(scene).GetProperty("body").GetString());
        Assert.Contains(FleetPublishLogic.HelloPrompt(1), scene.Platform.HelloPrompts);
        Assert.StartsWith("Published fleet serial 1 at ", window.FleetResult.Text);
    });

    [Fact]
    public void ABadOwnerNameOrSayingNoStartsNothing() => sta.Run(() =>
    {
        using var scene = Open(fleet: null, serial: 0);
        var window = scene.Window;

        window.FleetOwner.Text = "Alex \"the\" owner";
        StaWindowAdminScene.ClickAndWait(window.FleetStartButton);
        Assert.StartsWith("The owner's name may hold letters", scene.Notice);
        Assert.Empty(scene.Platform.Confirmations);

        window.FleetOwner.Text = string.Empty;
        scene.Platform.ConfirmAnswer = false;
        StaWindowAdminScene.ClickAndWait(window.FleetStartButton);
        Assert.Single(scene.Platform.Confirmations);
        SignReviewAssert.CancelSignedNothing(scene, FleetAccessLogic.StartCaption);
        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Bus.RequestsTo(PublishRoute));
    });

    [Fact]
    public void AFleetIsNeverStartedOverOneTheBusHolds() => sta.Run(() =>
    {
        using var scene = Open("before.toml", 5);

        Assert.Equal(Visibility.Collapsed, scene.Window.FleetStartPanel.Visibility);
        StaWindowAdminScene.ClickAndWait(scene.Window.FleetStartButton);

        Assert.StartsWith("The bus already holds a fleet.", scene.Notice);
        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.Signed);
    });

    [Fact]
    public void WithoutOperatorAccessNothingIsComposed() => sta.Run(() =>
    {
        using var scene = Open("before.toml", 5, withGrant: false);
        FillDocs(scene.Window);

        StaWindowAdminScene.ClickAndWait(scene.Window.AccessAuthoriseButton);
        Assert.Equal(AdminFlow.GrantNeeded, scene.Notice);
        StaWindowAdminScene.ClickAndWait(scene.Window.FleetStartButton);
        Assert.Equal(AdminFlow.GrantNeeded, scene.Notice);

        var row = ((IEnumerable<FleetEntryRow>)scene.Window.FleetEntriesList.ItemsSource).First();
        scene.Window.FleetEntryRemove_Click(new Button { Tag = row }, new RoutedEventArgs());
        Wait(scene);
        Assert.Empty(scene.Platform.Verified);
        Assert.Empty(scene.Platform.Confirmations);
    });

    [Fact]
    public void AFleetOutsideTheStrictReadingShowsNothingToRemoveAndIsNotStartedOver() => sta.Run(() =>
    {
        using var scene = Open("unknown-table.toml", 5);

        Assert.Empty((IEnumerable<FleetEntryRow>)scene.Window.FleetEntriesList.ItemsSource);
        Assert.StartsWith("The bus holds a fleet this app cannot read strictly", scene.Window.FleetAccessSummary.Text);
        Assert.Equal(Visibility.Collapsed, scene.Window.FleetStartPanel.Visibility);

        StaWindowAdminScene.ClickAndWait(scene.Window.FleetAccessReload);
        Assert.Empty((IEnumerable<FleetEntryRow>)scene.Window.FleetEntriesList.ItemsSource);
    });
}
