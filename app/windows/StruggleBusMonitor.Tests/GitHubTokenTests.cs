using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor.Tests;

/// <summary>
/// The GitHub token sealed to one host, held to contracts/sealed-signin/vector-github.json: the
/// same fixed inputs as the Claude token's vector, under the GitHub token's own info text.
/// </summary>
public sealed class GitHubTokenVectorTests
{
    internal static readonly JsonElement Vector = JsonDocument.Parse(
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "sealed-signin", "vector-github.json"))).RootElement.Clone();

    internal static string Text(string name) => Vector.GetProperty(name).GetString()!;
    private static byte[] Hex(string name) => Convert.FromHexString(Text(name));
    private static byte[] Token => Encoding.ASCII.GetBytes(Text("plaintext"));
    private static byte[] HostPublic => Hex("host_public_hex");

    private static SealedSecret SealVector(string info) => SealedToken.Seal(
        Token, HostPublic, Text("agent"), Text("nonce"), info, Hex("ephemeral_scalar_hex"), Hex("iv_hex"));

    /// <summary>The file this app's tests read is, byte for byte, the one the host's tests pin.</summary>
    [Fact]
    public void TheVectorIsTheOneTheHostPins() =>
        Assert.Equal("5c38af37e75cf70a8f78868cf315b576d675d55126355b461336feeb060369d2",
            Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "Contracts", "sealed-signin", "vector-github.json")))));

    [Fact]
    public void TheVectorsEpkAndCtAreMadeByteForByte()
    {
        var sealedSecret = SealVector(GitHubTokenLogic.Kind.Info);

        Assert.Equal(Text("epk"), sealedSecret.Epk);
        Assert.Equal(Text("ct"), sealedSecret.Ct);
        Assert.Equal(Text("host_fingerprint"), SealedToken.Fingerprint(HostPublic));
        Assert.Equal(SealedToken.GitHubInfo, Text("info"));
        Assert.Equal("strugglebus-github-token v1", GitHubTokenLogic.Kind.Info);
        Assert.Equal(GitHubTokenLogic.Verb, Text("verb"));
    }

    [Fact]
    public void ItOpensOnlyAsAGitHubTokenAndTheClaudeInfoMakesAnotherCt()
    {
        var sealedSecret = SealVector(SealedToken.GitHubInfo);

        Assert.Equal(Token, SealedTokenTests.Open(sealedSecret, Hex("host_scalar_hex"), HostPublic, Text("agent"), Text("nonce"), SealedToken.GitHubInfo));
        Assert.ThrowsAny<CryptographicException>(() => SealedTokenTests.Open(sealedSecret, Hex("host_scalar_hex"), HostPublic, Text("agent"), Text("nonce")));
        var asClaude = SealVector(SealedToken.ClaudeInfo);
        Assert.Equal(sealedSecret.Epk, asClaude.Epk);
        Assert.NotEqual(sealedSecret.Ct, asClaude.Ct);
    }

    /// <summary>
    /// The exact bytes a sign-in-github-token command is, for the vector's host, nonce, epk and ct.
    /// This verb has no case in contracts/host-command/app-composed.json (the host's tests read
    /// that file's cases as plain commands), so its document is pinned here.
    /// </summary>
    [Fact]
    public void TheCommandIsExactlyTheseBytes()
    {
        var card = new HostCard { AgentId = "a-1", Name = "office1", StateLabel = "", Tone = "Ok", Agent = Text("agent"), Channel = "worker-hosts" };

        var command = GitHubTokenLogic.Compose(card, Text("nonce"), new SealedSecret(Text("epk"), Text("ct")), DateTimeOffset.Parse("2026-11-30T10:00:00.750Z"));

        Assert.Equal(
            """{"v":1,"type":"sb-host-command","host":"host-office1-host","verb":"sign-in-github-token","nonce":"0123456789abcdef0123456789abcdef","issued_at":"2026-11-30T10:00:00Z","expires_at":"2026-11-30T10:05:00Z","epk":"VxR2nRFr92Q2rnS8eT0sMK0ZA8WaxSc4BcfiaYtBDDY=","ct":"ycrLzM3Oz9DR0tPUbOJb0pFc5EuSnLM+zHuRFNZLRtWd8UAbEf9LRRgaW2mJwyPfHYbh19gXe3Oyfev4Ar1wVPTJM3BInacKbh4nqX1J/rrVSp3dVeHagfGUjBcy3btaWhnaOdm+ymdCrrYJmSM="}""",
            Encoding.UTF8.GetString(command.Document));
        Assert.Equal(("a-1", "host-office1-host", "sign-in-github-token", "worker-hosts"), (command.AgentId, command.Host, command.Verb, command.Channel));
    }
}

/// <summary>The words, the checks, the document and the host's answer for giving a host a GitHub token.</summary>
public sealed class GitHubTokenLogicTests
{
    private static readonly DateTimeOffset Issued = DateTimeOffset.Parse("2026-11-30T10:00:00Z");
    private static readonly SealedSecret Sealed = new("VxR2nRFr92Q2rnS8eT0sMK0ZA8WaxSc4BcfiaYtBDDY=", "ycrLzM3Oz9DR0tPU+/8=");
    private const string Nonce = "0123456789abcdef0123456789abcdef";

    private static HostCard Card(HostSignIn? signIn = null, HostLastCommand? last = null) => new()
    {
        AgentId = "a-1", Name = "box1", StateLabel = "", Tone = "Ok", Agent = "host-box1-host", Channel = "worker-hosts", SignIn = signIn, LastCommand = last
    };

    private static HostCommand Sent() => GitHubTokenLogic.Compose(Card(), Nonce, Sealed, Issued);

    [Fact]
    public void ASignInGitHubTokenCommandCarriesExactlyEpkThenCtAndIsNotACardButton()
    {
        foreach (var fields in new[] { Array.Empty<KeyValuePair<string, string>>(), [KeyValuePair.Create("ct", "A"), KeyValuePair.Create("epk", "B")],
                     [KeyValuePair.Create("epk", "A"), KeyValuePair.Create("ct", "B"), KeyValuePair.Create("x", "C")] })
        {
            var error = Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document("host-box1-host", "sign-in-github-token", Nonce, Issued, fields));
            Assert.Equal("A sign-in-github-token command carries exactly the fields epk and ct, so it is not signed.", error.Message);
        }

        Assert.DoesNotContain("sign-in-github-token", HostCommandLogic.Verbs);
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSendable("host-box1-host", "sign-in-github-token", "worker-hosts"));
        HostCommandLogic.RequireSealedSendable("host-box1-host", "sign-in-github-token", "worker-hosts");
        Assert.Equal(HostCommandLogic.NoChannel, Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSealedSendable("host-box1-host", "sign-in-github-token", "")).Message);
    }

    [Fact]
    public void TheLongestTokenForTheLongestHostFitsAKilobyte()
    {
        var longest = new string('a', 58) + "-host";
        var token = Encoding.ASCII.GetBytes(new string('x', GitHubTokenLogic.MaxToken));
        GitHubTokenLogic.RequireToken(token);
        var sealedSecret = SealedToken.Seal(token, Convert.FromHexString("07a37cbc142093c8b755dc1b10e86cb426374ad16aa853ed0bdfc0b2b86d1c7c"), longest, Nonce, SealedToken.GitHubInfo);
        var card = new HostCard { AgentId = "a-1", Name = "", StateLabel = "", Tone = "", Agent = longest, Channel = "worker-hosts" };

        Assert.True(GitHubTokenLogic.Compose(card, Nonce, sealedSecret, Issued).Document.Length <= HostCommandLogic.MaxBytes);
    }

    [Fact]
    public void TheQuestionSaysWhichHostThatOnlyItCanOpenItAndWhatItIsFor()
    {
        var signer = FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(SshSignatureMaker.Key()))[0];

        var question = GitHubTokenLogic.Question("box1", "host-box1-host", "worker-hosts", new SigningKey(signer, @"C:\k"));

        Assert.StartsWith("Give host box1 (host-box1-host) this GitHub token?", question);
        Assert.Contains("sealed on this PC so that only that host can open it", question);
        Assert.Contains("gives it to gh, git and Copilot", question);
        Assert.Contains("PIN and a touch, then Windows Hello", question);
        Assert.EndsWith(signer.Fingerprint, question);
        Assert.Equal("Give a host a GitHub token", GitHubTokenLogic.Caption);
        Assert.Equal("Give host box1 (host-box1-host) a GitHub token", GitHubTokenLogic.Heading("box1 (host-box1-host)"));
        Assert.Equal("Send the GitHub token to host-box1-host", GitHubTokenLogic.HelloPrompt(Sent()));
        Assert.Equal("If you pasted it, clear your clipboard afterwards.", GitHubTokenLogic.ClearClipboard);
    }

    /// <summary>The steps quote the host's own list of settings (worker-host/docs/app-host-integration.md 4a).</summary>
    [Fact]
    public void TheStepsSayWhoseAccountWhichRepositoriesHowLongAndExactlyWhichPermissions()
    {
        var steps = GitHubTokenLogic.HowToMake;

        Assert.Contains("fine-grained token in your own GitHub account", steps);
        Assert.Contains("Only select repositories, and pick only the repositories the fleet works on", steps);
        Assert.Contains("a date 30 to 90 days away", steps);
        Assert.Contains("Contents, Read and write", steps);
        Assert.Contains("Pull requests, Read and write", steps);
        Assert.Contains("Metadata, Read-only", steps);
        Assert.Contains("Copilot Requests, Read, if GitHub offers it", steps);
        Assert.Contains("Never give it Workflows, Administration, Actions, Secrets, Variables, Environments, Webhooks or any organisation permission", steps);
        Assert.Contains("never saved, logged or shown", steps);
        Assert.Equal("https://github.com/settings/personal-access-tokens/new", GitHubTokenLogic.TokenPage);
        Assert.EndsWith(GitHubTokenLogic.TokenPage, GitHubTokenLogic.OpenPageFailed);
    }

    [Fact]
    public void WhatWasPastedIsCheckedInWordsBeforeAnythingIsAsked()
    {
        static string Refused(string text) => Assert.Throws<SealRefusedException>(() => GitHubTokenLogic.RequireToken(Encoding.ASCII.GetBytes(text))).Message;

        Assert.Equal(SealedToken.Empty, Refused(""));
        Assert.Equal(GitHubTokenLogic.TooLong, Refused(new string('a', 256)));
        foreach (var bad in new[] { "two words", "line\nbreak", "dash-ed", "quote\"", "tab\t" })
            Assert.Equal(GitHubTokenLogic.NotATokenCharacter, Refused(bad));
        Assert.Equal(GitHubTokenLogic.NotATokenCharacter,
            Assert.Throws<SealRefusedException>(() => GitHubTokenLogic.RequireToken([(byte)'a', 0xFF])).Message);

        GitHubTokenLogic.RequireToken(Encoding.ASCII.GetBytes(new string('a', 255)));
        GitHubTokenLogic.RequireToken(Encoding.ASCII.GetBytes(GitHubTokenVectorTests.Text("plaintext")));
        Assert.DoesNotContain("example", GitHubTokenLogic.NotATokenCharacter + GitHubTokenLogic.TooLong);
    }

    [Fact]
    public void ATokenThatDoesNotBeginAsAFineGrainedOneIsWarnedOfNotRefused()
    {
        Assert.True(GitHubTokenLogic.LooksFineGrained("github_pat_example_for_tests_only"u8));
        Assert.False(GitHubTokenLogic.LooksFineGrained("ghp_example_for_tests_only"u8));
        Assert.False(GitHubTokenLogic.LooksFineGrained("github_pa"u8));
        GitHubTokenLogic.RequireToken("ghp_example_for_tests_only"u8);
        Assert.Contains("those begin github_pat_", GitHubTokenLogic.NotFineGrainedQuestion);
        Assert.Contains("GitHub may change how its tokens look", GitHubTokenLogic.NotFineGrainedQuestion);
        Assert.EndsWith("Send it anyway?", GitHubTokenLogic.NotFineGrainedQuestion);
    }

    [Fact]
    public void TheAnswerIsShownOnlyForThisAppsNonceAndTheGitHubToken()
    {
        var sent = Sent();
        var now = Issued.AddMinutes(1);

        Assert.StartsWith("The host stored the GitHub token.", SealedSignIn.Answer(GitHubTokenLogic.Kind, sent, Card(new HostSignIn(Nonce, "github-token", "done", "")), now));
        Assert.Equal(
            "The GitHub token was not stored: the host could not open it; its key may have changed. Compare the host's sign-in key fingerprint with the installer's printout, then give the token again.",
            SealedSignIn.Answer(GitHubTokenLogic.Kind, sent, Card(new HostSignIn(Nonce, "github-token", "failed", "decrypt")), now));
        Assert.Null(SealedSignIn.Answer(GitHubTokenLogic.Kind, sent, Card(new HostSignIn(Nonce, "claude", "done", "")), now));
        Assert.Null(SealedSignIn.Answer(GitHubTokenLogic.Kind, sent, Card(new HostSignIn("ffffffffffffffffffffffffffffffff", "github-token", "done", "")), now));
        Assert.StartsWith("The host refused the command carrying the GitHub token: the host does not know this command.",
            SealedSignIn.Answer(GitHubTokenLogic.Kind, sent, Card(last: new HostLastCommand(Nonce, "", "refused", "bad-verb")), now));
    }

    [Fact]
    public void TheCardSaysNotSentWaitingTheAnswerOrExpiredForTheGitHubToken()
    {
        var sent = Sent();
        string Offered(HostCard card, bool posted, DateTimeOffset now)
        {
            HostCommandLogic.Offer(card, true, new SignedHostCommand(sent, "sig", posted), now);
            return card.CommandText;
        }

        Assert.Equal(GitHubTokenLogic.NotSentText(sent), Offered(Card(), false, Issued));
        Assert.StartsWith("The command carrying the GitHub token for host-box1-host was signed but the bus did not take it.", GitHubTokenLogic.NotSentText(sent));
        Assert.StartsWith("Sent the sealed GitHub token, waiting", Offered(Card(), true, Issued));
        Assert.StartsWith("No answer from the host about the GitHub token", Offered(Card(), true, sent.ExpiresAt));
        Assert.StartsWith("The host could not store the token (it said \"store\")", Offered(Card(new HostSignIn(Nonce, "github-token", "failed", "store")), true, Issued));
        Assert.Equal(string.Empty, Offered(Card(), true, sent.ExpiresAt + SealedSignIn.AnswerWindow + TimeSpan.FromSeconds(1)));
    }

    [Fact]
    public void TheTokenTheHostKeepsIsSaidWithItsDates()
    {
        Assert.Equal("This host has a GitHub token, given on 30 November 2026, expiring 28 February 2027", GitHubTokenLogic.SinceText("2026-11-30", "2027-02-28"));
        Assert.Equal("This host has a GitHub token, given on 30 November 2026", GitHubTokenLogic.SinceText("2026-11-30", ""));
        Assert.Equal(string.Empty, GitHubTokenLogic.SinceText("", "2027-02-28"));
        Assert.Equal(string.Empty, GitHubTokenLogic.SinceText("30/11/2026", "2027-02-28"));
    }

    private static HostSnapshot Snapshot(string json) => HostsParser.Snapshot(JsonDocument.Parse(json).RootElement);

    [Fact]
    public void TheHostsTokenDatesWarningAndProblemAreReadAndSaidInPlainWords()
    {
        var expiring = Snapshot("""
            {"agent":"host-box1-host","state":"online","warnings":["github-token-expiring"],
             "github_token_since":"2026-11-30","github_token_expires":"2026-12-20","bus":{"channel":"worker-hosts"}}
            """);
        Assert.Equal(("2026-11-30", "2026-12-20"), (expiring.GitHubTokenSince, expiring.GitHubTokenExpires));

        var card = HostsPageLogic.Card(new HostReport("a-1", "host-box1-host", DateTimeOffset.UtcNow, expiring), DateTimeOffset.UtcNow);
        Assert.Contains(GitHubTokenLogic.ExpiringText, card.Alerts);
        Assert.Contains("This host has a GitHub token, given on 30 November 2026, expiring 20 December 2026", card.Details);
        Assert.Contains(new HostFact("GitHub token", "This host has a GitHub token, given on 30 November 2026, expiring 20 December 2026"), card.Facts);
        Assert.True(card.NeedsGitHubToken);
        Assert.False(card.ShowGitHubTokenRenew);
        HostCommandLogic.Offer(card, true, null, DateTimeOffset.UtcNow);
        Assert.True(card.ShowGitHubTokenRenew);

        var expired = Snapshot("""
            {"agent":"host-box1-host","problem":{"code":"github-token-expired","text":"The GitHub token this host uses has expired; send it a new one from the App."}}
            """);
        Assert.Equal("github-token-expired", expired.Basic.ProblemCode);
        var expiredCard = HostsPageLogic.Card(new HostReport("a-1", "host-box1-host", DateTimeOffset.UtcNow, expired), DateTimeOffset.UtcNow);
        Assert.Equal(GitHubTokenLogic.ExpiredText, expiredCard.Alerts);
        Assert.True(expiredCard.NeedsGitHubToken);

        var other = Snapshot("""{"agent":"host-box1-host","problem":{"code":"disk-low","text":"Disk space is low."}}""");
        Assert.Equal("Problem: Disk space is low.", HostsPageLogic.Card(new HostReport("a-1", "host-box1-host", DateTimeOffset.UtcNow, other), DateTimeOffset.UtcNow).Alerts);
        Assert.False(GitHubTokenLogic.NeedsNewToken(other.Basic));

        var none = Snapshot("{}");
        Assert.Equal((string.Empty, string.Empty, string.Empty), (none.GitHubTokenSince, none.GitHubTokenExpires, none.Basic.ProblemCode));
        Assert.DoesNotContain(HostsListLogic.Facts(none), fact => fact.Label == "GitHub token");
        Assert.Equal(GitHubTokenLogic.ExpiringText, HostsLogic.WarningText("github-token-expiring"));
    }

    [Fact]
    public void TheEnginesFactSaysWhetherCopilotIsSignedIn()
    {
        Assert.Equal("Copilot (ghcp) signed in", GitHubTokenLogic.EngineLabel(new HostEngine("ghcp", "1.0", true)));
        Assert.Equal("Copilot (ghcp) not signed in, so this host takes no Copilot work. Sign it in to Copilot, or give it a GitHub token", GitHubTokenLogic.EngineLabel(new HostEngine("ghcp", "1.0", false)));
        Assert.Equal("ghcp", GitHubTokenLogic.EngineLabel(new HostEngine("ghcp", "1.0", null)));
        Assert.Equal("claude needs sign-in", GitHubTokenLogic.EngineLabel(new HostEngine("claude", "", false)));

        var snapshot = Snapshot("""
            {"engines":[{"name":"ghcp","signed_in":false},{"name":"claude","signed_in":true}]}
            """);
        Assert.Contains(new HostFact("Engines", "Copilot (ghcp) not signed in, so this host takes no Copilot work. Sign it in to Copilot, or give it a GitHub token, claude signed in"), HostsListLogic.Facts(snapshot));
    }
}

/// <summary>Giving a host a GitHub token from its details, in the real window.</summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class GitHubTokenWindowTests(StaWindowAdminFixture sta)
{
    private const string WholeRoute = "POST /api/mobile/admin/hosts/status";
    private const string HistoryRoute = "GET /api/mobile/hosts/a-1/status/history";
    private const string CommandRoute = "POST /api/mobile/hosts/commands";
    private const string KeyFile = @"C:\keys\id_ed25519_sk_test";
    private const string Agent = "host-box1-host";
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly string Signature = SshSignatureMaker.File(Key, purpose: HostCommandLogic.Namespace);

    /// <summary>The vector's made-up token. It does not begin github_pat_, so sending it is warned of.</summary>
    private static readonly string Token = GitHubTokenVectorTests.Text("plaintext");

    /// <summary>A made-up token that begins as a fine-grained one does.</summary>
    private const string FineGrained = "github_pat_example_for_tests_only";

    private static readonly byte[] HostScalar = Convert.FromHexString(GitHubTokenVectorTests.Text("host_scalar_hex"));
    private static readonly byte[] HostPublic = Convert.FromHexString(GitHubTokenVectorTests.Text("host_public_hex"));
    private static readonly string Fingerprint = GitHubTokenVectorTests.Text("host_fingerprint");
    private static readonly string KeyJson = $$"""{"x25519":"{{Convert.ToBase64String(HostPublic)}}","fingerprint":"{{Fingerprint}}"}""";

    private const string Carried =
        """{"seq":41,"channel":"worker-hosts","agent_name":"human:operator","body":"signed host command; see metadata","kind":"question","created_at":"2026-11-27T04:00:21Z"}""";

    private static string Contract(string name) =>
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", name));

    /// <summary>The bus's answer for host-box1-host, with its sign-in key, its last sign-in and its GitHub token's dates.</summary>
    private static string Hosts(string signIn = "null", string warning = "isolation-weak") =>
        "{\"now\":\"2026-11-27T04:00:20Z\",\"hosts\":[{\"agent_id\":\"a-1\",\"agent\":\"host-box1-host\",\"marked_at\":\"x\",\"received_at\":\"2026-11-27T04:00:00Z\",\"snapshot\":"
        + Contract("snapshot-v2.json").Replace("\"last_command\": null",
            $"\"last_command\": null, \"sign_in\": {signIn}, \"sign_in_key\": {KeyJson}, \"github_token_since\": \"2026-11-30\", \"github_token_expires\": \"2027-02-28\"")
            .Replace("\"isolation-weak\"", $"\"{warning}\"") + "}]}";

    private static StaWindowAdminScene Open(bool pinned = true, string? hosts = null)
    {
        var scene = new StaWindowAdminScene()
            .WithSettings(settings => settings.SignerKeyFiles[Convert.ToBase64String(Key)] = KeyFile).Enroll();
        try
        {
            if (pinned) HostKeyPinStore.Save(HostKeyPins.Pin(new Dictionary<string, HostKeyPin>(), "a-1", Fingerprint, DateTimeOffset.UtcNow));
            scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(hosts ?? Hosts()));
            scene.Bus.On(HistoryRoute, _ => StaWindowAdminBus.Ok("""{"samples":[]}"""));
            scene.Bus.On(CommandRoute, _ => StaWindowAdminBus.Ok(Carried));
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

    private static void Give(StaWindowAdminScene scene)
    {
        var button = new Button { Tag = TheCard(scene) };
        scene.Window.GitHubToken_Click(button, new RoutedEventArgs());
        StaWindowAdminScene.Until(() => button.IsEnabled, "the key check");
    }

    private static bool PanelOpen(StaWindowAdminScene scene) => scene.Window.GitHubTokenPanel.Visibility == Visibility.Visible;

    private static void Paste(StaWindowAdminScene scene, string token)
    {
        Assert.True(PanelOpen(scene));
        scene.Window.GitHubTokenBox.Password = token;
    }

    private static void Send(StaWindowAdminScene scene) => StaWindowAdminScene.ClickAndWait(scene.Window.GitHubTokenSend);

    /// <summary>Everything the fakes captured, and every file the app wrote: neither token is in any of it, nor its base64.</summary>
    private static void TokenAppearsNowhere(StaWindowAdminScene scene)
    {
        var platform = scene.Platform;
        var captured = new List<string> { scene.Notice, scene.Window.GitHubTokenBox.Password, scene.Window.HostsSummary.Text };
        captured.AddRange(platform.Confirmations.Select(question => question.Message + question.Caption));
        captured.AddRange(platform.HelloPrompts);
        captured.AddRange(platform.Clipboard);
        captured.AddRange(platform.OpenedLinks);
        captured.AddRange(platform.Signed.Select(signed => Encoding.Latin1.GetString(signed.Document)));
        captured.AddRange(scene.Bus.Requests.Select(request => request.Route + request.Body));
        captured.AddRange(((IEnumerable<HostCard>)scene.Window.HostsList.ItemsSource).Select(card => card.CommandText + card.Details + card.Alerts));
        captured.AddRange(Directory.EnumerateFiles(TestDataDirectory.Path, "*", SearchOption.AllDirectories).Select(file => Encoding.Latin1.GetString(File.ReadAllBytes(file))));

        foreach (var token in new[] { Token, FineGrained })
        {
            Assert.All(captured, text => Assert.DoesNotContain(token, text));
            Assert.All(captured, text => Assert.DoesNotContain(Convert.ToBase64String(Encoding.ASCII.GetBytes(token))[..24], text));
        }
    }

    [Fact]
    public void ATokenThatIsNotFineGrainedLookingIsWarnedOfThenSealedSignedAndPostedOnce() => sta.Run(() =>
    {
        using var scene = Open();
        Assert.Contains(new HostFact("GitHub token", "This host has a GitHub token, given on 30 November 2026, expiring 28 February 2027"), TheCard(scene).Facts);

        Give(scene);
        Assert.Equal("Give host box1 (host-box1-host) a GitHub token", scene.Window.GitHubTokenHeading.Text);
        Assert.Equal(GitHubTokenLogic.HowToMake, scene.Window.GitHubTokenHowTo.Text);
        Assert.Equal(GitHubTokenLogic.ClearClipboard, scene.Window.GitHubTokenClipboard.Text);
        Assert.Empty(scene.Platform.Confirmations);

        Paste(scene, Token);
        Send(scene);

        Assert.Equal((GitHubTokenLogic.NotFineGrainedQuestion, GitHubTokenLogic.NotFineGrainedCaption), scene.Platform.Confirmations[0]);
        var (question, caption) = scene.Platform.Confirmations[1];
        Assert.Equal(GitHubTokenLogic.Caption, caption);
        Assert.StartsWith("Give host box1 (host-box1-host) this GitHub token?", question);

        var signed = Assert.Single(scene.Platform.Signed);
        Assert.Equal("strugglebus-host-command", signed.Purpose);
        Assert.Equal(["Send the GitHub token to host-box1-host"], scene.Platform.HelloPrompts);

        var document = JsonDocument.Parse(signed.Document).RootElement;
        Assert.Equal("sign-in-github-token", document.GetProperty("verb").GetString());
        var nonce = document.GetProperty("nonce").GetString()!;
        var sealedSecret = new SealedSecret(document.GetProperty("epk").GetString()!, document.GetProperty("ct").GetString()!);
        var issued = DateTimeOffset.Parse(document.GetProperty("issued_at").GetString()!);
        Assert.Equal(HostCommandLogic.Document(Agent, "sign-in-github-token", nonce, issued, [KeyValuePair.Create("epk", sealedSecret.Epk), KeyValuePair.Create("ct", sealedSecret.Ct)]), signed.Document);
        Assert.Equal(Token, Encoding.ASCII.GetString(SealedTokenTests.Open(sealedSecret, HostScalar, HostPublic, Agent, nonce, SealedToken.GitHubInfo)));
        Assert.ThrowsAny<CryptographicException>(() => SealedTokenTests.Open(sealedSecret, HostScalar, HostPublic, Agent, nonce));

        var sent = JsonDocument.Parse(Assert.Single(scene.Bus.RequestsTo(CommandRoute)).Body).RootElement;
        Assert.Equal("worker-hosts", sent.GetProperty("channel").GetString());
        Assert.Equal(Convert.ToBase64String(signed.Document), sent.GetProperty("document").GetString());

        Assert.Equal(string.Empty, scene.Window.GitHubTokenBox.Password);
        Assert.False(PanelOpen(scene));
        Assert.StartsWith("Sent the sealed GitHub token, waiting", TheCard(scene).CommandText);
        Assert.Equal(string.Empty, scene.Notice);
        TokenAppearsNowhere(scene);

        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts($$"""{"nonce":"{{nonce}}","tool":"github-token","state":"failed","reason":"decrypt"}""")));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);
        Assert.StartsWith("The GitHub token was not stored: the host could not open it", TheCard(scene).CommandText);
    });

    [Fact]
    public void AFineGrainedLookingTokenIsNotWarnedOf() => sta.Run(() =>
    {
        using var scene = Open();
        Give(scene);
        Paste(scene, FineGrained);

        Send(scene);

        var (_, caption) = Assert.Single(scene.Platform.Confirmations);
        Assert.Equal(GitHubTokenLogic.Caption, caption);
        Assert.Single(scene.Bus.RequestsTo(CommandRoute));
        TokenAppearsNowhere(scene);
    });

    [Fact]
    public void ANoAtTheWarningSendsNothingAndEmptiesTheBox() => sta.Run(() =>
    {
        using var scene = Open();
        Give(scene);
        Paste(scene, Token);
        scene.Platform.ConfirmAnswer = false;

        Send(scene);

        Assert.Equal(GitHubTokenLogic.NotFineGrainedCaption, Assert.Single(scene.Platform.Confirmations).Caption);
        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
        Assert.Equal(string.Empty, scene.Window.GitHubTokenBox.Password);
        Assert.False(PanelOpen(scene));
        TokenAppearsNowhere(scene);
    });

    [Fact]
    public void WhatCannotBeATokenIsRefusedInWordsBeforeAnythingIsAsked() => sta.Run(() =>
    {
        using var scene = Open();
        foreach (var (bad, words) in new[] { ("", SealedToken.Empty), ("two words", GitHubTokenLogic.NotATokenCharacter), (new string('a', 256), GitHubTokenLogic.TooLong) })
        {
            scene.Window.NoticeDismiss_Click(scene.Window, new RoutedEventArgs());
            Give(scene);
            Paste(scene, bad);
            Send(scene);
            Assert.Equal(words, scene.Notice);
            Assert.Equal(string.Empty, scene.Window.GitHubTokenBox.Password);
        }

        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
    });

    [Fact]
    public void CancelEmptiesTheBoxAndOpeningOneBoxClosesTheOther() => sta.Run(() =>
    {
        using var scene = Open();
        Give(scene);
        Paste(scene, Token);

        StaWindowAdminScene.Click(scene.Window.GitHubTokenCancel);
        Assert.Equal(string.Empty, scene.Window.GitHubTokenBox.Password);
        Assert.False(PanelOpen(scene));
        Send(scene);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));

        Give(scene);
        Paste(scene, Token);
        var claude = new Button { Tag = TheCard(scene) };
        scene.Window.ClaudeToken_Click(claude, new RoutedEventArgs());
        StaWindowAdminScene.Until(() => claude.IsEnabled, "the key check");
        Assert.False(PanelOpen(scene));
        Assert.Equal(string.Empty, scene.Window.GitHubTokenBox.Password);
        Assert.Equal(Visibility.Visible, scene.Window.ClaudeTokenPanel.Visibility);

        Give(scene);
        Assert.Equal(Visibility.Collapsed, scene.Window.ClaudeTokenPanel.Visibility);
        Assert.True(PanelOpen(scene));
    });

    [Fact]
    public void AHostWithNoKeyOrWithoutOperatorAccessGetsTheClaudeTokensRefusals() => sta.Run(() =>
    {
        using var scene = Open(pinned: false, hosts: Hosts().Replace(KeyJson, "null"));
        Give(scene);
        Assert.Equal(HostKeyPins.NoKeyText("box1 (host-box1-host)"), scene.Notice);
        Assert.False(PanelOpen(scene));
    });

    [Fact]
    public void TheTokenPageButtonOpensGitHubsPageOrSaysWhereItIs() => sta.Run(() =>
    {
        using var scene = Open();

        StaWindowAdminScene.Click(scene.Window.GitHubTokenPage);
        Assert.Equal([GitHubTokenLogic.TokenPage], scene.Platform.OpenedLinks);

        scene.Platform.BrowserFails = true;
        StaWindowAdminScene.Click(scene.Window.GitHubTokenPage);
        Assert.Equal(GitHubTokenLogic.OpenPageFailed, scene.Notice);
    });

    [Fact]
    public void AnExpiringTokenIsWarnedOfWithTheButtonToGiveANewOne() => sta.Run(() =>
    {
        using var scene = Open(hosts: Hosts(warning: "github-token-expiring"));

        var card = TheCard(scene);
        Assert.Contains(GitHubTokenLogic.ExpiringText, card.Alerts);
        Assert.True(card.ShowGitHubTokenRenew);
    });
}
