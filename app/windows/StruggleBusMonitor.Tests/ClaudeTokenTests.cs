using System.IO;
using System.Security;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor.Tests;

/// <summary>The words, the document and the host's answer for giving a host a Claude token.</summary>
public sealed class ClaudeTokenLogicTests
{
    private static readonly DateTimeOffset Issued = DateTimeOffset.Parse("2026-11-30T10:00:00Z");
    private static readonly SealedSecret Sealed = new("VxR2nRFr92Q2rnS8eT0sMK0ZA8WaxSc4BcfiaYtBDDY=", "ycrLzM3Oz9DR0tPU+/8=");
    private const string Nonce = "0123456789abcdef0123456789abcdef";

    private static HostCard Card(HostSignIn? signIn = null, HostLastCommand? last = null, string agentId = "a-1") => new()
    {
        AgentId = agentId, Name = "box1", StateLabel = "", Tone = "Ok", Agent = "host-box1-host", Channel = "worker-hosts", SignIn = signIn, LastCommand = last
    };

    private static HostCommand Sent() => ClaudeTokenLogic.Compose(Card(), Nonce, Sealed, Issued);

    [Fact]
    public void TheDocumentIsTheFirstPiecesWithEpkAndCtAdded()
    {
        var command = Sent();

        var plain = Encoding.UTF8.GetString(HostCommandLogic.Document("host-box1-host", "pause", Nonce, Issued)).Replace("\"pause\"", "\"sign-in-claude\"");
        Assert.Equal(plain[..^1] + $",\"epk\":\"{Sealed.Epk}\",\"ct\":\"{Sealed.Ct}\"}}", Encoding.UTF8.GetString(command.Document));
        Assert.Equal(("a-1", "host-box1-host", "sign-in-claude", "worker-hosts", Nonce), (command.AgentId, command.Host, command.Verb, command.Channel, command.Nonce));
    }

    [Fact]
    public void ASignInClaudeCommandCarriesExactlyEpkThenCt()
    {
        foreach (var fields in new[] { Array.Empty<KeyValuePair<string, string>>(), [KeyValuePair.Create("epk", "A")], [KeyValuePair.Create("ct", "A"), KeyValuePair.Create("epk", "B")],
                     [KeyValuePair.Create("epk", "A"), KeyValuePair.Create("ct", "B"), KeyValuePair.Create("x", "C")] })
        {
            var error = Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document("host-box1-host", "sign-in-claude", Nonce, Issued, fields));
            Assert.Equal("A sign-in-claude command carries exactly the fields epk and ct, so it is not signed.", error.Message);
        }
    }

    [Fact]
    public void TheSealedVerbIsNotOneOfTheCardsButtonsAndTheButtonsAreNotSealed()
    {
        Assert.DoesNotContain("sign-in-claude", HostCommandLogic.Verbs);
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSendable("host-box1-host", "sign-in-claude", "worker-hosts"));
        Assert.Contains("is not a command this app sends", Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSealedSendable("host-box1-host", "pause", "worker-hosts")).Message);
        Assert.Contains("is not a worker host's bus name", Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSealedSendable("box1", "sign-in-claude", "worker-hosts")).Message);
        Assert.Equal(HostCommandLogic.NoChannel, Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSealedSendable("host-box1-host", "sign-in-claude", "")).Message);
        HostCommandLogic.RequireSealedSendable("host-box1-host", "sign-in-claude", "worker-hosts");
    }

    [Fact]
    public void ATokenOfTheLongestHostAndLongestTokenFitsAKilobyte()
    {
        var longest = new string('a', 58) + "-host";
        var token = Encoding.ASCII.GetBytes(new string('x', 160));
        var sealedSecret = SealedToken.Seal(token, Convert.FromHexString("07a37cbc142093c8b755dc1b10e86cb426374ad16aa853ed0bdfc0b2b86d1c7c"), longest, Nonce, SealedToken.ClaudeInfo);

        var card = new HostCard { AgentId = "a-1", Name = "", StateLabel = "", Tone = "", Agent = longest, Channel = "worker-hosts" };

        var command = ClaudeTokenLogic.Compose(card, Nonce, sealedSecret, Issued);

        Assert.True(command.Document.Length <= HostCommandLogic.MaxBytes);
    }

    [Fact]
    public void TheQuestionSaysWhichHostThatOnlyItCanOpenItAndThatTheHardwareKeySigns()
    {
        var signer = FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(SshSignatureMaker.Key()))[0];

        var question = ClaudeTokenLogic.Question("box1", "host-box1-host", "worker-hosts", new SigningKey(signer, @"C:\k"));

        Assert.StartsWith("Give host box1 (host-box1-host) this Claude token?", question);
        Assert.Contains("sealed on this PC so that only that host can open it", question);
        Assert.Contains("Your hardware key signs the command", question);
        Assert.Contains("PIN and a touch, then Windows Hello", question);
        Assert.EndsWith(signer.Fingerprint, question);
        Assert.Equal("Send the Claude token to host-box1-host", ClaudeTokenLogic.HelloPrompt(Sent()));
        Assert.Contains("claude setup-token", ClaudeTokenLogic.HowToMake);
        Assert.Equal("If you pasted it, clear your clipboard afterwards.", ClaudeTokenLogic.ClearClipboard);
    }

    [Fact]
    public void TheAnswerIsShownOnlyForThisAppsNonceThisHostAndClaude()
    {
        var sent = Sent();
        var now = Issued.AddMinutes(1);

        Assert.StartsWith("The host stored the Claude token.", ClaudeTokenLogic.Answer(sent, Card(new HostSignIn(Nonce, "claude", "done", "")), now));
        Assert.Equal(ClaudeTokenLogic.Failed("decrypt"), ClaudeTokenLogic.Answer(sent, Card(new HostSignIn(Nonce, "claude", "failed", "decrypt")), now));
        Assert.Null(ClaudeTokenLogic.Answer(sent, Card(new HostSignIn("ffffffffffffffffffffffffffffffff", "claude", "done", "")), now));
        Assert.Null(ClaudeTokenLogic.Answer(sent, Card(new HostSignIn(Nonce, "gh", "done", "")), now));
        Assert.Null(ClaudeTokenLogic.Answer(sent, Card(new HostSignIn(Nonce, "claude", "done", ""), agentId: "a-2"), now));
        Assert.Null(ClaudeTokenLogic.Answer(sent, Card(new HostSignIn(Nonce, "claude", "starting", "")), now));
        Assert.Null(ClaudeTokenLogic.Answer(sent, Card(), now));
    }

    [Fact]
    public void ARefusalOfTheCommandIsShownOnlyForThisNonceAndHost()
    {
        var sent = Sent();
        var now = Issued.AddMinutes(1);
        var refused = new HostLastCommand(Nonce, "sign-in-claude", "refused", "bad-time");

        Assert.StartsWith("The host refused the command carrying the Claude token: its times do not fit", ClaudeTokenLogic.Answer(sent, Card(last: refused), now));
        Assert.Null(ClaudeTokenLogic.Answer(sent, Card(last: refused with { Nonce = "ffffffffffffffffffffffffffffffff" }), now));
        Assert.Null(ClaudeTokenLogic.Answer(sent, Card(last: refused, agentId: "a-2"), now));
        Assert.Null(ClaudeTokenLogic.Answer(sent, Card(last: refused with { Result = "done" }), now));
    }

    [Fact]
    public void LongAfterItExpiresTheNonceIsForgottenAndNothingIsShown()
    {
        var sent = Sent();
        var late = sent.ExpiresAt + ClaudeTokenLogic.AnswerWindow + TimeSpan.FromSeconds(1);

        Assert.Null(ClaudeTokenLogic.Answer(sent, Card(new HostSignIn(Nonce, "claude", "done", "")), late));
        Assert.Null(ClaudeTokenLogic.Answer(sent, Card(last: new HostLastCommand(Nonce, "sign-in-claude", "refused", "expired")), late));
        Assert.Equal(string.Empty, ClaudeTokenLogic.Progress(new SignedHostCommand(sent, "sig", true), Card(), late));
    }

    [Fact]
    public void EveryFailureHasWordsAndDecryptSaysTheKeyMayHaveChanged()
    {
        Assert.Contains("the host could not open it; its key may have changed", ClaudeTokenLogic.Failed("decrypt"), StringComparison.OrdinalIgnoreCase);
        Assert.Contains("another sign-in", ClaudeTokenLogic.Failed("replaced"));
        Assert.Contains("\"tool-exit\"", ClaudeTokenLogic.Failed("tool-exit"));
    }

    [Fact]
    public void TheCardSaysNotSentWaitingTheAnswerOrExpired()
    {
        var sent = Sent();

        Assert.StartsWith("The command carrying the Claude token for host-box1-host was signed but the bus did not take it.", ClaudeTokenLogic.Progress(new SignedHostCommand(sent, "sig", false), Card(), Issued));
        Assert.StartsWith("Sent the sealed Claude token, waiting", ClaudeTokenLogic.Progress(new SignedHostCommand(sent, "sig", true), Card(), Issued));
        Assert.StartsWith("No answer from the host about the Claude token", ClaudeTokenLogic.Progress(new SignedHostCommand(sent, "sig", true), Card(), sent.ExpiresAt));
        Assert.StartsWith("The host stored", ClaudeTokenLogic.Progress(new SignedHostCommand(sent, "sig", true), Card(new HostSignIn(Nonce, "claude", "done", "")), sent.ExpiresAt));

        var card = Card(new HostSignIn(Nonce, "claude", "failed", "decrypt"));
        HostCommandLogic.Offer(card, true, new SignedHostCommand(sent, "sig", true), Issued);
        Assert.Equal(ClaudeTokenLogic.Failed("decrypt"), card.CommandText);
    }

    [Fact]
    public void TheDayATokenArrivedIsSaidOnTheCardAndAnOldTokenIsWarnedOf()
    {
        Assert.Equal("Claude token given on 30 November 2026", ClaudeTokenLogic.SinceText("2026-11-30"));
        Assert.Equal(string.Empty, ClaudeTokenLogic.SinceText(""));
        Assert.Equal(string.Empty, ClaudeTokenLogic.SinceText("30/11/2026"));
        Assert.Equal(ClaudeTokenLogic.OldWarning, HostsLogic.WarningText("claude-token-old"));
        Assert.Contains("nearly a year old", ClaudeTokenLogic.OldWarning);
    }

    [Fact]
    public void TheBoxIsReadAsBytesAndAnythingOutsideAsciiIsRefused()
    {
        Assert.Equal("abc~"u8.ToArray(), ClaudeTokenLogic.TokenBytes(Secure("abc~")));
        var wide = ClaudeTokenLogic.TokenBytes(Secure("ab\u00e9"));
        Assert.Equal(0xFF, wide[2]);
        Assert.Equal(SealedToken.NotPrintable, Assert.Throws<SealRefusedException>(() => SealedToken.RequireToken(wide)).Message);
        Assert.Empty(ClaudeTokenLogic.TokenBytes(Secure("")));
    }

    private static SecureString Secure(string text)
    {
        var secure = new SecureString();
        foreach (var character in text) secure.AppendChar(character);
        return secure;
    }

    [Fact]
    public void TheHostsSignInKeyItsLastSignInAndItsTokenDateAreReadFromItsStatus()
    {
        var snapshot = JsonDocument.Parse("""
            {"sign_in":{"nonce":"n1","tool":"claude","state":"failed","reason":"decrypt"},
             "sign_in_key":{"x25519":"KEY=","fingerprint":"SHA256:F"},"claude_token_since":"2026-11-30"}
            """).RootElement;

        var parsed = HostsParser.Snapshot(snapshot);

        Assert.Equal(new HostSignIn("n1", "claude", "failed", "decrypt"), parsed.SignIn);
        Assert.Equal(new HostSignInKey("KEY=", "SHA256:F"), parsed.SignInKey);
        Assert.Equal("2026-11-30", parsed.ClaudeTokenSince);
        var none = HostsParser.Snapshot(JsonDocument.Parse("{}").RootElement);
        Assert.Null(none.SignIn);
        Assert.Null(none.SignInKey);
        Assert.Equal(string.Empty, none.ClaudeTokenSince);

        var card = HostsPageLogic.Card(new HostReport("a-1", "host-box1-host", DateTimeOffset.UtcNow, parsed), DateTimeOffset.UtcNow);
        Assert.Contains("Claude token given on 30 November 2026", card.Details);
        Assert.Equal((parsed.SignIn, parsed.SignInKey), (card.SignIn, card.SignInKey));
    }
}

/// <summary>Giving a host a Claude token from its card, in the real window.</summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class ClaudeTokenWindowTests(StaWindowAdminFixture sta)
{
    private const string WholeRoute = "POST /api/mobile/admin/hosts/status";
    private const string HistoryRoute = "GET /api/mobile/hosts/a-1/status/history";
    private const string CommandRoute = "POST /api/mobile/hosts/commands";
    private const string KeyFile = @"C:\keys\id_ed25519_sk_test";
    private const string Agent = "host-box1-host";
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly string Signature = SshSignatureMaker.File(Key, purpose: HostCommandLogic.Namespace);

    private static readonly JsonElement Vector = JsonDocument.Parse(
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "sealed-signin", "vector.json"))).RootElement.Clone();

    /// <summary>The vector's made-up token: the only token any test uses.</summary>
    private static readonly string Token = Vector.GetProperty("plaintext").GetString()!;
    private static readonly byte[] HostScalar = Convert.FromHexString(Vector.GetProperty("host_scalar_hex").GetString()!);
    private static readonly byte[] HostPublic = Convert.FromHexString(Vector.GetProperty("host_public_hex").GetString()!);
    private static readonly string Fingerprint = Vector.GetProperty("host_fingerprint").GetString()!;
    private static readonly string KeyJson = $$"""{"x25519":"{{Convert.ToBase64String(HostPublic)}}","fingerprint":"{{Fingerprint}}"}""";

    private const string Carried =
        """{"seq":41,"channel":"worker-hosts","agent_name":"human:operator","body":"signed host command; see metadata","kind":"question","created_at":"2026-11-27T04:00:21Z"}""";

    private static string Contract(string name) =>
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", name));

    /// <summary>The bus's answer for host-box1-host, with its sign-in key, its last sign-in and its token's date.</summary>
    private static string Hosts(string key, string signIn = "null", string lastCommand = "null", string since = "\"2026-11-30\"") =>
        "{\"now\":\"2026-11-27T04:00:20Z\",\"hosts\":[{\"agent_id\":\"a-1\",\"agent\":\"host-box1-host\",\"marked_at\":\"x\",\"received_at\":\"2026-11-27T04:00:00Z\",\"snapshot\":"
        + Contract("snapshot-v2.json").Replace("\"last_command\": null",
            $"\"last_command\": {lastCommand}, \"sign_in\": {signIn}, \"sign_in_key\": {key}, \"claude_token_since\": {since}") + "}]}";

    private static StaWindowAdminScene Open(string? key = null, bool pinned = false, string? pinnedFingerprint = null)
    {
        var scene = new StaWindowAdminScene()
            .WithSettings(settings => settings.SignerKeyFiles[Convert.ToBase64String(Key)] = KeyFile).Enroll();
        try
        {
            if (pinned || pinnedFingerprint is not null)
                HostKeyPinStore.Save(HostKeyPins.Pin(new Dictionary<string, HostKeyPin>(), "a-1", pinnedFingerprint ?? Fingerprint, DateTimeOffset.UtcNow));
            scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts(key ?? KeyJson)));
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

    /// <summary>Presses Give this host a Claude token on the card, and waits until the window has done with it.</summary>
    private static void Give(StaWindowAdminScene scene, HostCard? card = null)
    {
        var button = new Button { Tag = card ?? TheCard(scene) };
        scene.Window.ClaudeToken_Click(button, new RoutedEventArgs());
        StaWindowAdminScene.Until(() => button.IsEnabled, "the key check");
    }

    private static bool PanelOpen(StaWindowAdminScene scene) => scene.Window.ClaudeTokenPanel.Visibility == Visibility.Visible;

    private static void Paste(StaWindowAdminScene scene, string token)
    {
        Assert.True(PanelOpen(scene));
        scene.Window.ClaudeTokenBox.Password = token;
    }

    private static void Send(StaWindowAdminScene scene) => StaWindowAdminScene.ClickAndWait(scene.Window.ClaudeTokenSend);

    private static JsonElement Posted(StaWindowAdminScene scene) =>
        JsonDocument.Parse(Assert.Single(scene.Bus.RequestsTo(CommandRoute)).Body).RootElement.Clone();

    /// <summary>
    /// Everything the fakes captured, and every file the app wrote, as text: the token must be in
    /// none of it. Files are read as Latin-1 so any bytes at all can be searched.
    /// </summary>
    private static void TokenAppearsNowhere(StaWindowAdminScene scene)
    {
        var platform = scene.Platform;
        var captured = new List<string> { scene.Notice, scene.Window.ClaudeTokenBox.Password, scene.Window.HostsSummary.Text };
        captured.AddRange(platform.Confirmations.Select(question => question.Message + question.Caption));
        captured.AddRange(platform.HelloPrompts);
        captured.AddRange(platform.Clipboard);
        captured.AddRange(platform.Signed.Select(signed => Encoding.Latin1.GetString(signed.Document)));
        captured.AddRange(scene.Bus.Requests.Select(request => request.Route + request.Body));
        captured.AddRange(((IEnumerable<HostCard>)scene.Window.HostsList.ItemsSource).Select(card => card.CommandText + card.Details + card.Alerts));
        captured.AddRange(Directory.EnumerateFiles(TestDataDirectory.Path, "*", SearchOption.AllDirectories).Select(file => Encoding.Latin1.GetString(File.ReadAllBytes(file))));

        Assert.All(captured, text => Assert.DoesNotContain(Token, text));
        // Base64 of the token would be a leak too.
        Assert.All(captured, text => Assert.DoesNotContain(Convert.ToBase64String(Encoding.ASCII.GetBytes(Token))[..40], text));
    }

    [Fact]
    public void TheFirstTimeTheKeyIsConfirmedThenTheTokenIsSealedSignedAndPostedOnce() => sta.Run(() =>
    {
        using var scene = Open();
        Assert.Contains("Claude token given on 30 November 2026", TheCard(scene).Details);

        Give(scene);

        var (keyQuestion, keyCaption) = Assert.Single(scene.Platform.Confirmations);
        Assert.Equal(HostKeyPins.Caption, keyCaption);
        Assert.Contains(Fingerprint, keyQuestion);
        Assert.Contains("box1 (host-box1-host)", keyQuestion);
        Assert.Contains("Does this match the sign-in key fingerprint the installer printed on that PC?", keyQuestion);
        Assert.Equal(["Confirm the sign-in key of host-box1-host"], scene.Platform.HelloPrompts);
        var pin = HostKeyPinStore.Load()["a-1"];
        Assert.Equal((Fingerprint, "installer-printout"), (pin.Fingerprint, pin.ConfirmedAgainst));
        Assert.Equal("Give host box1 (host-box1-host) a Claude token", scene.Window.ClaudeTokenHeading.Text);
        Assert.Equal(ClaudeTokenLogic.HowToMake, scene.Window.ClaudeTokenHowTo.Text);
        Assert.Equal(ClaudeTokenLogic.ClearClipboard, scene.Window.ClaudeTokenClipboard.Text);
        Assert.Empty(scene.Platform.Signed);

        Paste(scene, Token);
        Send(scene);

        var (question, caption) = scene.Platform.Confirmations[1];
        Assert.Equal(ClaudeTokenLogic.Caption, caption);
        Assert.StartsWith("Give host box1 (host-box1-host) this Claude token?", question);

        var signed = Assert.Single(scene.Platform.Signed);
        Assert.Equal((scene.Platform.HardwareSigningTool, KeyFile, "strugglebus-host-command"), (signed.Tool, signed.KeyFile, signed.Purpose));
        Assert.Equal("strugglebus-host-command", Assert.Single(scene.Platform.Verified).Purpose);
        Assert.Equal("Send the Claude token to host-box1-host", scene.Platform.HelloPrompts[1]);

        // The first piece's document, with epk and ct added: exactly what HostCommandLogic writes.
        var document = JsonDocument.Parse(signed.Document).RootElement;
        var nonce = document.GetProperty("nonce").GetString()!;
        var sealedSecret = new SealedSecret(document.GetProperty("epk").GetString()!, document.GetProperty("ct").GetString()!);
        var issued = DateTimeOffset.Parse(document.GetProperty("issued_at").GetString()!);
        Assert.Equal(HostCommandLogic.Document(Agent, "sign-in-claude", nonce, issued, [KeyValuePair.Create("epk", sealedSecret.Epk), KeyValuePair.Create("ct", sealedSecret.Ct)]), signed.Document);
        Assert.Equal(Token, Encoding.ASCII.GetString(SealedTokenTests.Open(sealedSecret, HostScalar, HostPublic, Agent, nonce)));

        var sent = Posted(scene);
        Assert.Equal("worker-hosts", sent.GetProperty("channel").GetString());
        Assert.Equal(Convert.ToBase64String(signed.Document), sent.GetProperty("document").GetString());
        Assert.Equal(Signature, sent.GetProperty("signature").GetString());

        Assert.Equal(string.Empty, scene.Window.ClaudeTokenBox.Password);
        Assert.False(PanelOpen(scene));
        Assert.StartsWith("Sent the sealed Claude token, waiting", TheCard(scene).CommandText);
        Assert.Equal(string.Empty, scene.Notice);
        TokenAppearsNowhere(scene);
    });

    [Fact]
    public void APinnedKeyIsUsedWithoutAskingAgain() => sta.Run(() =>
    {
        using var scene = Open(pinned: true);

        Give(scene);

        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.True(PanelOpen(scene));
    });

    [Fact]
    public void ANoAtTheKeysQuestionPinsNothingAndSendsNothing() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Platform.ConfirmAnswer = false;

        Give(scene);

        Assert.Single(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(HostKeyPinStore.Load());
        Assert.False(PanelOpen(scene));
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void ANoAtWindowsHelloForTheKeyPinsNothing() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Platform.HelloAnswer = false;

        Give(scene);

        Assert.Equal(AdminFlow.HelloNotCompleted, scene.Notice);
        Assert.Empty(HostKeyPinStore.Load());
        Assert.False(PanelOpen(scene));
    });

    [Fact]
    public void AChangedKeyIsSaidPlainlyAndNeverUsedUntilConfirmedAgain() => sta.Run(() =>
    {
        const string old = "SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA";
        using var scene = Open(pinnedFingerprint: old);
        scene.Platform.ConfirmAnswer = false;

        Give(scene);
        var (question, _) = Assert.Single(scene.Platform.Confirmations);
        Assert.StartsWith("Host box1 (host-box1-host)'s sign-in key has changed.", question);
        Assert.Contains("installed again", question);
        Assert.Contains(old, question);
        Assert.Contains(Fingerprint, question);
        Assert.False(PanelOpen(scene));
        Assert.Equal(old, HostKeyPinStore.Load()["a-1"].Fingerprint);

        scene.Platform.ConfirmAnswer = true;
        Give(scene);
        Assert.Equal(Fingerprint, HostKeyPinStore.Load()["a-1"].Fingerprint);
        Assert.Equal(["Confirm the sign-in key of host-box1-host"], scene.Platform.HelloPrompts);
        Assert.True(PanelOpen(scene));
    });

    [Fact]
    public void AHostWithNoKeyOrAFingerprintThatIsNotItsKeyIsRefusedInWords() => sta.Run(() =>
    {
        using (var scene = Open(key: "null"))
        {
            Give(scene);
            Assert.Equal(HostKeyPins.NoKeyText("box1 (host-box1-host)"), scene.Notice);
            Assert.Empty(scene.Platform.Confirmations);
            Assert.False(PanelOpen(scene));
        }

        using var wrong = Open(key: $$"""{"x25519":"{{Convert.ToBase64String(HostPublic)}}","fingerprint":"SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"}""");
        Give(wrong);
        Assert.Equal(HostKeyPins.NotItsKeyText("box1 (host-box1-host)"), wrong.Notice);
        Assert.Empty(wrong.Platform.Confirmations);
        Assert.Empty(HostKeyPinStore.Load());
    });

    [Fact]
    public void ANoAtTheTokensQuestionSignsAndSendsNothingAndEmptiesTheBox() => sta.Run(() =>
    {
        using var scene = Open(pinned: true);
        Give(scene);
        Paste(scene, Token);
        scene.Platform.ConfirmAnswer = false;

        Send(scene);

        Assert.Single(scene.Platform.Confirmations);
        SignReviewAssert.CancelSignedNothing(scene, ClaudeTokenLogic.Caption);
        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
        Assert.Equal(string.Empty, scene.Window.ClaudeTokenBox.Password);
        Assert.False(PanelOpen(scene));
        TokenAppearsNowhere(scene);
    });

    [Fact]
    public void CancelEmptiesTheBoxAndSendsNothing() => sta.Run(() =>
    {
        using var scene = Open(pinned: true);
        Give(scene);
        Paste(scene, Token);

        StaWindowAdminScene.Click(scene.Window.ClaudeTokenCancel);

        Assert.Equal(string.Empty, scene.Window.ClaudeTokenBox.Password);
        Assert.False(PanelOpen(scene));
        Send(scene);
        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
    });

    [Fact]
    public void ATokenThatIsNotOneIsRefusedBeforeAnythingIsAsked() => sta.Run(() =>
    {
        using var scene = Open(pinned: true);
        foreach (var (bad, words) in new[] { ("", SealedToken.Empty), ("two words", SealedToken.NotPrintable), (new string('a', 513), SealedToken.TooLong) })
        {
            scene.Window.NoticeDismiss_Click(scene.Window, new RoutedEventArgs());
            Give(scene);
            Paste(scene, bad);
            Send(scene);
            Assert.Equal(words, scene.Notice);
            Assert.Equal(string.Empty, scene.Window.ClaudeTokenBox.Password);
        }

        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
    });

    [Fact]
    public void ANoAtWindowsHelloOrAKeyThatDoesNotSignSendsNothing() => sta.Run(() =>
    {
        using (var scene = Open(pinned: true))
        {
            Give(scene);
            Paste(scene, Token);
            scene.Platform.HelloAnswer = false;
            Send(scene);
            Assert.Single(scene.Platform.Signed);
            Assert.Equal(AdminFlow.HelloNotCompleted, scene.Notice);
            Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
            Assert.Equal(string.Empty, scene.Window.ClaudeTokenBox.Password);
            TokenAppearsNowhere(scene);
        }

        using var unsigned = Open(pinned: true);
        unsigned.Platform.SigningFailure = new SshSigningException("device not found");
        Give(unsigned);
        Paste(unsigned, Token);
        Send(unsigned);
        Assert.StartsWith(HostCommandLogic.NotSigned, unsigned.Notice);
        Assert.Empty(unsigned.Bus.RequestsTo(CommandRoute));
        TokenAppearsNowhere(unsigned);
    });

    [Fact]
    public void ASignatureThatFailsTheChecksSendsNothing() => sta.Run(() =>
    {
        using var scene = Open(pinned: true);
        scene.Platform.HardwareKey = _ => SshSignatureMaker.File(Key, purpose: FleetPublishLogic.Namespace);
        Give(scene);
        Paste(scene, Token);

        Send(scene);

        Assert.Equal(HostCommandLogic.Purpose.WrongPurpose, scene.Notice);
        Assert.DoesNotContain("Send the Claude token to host-box1-host", scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
    });

    [Fact]
    public void WithoutOperatorAccessOrAChannelNothingIsAsked() => sta.Run(() =>
    {
        using var scene = Open(pinned: true);
        var card = TheCard(scene);

        Give(scene, new HostCard { AgentId = card.AgentId, Name = card.Name, StateLabel = "", Tone = "Ok", Agent = card.Agent, SignInKey = card.SignInKey });

        Assert.Equal(HostCommandLogic.NoChannel, scene.Notice);
        Assert.False(PanelOpen(scene));
        Assert.Empty(scene.Platform.Confirmations);
    });

    [Fact]
    public void TheBusNotTakingItIsSaidAndTheTokenIsNotKept() => sta.Run(() =>
    {
        using var scene = Open(pinned: true);
        scene.Bus.On(CommandRoute, _ => StaWindowAdminBus.Fail(503, "unavailable"));
        Give(scene);
        Paste(scene, Token);

        Send(scene);

        Assert.StartsWith("The command carrying the Claude token for host-box1-host was signed but the bus did not take it.", scene.Notice);
        Assert.StartsWith("The command carrying the Claude token", TheCard(scene).CommandText);
        TokenAppearsNowhere(scene);
    });

    [Fact]
    public void TheHostsAnswerIsShownOnlyForThisAppsNonce() => sta.Run(() =>
    {
        using var scene = Open(pinned: true);
        Give(scene);
        Paste(scene, Token);
        Send(scene);
        var nonce = JsonDocument.Parse(Assert.Single(scene.Platform.Signed).Document).RootElement.GetProperty("nonce").GetString();

        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts(KeyJson, """{"nonce":"0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b","tool":"claude","state":"done"}""")));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);
        Assert.StartsWith("Sent the sealed Claude token, waiting", TheCard(scene).CommandText);

        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts(KeyJson, $$"""{"nonce":"{{nonce}}","tool":"claude","state":"failed","reason":"decrypt"}""")));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);
        Assert.Equal(ClaudeTokenLogic.Failed("decrypt"), TheCard(scene).CommandText);

        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts(KeyJson, $$"""{"nonce":"{{nonce}}","tool":"claude","state":"done"}""", since: "\"2026-12-01\"")));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);
        Assert.StartsWith("The host stored the Claude token.", TheCard(scene).CommandText);
        Assert.Contains("Claude token given on 1 December 2026", TheCard(scene).Details);
    });

    [Fact]
    public void AnotherNoncesAnswerIsNeverShownWhenThisAppSentNothing() => sta.Run(() =>
    {
        using var scene = Open(pinned: true);
        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts(KeyJson, """{"nonce":"0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b","tool":"claude","state":"failed","reason":"decrypt"}""")));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);

        Assert.False(TheCard(scene).HasCommandText);
    });
}
