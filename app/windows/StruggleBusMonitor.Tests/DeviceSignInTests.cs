using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor.Tests;

/// <summary>
/// Signing a host in to Copilot or GitHub with a device code: which code may be shown, the words
/// for each state and reason, the time left, and when the nonce is forgotten. Every code here is
/// made up.
/// </summary>
public sealed class DeviceSignInLogicTests
{
    private const string Nonce = "5f0c2b8e9d4a4e17b3c1a6f2e8d90b44";
    private const string OtherNonce = "0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b";
    private const string FakeCode = "WXYZ-0123";
    private const string Label = "box1 (host-box1-host)";
    private static readonly DateTimeOffset Issued = DateTimeOffset.Parse("2026-12-01T10:00:00Z");

    private static SignedHostCommand Sent(string verb = HostCommandLogic.SignInCopilot, bool posted = true) =>
        new(HostCommandLogic.Compose("a-1", "host-box1-host", verb, "worker-hosts", Issued, Nonce), "sig", posted);

    private static HostSignIn SignIn(string state, string nonce = Nonce, string tool = "copilot", string reason = "") => new(nonce, tool, state, reason);

    private static HostDeviceCode Code(string code = FakeCode, string expires = "2026-12-01T10:12:00Z") => new(code, expires);

    private static DeviceSignInView View(SignedHostCommand? sent, HostSignIn? signIn, HostDeviceCode? code = null, DateTimeOffset? now = null, HostLastCommand? last = null) =>
        DeviceSignInLogic.View(sent, signIn, code, last, Label, now ?? Issued.AddMinutes(1));

    [Fact]
    public void TheTwoVerbsAreSignedLikePauseWithNoFieldOfTheirOwn()
    {
        var document = Encoding.UTF8.GetString(HostCommandLogic.Document("host-box1-host", "sign-in-copilot", Nonce, Issued));
        Assert.Equal(
            """{"v":1,"type":"sb-host-command","host":"host-box1-host","verb":"sign-in-copilot","nonce":"5f0c2b8e9d4a4e17b3c1a6f2e8d90b44","issued_at":"2026-12-01T10:00:00Z","expires_at":"2026-12-01T10:05:00Z"}""",
            document);
        Assert.Equal("sign-in-gh", Sent(HostCommandLogic.SignInGh).Command.Verb);
        Assert.Equal(["sign-in-copilot", "sign-in-gh"], HostCommandLogic.SignInVerbs);

        var withField = Assert.Throws<InvalidOperationException>(() =>
            HostCommandLogic.Document("host-box1-host", "sign-in-gh", Nonce, Issued, [KeyValuePair.Create("url", "x")]));
        Assert.Contains("carries no field of its own", withField.Message);
    }

    [Fact]
    public void TheyAreRefusedInTheSameWordsAsAnyHostCommand()
    {
        Assert.Contains("is not a worker host's bus name",
            Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSignInSendable("box1", "sign-in-gh", "worker-hosts")).Message);
        Assert.Equal(HostCommandLogic.NoChannel,
            Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSignInSendable("host-box1-host", "sign-in-gh", "")).Message);
        Assert.Contains("\"pause\" is not a command this app sends to a host",
            Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSignInSendable("host-box1-host", "pause", "worker-hosts")).Message);
        // The card's own buttons never send them, and they have no words there.
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSendable("host-box1-host", "sign-in-gh", "worker-hosts"));
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Effect("sign-in-copilot"));
        Assert.Null(DeviceSignInLogic.ForVerb("pause"));
        Assert.Same(DeviceSignInLogic.GitHub, DeviceSignInLogic.Require("sign-in-gh"));
    }

    [Fact]
    public void TheQuestionSaysWhichHostWhichToolAndWhatWillBeAsked()
    {
        var key = new SigningKey(FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(SshSignatureMaker.Key()))[0], @"C:\keys\k");
        var question = DeviceSignInLogic.Question(DeviceSignInLogic.Copilot, "box1", "host-box1-host", "worker-hosts", key);
        Assert.StartsWith("Sign host box1 (host-box1-host) in to Copilot?", question);
        Assert.Contains("GitHub Copilot's own sign-in", question);
        Assert.Contains("#worker-hosts", question);
        Assert.EndsWith(key.Signer.Fingerprint, question);
        Assert.Equal("Sign a host in to GitHub", DeviceSignInLogic.Caption(DeviceSignInLogic.GitHub));
        Assert.Equal("Send the command to sign host-box1-host in to GitHub", DeviceSignInLogic.HelloPrompt(DeviceSignInLogic.GitHub, Sent("sign-in-gh").Command));
    }

    [Fact]
    public void EachSignInSaysWhatItGrantsInTheReviewersWordsWithoutNamingScopes()
    {
        Assert.Equal(
            "Signing in gives this host your GitHub account's Copilot sign-in. That sign-in is not limited to Copilot: it can also read and change every repository your account can reach, private ones included. " +
            "Every worker on this host can use it. To take it back, remove \"GitHub Copilot CLI\" under Authorized OAuth Apps in your GitHub settings.",
            DeviceSignInLogic.Copilot.Grants);
        Assert.Equal(
            "Signing in gives this host your GitHub account's GitHub CLI sign-in. It grants what the GitHub CLI asks for, repositories included: it can read and change every repository your account can reach, private ones included. " +
            "Every worker on this host can use it. To take it back, remove \"GitHub CLI\" under Authorized OAuth Apps in your GitHub settings.",
            DeviceSignInLogic.GitHub.Grants);
        foreach (var scope in new[] { "repo", "read:org", "gist", "workflow", "scope" })
            Assert.DoesNotContain($" {scope} ", " " + DeviceSignInLogic.Copilot.Grants + " " + DeviceSignInLogic.GitHub.Grants + " ");

        // Before anything is signed: in the question, which comes before the key is asked.
        var key = new SigningKey(FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(SshSignatureMaker.Key()))[0], @"C:\keys\k");
        Assert.Contains(DeviceSignInLogic.Copilot.Grants, DeviceSignInLogic.Question(DeviceSignInLogic.Copilot, "box1", "host-box1-host", "worker-hosts", key));
        Assert.Contains(DeviceSignInLogic.GitHub.Grants, DeviceSignInLogic.Question(DeviceSignInLogic.GitHub, "box1", "host-box1-host", "worker-hosts", key));

        // Beside the buttons, on every card, before anything is pressed.
        var card = Card(null, null);
        Assert.Equal((DeviceSignInLogic.Copilot.Grants, DeviceSignInLogic.GitHub.Grants), (card.CopilotGrants, card.GitHubGrants));

        // Beside the code while it waits to be approved, and gone with it.
        Assert.Equal(DeviceSignInLogic.GitHub.Grants, View(Sent("sign-in-gh"), SignIn("code", tool: "gh"), Code()).Grants);
        var shown = Card(SignIn("code"), Code());
        DeviceSignInLogic.Offer(shown, Sent(), Issued.AddMinutes(1));
        Assert.Equal(DeviceSignInLogic.Copilot.Grants, shown.SignInGrants);
        DeviceSignInLogic.Offer(shown, Sent(), Issued.AddMinutes(13));
        Assert.Equal(string.Empty, shown.SignInGrants);
    }

    [Fact]
    public void BeforeTheHostStartsItTheDetailsSayItIsWaiting()
    {
        Assert.Equal(DeviceSignInLogic.Waiting, View(Sent(), null).Text);
        Assert.Equal(DeviceSignInLogic.Waiting, View(Sent(), SignIn("starting")).Text);
        Assert.Equal(DeviceSignInLogic.Waiting, View(Sent(), SignIn("something-new")).Text);
        Assert.Equal("Waiting for the host to start the sign-in.", DeviceSignInLogic.Waiting);
        Assert.Equal(string.Empty, View(Sent(), SignIn("starting")).RetryVerb);
    }

    [Fact]
    public void TheCodeIsShownForTheCommandThisAppSentWithTheToolTheHostTheFixedTextAndTheTimeLeft()
    {
        var view = View(Sent(), SignIn("code"), Code(), Issued.AddMinutes(1));

        Assert.Equal(FakeCode, view.Code);
        Assert.Equal("Enter this code on GitHub to sign the host in to Copilot.", view.Text);
        Assert.Equal("GitHub Copilot on host box1 (host-box1-host)", view.CodeFor);
        Assert.StartsWith("The code works for about 11 more minutes, until ", view.TimeLeft);
        Assert.Equal(DateTimeOffset.Parse("2026-12-01T10:12:00Z"), view.ClearAt);
        Assert.Equal(string.Empty, view.Dropped);
        Assert.Equal("Approve only at https://github.com/login/device, and check GitHub names GitHub CLI or GitHub Copilot", DeviceSignInLogic.Approve);
        Assert.Equal("https://github.com/login/device", DeviceSignInLogic.DevicePage);

        var gh = View(Sent("sign-in-gh"), SignIn("code", tool: "gh"), Code());
        Assert.Equal("GitHub CLI on host box1 (host-box1-host)", gh.CodeFor);
    }

    [Fact]
    public void ACodeIsNeverShownMoreThanFifteenMinutesAfterTheCommandWhateverTheHostSays()
    {
        var view = View(Sent(), SignIn("code"), Code(expires: "2026-12-01T11:00:00Z"));
        Assert.Equal(Issued + DeviceSignInLogic.NonceLife, view.ClearAt);

        var unreadable = View(Sent(), SignIn("code"), Code(expires: "soon"));
        Assert.Equal(Issued + DeviceSignInLogic.NonceLife, unreadable.ClearAt);
    }

    [Fact]
    public void AnExpiredCodeIsNotShownAndCanBeTriedAgain()
    {
        var view = View(Sent(), SignIn("code"), Code(expires: "2026-12-01T10:12:00Z"), Issued.AddMinutes(12));

        Assert.Equal(string.Empty, view.Code);
        Assert.Equal(DeviceSignInLogic.Expired, view.Text);
        Assert.Equal("sign-in-copilot", view.RetryVerb);
        Assert.Null(view.ClearAt);
    }

    [Theory]
    [InlineData("abcd-1234")]
    [InlineData("ABCD1234")]
    [InlineData("ABCD-12345")]
    [InlineData("ABC-1234")]
    [InlineData("ABCD-1234 ")]
    [InlineData(" ABCD-1234")]
    [InlineData("ABCD_1234")]
    [InlineData("ABCD\u20131234")]
    [InlineData("ABCD-12\u00c94")]
    [InlineData("ABCD-1234\nhttps://evil.example")]
    [InlineData("")]
    public void ACodeInTheWrongFormIsNotShownAndIsLoggedWithoutIt(string code)
    {
        Assert.False(DeviceSignInLogic.IsCode(code));
        var view = View(Sent(), SignIn("code"), Code(code));

        Assert.Equal(string.Empty, view.Code);
        Assert.Equal(DeviceSignInLogic.BadCode, view.Text);
        Assert.Equal("Host box1 (host-box1-host) reported a sign-in code that is not in GitHub's form. It was not shown.", view.Dropped);
        Assert.Equal("sign-in-copilot", view.RetryVerb);
    }

    [Fact]
    public void AStateOfCodeWithNoCodeShowsNone()
    {
        var view = View(Sent(), SignIn("code"), code: null);
        Assert.Equal(DeviceSignInLogic.BadCode, view.Text);
        Assert.Equal(string.Empty, view.Code);
    }

    [Fact]
    public void ACodeForAnotherNonceIsNeverShownAndIsLoggedWithoutIt()
    {
        var view = View(Sent(), SignIn("code", nonce: OtherNonce), Code());

        Assert.Equal(string.Empty, view.Code);
        Assert.Equal(DeviceSignInLogic.AnotherConsole, view.Text);
        Assert.Equal("Host box1 (host-box1-host) reported a sign-in code for a command this PC did not send. It was not shown.", view.Dropped);
        Assert.DoesNotContain(FakeCode, view.Dropped + view.Text + view.CodeFor + view.TimeLeft);
        Assert.Equal("Another console started a sign-in on this host. Its code is shown only on the console that asked for it.", DeviceSignInLogic.AnotherConsole);
    }

    [Fact]
    public void ACodeWhenThisAppSentNothingIsNeverShown()
    {
        var view = View(null, SignIn("code", nonce: OtherNonce), Code());
        Assert.Equal((DeviceSignInLogic.AnotherConsole, string.Empty), (view.Text, view.Code));
        Assert.NotEqual(string.Empty, view.Dropped);

        Assert.Equal(DeviceSignInLogic.AnotherConsole, View(null, SignIn("starting", nonce: OtherNonce, tool: "gh")).Text);
        Assert.Equal(string.Empty, View(null, SignIn("starting", nonce: OtherNonce, tool: "gh")).Dropped);
        // A finished sign-in, or a sealed token's, is not a device sign-in running now.
        Assert.Same(DeviceSignInView.None, View(null, SignIn("done", nonce: OtherNonce)));
        Assert.Same(DeviceSignInView.None, View(null, SignIn("starting", nonce: OtherNonce, tool: "claude")));
        Assert.Same(DeviceSignInView.None, View(null, null));
    }

    [Fact]
    public void TheSameNonceForTheOtherToolIsNotShown()
    {
        var view = View(Sent(HostCommandLogic.SignInGh), SignIn("code", tool: "copilot"), Code());
        Assert.Equal(string.Empty, view.Code);
        Assert.Equal(DeviceSignInLogic.AnotherConsole, view.Text);
    }

    [Fact]
    public void TheNonceIsForgottenFifteenMinutesAfterTheCommandAndItsCodeIsNoLongerShown()
    {
        Assert.True(DeviceSignInLogic.Remembered(Sent().Command, Issued.AddMinutes(14).AddSeconds(59)));
        Assert.False(DeviceSignInLogic.Remembered(Sent().Command, Issued.AddMinutes(15)));

        var view = View(Sent(), SignIn("code"), Code(expires: "2026-12-01T10:20:00Z"), Issued.AddMinutes(15));
        Assert.Equal(string.Empty, view.Code);
        Assert.Same(DeviceSignInView.None, View(Sent(), SignIn("done"), now: Issued.AddMinutes(16)));
    }

    [Fact]
    public void DoneIsSaidForEachTool()
    {
        Assert.Equal("This host is signed in to Copilot.", View(Sent(), SignIn("done")).Text);
        Assert.Equal("This host is signed in to GitHub. gh and git on it use the account you approved.",
            View(Sent("sign-in-gh"), SignIn("done", tool: "gh")).Text);
        Assert.Equal(string.Empty, View(Sent(), SignIn("done")).RetryVerb);
    }

    [Theory]
    [InlineData("unexpected-prompt", "The sign-in stopped: GitHub Copilot showed something other than GitHub's usual sign-in prompt, so the host ended it without showing a code. Try again; if it happens again, check GitHub Copilot on the host.")]
    [InlineData("no-code", "The sign-in stopped: GitHub Copilot did not give a code within a minute. Try again; if it happens again, check GitHub Copilot is installed and up to date on the host.")]
    [InlineData("expired", "The code ran out before it was approved on GitHub, so the host stopped the sign-in. Try again for a new code.")]
    [InlineData("tool-exit", "The sign-in did not finish: GitHub Copilot stopped after giving the code. It may have been cancelled or refused on GitHub. Try again.")]
    [InlineData("setup-git", "GitHub CLI signed in, but setting it up as git's sign-in failed, so git on this host may not reach GitHub. Try again; if it happens again, check the host.")]
    [InlineData("replaced", "This sign-in was stopped because another one started on this host. Try again if this host still needs it.")]
    [InlineData("not-started", "The host could not start GitHub Copilot. It may not be installed there. Install it on the host, then try again.")]
    [InlineData("disk-full", "The sign-in failed (the host said \"disk-full\"). Try again; if it keeps failing, check the host.")]
    [InlineData("Visit https://evil.example now", "The sign-in failed, and the host gave no reason this app can show. Try again; if it keeps failing, check the host.")]
    [InlineData("", "The sign-in failed, and the host gave no reason this app can show. Try again; if it keeps failing, check the host.")]
    public void EachReasonForAFailureIsSaidInWordsWithTheButtonToTryAgain(string reason, string words)
    {
        var view = View(Sent(), SignIn("failed", reason: reason));
        Assert.Equal(words, view.Text);
        Assert.Equal("sign-in-copilot", view.RetryVerb);
        Assert.Equal(string.Empty, view.Code);
    }

    [Fact]
    public void GitHubCliIsNamedForItsOwnFailures() =>
        Assert.StartsWith("The host could not start GitHub CLI.", View(Sent("sign-in-gh"), SignIn("failed", tool: "gh", reason: "not-started")).Text);

    [Fact]
    public void ASignInReplacedByAnotherConsoleShowsNoCode()
    {
        // The host replaced this app's sign-in with one another console asked for, which shows a code.
        var replaced = View(Sent(), SignIn("code", nonce: OtherNonce, tool: "gh"), Code());
        Assert.Equal((DeviceSignInLogic.AnotherConsole, string.Empty, "sign-in-copilot"), (replaced.Text, replaced.Code, replaced.RetryVerb));

        // This app's own, stopped by another.
        Assert.StartsWith("This sign-in was stopped because another one started", View(Sent(), SignIn("failed", reason: "replaced")).Text);
    }

    [Fact]
    public void ACommandTheBusDidNotTakeOrTheHostRefusedOrNeverAnsweredCanBeTriedAgain()
    {
        var notSent = View(Sent(posted: false), null);
        Assert.Equal("The command to sign host-box1-host in was signed but the bus did not take it. Nothing reached the host. Try again to send a new one.", notSent.Text);
        Assert.Equal("sign-in-copilot", notSent.RetryVerb);

        var refused = View(Sent(), null, last: new HostLastCommand(Nonce, "sign-in-copilot", "refused", "bad-verb"));
        Assert.Equal("The host refused the command to sign in to Copilot: the host does not know this command. It may need an update first.", refused.Text);
        // Another command's refusal is not this one's.
        Assert.Equal(DeviceSignInLogic.Waiting, View(Sent(), null, last: new HostLastCommand(OtherNonce, "pause", "refused", "expired")).Text);

        var silent = View(Sent(), SignIn("done", nonce: OtherNonce, tool: "claude"), now: Issued.AddMinutes(6));
        Assert.StartsWith("No answer from the host before the command expired at ", silent.Text);
        Assert.Equal("sign-in-copilot", silent.RetryVerb);
    }

    [Fact]
    public void TheTimeLeftIsSaidToTheMinute()
    {
        var until = Issued.AddMinutes(10);
        Assert.StartsWith("The code works for about 10 more minutes, until ", DeviceSignInLogic.TimeLeft(until, Issued));
        Assert.StartsWith("The code works for about 2 more minutes", DeviceSignInLogic.TimeLeft(until, until.AddSeconds(-61)));
        Assert.StartsWith("The code works for less than a minute", DeviceSignInLogic.TimeLeft(until, until.AddSeconds(-59)));
        Assert.Equal(TimeSpan.FromSeconds(61), DeviceSignInLogic.Wait(until, until.AddMinutes(-1)));
        Assert.Equal(TimeSpan.FromSeconds(1), DeviceSignInLogic.Wait(until, until.AddMinutes(1)));
    }

    private static HostCard Card(HostSignIn? signIn, HostDeviceCode? code) => new()
    {
        AgentId = "a-1", Name = "box1", Agent = "host-box1-host", StateLabel = "ONLINE", Tone = "Ok", Channel = "worker-hosts",
        SignIn = signIn, DeviceCode = code
    };

    [Fact]
    public void TheCardKeepsTheCodeOnlyWhileItIsShown()
    {
        var shown = Card(SignIn("code"), Code());
        var view = DeviceSignInLogic.Offer(shown, Sent(), Issued.AddMinutes(1));
        Assert.Equal((FakeCode, true, FakeCode), (shown.SignInCode, shown.HasSignInCode, shown.DeviceCode?.Code));
        Assert.Equal(view.CodeFor, shown.SignInCodeFor);
        Assert.Equal(view.TimeLeft, shown.SignInTimeLeft);
        Assert.Equal(DeviceSignInLogic.Approve, shown.SignInApprove);
        Assert.False(shown.HasSignInRetry);

        // Run out: taken off the screen and let go of.
        DeviceSignInLogic.Offer(shown, Sent(), Issued.AddMinutes(13));
        Assert.Equal((string.Empty, false, null), (shown.SignInCode, shown.HasSignInCode, shown.DeviceCode));
        Assert.Equal(("sign-in-copilot", true, true), (shown.SignInRetryVerb, shown.HasSignInRetry, shown.HasSignInText));

        var foreign = Card(SignIn("code", nonce: OtherNonce), Code());
        DeviceSignInLogic.Offer(foreign, Sent(), Issued.AddMinutes(1));
        Assert.Null(foreign.DeviceCode);
        Assert.Equal(string.Empty, foreign.SignInCode);

        var quiet = Card(null, null);
        DeviceSignInLogic.Offer(quiet, null, Issued);
        Assert.False(quiet.HasSignInText);
    }

    [Fact]
    public void TheCodeAndItsExpiryAreReadFromTheHostsSignIn()
    {
        var parsed = HostsParser.Snapshot(JsonDocument.Parse(
            $$$"""{"sign_in":{"nonce":"{{{Nonce}}}","tool":"gh","state":"code","code":"{{{FakeCode}}}","expires_at":"2026-12-01T10:12:00Z"}}""").RootElement);
        Assert.Equal(new HostSignIn(Nonce, "gh", "code", ""), parsed.SignIn);
        Assert.Equal(Code(), parsed.SignInCode);

        Assert.Null(HostsParser.Snapshot(JsonDocument.Parse($$$"""{"sign_in":{"nonce":"{{{Nonce}}}","tool":"gh","state":"starting"}}""").RootElement).SignInCode);
        Assert.Null(HostsParser.Snapshot(JsonDocument.Parse("""{"sign_in":{"code":5}}""").RootElement).SignInCode);
        Assert.Null(HostsParser.Snapshot(JsonDocument.Parse("{}").RootElement).SignInCode);

        var card = HostsPageLogic.Card(new HostReport("a-1", "host-box1-host", Issued, parsed), Issued);
        Assert.Equal(Code(), card.DeviceCode);
    }
}

/// <summary>The two buttons in the host's details, the code the host reports, Copy and GitHub's page.</summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class DeviceSignInWindowTests(StaWindowAdminFixture sta)
{
    private const string WholeRoute = "POST /api/mobile/admin/hosts/status";
    private const string DeviceRoute = "GET /api/mobile/hosts/status";
    private const string HistoryRoute = "GET /api/mobile/hosts/a-1/status/history";
    private const string CommandRoute = "POST /api/mobile/hosts/commands";
    private const string KeyFile = @"C:\keys\id_ed25519_sk_test";
    private const string FakeCode = "QRST-4567";
    private const string OtherNonce = "0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b";
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly string KeyText = Convert.ToBase64String(Key);
    private static readonly string Signature = SshSignatureMaker.File(Key, purpose: HostCommandLogic.Namespace);

    private const string Carried =
        """{"seq":41,"channel":"worker-hosts","agent_name":"human:operator","body":"signed host command; see metadata","kind":"question","created_at":"2026-11-27T04:00:21Z"}""";

    private static string Contract(string name) =>
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", name));

    private static string Hosts(string signIn = "null") =>
        "{\"now\":\"2026-11-27T04:00:20Z\",\"hosts\":[{\"agent_id\":\"a-1\",\"agent\":\"host-box1-host\",\"marked_at\":\"x\",\"received_at\":\"2026-11-27T04:00:00Z\",\"snapshot\":"
        + Contract("snapshot-v2.json").Replace("\"last_command\": null", $"\"last_command\": null, \"sign_in\": {signIn}") + "}]}";

    private static string SignIn(string nonce, string state, string tool = "copilot", string extra = "") =>
        $$"""{"nonce":"{{nonce}}","tool":"{{tool}}","state":"{{state}}" """.TrimEnd() + extra + "}";

    private static string WithCode(string nonce, string code = FakeCode) =>
        SignIn(nonce, "code", extra: $",\"code\":\"{code}\",\"expires_at\":\"{HostCommandLogic.Time(DateTimeOffset.UtcNow.AddMinutes(10))}\"");

    private static StaWindowAdminScene Open(bool withGrant = true)
    {
        var scene = new StaWindowAdminScene().WithSettings(settings => settings.SignerKeyFiles[KeyText] = KeyFile).Enroll(withGrant);
        try
        {
            var bus = scene.Bus;
            bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts()));
            bus.On(DeviceRoute, _ => StaWindowAdminBus.Ok(Hosts()));
            bus.On(HistoryRoute, _ => StaWindowAdminBus.Ok("""{"samples":[]}"""));
            bus.On(CommandRoute, _ => StaWindowAdminBus.Ok(Carried));
            scene.Platform.KeyFiles.Add(KeyFile);
            scene.Platform.HardwareKey = _ => Signature;
            scene.Open();
            scene.Window.HostSigners.Text = SshSignatureMaker.SignerLine(Key);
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

    private static HostCard TheCard(StaWindowAdminScene scene) => ((IEnumerable<HostCard>)scene.Window.HostsList.ItemsSource).Single();

    private static void Press(StaWindowAdminScene scene, string verb)
    {
        var button = new Button { Tag = TheCard(scene), CommandParameter = verb };
        scene.Window.DeviceSignIn_Click(button, new RoutedEventArgs());
        StaWindowAdminScene.Until(() => button.IsEnabled, "the sign-in's outcome");
    }

    private static string SentNonce(StaWindowAdminScene scene, int index = 0) =>
        JsonDocument.Parse(scene.Platform.Signed[index].Document).RootElement.GetProperty("nonce").GetString()!;

    private static void Reload(StaWindowAdminScene scene, string signIn)
    {
        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts(signIn)));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);
    }

    private static string Logged(StaWindowAdminScene scene) =>
        string.Join("\n", ((IEnumerable<ConnectionEvent>)scene.Window.ConnectionLogList.ItemsSource).Select(entry => entry.Text));

    [Fact]
    public void TheQuestionTheKeyWindowsHelloOnePostThenTheCodeCopyAndGitHubsPage() => sta.Run(() =>
    {
        using var scene = Open();
        Press(scene, "sign-in-copilot");

        var (message, caption) = Assert.Single(scene.Platform.Confirmations);
        Assert.Equal("Sign a host in to Copilot", caption);
        Assert.StartsWith("Sign host box1 (host-box1-host) in to Copilot?", message);
        var document = JsonDocument.Parse(Assert.Single(scene.Platform.Signed).Document).RootElement;
        Assert.Equal("sign-in-copilot", document.GetProperty("verb").GetString());
        Assert.Equal(7, document.EnumerateObject().Count());
        Assert.Equal(["Send the command to sign host-box1-host in to Copilot"], scene.Platform.HelloPrompts);
        Assert.Single(scene.Bus.RequestsTo(CommandRoute));
        Assert.Equal(DeviceSignInLogic.Waiting, TheCard(scene).SignInText);
        Assert.False(TheCard(scene).HasCommandText);

        var nonce = SentNonce(scene);
        Reload(scene, WithCode(nonce));
        var card = TheCard(scene);
        Assert.Equal(FakeCode, card.SignInCode);
        Assert.Equal("GitHub Copilot on host box1 (host-box1-host)", card.SignInCodeFor);
        Assert.Empty(scene.Platform.Clipboard);
        Assert.DoesNotContain(FakeCode, Logged(scene));

        scene.Window.DeviceSignInCopy_Click(new Button { Tag = card }, new RoutedEventArgs());
        Assert.Equal([FakeCode], scene.Platform.Clipboard);
        scene.Window.DeviceSignInPage_Click(new Button(), new RoutedEventArgs());
        Assert.Equal([DeviceSignInLogic.DevicePage], scene.Platform.OpenedLinks);

        // A wait was set to take the code away when it runs out; when it ends the details are looked at again.
        StaWindowAdminScene.Until(() => scene.Platform.Delays.Any(delay => delay > TimeSpan.FromMinutes(5)), "the wait for the code to run out");
        scene.Platform.EndDelay(scene.Platform.Delays.FindIndex(delay => delay > TimeSpan.FromMinutes(5)));
        StaWindowAdminScene.Until(() => TheCard(scene).HasSignInCode, "the details again");

        Reload(scene, SignIn(nonce, "done"));
        card = TheCard(scene);
        Assert.Equal(("This host is signed in to Copilot.", string.Empty), (card.SignInText, card.SignInCode));
        Assert.Null(card.DeviceCode);
        Assert.Equal(string.Empty, scene.Notice);
    });

    private static List<string> DetailTexts(StaWindowAdminScene scene)
    {
        scene.Window.HostDetail.UpdateLayout();
        var texts = new List<string>();
        // Walks only what is not collapsed, so a text inside a hidden panel is not counted.
        var pending = new Stack<DependencyObject>([scene.Window.HostDetail]);
        while (pending.Count > 0)
        {
            var node = pending.Pop();
            if (node is UIElement { Visibility: not Visibility.Visible }) continue;
            if (node is TextBlock text) texts.Add(text.Text);
            foreach (var child in LogicalTreeHelper.GetChildren(node).OfType<DependencyObject>()) pending.Push(child);
        }
        return texts;
    }

    [Fact]
    public void WhatEachSignInGrantsIsBesideItsButtonBeforeItIsPressedAndBesideItsCode() => sta.Run(() =>
    {
        using var scene = Open();
        var before = DetailTexts(scene);
        Assert.Contains(DeviceSignInLogic.Copilot.Grants, before);
        Assert.Contains(DeviceSignInLogic.GitHub.Grants, before);
        Assert.Empty(scene.Platform.Signed);

        scene.Platform.ConfirmAnswer = false;
        Press(scene, "sign-in-gh");
        Assert.Contains(DeviceSignInLogic.GitHub.Grants, Assert.Single(scene.Platform.Confirmations).Message);
        Assert.Empty(scene.Platform.Signed);

        scene.Platform.ConfirmAnswer = true;
        Press(scene, "sign-in-gh");
        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts(SignIn(SentNonce(scene), "code", tool: "gh",
            extra: $",\"code\":\"{FakeCode}\",\"expires_at\":\"{HostCommandLogic.Time(DateTimeOffset.UtcNow.AddMinutes(10))}\""))));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);
        Assert.Equal(DeviceSignInLogic.GitHub.Grants, TheCard(scene).SignInGrants);
        Assert.Equal(2, DetailTexts(scene).Count(text => text == DeviceSignInLogic.GitHub.Grants));

        // Without operator access there are no buttons, and nothing beside them.
        using var without = Open(withGrant: false);
        Assert.DoesNotContain(DeviceSignInLogic.Copilot.Grants, DetailTexts(without));
    });

    [Fact]
    public void AnotherConsolesCodeIsNeverShownAndIsLoggedOnceWithoutIt() => sta.Run(() =>
    {
        using var scene = Open();
        Reload(scene, WithCode(OtherNonce));
        Reload(scene, WithCode(OtherNonce));

        var card = TheCard(scene);
        Assert.Equal((DeviceSignInLogic.AnotherConsole, string.Empty), (card.SignInText, card.SignInCode));
        Assert.Null(card.DeviceCode);
        var log = Logged(scene);
        Assert.Single(log.Split('\n'), line => line.Contains("for a command this PC did not send"));
        Assert.DoesNotContain(FakeCode, log);

        // Copy does nothing without a shown code.
        scene.Window.DeviceSignInCopy_Click(new Button { Tag = card }, new RoutedEventArgs());
        Assert.Empty(scene.Platform.Clipboard);
    });

    [Fact]
    public void AFailureSaysWhyAndTryAgainSignsANewCommand() => sta.Run(() =>
    {
        using var scene = Open();
        Press(scene, "sign-in-gh");
        Reload(scene, SignIn(SentNonce(scene), "failed", tool: "gh", extra: ",\"reason\":\"no-code\""));

        var card = TheCard(scene);
        Assert.StartsWith("The sign-in stopped: GitHub CLI did not give a code within a minute.", card.SignInText);
        Assert.Equal("sign-in-gh", card.SignInRetryVerb);

        Press(scene, card.SignInRetryVerb);
        Assert.Equal(2, scene.Platform.Signed.Count);
        Assert.NotEqual(SentNonce(scene, 0), SentNonce(scene, 1));
        Assert.Equal(DeviceSignInLogic.Waiting, TheCard(scene).SignInText);
    });

    [Fact]
    public void ACommandTheBusDidNotTakeIsSaidSo() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Bus.On(CommandRoute, _ => StaWindowAdminBus.Fail(503, "busy"));
        Press(scene, "sign-in-copilot");

        Assert.StartsWith("The command to sign host-box1-host in was signed but the bus did not take it.", scene.Notice);
        Assert.Equal("sign-in-copilot", TheCard(scene).SignInRetryVerb);
    });

    [Fact]
    public void WithoutOperatorAccessNothingIsSignedAndABrowserThatFailsIsSaid() => sta.Run(() =>
    {
        using var scene = Open(withGrant: false);
        Press(scene, "sign-in-copilot");
        Assert.Equal(HostCommandLogic.NeedsOperator, scene.Notice);
        Assert.Empty(scene.Platform.Signed);

        scene.Platform.BrowserFails = true;
        scene.Window.DeviceSignInPage_Click(new Button(), new RoutedEventArgs());
        Assert.Equal(DeviceSignInLogic.OpenPageFailed, scene.Notice);
    });

    [Fact]
    public void ANoAtTheQuestionSendsNothing() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Platform.ConfirmAnswer = false;
        Press(scene, "sign-in-gh");
        Assert.Empty(scene.Platform.Signed);
        SignReviewAssert.CancelSignedNothing(scene, DeviceSignInLogic.Caption(DeviceSignInLogic.GitHub));
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
        Assert.False(TheCard(scene).HasSignInText);
    });
}
