using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using Microsoft.Win32;

namespace StruggleBusMonitor.Tests;

/// <summary>Admin, People (B-121e) in the real window, against a loopback bus and a fake Windows.</summary>
[Collection(StaWindowAdminCollection.Name)]
public class PeopleWindowTests(StaWindowAdminFixture sta)
{
    private const string Invite = "MADE-UP-INVITE-TEXT";
    private const string HelloNotCompleted = "Windows Hello verification was not completed.";

    private const string TwoPeople = """
        {"humans":[
          {"id":"h1","name":"chris","display_name":"Chris","status":"active","created_at":"2025-03-01T10:00:00Z"},
          {"id":"h2","name":"old","display_name":"Old Account","status":"removed","created_at":"2025-02-01T10:00:00Z"},
          {"id":"h3","name":"alex","display_name":"Alex","status":"active","created_at":"2025-04-01T10:00:00Z"}],
         "you":"h1"}
        """;

    private const string OnePerson = """
        {"humans":[{"id":"h1","name":"chris","display_name":"Chris","status":"active","created_at":"2025-03-01T10:00:00Z"},
          {"id":"h3","name":"alex","display_name":"Alex","status":"removed","created_at":"2025-04-01T10:00:00Z"}],
         "you":"h1"}
        """;

    private const string OlderBus = """
        {"humans":[
          {"id":"h1","name":"chris","display_name":"Chris","status":"active","created_at":"2025-03-01T10:00:00Z"},
          {"id":"h3","name":"alex","display_name":"Alex","status":"active","created_at":"2025-04-01T10:00:00Z"}]}
        """;

    private const string OneInvite = """
        {"invites":[{"id":"i1","name":"sam","created_at":"2025-05-01T10:00:00Z","expires_at":"2025-05-01T11:00:00Z"}]}
        """;

    private const string ThreeInvites = """
        {"invites":[{"id":"i1","name":"sam","created_at":"2025-05-01T10:00:00Z","expires_at":"2025-05-01T11:00:00Z"},
          {"id":"i2","name":"kim","created_at":"2025-05-01T10:00:00Z","expires_at":"2025-05-01T11:00:00Z"},
          {"id":"i3","name":"lee","created_at":"2025-05-01T10:00:00Z","expires_at":"2025-05-01T11:00:00Z"}]}
        """;

    private const string ListRoute = "POST /api/mobile/humans/list";
    private const string InvitesRoute = "POST /api/mobile/humans/invites";
    private const string InviteRoute = "POST /api/mobile/humans/invite";
    private const string NameRoute = "POST /api/mobile/humans/self/display-name";
    private const string RemoveRoute = "POST /api/mobile/humans/h3/remove";

    /// <summary>
    /// An enrolled window with Admin, People open and its list read. With <paramref name="busVersion"/>
    /// the bus's log says that version and the window has read it first; without, the version is
    /// unknown. Null <paramref name="invites"/> leaves the invites route to answer as a bus without it.
    /// </summary>
    private static StaWindowAdminScene OpenPeople(string humans = TwoPeople, string? invites = OneInvite, bool withGrant = true, string? busVersion = null)
    {
        var scene = new StaWindowAdminScene().Enroll(withGrant);
        try
        {
            scene.Bus.On("GET /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok("[]"));
            scene.Bus.On("POST /api/mobile/admin/agents", _ => StaWindowAdminBus.Ok("[]"));
            scene.Bus.On("GET /api/mobile/admin/devices", _ => StaWindowAdminBus.Ok("[]"));
            scene.Bus.On("GET /api/mobile/admin/service-principals", _ => StaWindowAdminBus.Ok("[]"));
            scene.Bus.On(ListRoute, _ => StaWindowAdminBus.Ok(humans));
            if (invites is not null) scene.Bus.On(InvitesRoute, _ => StaWindowAdminBus.Ok(invites));
            if (busVersion is not null) scene.Bus.On("GET /api/mobile/admin/logs", _ => StaWindowAdminBus.Ok($$"""{"version":"{{busVersion}}","started_at":null,"entries":[]}"""));
            scene.Open();
            if (busVersion is not null) StaWindowAdminScene.Until(() => scene.Window.ConnectedBusVersion is not null, "the bus's version");
            scene.Window.AdminNav.IsChecked = true;
            StaWindowAdminScene.Until(() => scene.Window.AdminDevicesSummary.Text.Length > 0, "the Admin lists");
            scene.Window.ShowAdminPlace(AdminPlace.People);
            StaWindowAdminScene.Until(() => scene.Window.PeopleSummary.Text.Length > 0 || scene.Notice.Length > 0, "the people");
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    private static List<PersonRow> Rows(MainWindow window) => ((IEnumerable<PersonRow>)window.PeopleList.ItemsSource).ToList();

    private static PersonRow Row(MainWindow window, string handle) => Rows(window).Single(row => row.Handle == handle);

    private static JsonElement Body(BusRequest request) => JsonDocument.Parse(request.Body).RootElement;

    private static void Press(Action<object, RoutedEventArgs> handler, object? tag = null)
    {
        var button = new Button { Tag = tag };
        handler(button, new RoutedEventArgs());
        StaWindowAdminScene.WaitFor(button);
    }

    private static void AnswerDisplayName(StaWindowAdminBus bus) => bus.On(NameRoute, request => StaWindowAdminBus.Ok(JsonSerializer.Serialize(new
    {
        id = "h1", name = "chris", display_name = Body(request).GetProperty("display_name").GetString(), status = "active", created_at = "2025-03-01T10:00:00Z"
    })));

    /// <summary>Saves the display name, which is how the App learns which person is this device's.</summary>
    private static void SaveName(StaWindowAdminScene scene, string name = "Chris W")
    {
        AnswerDisplayName(scene.Bus);
        scene.Window.PeopleDisplayName.Text = name;
        StaWindowAdminScene.ClickAndWait(scene.Window.PeopleSaveName);
    }

    private static void AnswerInvite(StaWindowAdminBus bus) => bus.On(InviteRoute, _ => StaWindowAdminBus.Ok(
        $$"""{"id":"i9","name":"sam","created_at":"2025-05-01T10:00:00Z","expires_at":"2099-05-01T11:00:00Z","invite":"{{Invite}}"}"""));

    private static void MakeInvite(StaWindowAdminScene scene)
    {
        AnswerInvite(scene.Bus);
        scene.Window.PeopleInviteName.Text = "sam";
        StaWindowAdminScene.ClickAndWait(scene.Window.PeopleInviteButton);
        Assert.Equal(Invite, scene.Window.EnrollResultSecret.Text);
    }

    // ---- The list ----------------------------------------------------------------------------

    [Fact]
    public void ThePeopleAreListedActiveFirstWithTheirHandlesAndTheWaitingInvites() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;

        Assert.Equal(["Chris (human:chris)", "Alex (human:alex)", "Old Account (human:old)"], Rows(window).Select(row => row.Label));
        Assert.Equal(["active", "active", "removed"], Rows(window).Select(row => row.StatusLabel));
        Assert.Equal([true, false, false], Rows(window).Select(row => row.IsYou));
        Assert.Equal([false, true, false], Rows(window).Select(row => row.CanRemove));
        Assert.Equal("2 people on the site, 1 removed.", window.PeopleSummary.Text);
        Assert.Equal("human:sam", Row(window, "human:chris").Invites.Single().Handle);
        Assert.Equal(Visibility.Collapsed, window.PeopleOwnInvitesPanel.Visibility);
        Assert.Equal("Chris", window.PeopleDisplayName.Text);
        Assert.Equal("2", NavFigure(window));
        Assert.Equal("grant-secret", Body(scene.Bus.RequestsTo(ListRoute).Last()).GetProperty("grant_secret").GetString());
        Assert.DoesNotContain("verifier", scene.Bus.RequestsTo(ListRoute).Last().Body);
    });

    private static string NavFigure(MainWindow window) =>
        ((System.Collections.IEnumerable)window.AdminNavList.ItemsSource).Cast<AdminNavItem>().Single(item => item.Place == AdminPlace.People).Figure;

    [Fact]
    public void SavingYourNameUsesWindowsHello() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;

        SaveName(scene);

        Assert.Equal("Change your display name to Chris W", scene.Platform.HelloPrompts.Single());
        Assert.Equal("Chris W", Body(scene.Bus.RequestsTo(NameRoute).Single()).GetProperty("display_name").GetString());
        Assert.Equal("Your display name is now Chris W (human:chris).", window.AdminResult.Text);
        Assert.Equal(2, scene.Bus.RequestsTo(ListRoute).Count);
    });

    [Fact]
    public void ABadDisplayNameIsRefusedBeforeWindowsHello() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        scene.Window.PeopleDisplayName.Text = "   ";

        StaWindowAdminScene.ClickAndWait(scene.Window.PeopleSaveName);

        Assert.Equal("Type the name people will see, like Sam Smith.", scene.Notice);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo(NameRoute));
    });

    [Fact]
    public void TheOnlyActivePersonIsYouAndCannotBeRemoved() => sta.Run(() =>
    {
        using var scene = OpenPeople(OnePerson, """{"invites":[]}""");
        var window = scene.Window;

        Assert.True(Row(window, "human:chris").IsYou);
        Assert.All(Rows(window), row => Assert.False(row.CanRemove));
        Assert.Equal("Chris", window.PeopleDisplayName.Text);
        Assert.Equal(Visibility.Collapsed, window.PeopleOwnInvitesPanel.Visibility);
    });

    [Fact]
    public void WithoutTheWriteGrantTheListSaysSoAndAsksNothing() => sta.Run(() =>
    {
        using var scene = OpenPeople(withGrant: false);

        Assert.Equal(AdminFlow.GrantNeeded, scene.Window.PeopleSummary.Text);
        Assert.Empty(scene.Bus.RequestsTo(ListRoute));
    });

    [Fact]
    public void AnOlderBusThatDoesNotSayWhoYouAreMarksNobody() => sta.Run(() =>
    {
        using var scene = OpenPeople(OlderBus);
        var window = scene.Window;

        Assert.All(Rows(window), row => Assert.False(row.IsYou));
        Assert.All(Rows(window), row => Assert.True(row.CanRemove));
        Assert.Contains("doesn't say which of them is you", window.PeopleSummary.Text);
        Assert.Equal(Visibility.Visible, window.PeopleOwnInvitesPanel.Visibility);
        Assert.Equal("human:sam", ((IEnumerable<InviteRow>)window.PeopleOwnInvites.ItemsSource).Single().Handle);
    });

    // ---- A bus too old for some of it (B-131) ---------------------------------------------------

    [Fact]
    public void ABusTooOldForInvitesStillListsThePeopleAndSaysWhatItNeeds() => sta.Run(() =>
    {
        using var scene = OpenPeople(invites: null, busVersion: "0.2.87");
        var window = scene.Window;

        Assert.Equal(string.Empty, scene.Notice);
        Assert.Equal(["Chris (human:chris)", "Alex (human:alex)", "Old Account (human:old)"], Rows(window).Select(row => row.Label));
        Assert.Equal("2 people on the site, 1 removed.", window.PeopleSummary.Text);
        Assert.Equal("Invites and removing a person need bus 0.2.88 or later. This bus is 0.2.87.", window.PeopleBusTooOld.Text);
        Assert.Equal(Visibility.Visible, window.PeopleBusTooOld.Visibility);
        Assert.Equal(Visibility.Collapsed, window.PeopleInviteCard.Visibility);
        Assert.Equal(Visibility.Visible, window.PeopleNameCard.Visibility);
        Assert.All(Rows(window), row => Assert.False(row.CanRemove));
        Assert.All(Rows(window), row => Assert.False(row.HasInvites));
        Assert.Empty(scene.Bus.RequestsTo(InvitesRoute));
    });

    [Fact]
    public void WithTheBussVersionUnknownTheInvitesAreAskedForAndARefusalReachesTheUser() => sta.Run(() =>
    {
        using var scene = OpenPeople(invites: null);

        Assert.Null(scene.Window.ConnectedBusVersion);
        Assert.Single(scene.Bus.RequestsTo(InvitesRoute));
        Assert.Contains(AdminFlow.UnknownRouteDetail, scene.Notice);
        Assert.Equal(Visibility.Collapsed, scene.Window.PeopleBusTooOld.Visibility);
    });

    [Fact]
    public void ABusNewEnoughShowsInvitesAndRemoval() => sta.Run(() =>
    {
        using var scene = OpenPeople(busVersion: "0.2.88");
        var window = scene.Window;

        Assert.Equal(Visibility.Collapsed, window.PeopleBusTooOld.Visibility);
        Assert.Equal(Visibility.Visible, window.PeopleInviteCard.Visibility);
        Assert.True(Row(window, "human:alex").CanRemove);
        Assert.Equal("human:sam", Row(window, "human:chris").Invites.Single().Handle);
    });

    [Fact]
    public void ABusTooOldForPeopleIsNotAskedAndSaysWhatItNeeds() => sta.Run(() =>
    {
        using var scene = OpenPeople(busVersion: "0.2.86");
        var window = scene.Window;

        Assert.Equal("Admin, People needs bus 0.2.87 or later. This bus is 0.2.86.", window.PeopleSummary.Text);
        Assert.Empty(Rows(window));
        Assert.Equal(Visibility.Collapsed, window.PeopleNameCard.Visibility);
        Assert.Equal(Visibility.Collapsed, window.PeopleInviteCard.Visibility);
        Assert.Empty(scene.Bus.RequestsTo(ListRoute));
        Assert.Empty(scene.Bus.RequestsTo(InvitesRoute));
    });

    // ---- Invites -----------------------------------------------------------------------------

    [Fact]
    public void AnInviteAsksWindowsHelloFirstThenIsShownOnceOutOfScreenCaptures() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        var requestsDuringHello = -1;
        scene.Platform.WhileHello = () => requestsDuringHello = scene.Bus.RequestsTo(InviteRoute).Count;
        window.PeopleInviteLifetime.SelectedItem = PeopleLogic.Lifetimes[1];

        MakeInvite(scene);

        Assert.Equal(0, requestsDuringHello);
        Assert.Equal("Invite human:sam to the bus", scene.Platform.HelloPrompts.Single());
        var body = Body(scene.Bus.RequestsTo(InviteRoute).Single());
        Assert.Equal("sam", body.GetProperty("name").GetString());
        Assert.Equal(8 * 3600, body.GetProperty("lifetime_seconds").GetInt32());
        Assert.Equal("Invite for human:sam", window.EnrollResultTitle.Text);
        Assert.Equal(PeopleLogic.InviteText("sam", new DateTimeOffset(2099, 5, 1, 11, 0, 0, TimeSpan.Zero)), window.EnrollResultDetail.Text);
        Assert.StartsWith("Give this to sam yourself, not through the bus or an agent.", window.EnrollResultDetail.Text);
        Assert.True(window.EnrollResultSecret.IsReadOnly);
        Assert.Equal(Visibility.Visible, window.EnrollResultPanel.Visibility);
        Assert.True(scene.Platform.ExcludedFromCapture);
        Assert.Equal(string.Empty, window.PeopleInviteName.Text);
        Assert.Equal(2, scene.Bus.RequestsTo(ListRoute).Count);
    });

    [Fact]
    public void AnInviteIsNeverLoggedPostedOrKeptOnceWiped() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        MakeInvite(scene);

        window.EnrollClear_Click(window, new RoutedEventArgs());

        Assert.Equal(string.Empty, window.EnrollResultSecret.Text);
        Assert.False(scene.Platform.ExcludedFromCapture);
        Assert.DoesNotContain(scene.Bus.Requests, request => request.Route != InviteRoute && request.Body.Contains(Invite));
        Assert.DoesNotContain(Invite, string.Join("\n", ((IEnumerable<ConnectionEvent>)window.ConnectionLogList.ItemsSource).Select(entry => entry.Text)));
        Assert.DoesNotContain(Invite, window.AdminResult.Text);
        Assert.DoesNotContain(Invite, scene.Notice);
    });

    [Fact]
    public void ACopiedInviteIsKeptOutOfClipboardHistoryAndClearedAfterAMinute() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        MakeInvite(scene);

        window.EnrollCopy_Click(window, new RoutedEventArgs());
        Assert.Equal(Invite, scene.Platform.ClipboardNow);
        Assert.True(scene.Platform.ClipboardIsSecret);

        scene.Platform.EndDelay(scene.Platform.Delays.LastIndexOf(SecretClipboard.ClearAfter));
        StaWindowAdminScene.Until(() => scene.Platform.ClipboardNow is null, "the clipboard to be cleared");

        Assert.Equal(1, scene.Platform.ClipboardClears);
        Assert.Equal(Invite, window.EnrollResultSecret.Text);
    });

    [Fact]
    public void TheClipboardIsLeftAloneOnceSomethingElseWasCopied() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        MakeInvite(scene);
        window.EnrollCopy_Click(window, new RoutedEventArgs());
        scene.Platform.SetClipboardText("something the owner copied after");

        window.EnrollClear_Click(window, new RoutedEventArgs());

        Assert.Equal("something the owner copied after", scene.Platform.ClipboardNow);
        Assert.Equal(0, scene.Platform.ClipboardClears);
    });

    [Fact]
    public void ACopiedInviteIsWipedWithTheClipboardOnLeavingThePage() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        MakeInvite(scene);
        window.EnrollCopy_Click(window, new RoutedEventArgs());

        window.ShowAdminPlace(AdminPlace.Agents);

        Assert.Empty(scene.Platform.Confirmations);
        Assert.Equal(string.Empty, window.EnrollResultSecret.Text);
        Assert.Null(scene.Platform.ClipboardNow);
        Assert.False(scene.Platform.ExcludedFromCapture);
    });

    [Fact]
    public void LockingWindowsWipesTheInviteAndClearsTheClipboard() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        MakeInvite(scene);
        window.EnrollCopy_Click(window, new RoutedEventArgs());

        window.OnSessionSwitch(window, new SessionSwitchEventArgs(SessionSwitchReason.SessionLock));
        StaWindowAdminScene.Until(() => window.EnrollResultSecret.Text.Length == 0, "the invite to be wiped");

        Assert.Empty(scene.Platform.Confirmations);
        Assert.Null(scene.Platform.ClipboardNow);
        Assert.False(scene.Platform.ExcludedFromCapture);
    });

    [Fact]
    public void LeavingAnInviteNotYetCopiedAsksFirst() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        MakeInvite(scene);

        scene.Platform.ConfirmAnswers.Enqueue(false);
        window.MonitorNav.IsChecked = true;
        Assert.Equal(("This invite hasn't been copied. Leave anyway? It can't be shown again.", AdminFlow.LeaveUncopiedCaption), scene.Platform.Confirmations.Single());
        Assert.Equal(Invite, window.EnrollResultSecret.Text);
        Assert.True(scene.Platform.ExcludedFromCapture);

        window.MonitorNav.IsChecked = true;
        Assert.Equal(string.Empty, window.EnrollResultSecret.Text);
        Assert.False(scene.Platform.ExcludedFromCapture);
    });

    [Fact]
    public void EndingTheSessionWipesTheInviteWithoutAsking() => sta.Run(() =>
    {
        var scene = OpenPeople();
        try
        {
            MakeInvite(scene);
            scene.Close();

            Assert.Empty(scene.Platform.Confirmations);
            Assert.Equal(string.Empty, scene.Window.EnrollResultSecret.Text);
        }
        finally
        {
            scene.Dispose();
        }
    });

    [Fact]
    public void AnInviteIsNotMadeWithoutWindowsHelloOrWithABadName() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        AnswerInvite(scene.Bus);

        window.PeopleInviteName.Text = "root";
        StaWindowAdminScene.ClickAndWait(window.PeopleInviteButton);
        Assert.Equal("root is kept for the bus itself. Choose another name.", scene.Notice);
        Assert.Empty(scene.Platform.HelloPrompts);

        scene.Platform.HelloAnswer = false;
        window.PeopleInviteName.Text = "sam";
        StaWindowAdminScene.ClickAndWait(window.PeopleInviteButton);
        Assert.Equal(HelloNotCompleted, scene.Notice);
        Assert.Empty(scene.Bus.RequestsTo(InviteRoute));
        Assert.Equal(Visibility.Collapsed, window.EnrollResultPanel.Visibility);
    });

    [Fact]
    public void AFourthWaitingInviteIsExplainedBeforeAsking() => sta.Run(() =>
    {
        using var scene = OpenPeople(invites: ThreeInvites);
        scene.Window.PeopleInviteName.Text = "sam";

        StaWindowAdminScene.ClickAndWait(scene.Window.PeopleInviteButton);

        Assert.Equal(PeopleLogic.TooManyInvites, scene.Notice);
        Assert.Empty(scene.Platform.HelloPrompts);
    });

    [Fact]
    public void TheBussRefusalOfAFourthInviteIsExplainedToo() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        scene.Bus.On(InviteRoute, _ => StaWindowAdminBus.Fail(409, "The target changed or a limit was reached. Reload the list before trying again."));
        scene.Window.PeopleInviteName.Text = "sam";

        StaWindowAdminScene.ClickAndWait(scene.Window.PeopleInviteButton);

        Assert.Equal(PeopleLogic.TooManyInvites, scene.Notice);
        Assert.Equal(Visibility.Collapsed, scene.Window.EnrollResultPanel.Visibility);
    });

    [Fact]
    public void AWaitingInviteIsRevokedWithWindowsHello() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        scene.Bus.On("POST /api/mobile/humans/invites/i1/revoke", _ => new BusReply(204, string.Empty));
        var invite = Row(window, "human:chris").Invites.Single();

        Press(window.InviteRevoke_Click, invite);

        Assert.Equal("Cancel the invite for human:sam", scene.Platform.HelloPrompts.Single());
        Assert.Single(scene.Bus.RequestsTo("POST /api/mobile/humans/invites/i1/revoke"));
        Assert.Equal("The invite for human:sam is cancelled. It no longer works.", window.AdminResult.Text);
    });

    [Fact]
    public void AnInviteNoLongerWaitingIsSaidPlainly() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        scene.Bus.On("POST /api/mobile/humans/invites/i1/revoke", _ => StaWindowAdminBus.Fail(404, "no such invite is waiting"));

        Press(window.InviteRevoke_Click, Row(window, "human:chris").Invites.Single());

        Assert.Equal(PeopleLogic.InviteNotWaiting, window.AdminResult.Text);
    });

    // ---- Removal -----------------------------------------------------------------------------

    private static void StartRemoval(MainWindow window, string reason = "moved out")
    {
        window.PersonRemove_Click(new Button { Tag = Row(window, "human:alex") }, new RoutedEventArgs());
        Assert.Equal(Visibility.Visible, window.PeopleRemoveCard.Visibility);
        Assert.Equal("Remove Alex (human:alex)", window.PeopleRemoveTitle.Text);
        window.PeopleRemoveReason.Text = reason;
    }

    private static void Removed(StaWindowAdminBus bus, int devices = 2) => bus.On(RemoveRoute, _ => StaWindowAdminBus.Ok(
        $$"""{"outcome":"removed","human":{"id":"h3","name":"alex","display_name":"Alex","status":"removed","created_at":"2025-04-01T10:00:00Z"},"devices_revoked":{{devices}},"confirmation_id":null}"""));

    [Fact]
    public void ARemovalIsReviewedThenConfirmedWithWindowsHello() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        Removed(scene.Bus);
        StartRemoval(window);

        Press(window.PeopleRemoveGo_Click);

        var review = scene.Platform.Reviews.Single();
        Assert.Contains("Their App and phone stop working, their sessions end, any invites they made are cancelled, and their name can never be used again.", review.Details);
        Assert.Contains("Reason: moved out", review.Details);
        Assert.Equal("Remove Alex (human:alex) from the site", scene.Platform.HelloPrompts.Single());
        var body = Body(scene.Bus.RequestsTo(RemoveRoute).Single());
        Assert.Equal("moved out", body.GetProperty("reason").GetString());
        Assert.Equal(JsonValueKind.Null, body.GetProperty("confirmation_id").ValueKind);
        Assert.Equal("Alex (human:alex) was removed. 2 devices were revoked, and their sessions have ended.", window.AdminResult.Text);
        Assert.Equal(Visibility.Collapsed, window.PeopleRemoveCard.Visibility);
    });

    [Fact]
    public void ASecondRemovalSoonAfterIsReviewedAndConfirmedAgainWithTheBussId() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        var calls = 0;
        scene.Bus.On(RemoveRoute, _ => ++calls == 1
            ? new BusReply(202, """{"outcome":"confirm-needed","confirmation_id":"c-42"}""")
            : StaWindowAdminBus.Ok("""{"outcome":"removed","devices_revoked":1,"confirmation_id":null}"""));
        StartRemoval(window);

        Press(window.PeopleRemoveGo_Click);

        Assert.Equal(2, scene.Platform.Reviews.Count);
        Assert.Contains("less than 10 minutes ago", scene.Platform.Reviews[1].Details);
        Assert.Equal(["Remove Alex (human:alex) from the site", "Confirm: remove Alex (human:alex) from the site"], scene.Platform.HelloPrompts);
        var requests = scene.Bus.RequestsTo(RemoveRoute);
        Assert.Equal(2, requests.Count);
        Assert.Equal("c-42", Body(requests[1]).GetProperty("confirmation_id").GetString());
        Assert.Equal("Alex (human:alex) was removed. 1 device was revoked, and their sessions have ended.", window.AdminResult.Text);
    });

    [Fact]
    public void ASecondRemovalCancelledAtTheSecondReviewRemovesNobody() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        scene.Bus.On(RemoveRoute, _ => new BusReply(202, """{"outcome":"confirm-needed","confirmation_id":"c-42"}"""));
        scene.Platform.ConfirmAnswers.Enqueue(true);
        scene.Platform.ConfirmAnswers.Enqueue(false);
        StartRemoval(window);

        Press(window.PeopleRemoveGo_Click);

        Assert.Single(scene.Bus.RequestsTo(RemoveRoute));
        Assert.Single(scene.Platform.HelloPrompts);
        Assert.Equal(Visibility.Visible, window.PeopleRemoveCard.Visibility);
    });

    [Fact]
    public void ARemovalStillHeldAfterConfirmingIsSaidPlainly() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        scene.Bus.On(RemoveRoute, _ => new BusReply(202, """{"outcome":"confirm-needed","confirmation_id":"c-42"}"""));
        StartRemoval(window);

        Press(window.PeopleRemoveGo_Click);

        Assert.Equal(PeopleLogic.StillNotConfirmed, scene.Notice);
    });

    [Theory]
    [InlineData(409, "the last active person cannot be removed", "You can't remove the last person on the site.")]
    [InlineData(404, "no such active person", PeopleLogic.NotFound)]
    public void ARefusedRemovalIsSaidInPlainWords(int status, string detail, string shown) => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        scene.Bus.On(RemoveRoute, _ => StaWindowAdminBus.Fail(status, detail));
        StartRemoval(window);
        var lists = scene.Bus.RequestsTo(ListRoute).Count;

        Press(window.PeopleRemoveGo_Click);

        Assert.Equal(shown, scene.Notice);
        Assert.Equal(lists + 1, scene.Bus.RequestsTo(ListRoute).Count);
    });

    [Fact]
    public void ARemovalNeedsAReasonAndWindowsHello() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        Removed(scene.Bus);
        StartRemoval(window, " ");

        Press(window.PeopleRemoveGo_Click);
        Assert.StartsWith("Type why", scene.Notice);
        Assert.Empty(scene.Platform.Reviews);

        window.PeopleRemoveReason.Text = "moved out";
        scene.Platform.HelloAnswer = false;
        Press(window.PeopleRemoveGo_Click);
        Assert.Empty(scene.Bus.RequestsTo(RemoveRoute));

        window.PeopleRemoveCancel_Click(window, new RoutedEventArgs());
        Assert.Equal(Visibility.Collapsed, window.PeopleRemoveCard.Visibility);
        Assert.Equal(string.Empty, window.PeopleRemoveReason.Text);
        Press(window.PeopleRemoveGo_Click);
        Assert.Empty(scene.Bus.RequestsTo(RemoveRoute));
    });

    // ---- The onboarding package gets the same care (B-120a) ----------------------------------

    [Fact]
    public void AnOnboardingPackageIsKeptOutOfCapturesAndClipboardHistoryToo() => sta.Run(() =>
    {
        using var scene = OpenPeople();
        var window = scene.Window;
        scene.Bus.On("POST /api/mobile/enrollments/agents", _ => StaWindowAdminBus.Ok(
            """{"enrollment_id":"e1","agent_name":"adlab-cli-win","expires_at":"2099-01-01T00:00:00Z","package":"PACKAGE-TEXT"}"""));
        window.ShowAdminPlace(AdminPlace.Enroll);
        window.EnrollName.Text = "adlab-cli-win";
        window.EnrollReason.Text = "new agent";
        StaWindowAdminScene.ClickAndWait(window.EnrollCreateButton);

        Assert.True(scene.Platform.ExcludedFromCapture);
        window.EnrollCopy_Click(window, new RoutedEventArgs());
        Assert.True(scene.Platform.ClipboardIsSecret);
        Assert.Contains(SecretClipboard.ClearAfter, scene.Platform.Delays);

        window.ShowAdminPlace(AdminPlace.People);
        Assert.Null(scene.Platform.ClipboardNow);
        Assert.False(scene.Platform.ExcludedFromCapture);
    });
}
