using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;

namespace StruggleBusMonitor.Tests;

/// <summary>Stopping one running worker (B-101c): what the app reads, composes, asks and says.</summary>
public sealed class StopWorkerLogicTests
{
    private static readonly DateTimeOffset Issued = DateTimeOffset.Parse("2026-11-24T14:02:11Z");
    private static readonly DateTimeOffset BusNow = DateTimeOffset.Parse("2026-11-27T04:00:20Z");
    private static readonly DateTimeOffset Received = DateTimeOffset.Parse("2026-11-27T04:00:00Z");
    private const string Nonce = "5f0c2b8e9d4a4e17b3c1a6f2e8d90b44";
    private const string TaskOne = "00000000-0000-4000-8000-00000000a001";
    private static readonly StopTarget One = new(TaskOne, "w01", 1795749480);
    private static readonly StopRequest Request = new("a-1", "host-box1-host", "box1", "worker-hosts", One);
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly SigningKey Signing = new(FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(Key))[0], @"C:\keys\id_ed25519_sk_test");
    private static readonly DateTimeOffset Late = Issued.AddHours(1);

    private static HostSnapshot RunningTasks() =>
        HostsParser.Snapshot(JsonDocument.Parse(File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", "snapshot-v2-running-tasks.json"))).RootElement);

    private static HostCard Card(bool canCommand = true, HostLastCommand? last = null, HostSnapshot? snapshot = null, DateTimeOffset? received = null)
    {
        var shown = snapshot ?? RunningTasks();
        var card = HostsPageLogic.Card(new HostReport("a-1", "host-box1-host", received ?? Received, shown with { LastCommand = last }), BusNow);
        card.CanCommand = canCommand;
        return card;
    }

    private static HostCard WithoutOne(DateTimeOffset? received = null)
    {
        var snapshot = RunningTasks();
        return Card(snapshot: snapshot with { Running = snapshot.Running.Skip(1).ToList() }, received: received);
    }

    private static HostCard Unreported() => HostsPageLogic.Card(new HostReport("a-1", "host-box1-host", null, null), BusNow);

    private static JsonElement? Json(string json) => JsonDocument.Parse(json).RootElement.Clone();

    private static HostCommand Command() => HostCommandLogic.ComposeStop("a-1", "host-box1-host", "worker-hosts", Issued, Nonce, One);

    private static StopAttempt Attempt(bool signed = true, bool reported = false, bool unanswered = false, DateTimeOffset? seenAt = null) =>
        new("a-1", "host-box1-host", One, signed ? new SignedHostCommand(Command(), "sig", Posted: true) : null, reported, unanswered, seenAt);

    private static HostLastCommand Last(string result, string reason = "", string nonce = Nonce, string verb = "stop-worker") => new(nonce, verb, result, reason);

    private static (string, string) Pair(StopOutcome outcome) => (outcome.Code, outcome.Text);

    // ---- Reading the three fields ----

    [Fact]
    public void TheSharedCaseGivesTwoExactTargetsAndOneRowWithout()
    {
        var running = RunningTasks().Running;

        Assert.Equal(One, running[0].Target);
        Assert.Equal(new StopTarget("00000000-0000-4000-8000-00000000a002", "Worker_7", 1795751580), running[1].Target);
        Assert.Null(running[2].Target);
        Assert.Equal(("", "", (long?)null), (running[2].TaskId, running[2].Worker, running[2].LaunchedAt));
    }

    [Fact]
    public void EachRowShowsItsWorkerEngineTimeAndTaskInShort()
    {
        var blocks = Card().WorkerBlocks;

        Assert.Equal(("w01", "running 42 min", "ghcp, claude-opus-5.5", "task 00000000…a001", TaskOne), (blocks[0].Name, blocks[0].Running, blocks[0].Engine, blocks[0].Task, blocks[0].TaskId));
        Assert.Equal(("Worker_7", "running 7 min", "task 00000000…a002"), (blocks[1].Name, blocks[1].Running, blocks[1].Task));
        // A row without the fields looks as it did: its slot, its minutes, no task line.
        Assert.Equal(new HostWorkerBlock("w03", "running 1 min", "claude, claude-sonnet-5.5") { AgentId = "a-1" }, blocks[2]);
        Assert.False(blocks[2].HasTask);
        Assert.Equal("Stop w01", blocks[0].StopName);
        Assert.Equal(Received, Card().ReceivedAt);
    }

    [Fact]
    public void HowLongItHasRunComesFromWhenItStartedWhereTheHostSays()
    {
        Assert.Equal(42, StopWorkerLogic.Minutes(One, 999, BusNow));
        Assert.Equal(999, StopWorkerLogic.Minutes(null, 999, BusNow));
        Assert.Equal(0, StopWorkerLogic.Minutes(One, 5, DateTimeOffset.FromUnixTimeSeconds(1795749480 - 600)));
        Assert.Equal("5 h 12 min", HostsListLogic.Elapsed(StopWorkerLogic.Minutes(One, 0, DateTimeOffset.FromUnixTimeSeconds(1795749480 + 312 * 60 + 59))));
    }

    [Theory]
    [InlineData("\"00000000-0000-4000-8000-00000000a001\"", true)]
    [InlineData("\"00000000-0000-4000-8000-00000000A001\"", false)]
    [InlineData("\"000000000000400080000000000a001\"", false)]
    [InlineData("\" 00000000-0000-4000-8000-00000000a001\"", false)]
    [InlineData("\"00000000-0000-4000-8000-00000000a001\\n\"", false)]
    [InlineData("\"{00000000-0000-4000-8000-00000000a001}\"", false)]
    [InlineData("12", false)]
    [InlineData("null", false)]
    public void ATaskIdIsTakenOnlyAsALowerCaseUuidString(string json, bool taken) =>
        Assert.Equal(taken ? TaskOne : "", StopWorkerLogic.TaskIdOf(Json(json)));

    [Theory]
    [InlineData("\"w01\"", "w01")]
    [InlineData("\"Worker_7-b\"", "Worker_7-b")]
    [InlineData("\"\"", "")]
    [InlineData("\"w 01\"", "")]
    [InlineData("\"w01 \"", "")]
    [InlineData("\"wörker\"", "")]
    [InlineData("7", "")]
    public void AWorkerIsTakenOnlyAsOneTo64LettersDigitsHyphensAndUnderscores(string json, string taken) =>
        Assert.Equal(taken, StopWorkerLogic.WorkerOf(Json(json)));

    [Fact]
    public void AWorkerOf64IsTakenAnd65IsNot()
    {
        Assert.Equal(new string('w', 64), StopWorkerLogic.WorkerOf(Json($"\"{new string('w', 64)}\"")));
        Assert.Equal("", StopWorkerLogic.WorkerOf(Json($"\"{new string('w', 65)}\"")));
        Assert.Equal("", StopWorkerLogic.TaskIdOf(null));
    }

    [Theory]
    [InlineData("1795749480", 1795749480L)]
    [InlineData("1", 1L)]
    [InlineData("9999999999", 9999999999L)]
    [InlineData("10000000000", null)]
    [InlineData("0", null)]
    [InlineData("-5", null)]
    [InlineData("1795749480.0", null)]
    [InlineData("1.79574948e9", null)]
    [InlineData("\"1795749480\"", null)]
    [InlineData("true", null)]
    [InlineData("null", null)]
    public void ALaunchTimeIsTakenOnlyAsAJsonIntegerOfWholeSeconds(string json, long? taken) =>
        Assert.Equal(taken, StopWorkerLogic.LaunchedAtOf(Json(json)));

    [Fact]
    public void ATargetNeedsAllThreeInTheirForm()
    {
        Assert.Equal(One, StopWorkerLogic.Target(TaskOne, "w01", 1795749480));
        Assert.Null(StopWorkerLogic.Target(null, "w01", 1795749480));
        Assert.Null(StopWorkerLogic.Target(TaskOne, "", 1795749480));
        Assert.Null(StopWorkerLogic.Target(TaskOne, null, 1795749480));
        Assert.Null(StopWorkerLogic.Target(TaskOne, "w01", null));
        Assert.Null(StopWorkerLogic.Target(TaskOne, "w01", 0));
        Assert.Null(StopWorkerLogic.Target(TaskOne, "w01", 10_000_000_000));
        Assert.Null(StopWorkerLogic.Target(TaskOne.ToUpperInvariant(), "w01", 1));
    }

    // ---- The command ----

    [Fact]
    public void TheDocumentIsTheFixedFieldsThenTheThreeWithTheLaunchTimeAnInteger()
    {
        var expected =
            """{"v":1,"type":"sb-host-command","host":"host-office1-host","verb":"stop-worker","nonce":"5f0c2b8e9d4a4e17b3c1a6f2e8d90b44","issued_at":"2026-11-24T14:02:11Z","expires_at":"2026-11-24T14:07:11Z","task_id":"00000000-0000-4000-8000-00000000a001","worker":"w01","launched_at":1795749480}""";

        var document = HostCommandLogic.StopDocument("host-office1-host", Nonce, Issued, One);

        Assert.Equal(expected, Encoding.UTF8.GetString(document));
        var read = JsonDocument.Parse(document).RootElement;
        Assert.Equal(["v", "type", "host", "verb", "nonce", "issued_at", "expires_at", "task_id", "worker", "launched_at"], read.EnumerateObject().Select(field => field.Name));
        Assert.Equal(JsonValueKind.Number, read.GetProperty("launched_at").ValueKind);
        Assert.Equal(1795749480L, read.GetProperty("launched_at").GetInt64());
    }

    [Fact]
    public void ComposingAStopGivesTheSameDocumentForFiveMinutes()
    {
        var command = HostCommandLogic.ComposeStop("a-1", "host-office1-host", "worker-hosts", Issued.AddTicks(1234), Nonce, One);

        Assert.Equal(HostCommandLogic.StopDocument("host-office1-host", Nonce, Issued, One), command.Document);
        Assert.Equal(("stop-worker", "worker-hosts", Issued, Issued.AddMinutes(5)), (command.Verb, command.Channel, command.IssuedAt, command.ExpiresAt));
        Assert.True(Guid.TryParse(command.RequestId, out _));
    }

    public static TheoryData<StopTarget?> Malformed() =>
    [
        null,
        new StopTarget("", "w01", 1795749480),
        new StopTarget(TaskOne.ToUpperInvariant(), "w01", 1795749480),
        new StopTarget(TaskOne, "", 1795749480),
        new StopTarget(TaskOne, "w\"01", 1795749480),
        new StopTarget(TaskOne, "w01", 0),
        new StopTarget(TaskOne, "w01", -1),
        new StopTarget(TaskOne, "w01", 10_000_000_000)
    ];

    [Theory]
    [MemberData(nameof(Malformed))]
    public void AMissingOrMalformedTargetIsRefusedBeforeAnythingIsSigned(StopTarget? target)
    {
        Assert.Equal(StopWorkerLogic.NoTarget, Assert.Throws<InvalidOperationException>(() => HostCommandLogic.ComposeStop("a-1", "host-box1-host", "worker-hosts", Issued, Nonce, target)).Message);
        Assert.Equal(StopWorkerLogic.NoTarget, Assert.Throws<InvalidOperationException>(() => HostCommandLogic.StopDocument("host-box1-host", Nonce, Issued, target)).Message);
        var card = Card();
        Assert.Equal(StopWorkerLogic.NoTarget, Assert.Throws<InvalidOperationException>(() => StopWorkerLogic.Capture(card, card.WorkerBlocks[0] with { Target = target })).Message);
    }

    [Fact]
    public void ABadHostNoChannelOrABadNonceIsRefusedToo()
    {
        Assert.Contains("is not a worker host's bus name", Assert.Throws<InvalidOperationException>(() => HostCommandLogic.ComposeStop("a-1", "box1", "worker-hosts", Issued, Nonce, One)).Message);
        Assert.Equal(HostCommandLogic.NoChannel, Assert.Throws<InvalidOperationException>(() => HostCommandLogic.ComposeStop("a-1", "host-box1-host", "", Issued, Nonce, One)).Message);
        Assert.Contains("nonce", Assert.Throws<InvalidOperationException>(() => HostCommandLogic.StopDocument("host-box1-host", "NOPE", Issued, One)).Message);
    }

    [Fact]
    public void StopIsNotOneOfTheCardsVerbsAndIsNeverComposedWithoutItsThreeFields()
    {
        Assert.DoesNotContain("stop-worker", HostCommandLogic.Verbs);
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.RequireSendable("host-box1-host", "stop-worker", "worker-hosts"));
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document("host-box1-host", "stop-worker", Nonce, Issued));
        Assert.Throws<InvalidOperationException>(() => HostCommandLogic.Document("host-box1-host", "stop-worker", Nonce, Issued, [KeyValuePair.Create("task_id", TaskOne)]));
    }

    // ---- What is asked is what is signed ----

    [Fact]
    public void TheRequestIsCapturedFromTheCardAndTheRowAsTheyAre()
    {
        var card = Card();

        Assert.Equal(Request, StopWorkerLogic.Capture(card, card.WorkerBlocks[0]));
    }

    [Fact]
    public void TheQuestionLeadsWithTheBusIdentityThenNamesTheWorkerTaskAndTimeAndSaysWhatIsKept()
    {
        var question = StopWorkerLogic.Question(Request, BusNow, Signing);

        Assert.Equal(string.Join("\n",
        [
            "Stop worker w01 on host host-box1-host?",
            "",
            "Host (bus identity): host-box1-host",
            "Computer, as the host names itself: box1",
            "Worker: w01",
            "Task: 00000000-0000-4000-8000-00000000a001",
            "Running for: 42 min",
            "",
            "The worker's process is ended now.",
            "Its folder, and any unfinished work in it, is kept.",
            "The task is reported as interrupted and is not resumed automatically. Its coordinator can resume it.",
            "",
            "Your hardware key signs this one command, for this one task on this host only. Windows will ask for the key's PIN and a touch, then Windows Hello, and the app sends it to the host's channel #worker-hosts. It can be used for five minutes.",
            "",
            $"Key:  {Signing.Signer.Fingerprint}"
        ]), question);
        Assert.Equal("Stop a worker", StopWorkerLogic.Caption);
        Assert.Equal("Send the command to stop w01 on host-box1-host", StopWorkerLogic.HelloPrompt(Request));
    }

    [Theory]
    [InlineData("")]
    [InlineData("HOST-BOX1-HOST")]
    public void AComputerNameThatIsMissingOrTheSameIsNotSaid(string computer) =>
        Assert.DoesNotContain("Computer", StopWorkerLogic.Question(Request with { Computer = computer }, BusNow, Signing));

    [Fact]
    public void TheComputerNameIsALabelNeverTheIdentity() =>
        Assert.StartsWith(
            "Stop worker w01 on host host-box1-host?\n\nHost (bus identity): host-box1-host\nComputer, as the host names itself: host-other-host\n",
            StopWorkerLogic.Question(Request with { Computer = "host-other-host" }, BusNow, Signing));

    // ---- The row ----

    [Fact]
    public void WithOperatorAccessEachRowThatNamesItsTaskGetsAStopAndTheOthersOneLine()
    {
        var card = Card();
        StopWorkerLogic.Offer(card, _ => null);

        Assert.Equal([true, true, false], card.WorkerBlocks.Select(block => block.ShowStop));
        Assert.Equal([true, true, false], card.WorkerBlocks.Select(block => block.CanStop));
        Assert.All(card.WorkerBlocks, block => Assert.False(block.HasStopState));
        Assert.Equal("This host does not yet say which task each worker runs; update it to stop a worker from here.", card.StopNote);
        Assert.True(card.HasStopNote);
    }

    [Fact]
    public void WithoutOperatorAccessThereIsNoStopAndNoLine()
    {
        var card = Card(canCommand: false);
        StopWorkerLogic.Offer(card, _ => null);

        Assert.All(card.WorkerBlocks, block => Assert.False(block.ShowStop || block.CanStop));
        Assert.False(card.HasStopNote);
    }

    [Fact]
    public void WhenEveryRowNamesItsTaskThereIsNoLine()
    {
        var snapshot = RunningTasks();
        var card = Card(snapshot: snapshot with { Running = snapshot.Running.Take(2).ToList() });
        StopWorkerLogic.Offer(card, _ => null);

        Assert.Equal("", card.StopNote);
    }

    [Fact]
    public void OnlyTheRowBeingStoppedWaitsAndCannotBePressed()
    {
        var card = Card();
        var signing = Attempt(signed: false);
        StopWorkerLogic.Offer(card, key => key == signing.Key ? signing : null);

        Assert.Equal((false, StopWorkerLogic.Signing), (card.WorkerBlocks[0].CanStop, card.WorkerBlocks[0].StopState));
        Assert.Equal((true, ""), (card.WorkerBlocks[1].CanStop, card.WorkerBlocks[1].StopState));

        var waiting = Attempt();
        StopWorkerLogic.Offer(card, key => key == waiting.Key ? waiting : null);
        Assert.Equal((false, "Stop sent. Waiting for the host to answer."), (card.WorkerBlocks[0].CanStop, card.WorkerBlocks[0].StopState));

        var unheard = Attempt(reported: true, unanswered: true);
        StopWorkerLogic.Offer(card, key => key == unheard.Key ? unheard : null);
        Assert.Equal((false, StopWorkerLogic.Unheard), (card.WorkerBlocks[0].CanStop, card.WorkerBlocks[0].StopState));

        var answered = Attempt(reported: true);
        StopWorkerLogic.Offer(card, key => key == answered.Key ? answered : null);
        Assert.Equal((true, ""), (card.WorkerBlocks[0].CanStop, card.WorkerBlocks[0].StopState));
    }

    [Fact]
    public void NoPathSendsASecondStopWhileOneIsBeingSignedSentAnsweredOrWentUnanswered()
    {
        Assert.True(StopWorkerLogic.Busy(Attempt(signed: false)));
        Assert.True(StopWorkerLogic.Busy(Attempt()));
        Assert.True(StopWorkerLogic.Busy(Attempt(reported: true, unanswered: true)));
        Assert.False(StopWorkerLogic.Busy(Attempt(reported: true)));
        Assert.False(StopWorkerLogic.Busy(null));
    }

    [Fact]
    public void AStopTheBusDidNotTakeSaysANewPressSignsANewCommand() =>
        Assert.Equal("The bus did not take the stop of w01 on host-box1-host. Pressing Stop again signs a new command.", StopWorkerLogic.NotSentText(Request));

    [Fact]
    public void ATaskIdIsShortenedToItsEndsAndAStopIsKeyedByAllThree()
    {
        Assert.Equal("00000000…a001", StopWorkerLogic.Short(TaskOne));
        Assert.Equal("short", StopWorkerLogic.Short("short"));
        Assert.NotEqual(StopWorkerLogic.Key("a-1", One), StopWorkerLogic.Key("a-1", One with { LaunchedAt = 1795749481 }));
        Assert.NotEqual(StopWorkerLogic.Key("a-1", One), StopWorkerLogic.Key("a-2", One));
        Assert.Equal(StopWorkerLogic.Key("a-1", One), Attempt().Key);
    }

    // ---- What came of it ----

    [Fact]
    public void DoneIsStoppedWithItsFolderKept()
    {
        var outcome = StopWorkerLogic.Outcome(Attempt(), Last("done"), stillListed: true, Issued)!;

        Assert.Equal(new StopOutcome("stopped", "Stopped w01 on host-box1-host. Its folder was kept.", NoticeKind.Done, "Ok"), outcome);
        Assert.Equal(NoticeSeverity.Success, NoticeLogic.Severity(outcome.Kind));
    }

    [Theory]
    [InlineData("not-running", "It had already finished; nothing was stopped.", NoticeSeverity.Info)]
    [InlineData("mismatch", "That worker is now running something else; nothing was stopped. Look again.", NoticeSeverity.Info)]
    [InlineData("kill-failed", "The host could not end the process. It needs someone at the machine.", NoticeSeverity.Error)]
    [InlineData("rate-limited", "The host has had ten stops in ten minutes and is refusing more for now.", NoticeSeverity.Info)]
    [InlineData("expired", "The host refused to stop w01: it had expired before the host read it. Send it again.", NoticeSeverity.Info)]
    [InlineData("replayed", "The host refused to stop w01: the host has already carried out a command with this nonce, and never carries one out twice.", NoticeSeverity.Info)]
    [InlineData("bad-signature", "The host refused to stop w01: the signature did not verify", NoticeSeverity.Info)]
    [InlineData("not-this-host", "The host refused to stop w01: the command was for another host.", NoticeSeverity.Info)]
    [InlineData("bad-verb", "The host refused to stop w01: the host does not know this command. It may need an update first.", NoticeSeverity.Info)]
    [InlineData("something-new", "The host refused to stop w01: it gave the reason \"something-new\", which this version of the app does not know.", NoticeSeverity.Info)]
    public void EachRefusalIsOnePlainSentenceAWarningAndAFailedKillAnError(string reason, string words, NoticeSeverity severity)
    {
        var outcome = StopWorkerLogic.Outcome(Attempt(), Last("refused", reason), stillListed: true, Issued)!;

        Assert.StartsWith(words, outcome.Text);
        Assert.Equal(reason, outcome.Code);
        Assert.Equal(severity, NoticeLogic.Severity(outcome.Kind));
        Assert.Equal(severity == NoticeSeverity.Error ? "Bad" : "Warn", outcome.Tone);
    }

    [Fact]
    public void ARefusalWithNoReasonOrAnUnknownResultClaimsNothing()
    {
        Assert.Equal(("refused", "The host refused to stop w01: it gave no reason."), Pair(StopWorkerLogic.Outcome(Attempt(), Last("refused"), true, Issued)!));
        Assert.Equal(("odd", "The host answered \"odd\" to the stop of w01; nothing is known to have been stopped."), Pair(StopWorkerLogic.Outcome(Attempt(), Last("odd"), true, Issued)!));
        // A host refusing a command it could not read reports no verb; the nonce is what ties it to this stop.
        Assert.Equal("stopped", StopWorkerLogic.Outcome(Attempt(), Last("done", verb: ""), true, Issued)!.Code);
    }

    [Fact]
    public void OnlyThisCommandsNonceAndVerbCount()
    {
        Assert.Null(StopWorkerLogic.Outcome(Attempt(), Last("done", nonce: "0b9e6f3a2c1d4e5f8a7b6c5d4e3f2a1b"), true, Issued));
        Assert.Null(StopWorkerLogic.Outcome(Attempt(), Last("done", verb: "pause"), true, Issued));
        Assert.Null(StopWorkerLogic.Outcome(Attempt(), null, true, Issued));
    }

    [Fact]
    public void NothingIsSaidOfAStopNotYetSentOrAlreadyReported()
    {
        Assert.Null(StopWorkerLogic.Outcome(Attempt(signed: false), Last("done"), true, Late));
        Assert.Null(StopWorkerLogic.Outcome(Attempt(reported: true), Last("done"), true, Late));
        Assert.Null(StopWorkerLogic.Outcome(Attempt(reported: true, unanswered: true), Last("done"), true, Late));
    }

    [Fact]
    public void NoAnswerIsSaidOnlyOnceTheCommandHasExpiredAndTheHostHasHadTimeToReport()
    {
        var expired = Issued.AddMinutes(5);
        Assert.Null(StopWorkerLogic.Outcome(Attempt(), null, true, expired));
        Assert.Null(StopWorkerLogic.Outcome(Attempt(), null, true, expired + StopWorkerLogic.AnswerGrace - TimeSpan.FromSeconds(1)));

        var silent = StopWorkerLogic.Outcome(Attempt(), null, true, expired + StopWorkerLogic.AnswerGrace)!;
        Assert.Equal(("no-answer", "The host has not answered. It may be offline; nothing is known to have been stopped."), Pair(silent));
        Assert.Equal(NoticeSeverity.Info, NoticeLogic.Severity(silent.Kind));

        var gone = StopWorkerLogic.Outcome(Attempt(), null, false, expired + StopWorkerLogic.AnswerGrace)!;
        Assert.Equal("w01 is no longer running on host-box1-host, but the host has not said whether it stopped it.", gone.Text);
    }

    [Fact]
    public void OutcomesLookUpEachStopsHostAndWhetherItsRowIsStillThere()
    {
        var (next, outcome) = Assert.Single(StopWorkerLogic.Outcomes([Attempt()], [Card()], Late));
        Assert.Equal(StopWorkerLogic.NoAnswer, outcome.Text);
        Assert.Equal((true, true, (DateTimeOffset?)Received), (next.Reported, next.Unanswered, next.SeenAt));

        Assert.StartsWith("w01 is no longer running", Assert.Single(StopWorkerLogic.Outcomes([Attempt()], [WithoutOne()], Late)).Outcome.Text);

        // A host no longer listed, or with no report, is not taken to have dropped the row.
        var (unlisted, said) = Assert.Single(StopWorkerLogic.Outcomes([Attempt()], [], Late));
        Assert.Equal((StopWorkerLogic.NoAnswer, (DateTimeOffset?)null), (said.Text, unlisted.SeenAt));
        Assert.Equal(StopWorkerLogic.NoAnswer, Assert.Single(StopWorkerLogic.Outcomes([Attempt()], [Unreported()], Late)).Outcome.Text);

        var (answered, done) = Assert.Single(StopWorkerLogic.Outcomes([Attempt(), Attempt(reported: true)], [Card(last: Last("done"))], Issued));
        Assert.Equal(("stopped", true, false), (done.Code, answered.Reported, answered.Unanswered));
        Assert.Empty(StopWorkerLogic.Outcomes([Attempt()], [Card()], Issued));
    }

    [Fact]
    public void AnUnansweredStopIsFreedOnlyByALaterStatusShowingTheSameTaskStillRunning()
    {
        var unheard = Attempt(reported: true, unanswered: true, seenAt: Received);
        var later = Received.AddMinutes(1);

        Assert.Empty(StopWorkerLogic.Freed([unheard], [Card()]));
        Assert.Empty(StopWorkerLogic.Freed([unheard], [WithoutOne(later)]));
        Assert.Empty(StopWorkerLogic.Freed([unheard], [Card(received: Received.AddMinutes(-1))]));
        Assert.Empty(StopWorkerLogic.Freed([unheard], []));
        Assert.Empty(StopWorkerLogic.Freed([Attempt(reported: true, seenAt: Received)], [Card(received: later)]));
        Assert.Empty(StopWorkerLogic.Freed([Attempt()], [Card(received: later)]));
        Assert.Equal([unheard], StopWorkerLogic.Freed([unheard], [Card(received: later)]));

        // Decided while the host was not listed: any report of it still running frees it.
        Assert.Single(StopWorkerLogic.Freed([unheard with { SeenAt = null }], [Card()]));
        Assert.Empty(StopWorkerLogic.Freed([unheard with { SeenAt = null }], [Unreported()]));
    }

    // ---- The app's log ----

    [Fact]
    public void EachLogLineNamesTheHostWorkerTaskAndOutcomeAndNoSignature()
    {
        var outcome = StopWorkerLogic.Outcome(Attempt(), Last("refused", "kill-failed"), true, Issued)!;

        Assert.Equal(
            "Stop of worker w01, task 00000000-0000-4000-8000-00000000a001, on host-box1-host: kill-failed: The host could not end the process. It needs someone at the machine.",
            StopWorkerLogic.LogLine("host-box1-host", One, StopWorkerLogic.LogOutcome(outcome)));
        Assert.EndsWith(": sent, waiting for the host.", StopWorkerLogic.LogLine("host-box1-host", One, StopWorkerLogic.LogSent));
        Assert.EndsWith(": not sent (The key said no).", StopWorkerLogic.LogLine("host-box1-host", One, StopWorkerLogic.LogNotSent("The key said no.")));
        Assert.EndsWith(": cancelled at the question, nothing signed.", StopWorkerLogic.LogLine("host-box1-host", One, StopWorkerLogic.LogCancelled));
    }
}

/// <summary>Stopping one worker from the chosen host's details, in the real window.</summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class StopWorkerWindowTests(StaWindowAdminFixture sta)
{
    private const string WholeRoute = "POST /api/mobile/admin/hosts/status";
    private const string DeviceRoute = "GET /api/mobile/hosts/status";
    private const string HistoryRoute = "GET /api/mobile/hosts/a-1/status/history";
    private const string CommandRoute = "POST /api/mobile/hosts/commands";
    private const string KeyFile = @"C:\keys\id_ed25519_sk_test";
    private const string TaskOne = "00000000-0000-4000-8000-00000000a001";
    private const string Received = "2026-11-27T04:00:00Z";
    private const string Running = "snapshot-v2-running-tasks.json";
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly string KeyText = Convert.ToBase64String(Key);
    private static readonly string Signature = SshSignatureMaker.File(Key, purpose: HostCommandLogic.Namespace);

    private const string Carried =
        """{"seq":41,"channel":"worker-hosts","agent_name":"human:operator","body":"signed host command; see metadata","kind":"question","created_at":"2026-11-27T04:00:21Z"}""";

    private static string Contract(string file) => File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", file));

    private static string Hosts(string snapshot, string received = Received) =>
        "{\"now\":\"2026-11-27T04:00:20Z\",\"hosts\":[{\"agent_id\":\"a-1\",\"agent\":\"host-box1-host\",\"marked_at\":\"x\",\"received_at\":\"" + received + "\",\"snapshot\":" + snapshot + "}]}";

    private static string Snapshot(string file = Running, string lastCommand = "null") =>
        Contract(file).Replace("\"last_command\": null", "\"last_command\": " + lastCommand);

    private static StaWindowAdminScene Open(bool withGrant = true, bool busTakes = true)
    {
        var scene = new StaWindowAdminScene().WithSettings(settings => settings.SignerKeyFiles[KeyText] = KeyFile).Enroll(withGrant);
        try
        {
            var bus = scene.Bus;
            bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts(Snapshot())));
            bus.On(DeviceRoute, _ => StaWindowAdminBus.Ok(Hosts(Snapshot("snapshot-v2-device.json"))));
            bus.On(HistoryRoute, _ => StaWindowAdminBus.Ok("""{"samples":[]}"""));
            bus.On(CommandRoute, _ => busTakes ? StaWindowAdminBus.Ok(Carried) : StaWindowAdminBus.Fail(503, "busy"));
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

    private static HostWorkerBlock Row(StaWindowAdminScene scene, int index = 0) => TheCard(scene).WorkerBlocks[index];

    /// <summary>Presses a row's Stop and waits until the window has done with it.</summary>
    private static void PressStop(StaWindowAdminScene scene, HostWorkerBlock? block = null)
    {
        var button = new Button { Tag = block ?? Row(scene) };
        scene.Window.StopWorker_Click(button, new RoutedEventArgs());
        StaWindowAdminScene.Until(() => button.IsEnabled, "the stop's outcome");
    }

    private static string Log(StaWindowAdminScene scene) =>
        string.Join("\n", ((IEnumerable<ConnectionEvent>)scene.Window.ConnectionLogList.ItemsSource).Select(entry => entry.Text));

    private static string Answer(StaWindowAdminScene scene, string result, string reason = "")
    {
        var nonce = JsonDocument.Parse(scene.Platform.Signed.Last().Document).RootElement.GetProperty("nonce").GetString();
        return $$"""{"nonce":"{{nonce}}","verb":"stop-worker","result":"{{result}}","reason":"{{reason}}"}""";
    }

    /// <summary>The host reports this, and the page reloads.</summary>
    private static void HostSays(StaWindowAdminScene scene, string snapshot, string received = Received)
    {
        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Ok(Hosts(snapshot, received)));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);
    }

    private static int Posts(StaWindowAdminScene scene) => scene.Bus.RequestsTo(CommandRoute).Count;

    [Fact]
    public void TheQuestionDefaultsToCancelThenTheKeyHelloAndExactlyOnePostNamingThatTask() => sta.Run(() =>
    {
        using var scene = Open();
        Assert.Equal([true, true, false], TheCard(scene).WorkerBlocks.Select(block => block.ShowStop));
        Assert.Equal(StopWorkerLogic.NotSaid, TheCard(scene).StopNote);

        PressStop(scene);

        Assert.Empty(scene.Platform.MessageBoxes);
        Assert.Equal(ReviewNext.Touch, Assert.Single(scene.Platform.Reviews).Next);
        var (message, caption) = Assert.Single(scene.Platform.Confirmations);
        Assert.Equal("Stop a worker", caption);
        Assert.StartsWith("Stop worker w01 on host host-box1-host?\n\nHost (bus identity): host-box1-host\nComputer, as the host names itself: box1\nWorker: w01\nTask: 00000000-0000-4000-8000-00000000a001\nRunning for: ", message);
        Assert.Contains("Its folder, and any unfinished work in it, is kept.", message);

        var signed = Assert.Single(scene.Platform.Signed);
        Assert.Equal("strugglebus-host-command", signed.Purpose);
        var document = JsonDocument.Parse(signed.Document).RootElement;
        Assert.Equal(("host-box1-host", "stop-worker", TaskOne, "w01", 1795749480L),
            (document.GetProperty("host").GetString(), document.GetProperty("verb").GetString(), document.GetProperty("task_id").GetString(), document.GetProperty("worker").GetString(), document.GetProperty("launched_at").GetInt64()));
        Assert.EndsWith(",\"task_id\":\"00000000-0000-4000-8000-00000000a001\",\"worker\":\"w01\",\"launched_at\":1795749480}", Encoding.UTF8.GetString(signed.Document));
        Assert.Equal(["Send the command to stop w01 on host-box1-host"], scene.Platform.HelloPrompts);

        var sent = JsonDocument.Parse(Assert.Single(scene.Bus.RequestsTo(CommandRoute)).Body).RootElement;
        Assert.Equal("worker-hosts", sent.GetProperty("channel").GetString());
        Assert.Equal(Convert.ToBase64String(signed.Document), sent.GetProperty("document").GetString());

        // The row waits and cannot be pressed; the other row can.
        Assert.Equal((false, StopWorkerLogic.Waiting), (Row(scene).CanStop, Row(scene).StopState));
        Assert.True(Row(scene, 1).CanStop);
        Assert.Contains("Stop of worker w01, task 00000000-0000-4000-8000-00000000a001, on host-box1-host: sent, waiting for the host.", Log(scene));
        Assert.DoesNotContain(Signature, Log(scene));
        Assert.Equal(string.Empty, scene.Notice);

        // A second press while it waits sends nothing more.
        PressStop(scene);
        Assert.Single(scene.Platform.Confirmations);
        Assert.Equal(1, Posts(scene));
    });

    [Fact]
    public void WhatTheQuestionShowsAndTheKeySignsIsCapturedWhenTheQuestionOpens() => sta.Run(() =>
    {
        using var scene = Open();
        const string Other = "11111111-1111-4111-8111-111111111111";
        // Behind the open question the host reports again: w01 now runs another task, started later.
        scene.Platform.WhileAsking = () =>
        {
            HostSays(scene, Snapshot().Replace(TaskOne, Other).Replace("1795749480", "1795750000"), "2026-11-27T04:01:00Z");
            Assert.Equal(Other, Row(scene).TaskId);
        };

        PressStop(scene);

        Assert.Contains("Task: 00000000-0000-4000-8000-00000000a001", Assert.Single(scene.Platform.Confirmations).Message);
        var document = JsonDocument.Parse(Assert.Single(scene.Platform.Signed).Document).RootElement;
        Assert.Equal((TaskOne, "w01", 1795749480L, "host-box1-host"),
            (document.GetProperty("task_id").GetString(), document.GetProperty("worker").GetString(), document.GetProperty("launched_at").GetInt64(), document.GetProperty("host").GetString()));
        Assert.Equal(1, Posts(scene));
    });

    [Fact]
    public void TheHostsDoneIsSaidOnceWithTheFolderKept() => sta.Run(() =>
    {
        using var scene = Open();
        PressStop(scene);

        HostSays(scene, Snapshot(lastCommand: Answer(scene, "done")));

        Assert.Equal("Stopped w01 on host-box1-host. Its folder was kept.", scene.Notice);
        Assert.Equal(NoticeSeverity.Success, scene.Window.NoticeSeverityShown);
        Assert.Contains(": stopped: Stopped w01 on host-box1-host. Its folder was kept.", Log(scene));
        Assert.True(Row(scene).CanStop);
        Assert.False(Row(scene).HasStopState);

        scene.Window.NoticeDismiss_Click(scene.Window, new RoutedEventArgs());
        HostSays(scene, Snapshot(lastCommand: Answer(scene, "done")));
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void AFailedKillIsAnErrorARefusalAWarningAndNeitherIsSentAgain() => sta.Run(() =>
    {
        using var scene = Open();
        PressStop(scene);
        var killFailed = Snapshot(lastCommand: Answer(scene, "refused", "kill-failed"));
        HostSays(scene, killFailed);
        Assert.Equal(StopWorkerLogic.KillFailed, scene.Notice);
        Assert.Equal(NoticeSeverity.Error, scene.Window.NoticeSeverityShown);

        HostSays(scene, killFailed, "2026-11-27T04:02:00Z");
        HostSays(scene, killFailed, "2026-11-27T04:03:00Z");
        Assert.Equal(1, Posts(scene));
        Assert.Single(scene.Platform.Signed);

        PressStop(scene, Row(scene, 1));
        HostSays(scene, Snapshot(lastCommand: Answer(scene, "refused", "mismatch")));
        Assert.Equal(StopWorkerLogic.Mismatch, scene.Notice);
        Assert.Equal(NoticeSeverity.Info, scene.Window.NoticeSeverityShown);
        Assert.Equal(2, Posts(scene));
    });

    [Fact]
    public void NoAnswerIsSaidAndTheRowIsHeldUntilALaterStatusShowsTheTaskStillRunningAndNothingIsSentAgain() => sta.Run(() =>
    {
        using var scene = Open();
        PressStop(scene);

        scene.Window.StopClock = () => DateTimeOffset.UtcNow.AddMinutes(10);
        HostSays(scene, Snapshot());
        Assert.Equal(StopWorkerLogic.NoAnswer, scene.Notice);
        Assert.Equal((false, StopWorkerLogic.Unheard), (Row(scene).CanStop, Row(scene).StopState));
        Assert.Contains(": no-answer: The host has not answered.", Log(scene));

        // A press does nothing, and the same status again changes nothing.
        PressStop(scene);
        HostSays(scene, Snapshot());
        Assert.False(Row(scene).CanStop);

        // A later status without the task does not bring it back.
        HostSays(scene, Snapshot("snapshot-v2.json"), "2026-11-27T04:02:00Z");
        Assert.DoesNotContain(TheCard(scene).WorkerBlocks, block => block.TaskId == TaskOne);

        // A later status with the same task still running does.
        HostSays(scene, Snapshot(), "2026-11-27T04:03:00Z");
        Assert.Equal((true, ""), (Row(scene).CanStop, Row(scene).StopState));
        Assert.Contains(": the host reports it still running, so Stop is offered again; nothing was sent.", Log(scene));

        Assert.Single(scene.Platform.Confirmations);
        Assert.Single(scene.Platform.Signed);
        Assert.Equal(1, Posts(scene));
    });

    [Fact]
    public void LosingAndRegainingTheBusSendsNothingAgain() => sta.Run(() =>
    {
        using var scene = Open();
        PressStop(scene);

        scene.Bus.On(WholeRoute, _ => StaWindowAdminBus.Fail(503, "unavailable"));
        StaWindowAdminScene.ClickAndWait(scene.Window.HostsReload);
        HostSays(scene, Snapshot(), "2026-11-27T04:02:00Z");

        Assert.Equal(1, Posts(scene));
        Assert.Single(scene.Platform.Signed);
        Assert.Equal(StopWorkerLogic.Waiting, Row(scene).StopState);
    });

    [Fact]
    public void CancelAtTheQuestionSignsAndSendsNothingAndIsLogged() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Platform.ConfirmAnswer = false;

        PressStop(scene);

        Assert.Single(scene.Platform.Confirmations);
        SignReviewAssert.CancelSignedNothing(scene, StopWorkerLogic.Caption);
        Assert.Empty(scene.Platform.Signed);
        Assert.Equal(0, Posts(scene));
        Assert.Contains(": cancelled at the question, nothing signed.", Log(scene));
        Assert.True(Row(scene).CanStop);
    });

    [Fact]
    public void ANoAtWindowsHelloSendsNothingAndTheRowCanBePressedAgain() => sta.Run(() =>
    {
        using var scene = Open();
        scene.Platform.HelloAnswer = false;

        PressStop(scene);

        Assert.Single(scene.Platform.Signed);
        Assert.Equal(0, Posts(scene));
        Assert.Contains(": not sent (", Log(scene));
        Assert.NotEqual(string.Empty, scene.Notice);
        Assert.Equal((true, ""), (Row(scene).CanStop, Row(scene).StopState));
    });

    [Fact]
    public void AStopTheBusDidNotTakeIsDroppedAndANewPressSignsANewCommand() => sta.Run(() =>
    {
        using var scene = Open(busTakes: false);

        PressStop(scene);
        Assert.StartsWith("The bus did not take the stop of w01 on host-box1-host. Pressing Stop again signs a new command.", scene.Notice);
        Assert.Equal((true, ""), (Row(scene).CanStop, Row(scene).StopState));
        Assert.Contains(": not sent (The bus did not take the stop", Log(scene));

        scene.Bus.On(CommandRoute, _ => StaWindowAdminBus.Ok(Carried));
        PressStop(scene);

        Assert.Equal(2, scene.Platform.Confirmations.Count);
        Assert.Equal(2, scene.Platform.Signed.Count);
        var posts = scene.Bus.RequestsTo(CommandRoute).Select(request => JsonDocument.Parse(request.Body).RootElement).ToList();
        Assert.Equal(2, posts.Count);
        Assert.NotEqual(posts[0].GetProperty("request_id").GetString(), posts[1].GetProperty("request_id").GetString());
        var nonces = scene.Platform.Signed.Select(one => JsonDocument.Parse(one.Document).RootElement.GetProperty("nonce").GetString()).ToList();
        Assert.NotEqual(nonces[0], nonces[1]);
        Assert.Equal(StopWorkerLogic.Waiting, Row(scene).StopState);
    });

    [Fact]
    public void WithoutOperatorAccessThereIsNoStopAndAPressIsRefused() => sta.Run(() =>
    {
        using var scene = Open(withGrant: false);
        Assert.All(TheCard(scene).WorkerBlocks, block => Assert.False(block.ShowStop));
        Assert.False(TheCard(scene).HasStopNote);

        PressStop(scene, new HostWorkerBlock("w01", "", "") { AgentId = "a-1", Target = new StopTarget(TaskOne, "w01", 1795749480) });

        Assert.Equal(HostCommandLogic.NeedsOperator, scene.Notice);
        Assert.Empty(scene.Platform.Signed);
    });

    [Fact]
    public void ARowWithoutItsTaskOrForAHostNoLongerListedIsRefusedBeforeTheQuestion() => sta.Run(() =>
    {
        using var scene = Open();

        PressStop(scene, Row(scene, 2));
        Assert.Equal(StopWorkerLogic.NoTarget, scene.Notice);

        PressStop(scene, Row(scene) with { AgentId = "a-gone" });
        Assert.Equal(StopWorkerLogic.HostGone, scene.Notice);

        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.Signed);
    });

    [Fact]
    public void CopyPutsTheWholeTaskIdOnTheClipboard() => sta.Run(() =>
    {
        using var scene = Open();

        scene.Window.WorkerTaskCopy_Click(new Button { Tag = Row(scene) }, new RoutedEventArgs());
        scene.Window.WorkerTaskCopy_Click(new Button { Tag = Row(scene, 2) }, new RoutedEventArgs());

        Assert.Equal([TaskOne], scene.Platform.Clipboard);
    });

    /// <summary>The buttons each worker row shows, in the order they are drawn, keyed by the worker.</summary>
    private static Dictionary<string, List<Button>> RowButtons(StaWindowAdminScene scene)
    {
        var detail = scene.Window.HostDetail;
        // Layout needs a window on screen; the scene's own is never shown.
        scene.Window.Show();
        scene.Window.UpdateLayout();
        var pending = new Stack<DependencyObject>([detail]);
        var all = new List<Button>();
        while (pending.Count > 0)
        {
            var node = pending.Pop();
            if (node is Button { Tag: HostWorkerBlock, IsVisible: true } button) all.Add(button);
            for (var index = VisualTreeHelper.GetChildrenCount(node) - 1; index >= 0; index--) pending.Push(VisualTreeHelper.GetChild(node, index));
        }
        return all.GroupBy(button => ((HostWorkerBlock)button.Tag).Name).ToDictionary(group => group.Key, group => group.ToList());
    }

    private static Point At(FrameworkElement element, StaWindowAdminScene scene) => element.TranslatePoint(new Point(0, 0), scene.Window.HostDetail);

    [Fact]
    public void EachTaskLineEndsWithCopyThenStopAsTwoNamedIconButtonsOfOneSizeLinedUp() => sta.Run(() =>
    {
        using var scene = Open();
        var rows = RowButtons(scene);

        // The row without a task shows neither.
        Assert.Equal(["Worker_7", "w01"], rows.Keys.Order(StringComparer.Ordinal));
        foreach (var (name, buttons) in rows)
        {
            Assert.Equal(2, buttons.Count);
            var (copy, stop) = (buttons[0], buttons[1]);
            Assert.Equal(("\uE8C8", "Copy the task id", "Copy the task id"), (copy.Content, copy.ToolTip, AutomationProperties.GetName(copy)));
            Assert.Equal(("\uE71A", "Stop this worker (its folder is kept)", "Stop this worker (its folder is kept)"), (stop.Content, stop.ToolTip, AutomationProperties.GetName(stop)));
            Assert.All(buttons, button => Assert.Equal(("Segoe Fluent Icons, Segoe MDL2 Assets", 14.0, 28.0, 28.0), (button.FontFamily.Source, button.FontSize, button.ActualWidth, button.ActualHeight)));
            Assert.True(stop.IsEnabled, name);
            Assert.Equal(scene.Window.FindResource("Bad"), stop.Foreground);

            // Side by side on the right of the task line, Copy first, with the same top.
            var (copyAt, stopAt) = (At(copy, scene), At(stop, scene));
            Assert.Equal(copyAt.Y, stopAt.Y, 1);
            Assert.Equal(copyAt.X + copy.ActualWidth + 4, stopAt.X, 1);
            var line = (FrameworkElement)VisualTreeHelper.GetParent(VisualTreeHelper.GetParent(stop));
            Assert.IsType<DockPanel>(line);
            Assert.Equal(At(line, scene).X + line.ActualWidth, stopAt.X + stop.ActualWidth, 1);
            var task = LogicalTreeHelper.GetChildren(line).OfType<TextBlock>().Single();
            Assert.Equal(At(task, scene).Y + task.ActualHeight / 2, stopAt.Y + stop.ActualHeight / 2, 1);
        }
    });

    [Fact]
    public void TheStopIconOpensTheSameQuestionAndCannotBePressedWhileItsStopWaits() => sta.Run(() =>
    {
        using var scene = Open();
        var stop = RowButtons(scene)["w01"][1];

        stop.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent, stop));
        StaWindowAdminScene.Until(() => Posts(scene) == 1 && Row(scene).StopState == StopWorkerLogic.Waiting, "the stop sent");

        var (message, caption) = Assert.Single(scene.Platform.Confirmations);
        Assert.Equal("Stop a worker", caption);
        Assert.StartsWith("Stop worker w01 on host host-box1-host?", message);
        var rows = RowButtons(scene);
        Assert.False(rows["w01"][1].IsEnabled);
        Assert.True(rows["w01"][0].IsEnabled);
        Assert.True(rows["Worker_7"][1].IsEnabled);
    });

    [Fact]
    public void AfterTheWaitTheHostsAreLookedAtAgainAndNothingIsSent() => sta.Run(() =>
    {
        using var scene = Open();
        PressStop(scene);
        var wait = scene.Platform.Delays.FindIndex(delay => delay > TimeSpan.FromMinutes(5));
        Assert.True(wait >= 0);
        var before = scene.Bus.RequestsTo(WholeRoute).Count;

        scene.Platform.EndDelay(wait);

        StaWindowAdminScene.Until(() => scene.Bus.RequestsTo(WholeRoute).Count > before, "the look again");
        Assert.Equal(StopWorkerLogic.Waiting, Row(scene).StopState);
        Assert.Equal(1, Posts(scene));
    });
}
