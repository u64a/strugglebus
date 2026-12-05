using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Automation.Provider;
using System.Windows.Controls;
using InputKey = System.Windows.Input.Key;
using System.Windows.Input;
using System.Windows.Interop;

namespace StruggleBusMonitor.Tests;

/// <summary>Composing a signed command to a worker host, and reading the host's answer.</summary>
public sealed class HostCommandLogicTests
{
    private static readonly string Vectors = Path.Combine(AppContext.BaseDirectory, "Contracts", "host-command");
    private static readonly DateTimeOffset Issued = DateTimeOffset.Parse("2026-11-24T14:02:11Z");
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly IReadOnlyList<SiteSigner> Held = FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(Key));
    private static readonly SigningKey Signing = new(Held[0], @"C:\keys\id_ed25519_sk_test");

    private static byte[] Vector(string name) => File.ReadAllBytes(Path.Combine(Vectors, name));

    private static HostCommand Pause(string nonce = "5f0c2b8e9d4a4e17b3c1a6f2e8d90b44") =>
        HostCommandLogic.Compose("a-1", "host-office1-host", "pause", "worker-hosts", Issued, nonce);

    [Fact]
    public void CommandsAreSignedForTheirOwnPurposeWhichTheAppMaySignFor()
    {
        Assert.Equal("strugglebus-host-command", HostCommandLogic.Namespace);
        Assert.Equal(HostCommandLogic.Namespace, HostCommandLogic.Purpose.Namespace);
        Assert.Contains(HostCommandLogic.Namespace, SshKeygen.SignablePurposes);
        Assert.NotEqual(FleetPublishLogic.Namespace, HostCommandLogic.Namespace);
        Assert.Equal(FleetPublishLogic.Namespace, FleetPublishLogic.Fleet.Namespace);
    }

    [Theory]
    [InlineData("cmd-pause.json", "pause", "5f0c2b8e9d4a4e17b3c1a6f2e8d90b44")]
    [InlineData("cmd-update.json", "update", "0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b")]
    public void TheDocumentIsTheSharedCaseByteForByte(string file, string verb, string nonce)
    {
        Assert.Equal(Vector(file), HostCommandLogic.Document("host-office1-host", verb, nonce, Issued));
        Assert.Equal(Vector(file), HostCommandLogic.Compose("a-1", "host-office1-host", verb, "worker-hosts", Issued, nonce).Document);
    }

    public static TheoryData<string, string, string, string, string> AppComposed()
    {
        var data = new TheoryData<string, string, string, string, string>();
        using var cases = System.Text.Json.JsonDocument.Parse(File.ReadAllText(Path.Combine(Vectors, "app-composed.json")));
        foreach (var one in cases.RootElement.GetProperty("cases").EnumerateArray())
        {
            data.Add(Text(one, "host"), Text(one, "verb"), Text(one, "nonce"), Text(one, "issued_at"), Text(one, "document"));
        }

        return data;
    }

    private static string Text(System.Text.Json.JsonElement one, string name) => one.GetProperty(name).GetString()!;

    /// <summary>
    /// contracts/host-command/app-composed.json: from the inputs a case gives, the app writes
    /// exactly the signed document the case names. The worker host's tests check that same
    /// document reads back as those inputs and is accepted. So what the app has a key sign is,
    /// byte for byte, what a host accepts.
    /// </summary>
    [Theory]
    [MemberData(nameof(AppComposed))]
    public void WhatTheAppComposesIsTheSharedDocumentAHostAccepts(string host, string verb, string nonce, string issuedAt, string document)
    {
        var issued = DateTimeOffset.Parse(issuedAt, System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.AssumeUniversal);

        Assert.Equal(Vector(document), HostCommandLogic.Document(host, verb, nonce, issued));
    }

    /// <summary>contracts/host-command/offboard-composed.json: the seven fixed fields then record, byte for byte cmd-offboard.json.</summary>
    [Fact]
    public void TheOffboardCommandIsTheSharedDocumentByteForByte()
    {
        using var cases = JsonDocument.Parse(File.ReadAllText(Path.Combine(Vectors, "offboard-composed.json")));
        var one = Assert.Single(cases.RootElement.GetProperty("cases").EnumerateArray());
        var issued = DateTimeOffset.Parse(Text(one, "issued_at"), System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.AssumeUniversal);
        Assert.Equal("offboard", Text(one, "verb"));

        var command = HostCommandLogic.ComposeOffboard("a-1", Text(one, "host"), "worker-hosts", issued.AddMilliseconds(400), Text(one, "nonce"), Text(one, "record"));

        Assert.Equal(Vector(Text(one, "document")), HostCommandLogic.OffboardDocument(Text(one, "host"), Text(one, "nonce"), issued, Text(one, "record")));
        Assert.Equal(Vector(Text(one, "document")), command.Document);
        Assert.Equal(("offboard", issued.AddSeconds(cases.RootElement.GetProperty("lifetime_seconds").GetInt32())), (command.Verb, command.ExpiresAt));
        Assert.DoesNotContain("offboard", HostCommandLogic.Verbs);
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.OffboardDocument(Text(one, "host"), Text(one, "nonce"), issued, "rec-1"));
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.ComposeOffboard("a-1", Text(one, "host"), "", issued, Text(one, "nonce"), Text(one, "record")));
    }

    [Fact]
    public void TheSharedCasesAreAllRun()
    {
        using var cases = System.Text.Json.JsonDocument.Parse(File.ReadAllText(Path.Combine(Vectors, "app-composed.json")));
        Assert.Equal(300, cases.RootElement.GetProperty("lifetime_seconds").GetInt32());
        Assert.Equal(TimeSpan.FromSeconds(300), HostCommandLogic.Lifetime);
        Assert.True(cases.RootElement.GetProperty("cases").GetArrayLength() >= 2);
    }

    [Fact]
    public void TimesAreUtcToTheSecondAndTheCommandExpiresFiveMinutesLater()
    {
        var local = new DateTimeOffset(2026, 11, 24, 15, 2, 11, 789, TimeSpan.FromHours(1));

        var command = HostCommandLogic.Compose("a-1", "host-office1-host", "pause", "worker-hosts", local, HostCommandLogic.NewNonce());

        var document = JsonDocument.Parse(command.Document).RootElement;
        Assert.Equal("2026-11-24T14:02:11Z", document.GetProperty("issued_at").GetString());
        Assert.Equal("2026-11-24T14:07:11Z", document.GetProperty("expires_at").GetString());
        Assert.Equal(Issued, command.IssuedAt);
        Assert.Equal(Issued + TimeSpan.FromMinutes(5), command.ExpiresAt);
        Assert.Equal(TimeSpan.FromMinutes(5), HostCommandLogic.Lifetime);
        Assert.Equal("2026-11-24T14:02:11Z", HostCommandLogic.Time(local));
        Assert.True(Guid.TryParse(command.RequestId, out _));
        Assert.Equal(("a-1", "host-office1-host", "pause", "worker-hosts"), (command.AgentId, command.Host, command.Verb, command.Channel));
    }

    [Fact]
    public void ADocumentIsNeverOverOneKilobyte()
    {
        var longest = new string('a', 58) + "-host";
        Assert.True(FleetCompose.IsHostName(longest));

        foreach (var verb in HostCommandLogic.Verbs)
            Assert.True(HostCommandLogic.Document(longest, verb, HostCommandLogic.NewNonce(), Issued).Length <= HostCommandLogic.MaxBytes);

        var tooMuch = new[] { KeyValuePair.Create("ct", new string('A', 1000)) };
        var error = Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document(longest, "pause", HostCommandLogic.NewNonce(), Issued, tooMuch));
        Assert.EndsWith("so it is not signed.", error.Message);
    }

    /// <summary>The sign-in verbs to come carry fields of their own; they follow the fixed ones, in order, and are never escaped.</summary>
    [Fact]
    public void AVerbsOwnFieldsFollowTheFixedOnesAndMustNeedNoEscaping()
    {
        var bytes = HostCommandLogic.Document("host-office1-host", "pause", "5f0c2b8e9d4a4e17b3c1a6f2e8d90b44", Issued,
            [KeyValuePair.Create("epk", "AAAA+/=="), KeyValuePair.Create("ct", "BBBB")]);

        Assert.Equal(Encoding.UTF8.GetString(Vector("cmd-pause.json"))[..^1] + ",\"epk\":\"AAAA+/==\",\"ct\":\"BBBB\"}", Encoding.UTF8.GetString(bytes));
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document("host-office1-host", "pause", HostCommandLogic.NewNonce(), Issued, [KeyValuePair.Create("ct", "a\"b")]));
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document("host-office1-host", "pause", HostCommandLogic.NewNonce(), Issued, [KeyValuePair.Create("ct", "a\\b")]));
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document("host-office1-host", "pause", HostCommandLogic.NewNonce(), Issued, [KeyValuePair.Create("Path", "x")]));
    }

    [Fact]
    public void ANonceIsSixteenFreshBytesAsLowerCaseHex()
    {
        var nonces = Enumerable.Range(0, 50).Select(_ => HostCommandLogic.NewNonce()).ToList();

        Assert.All(nonces, nonce => Assert.Matches("^[0-9a-f]{32}$", nonce));
        Assert.Equal(nonces.Count, nonces.Distinct().Count());
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document("host-office1-host", "pause", "5F0C2B8E9D4A4E17B3C1A6F2E8D90B44", Issued));
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document("host-office1-host", "pause", "5f0c", Issued));
    }

    [Fact]
    public void TheAppSendsExactlyFourVerbs() =>
        Assert.Equal(["pause", "resume", "drain", "update"], HostCommandLogic.Verbs);

    [Theory]
    [InlineData("stop")]
    [InlineData("sign-in-github")]
    [InlineData("PAUSE")]
    [InlineData("")]
    public void AnUnknownVerbIsRefusedBeforeAnythingIsSigned(string verb)
    {
        var error = Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSendable("host-office1-host", verb, "worker-hosts"));
        Assert.Contains("is not a command this app sends to a host", error.Message);
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document("host-office1-host", verb, HostCommandLogic.NewNonce(), Issued));
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Effect(verb));
    }

    [Theory]
    [InlineData("host-office1")]
    [InlineData("Host-office1-host")]
    [InlineData("host office1-host")]
    [InlineData("-host")]
    [InlineData("")]
    public void ABadHostNameIsRefusedBeforeAnythingIsSigned(string host)
    {
        var error = Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSendable(host, "pause", "worker-hosts"));
        Assert.Contains("is not a worker host's bus name", error.Message);
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Compose("a-1", host, "pause", "worker-hosts", Issued, HostCommandLogic.NewNonce()));
    }

    [Fact]
    public void AMissingChannelIsRefusedBeforeAnythingIsSigned()
    {
        Assert.Equal(HostCommandLogic.NoChannel, Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSendable("host-office1-host", "pause", "")).Message);
        HostCommandLogic.RequireSendable("host-office1-host", "pause", "worker-hosts");
    }

    [Fact]
    public void EachQuestionSaysWhatWillHappenInPlainWords()
    {
        var pause = HostCommandLogic.Question("pause", "office1", "host-office1-host", "worker-hosts", Signing);
        Assert.StartsWith("Pause host office1 (host-office1-host)?", pause);
        Assert.Contains("Workers that are running carry on. It takes no new work until you resume it.", pause);
        Assert.Contains("channel #worker-hosts", pause);
        Assert.Contains("five minutes", pause);
        Assert.Contains(Held[0].Fingerprint, pause);

        Assert.StartsWith("Resume host host-office1-host?", HostCommandLogic.Question("resume", "", "host-office1-host", "c", Signing));
        var drain = HostCommandLogic.Question("drain", "host-office1-host", "host-office1-host", "c", Signing);
        Assert.StartsWith("Drain host host-office1-host?", drain);
        Assert.Contains("stays running and paused", drain);
        var update = HostCommandLogic.Question("update", "office1", "host-office1-host", "c", Signing);
        Assert.Contains("newest release signed by the project, as soon as no worker is running", update);
        Assert.Contains("The app cannot choose a version", update);

        Assert.Equal("Update a host", HostCommandLogic.Caption("update"));
        Assert.Equal(string.Empty, HostCommandLogic.Label(string.Empty));
        Assert.Equal("Send the command to pause host-office1-host", HostCommandLogic.HelloPrompt(Pause()));
    }

    // ---- The signature: the fleet's own checks, for this purpose ------------------------------

    private static string Signed(byte[]? key = null, string purpose = HostCommandLogic.Namespace, byte? flags = 0x05, string type = SshSignatureMaker.HardwareKey) =>
        SshSignatureMaker.File(key ?? Key, purpose, flags, type);

    private static string Refusal(string signature, IReadOnlyList<SiteSigner>? held = null) =>
        Assert.Throws<InvalidOperationException>(() => FleetPublishLogic.SignerOf(signature, held ?? Held, HostCommandLogic.Purpose)).Message;

    [Fact]
    public void ASignatureByAHeldHardwareKeyWithTouchAndPinPasses() =>
        Assert.Same(Held[0], FleetPublishLogic.SignerOf(Signed(), Held, HostCommandLogic.Purpose));

    [Fact]
    public void ASignatureByAKeyThatIsNotASiteSignerIsRefused()
    {
        Assert.Equal(HostCommandLogic.Purpose.UnknownSigner, Refusal(Signed(SshSignatureMaker.Key(seed: 9))));

        // A signer held for fleets only does not sign commands.
        var fleetOnly = FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(Key, namespaces: "strugglebus-fleet"));
        Assert.Equal(HostCommandLogic.Purpose.UnknownSigner, Refusal(Signed(), fleetOnly));
    }

    [Fact]
    public void ASignatureWithoutTouchAndPinOrNotByAHardwareKeyIsRefused()
    {
        Assert.Equal(HostCommandLogic.Purpose.NoTouchAndPin, Refusal(Signed(flags: 0x01)));
        Assert.Equal(HostCommandLogic.Purpose.NoTouchAndPin, Refusal(Signed(flags: 0x04)));

        var software = SshSignatureMaker.Key("ssh-ed25519");
        var held = FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(software, type: "ssh-ed25519"));
        Assert.Equal(HostCommandLogic.Purpose.NotAHardwareKey, Refusal(Signed(software, flags: null, type: "ssh-ed25519"), held));
    }

    [Fact]
    public void ASignatureForAnotherPurposeIsRefused()
    {
        Assert.Equal(HostCommandLogic.Purpose.WrongPurpose, Refusal(Signed(purpose: FleetPublishLogic.Namespace)));

        // The shared case: a fleet signature over a command's bytes.
        var replayed = File.ReadAllText(Path.Combine(Vectors, "cmd-fleet-namespace.json.sig"));
        Assert.Equal("strugglebus-fleet", SshSignature.Read(replayed)!.Namespace);
        Assert.Equal(HostCommandLogic.Purpose.WrongPurpose, Refusal(replayed, FleetPublishLogic.Signers(File.ReadAllText(Path.Combine(Vectors, "allowed_signers")))));

        // And a command signature is never a fleet's.
        Assert.Equal(FleetPublishLogic.WrongPurpose, Assert.Throws<InvalidOperationException>(() => FleetPublishLogic.SignerOf(Signed(), Held)).Message);
    }

    [Fact]
    public void WhatSshKeygenSaysIsPutInWordsAboutACommand()
    {
        Assert.Null(FleetPublishLogic.VerdictProblem(SshVerdict.Good, HostCommandLogic.Purpose));
        Assert.Equal(HostCommandLogic.Purpose.BadSignature, FleetPublishLogic.VerdictProblem(SshVerdict.Bad, HostCommandLogic.Purpose));
        Assert.Equal(HostCommandLogic.Purpose.NoTool, FleetPublishLogic.VerdictProblem(SshVerdict.NoTool, HostCommandLogic.Purpose));
        Assert.Equal(HostCommandLogic.Purpose.UntrustedTool, FleetPublishLogic.VerdictProblem(SshVerdict.UntrustedTool, HostCommandLogic.Purpose));
        Assert.Equal(FleetPublishLogic.BadSignature, FleetPublishLogic.VerdictProblem(SshVerdict.Bad));
        Assert.All(
            new[] { HostCommandLogic.Purpose.WrongPurpose, HostCommandLogic.Purpose.UnknownSigner, HostCommandLogic.Purpose.NotAHardwareKey, HostCommandLogic.Purpose.NoTouchAndPin, HostCommandLogic.Purpose.BadSignature, HostCommandLogic.Purpose.NoTool, HostCommandLogic.Purpose.UntrustedTool },
            words => Assert.Contains("nothing was sent", words, StringComparison.OrdinalIgnoreCase));
    }

    // ---- The answer ---------------------------------------------------------------------------

    private static HostLastCommand Last(string nonce, string verb = "pause", string result = "done", string reason = "") => new(nonce, verb, result, reason);

    [Fact]
    public void AnAnswerIsShownOnlyForThisAppsNonce()
    {
        var sent = Pause();

        Assert.Null(HostCommandLogic.Answer(sent, null));
        Assert.Null(HostCommandLogic.Answer(sent, Last("0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b")));
        Assert.Null(HostCommandLogic.Answer(sent, Last(sent.Nonce, verb: "update")));
        Assert.Equal(HostCommandLogic.Answer(sent, Last(sent.Nonce)), HostCommandLogic.Answer(sent, Last(sent.Nonce, verb: "")));
        Assert.StartsWith("The host paused.", HostCommandLogic.Answer(sent, Last(sent.Nonce)));
    }

    [Theory]
    [InlineData("pause", "The host paused.")]
    [InlineData("resume", "The host resumed")]
    [InlineData("drain", "The host is draining")]
    [InlineData("update", "The host took the update")]
    public void DoneIsSaidForEachVerb(string verb, string words)
    {
        var sent = HostCommandLogic.Compose("a-1", "host-office1-host", verb, "c", Issued, HostCommandLogic.NewNonce());
        Assert.StartsWith(words, HostCommandLogic.Answer(sent, Last(sent.Nonce, verb)));
    }

    [Fact]
    public void EveryRefusalReasonHasWords()
    {
        using var expected = JsonDocument.Parse(File.ReadAllText(Path.Combine(Vectors, "expected.json")));
        var reasons = expected.RootElement.GetProperty("commands").EnumerateObject().Select(entry => entry.Value.GetString()!).Where(reason => reason != "accept")
            .Concat(["bad-document"]).Distinct().ToList();
        var sent = Pause();

        foreach (var reason in reasons)
        {
            Assert.True(HostCommandLogic.Reasons.ContainsKey(reason), reason);
            var answer = HostCommandLogic.Answer(sent, Last(sent.Nonce, result: "refused", reason: reason))!;
            Assert.StartsWith("The host refused the command to pause: ", answer);
            Assert.DoesNotContain("which this version of the app does not know", answer);
        }

        Assert.Contains("Check the host PC's clock", HostCommandLogic.ReasonText("bad-time"));
        Assert.Equal("it gave no reason.", HostCommandLogic.ReasonText(""));
        Assert.Equal("it gave the reason \"new-thing\", which this version of the app does not know.", HostCommandLogic.ReasonText("new-thing"));
        Assert.Equal("The host answered \"later\" to the command to pause.", HostCommandLogic.Answer(sent, Last(sent.Nonce, result: "later")));
    }

    [Fact]
    public void TheCardSaysWaitingThenTheAnswerOrThatTheWaitExpired()
    {
        var sent = Pause();
        var posted = new SignedHostCommand(sent, "sig", Posted: true);

        Assert.Equal(string.Empty, HostCommandLogic.Progress(null, Last(sent.Nonce), Issued));
        Assert.StartsWith("Sent the command to pause, waiting for the host to answer.", HostCommandLogic.Progress(posted, null, Issued.AddMinutes(1)));
        Assert.StartsWith("Sent the command to pause, waiting", HostCommandLogic.Progress(posted, Last("0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b"), Issued.AddMinutes(1)));
        Assert.StartsWith("The host paused.", HostCommandLogic.Progress(posted, Last(sent.Nonce), Issued.AddMinutes(1)));

        var expired = HostCommandLogic.Progress(posted, Last("0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b"), sent.ExpiresAt);
        Assert.StartsWith("No answer from the host to the command to pause before it expired", expired);
        Assert.Contains("may be off", expired);
        Assert.Contains("clock may be wrong", expired);
        Assert.Contains("can no longer be used", expired);

        Assert.StartsWith("The command to pause host-office1-host was signed but the bus did not take it.", HostCommandLogic.Progress(posted with { Posted = false }, null, Issued));
    }

    [Fact]
    public void OnlyACommandTheBusDidNotTakeWithTimeLeftIsSentAgain()
    {
        var unsent = new SignedHostCommand(Pause(), "sig", Posted: false);

        Assert.True(HostCommandLogic.CanResend(unsent, "pause", Issued));
        Assert.False(HostCommandLogic.CanResend(unsent, "update", Issued));
        Assert.False(HostCommandLogic.CanResend(unsent with { Posted = true }, "pause", Issued));
        Assert.False(HostCommandLogic.CanResend(unsent, "pause", unsent.Command.ExpiresAt - TimeSpan.FromSeconds(29)));
        Assert.False(HostCommandLogic.CanResend(null, "pause", Issued));
        Assert.Contains("again?", HostCommandLogic.ResendQuestion(unsent.Command));
    }

    private static HostCard Card(string state = "online", string channel = "worker-hosts") => new()
    {
        AgentId = "a-1", Name = "office1", StateLabel = "", Tone = "Ok", Agent = "host-office1-host", Channel = channel, State = state
    };

    [Fact]
    public void TheButtonsAreOfferedOnlyWithOperatorAccessAndAChannel()
    {
        var card = Card();
        HostCommandLogic.Offer(card, operatorAccess: true, null, Issued);
        Assert.True(card.CanCommand);
        Assert.False(card.HasCommandText);

        HostCommandLogic.Offer(card, operatorAccess: false, null, Issued);
        Assert.False(card.CanCommand || card.ShowPause || card.ShowResume || card.ShowDrain || card.ShowUpdate);

        var silent = Card(channel: "");
        HostCommandLogic.Offer(silent, operatorAccess: true, new SignedHostCommand(Pause(), "sig", true), Issued);
        Assert.False(silent.CanCommand);
        Assert.StartsWith("Sent the command", silent.CommandText);
        Assert.True(silent.HasCommandText);
    }

    [Theory]
    [InlineData("online", true, false, true)]
    [InlineData("paused", false, true, false)]
    [InlineData("draining", true, false, false)]
    [InlineData("needs-sign-in", true, false, true)]
    public void OnlyTheButtonsThatApplyAreShown(string state, bool pause, bool resume, bool drain)
    {
        var card = Card(state);
        card.CanCommand = true;

        Assert.Equal((pause, resume, drain, true), (card.ShowPause, card.ShowResume, card.ShowDrain, card.ShowUpdate));
    }

    [Fact]
    public void TheHostsLastCommandIsReadFromItsStatus()
    {
        var json = File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", "snapshot-v2.json"));
        Assert.Null(HostsParser.Snapshot(JsonDocument.Parse(json).RootElement).LastCommand);

        var answered = json.Replace("\"last_command\": null", """ "last_command": {"nonce": "5f0c2b8e9d4a4e17b3c1a6f2e8d90b44", "verb": "pause", "result": "refused", "reason": "bad-time"} """);
        var snapshot = HostsParser.Snapshot(JsonDocument.Parse(answered).RootElement);
        Assert.Equal(new HostLastCommand("5f0c2b8e9d4a4e17b3c1a6f2e8d90b44", "pause", "refused", "bad-time"), snapshot.LastCommand);

        var card = HostsPageLogic.Card(new HostReport("a-1", "host-box1-host", DateTimeOffset.UtcNow, snapshot), DateTimeOffset.UtcNow);
        Assert.Equal(("host-box1-host", "worker-hosts", "online"), (card.Agent, card.Channel, card.State));
        Assert.Same(snapshot.LastCommand, card.LastCommand);

        var nothing = HostsPageLogic.Card(new HostReport("a-2", "host-box2-host", null, null), DateTimeOffset.UtcNow);
        Assert.Equal(("host-box2-host", "", ""), (nothing.Agent, nothing.Channel, nothing.State));
    }
}

/// <summary>Pause, resume, drain and update from a host's card, in the real window.</summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class HostCommandWindowTests(StaWindowAdminFixture sta)
{
    private const string WholeRoute = "POST /api/mobile/admin/hosts/status";
    private const string DeviceRoute = "GET /api/mobile/hosts/status";
    private const string HistoryRoute = "GET /api/mobile/hosts/a-1/status/history";
    private const string CommandRoute = "POST /api/mobile/hosts/commands";
    private const string KeyFile = @"C:\keys\id_ed25519_sk_test";
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly string KeyText = Convert.ToBase64String(Key);
    private static readonly string Signature = SshSignatureMaker.File(Key, purpose: HostCommandLogic.Namespace);

    private const string Carried =
        """{"seq":41,"channel":"worker-hosts","agent_name":"human:operator","body":"signed host command; see metadata","kind":"question","created_at":"2026-11-27T04:00:21Z"}""";

    private static string Contract(string name) =>
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", name));

    /// <summary>The bus's answer for host-box1-host, with what it last said of a command.</summary>
    private static string Hosts(string snapshotFile, string lastCommand = "null") =>
        "{\"now\":\"2026-11-27T04:00:20Z\",\"hosts\":[{\"agent_id\":\"a-1\",\"agent\":\"host-box1-host\",\"marked_at\":\"x\",\"received_at\":\"2026-11-27T04:00:00Z\",\"snapshot\":"
        + Contract(snapshotFile).Replace("\"last_command\": null", "\"last_command\": " + lastCommand) + "}]}";

    /// <summary>The Hosts page, open, for one host on channel worker-hosts, with a signer whose key file is on this PC.</summary>
    private static StaWindowAdminScene Open(bool withGrant = true, bool keyFileHere = true)
    {
        var scene = new StaWindowAdminScene().WithSettings(settings => settings.SignerKeyFiles[KeyText] = KeyFile).Enroll(withGrant);
        try
        {
            var bus = scene.Bus;
            bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts("snapshot-v2.json")));
            bus.On(DeviceRoute, _ => StaWindowAdminBus.Ok(Hosts("snapshot-v2-device.json")));
            bus.On(HistoryRoute, _ => StaWindowAdminBus.Ok("""{"samples":[]}"""));
            bus.On(CommandRoute, _ => StaWindowAdminBus.Ok(Carried));
            if (keyFileHere) scene.Platform.KeyFiles.Add(KeyFile);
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

    /// <summary>
    /// Presses a verb's button on a card and waits until the window has done with it: the window
    /// keeps the button disabled for as long as the command, its post and the reload after it run.
    /// </summary>
    private static void Press(StaWindowAdminScene scene, string verb, HostCard? card = null)
    {
        var button = new Button { Tag = card ?? TheCard(scene), CommandParameter = verb };
        scene.Window.HostCommand_Click(button, new RoutedEventArgs());
        StaWindowAdminScene.Until(() => button.IsEnabled, "the command's outcome");
    }

    private static JsonElement Posted(StaWindowAdminScene scene, int index = 0) =>
        JsonDocument.Parse(scene.Bus.RequestsTo(CommandRoute)[index].Body).RootElement.Clone();

    [Fact]
    public void TheQuestionTheKeyWindowsHelloThenExactlyOnePostToTheHostsChannel() => sta.Run(() =>
    {
        using var scene = Open();
        var card = TheCard(scene);
        Assert.True(card.CanCommand && card.ShowPause && card.ShowDrain && card.ShowUpdate);
        Assert.False(card.ShowResume);

        Press(scene, "pause");
        StaWindowAdminScene.Until(() => TheCard(scene).HasCommandText, "the waiting text");

        var (message, caption) = Assert.Single(scene.Platform.Confirmations);
        Assert.Equal("Pause a host", caption);
        Assert.StartsWith("Pause host box1 (host-box1-host)?", message);

        var signed = Assert.Single(scene.Platform.Signed);
        Assert.Equal((scene.Platform.HardwareSigningTool, KeyFile, "strugglebus-host-command"), (signed.Tool, signed.KeyFile, signed.Purpose));
        var document = JsonDocument.Parse(signed.Document).RootElement;
        Assert.Equal(("host-box1-host", "pause"), (document.GetProperty("host").GetString(), document.GetProperty("verb").GetString()));
        Assert.Matches("^[0-9a-f]{32}$", document.GetProperty("nonce").GetString());

        Assert.Equal("strugglebus-host-command", Assert.Single(scene.Platform.Verified).Purpose);
        Assert.Equal(["Send the command to pause host-box1-host"], scene.Platform.HelloPrompts);

        var sent = Posted(scene);
        Assert.Single(scene.Bus.RequestsTo(CommandRoute));
        Assert.Equal("worker-hosts", sent.GetProperty("channel").GetString());
        Assert.Equal(Convert.ToBase64String(signed.Document), sent.GetProperty("document").GetString());
        Assert.Equal(Signature, sent.GetProperty("signature").GetString());
        Assert.True(Guid.TryParse(sent.GetProperty("request_id").GetString(), out _));
        Assert.Equal("grant-secret", sent.GetProperty("grant_secret").GetString());
        Assert.StartsWith("Sent the command to pause, waiting for the host to answer.", TheCard(scene).CommandText);
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void TheHostsAnswerReplacesTheWaitOnlyForThisAppsNonce() => sta.Run(() =>
    {
        using var scene = Open();
        Press(scene, "pause");
        var nonce = JsonDocument.Parse(Assert.Single(scene.Platform.Signed).Document).RootElement.GetProperty("nonce").GetString();

        // Another command's answer, even one for pause, is not this app's.
        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts("snapshot-v2.json", """{"nonce":"0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b","verb":"pause","result":"done","reason":null}""")));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);
        Assert.StartsWith("Sent the command to pause, waiting", TheCard(scene).CommandText);

        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts("snapshot-v2.json", $$"""{"nonce":"{{nonce}}","verb":"pause","result":"refused","reason":"bad-time"}""")));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);
        Assert.StartsWith("The host refused the command to pause: its times do not fit the host's clock. Check the host PC's clock", TheCard(scene).CommandText);
    });

    [Fact]
    public void AnotherNoncesAnswerIsNeverShownWhenThisAppSentNothing() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts("snapshot-v2.json", """{"nonce":"0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b","verb":"pause","result":"done","reason":null}""")));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);

        Assert.False(TheCard(scene).HasCommandText);
    });

    [Fact]
    public void ANoAtTheQuestionSignsAndSendsNothing() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Platform.ConfirmAnswer = false;

        Press(scene, "drain");

        Assert.Contains("stays running and paused", Assert.Single(scene.Platform.Confirmations).Message);
        SignReviewAssert.CancelSignedNothing(scene, "Drain a host");
        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void AKeyThatDoesNotSignOrAFileThatChangedSendsNothing() => sta.Run(() =>
    {
        using (var scene = Open())
        {
            scene.Platform.SigningFailure = new SshSigningException("device not found");
            Press(scene, "update");
            Assert.StartsWith(HostCommandLogic.NotSigned, scene.Notice);
            Assert.EndsWith("ssh-keygen said: device not found", scene.Notice);
            Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
        }

        using var changed = Open();
        changed.Platform.SigningFailure = new InvalidDataException();
        Press(changed, "update");
        Assert.Equal(HostCommandLogic.Changed, changed.Notice);
        Assert.Empty(changed.Bus.RequestsTo(CommandRoute));
    });

    public static TheoryData<string, string> BadSignatures() => new()
    {
        { SshSignatureMaker.File(SshSignatureMaker.Key(seed: 9), purpose: HostCommandLogic.Namespace), HostCommandLogic.Purpose.UnknownSigner },
        { SshSignatureMaker.File(Key, purpose: HostCommandLogic.Namespace, flags: 0x01), HostCommandLogic.Purpose.NoTouchAndPin },
        { SshSignatureMaker.File(Key, purpose: FleetPublishLogic.Namespace), HostCommandLogic.Purpose.WrongPurpose }
    };

    [Theory]
    [MemberData(nameof(BadSignatures))]
    public void ASignatureThatFailsTheFleetsChecksSendsNothing(string signature, string notice) => sta.Run(() =>
    {
        using var scene = Open();
        scene.Platform.HardwareKey = _ => signature;

        Press(scene, "pause");

        Assert.Equal(notice, scene.Notice);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
    });

    [Fact]
    public void ASignatureSshKeygenDoesNotVerifySendsNothing() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Platform.Verdict = SshVerdict.Bad;

        Press(scene, "pause");

        Assert.Equal(HostCommandLogic.Purpose.BadSignature, scene.Notice);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
    });

    [Fact]
    public void ANoAtWindowsHelloSendsNothing() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Platform.HelloAnswer = false;

        Press(scene, "pause");
        StaWindowAdminScene.Until(() => scene.Notice.Length > 0, "the notice");

        Assert.Single(scene.Platform.Signed);
        Assert.Single(scene.Platform.HelloPrompts);
        Assert.Equal(AdminFlow.HelloNotCompleted, scene.Notice);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
    });

    [Fact]
    public void WithNoKeyFileOrNoSshKeygenTheAppSaysSoAndSendsNothing() => sta.Run(() =>
    {
        using (var scene = Open(keyFileHere: false))
        {
            Press(scene, "pause");
            Assert.Equal(HostCommandLogic.NoSigningKey, scene.Notice);
            Assert.Empty(scene.Platform.Confirmations);
            Assert.Empty(scene.Platform.Signed);
            Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
        }

        using var noTool = Open();
        noTool.Platform.HardwareSigningTool = null;
        Press(noTool, "pause");
        Assert.Equal(HostCommandLogic.NoSigningTool, noTool.Notice);
        Assert.Empty(noTool.Platform.Signed);
    });

    [Fact]
    public void AnUnknownVerbABadHostNameAndAMissingChannelAreRefusedBeforeAnythingIsSigned() => sta.Run(() =>
    {
        using var scene = Open();
        var card = TheCard(scene);

        Press(scene, "stop");
        Assert.Contains("\"stop\" is not a command this app sends to a host", scene.Notice);

        scene.Window.NoticeDismiss_Click(scene.Window, new RoutedEventArgs());
        Press(scene, "pause", new HostCard { AgentId = card.AgentId, Name = card.Name, StateLabel = "", Tone = "Ok", Agent = "box1", Channel = "worker-hosts" });
        Assert.Contains("is not a worker host's bus name", scene.Notice);

        scene.Window.NoticeDismiss_Click(scene.Window, new RoutedEventArgs());
        Press(scene, "pause", new HostCard { AgentId = card.AgentId, Name = card.Name, StateLabel = "", Tone = "Ok", Agent = card.Agent });
        Assert.Equal(HostCommandLogic.NoChannel, scene.Notice);

        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
    });

    [Fact]
    public void WithoutOperatorAccessNoButtonsAreOfferedAndNothingIsSigned() => sta.Run(() =>
    {
        using var scene = Open(withGrant: false);
        var card = TheCard(scene);
        Assert.False(card.CanCommand || card.ShowUpdate);

        Press(scene, "pause");

        Assert.Equal(HostCommandLogic.NeedsOperator, scene.Notice);
        Assert.Empty(scene.Platform.Signed);
    });

    [Fact]
    public void ACommandTheBusDidNotTakeIsSentAgainUnchangedWithTheSameRequestId() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Bus.On(CommandRoute, _ => StaWindowAdminBus.Fail(503, "unavailable"));

        Press(scene, "resume", TheCard(scene));
        StaWindowAdminScene.Until(() => scene.Notice.Length > 0, "the notice");
        Assert.StartsWith("The command to resume host-box1-host was signed but the bus did not take it.", scene.Notice);
        Assert.StartsWith("The command to resume host-box1-host was signed", TheCard(scene).CommandText);

        scene.Window.NoticeDismiss_Click(scene.Window, new RoutedEventArgs());
        scene.Bus.On(CommandRoute, _ => StaWindowAdminBus.Ok(Carried));
        Press(scene, "resume");
        StaWindowAdminScene.Until(() => scene.Bus.RequestsTo(CommandRoute).Count == 2, "the second post");
        StaWindowAdminScene.Until(() => TheCard(scene).CommandText.StartsWith("Sent", StringComparison.Ordinal), "the waiting text");

        Assert.Single(scene.Platform.Signed);
        Assert.Contains("again?", scene.Platform.Confirmations[^1].Message);
        Assert.Equal(2, scene.Platform.HelloPrompts.Count);
        var (first, second) = (Posted(scene, 0), Posted(scene, 1));
        foreach (var field in new[] { "request_id", "channel", "document", "signature" })
            Assert.Equal(first.GetProperty(field).GetString(), second.GetProperty(field).GetString());

        // Once the bus has taken it, the next press signs a new command.
        Press(scene, "resume");
        StaWindowAdminScene.Until(() => scene.Bus.RequestsTo(CommandRoute).Count == 3, "the new command");
        Assert.Equal(2, scene.Platform.Signed.Count);
        Assert.NotEqual(first.GetProperty("request_id").GetString(), Posted(scene, 2).GetProperty("request_id").GetString());
    });

    // ---- The review panel, as every signed change shows it ----------------------------------

    private static bool PressKey(StaWindowAdminScene scene, InputKey key)
    {
        var source = HwndSource.FromHwnd(new WindowInteropHelper(scene.Window).EnsureHandle());
        var press = new KeyEventArgs(Keyboard.PrimaryDevice, source, 0, key) { RoutedEvent = Keyboard.PreviewKeyDownEvent };
        scene.Window.RaiseEvent(press);
        return press.Handled;
    }

    [Fact]
    public void ThePanelAsksWithCancelAsTheDefaultThenWaitsInTheWindowForTheKeyAndHelloThenSaysDone() => sta.Run(() =>
    {
        using var scene = Open();
        scene.KeepEndedReviews = true;
        var panel = scene.Window.SignReviewPanel;
        var seen = new List<string>();
        scene.Platform.WhileAsking = () => seen.Add(string.Join(" | ",
            scene.Window.Review.View.Stage, panel.Visibility, panel.CaptionText.Text, panel.TargetText.Text, panel.ActionText.Text, panel.EffectText.Text,
            panel.CancelButton.IsDefault, panel.ContinueButton.IsDefault, panel.ContinueButton.Visibility, panel.CloseButton.Visibility, panel.StatusBox.Visibility));
        scene.Platform.HardwareKey = _ =>
        {
            seen.Add(string.Join(" | ", scene.Window.Review.View.Stage, panel.StatusText.Text, panel.ContinueButton.Visibility));
            return Signature;
        };
        scene.Platform.WhileHello = () => seen.Add(string.Join(" | ", scene.Window.Review.View.Stage, panel.StatusText.Text));

        Press(scene, "pause");

        Assert.Equal(
        [
            "Asking | Visible | Pause a host | Worker host box1 (host-box1-host), through its channel #worker-hosts | Pause: one command, signed by your hardware key | "
                + HostCommandLogic.Effect("pause") + " | True | False | Visible | Collapsed | Collapsed",
            "Waiting | " + SignReview.TouchText + " | Collapsed",
            "Waiting | " + SignReview.HelloText
        ], seen);
        Assert.StartsWith("Pause host box1 (host-box1-host)?", panel.DetailsBox.Text);
        Assert.Equal((ReviewStage.Done, SignReview.DoneText, Visibility.Visible), (scene.Window.Review.View.Stage, panel.StatusText.Text, panel.CloseButton.Visibility));
        Assert.Single(scene.Bus.RequestsTo(CommandRoute));
        Assert.False(scene.BehindThePanelWorks);

        StaWindowAdminScene.Click(panel.CloseButton);
        Assert.Equal(Visibility.Collapsed, panel.Visibility);
        Assert.True(scene.BehindThePanelWorks);
    });

    [Fact]
    public void WhileThePanelAsksNothingBehindItTakesTheKeyboardOrActsAndAfterCancelTheWindowWorksAgain() => sta.Run(() =>
    {
        using var scene = Open();
        var window = scene.Window;
        var panel = window.SignReviewPanel;
        // Keyboard focus needs a window on screen; the scene's own is never shown.
        (window.WindowStartupLocation, window.Left, window.Top) = (WindowStartupLocation.Manual, -20000, -20000);
        window.Show();
        window.Activate();
        window.UpdateLayout();
        var reached = new List<IInputElement>();
        scene.Platform.WhileAsking = () =>
        {
            window.UpdateLayout();
            reached.Add(Keyboard.FocusedElement);
            foreach (var direction in Enumerable.Repeat(FocusNavigationDirection.Next, 6).Concat(Enumerable.Repeat(FocusNavigationDirection.Previous, 6)))
            {
                ((UIElement)Keyboard.FocusedElement).MoveFocus(new TraversalRequest(direction));
                reached.Add(Keyboard.FocusedElement);
            }
            Assert.False(window.HostsReload.IsEnabled);
            Assert.Throws<ElementNotEnabledException>(() => ((IInvokeProvider)new ButtonAutomationPeer(window.HostsReload)).Invoke());
            Assert.False(window.RunShortcut(ShortcutAction.OpenQuickFind));
            StaWindowAdminScene.Click(window.QuickFindButton);
            Assert.Equal(Visibility.Collapsed, window.QuickFindOverlay.Visibility);
        };
        scene.Platform.ConfirmAnswer = false;

        Press(scene, "pause");

        Assert.Same(panel.CancelButton, reached[0]);
        Assert.All(reached, element => Assert.True(panel.IsAncestorOf((DependencyObject)element), $"{element} is behind the panel"));
        Assert.Contains(panel.ContinueButton, reached);
        Assert.Contains(panel.DetailsBox, reached);
        Assert.Empty(scene.Platform.Signed);

        Assert.True(window.HostsReload.IsEnabled);
        Assert.True(window.RunShortcut(ShortcutAction.OpenQuickFind));
        Assert.Equal(Visibility.Visible, window.QuickFindOverlay.Visibility);
    });

    [Fact]
    public void EscCancelsTheQuestionAndSignsNothingDoesNothingWhileTheKeyIsAskedAndClosesTheEnd() => sta.Run(() =>
    {
        using var scene = Open();
        scene.KeepEndedReviews = true;
        scene.Platform.WhileAsking = () => Assert.True(PressKey(scene, InputKey.Escape));

        Press(scene, "pause");

        Assert.Single(scene.Platform.Reviews);
        Assert.Equal(Visibility.Collapsed, scene.Window.SignReviewPanel.Visibility);
        Assert.Empty(scene.Platform.Signed);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Empty(scene.Bus.RequestsTo(CommandRoute));
        Assert.False(PressKey(scene, InputKey.Escape));

        scene.Platform.WhileAsking = null;
        scene.Platform.HardwareKey = _ =>
        {
            Assert.True(PressKey(scene, InputKey.Escape));
            Assert.Equal(ReviewStage.Waiting, scene.Window.Review.View.Stage);
            return Signature;
        };
        Press(scene, "pause");
        Assert.Equal(ReviewStage.Done, scene.Window.Review.View.Stage);
        Assert.True(PressKey(scene, InputKey.Escape));
        Assert.Equal(Visibility.Collapsed, scene.Window.SignReviewPanel.Visibility);
        Assert.True(scene.BehindThePanelWorks);
    });

    [Fact]
    public void AKeyPromptCancelledOrTimedOutIsSaidApartFromAnyOtherFailure() => sta.Run(() =>
    {
        using (var cancelled = Open())
        {
            cancelled.KeepEndedReviews = true;
            cancelled.Platform.SigningFailure = new SshSigningException("The operation was canceled by the user.");
            Press(cancelled, "update");
            Assert.Equal(ReviewStage.Stopped, cancelled.Window.Review.View.Stage);
            Assert.StartsWith(SignReview.StoppedLead + "\n\n" + HostCommandLogic.NotSigned, cancelled.Window.SignReviewPanel.StatusText.Text);
            Assert.StartsWith(HostCommandLogic.NotSigned, cancelled.Notice);
            Assert.Empty(cancelled.Bus.RequestsTo(CommandRoute));
        }

        using (var hello = Open())
        {
            hello.KeepEndedReviews = true;
            hello.Platform.HelloAnswer = false;
            Press(hello, "update");
            Assert.Equal(ReviewStage.Stopped, hello.Window.Review.View.Stage);
            Assert.Equal(SignReview.StoppedLead + "\n\n" + AdminFlow.HelloNotCompleted, hello.Window.SignReviewPanel.StatusText.Text);
            Assert.Empty(hello.Bus.RequestsTo(CommandRoute));
        }

        using var failed = Open();
        failed.KeepEndedReviews = true;
        failed.Platform.SigningFailure = new SshSigningException("device not found");
        Press(failed, "update");
        Assert.Equal(ReviewStage.Failed, failed.Window.Review.View.Stage);
        Assert.StartsWith(SignReview.FailedLead + "\n\n" + HostCommandLogic.NotSigned, failed.Window.SignReviewPanel.StatusText.Text);
        Assert.DoesNotContain("Cancelled", failed.Window.SignReviewPanel.StatusText.Text);
    });

    [Fact]
    public void CancelOnAResendSendsNothing() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Bus.On(CommandRoute, _ => StaWindowAdminBus.Fail(503, "unavailable"));
        Press(scene, "resume");
        StaWindowAdminScene.Until(() => scene.Notice.Length > 0, "the notice");

        scene.Platform.ConfirmAnswer = false;
        Press(scene, "resume");

        SignReviewAssert.CancelSignedNothing(scene, "Resume a host", signedBefore: 1);
        Assert.Single(scene.Platform.HelloPrompts);
        Assert.Single(scene.Bus.RequestsTo(CommandRoute));
    });
}
