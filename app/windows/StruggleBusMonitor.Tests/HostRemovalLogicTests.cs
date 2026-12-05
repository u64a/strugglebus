using System.Text.Json;
using System.Text.Json.Nodes;

namespace StruggleBusMonitor.Tests;

/// <summary>The checklist, the event bodies and the record rebuilt from its trail, for "Remove this host…".</summary>
public class HostRemovalLogicTests
{
    private const string Agent1 = "11111111-1111-4111-8111-111111111111";
    private const string Agent2 = "22222222-2222-4222-8222-222222222222";

    private static readonly string[] WayA =
    [
        "out-of-fleet", "drain", "unsaved-work", "host-tidy", "bus-revoked", "openbao-revoked", "old-leaf-refused",
        "ca-revoked", "device-revoked", "siem-removed", "outside-services", "local-removal", "leftovers-check"
    ];

    private static readonly string[] WayB =
        ["out-of-fleet", "bus-revoked", "openbao-revoked", "old-leaf-refused", "ca-revoked", "device-revoked", "siem-removed", "outside-services"];

    private static string Json(JsonNode node) => node.ToJsonString();

    private static ManagedAgent Agent(string id, string name, string state = "enabled") => new(id, name, "", "", state, 2, null, []);

    private static ManagedDevice Device(string id, string label, string status = "enabled", bool thisDevice = false) =>
        new(id, label, status, null, false, thisDevice, []);

    private static HostStatus Status(string state, int busy) => new("office1", "office1-host", "1.0", state, "", [], busy, 4, 0, 0, null, "", []);

    private static ManagedServicePrincipal Principal(string status = "enabled") => new("s1", "office1", "office1", status, 3, []);

    private static RemovalRecord Record(RemovalMode mode = RemovalMode.Normal) =>
        HostRemovalLogic.Started("rec-1", "office1", "office1", mode, [Agent1]);

    // ---- The checklist ----------------------------------------------------------------------

    [Fact]
    public void WayAHasEveryStepInTheDesignsOrderAndWayBOnlyTheCentralOnes()
    {
        Assert.Equal(WayA, HostRemovalLogic.Steps(RemovalMode.Normal).Select(step => step.Code));
        Assert.Equal(WayB, HostRemovalLogic.Steps(RemovalMode.Lost).Select(step => step.Code));
    }

    [Fact]
    public void EveryStepIsToDoUntilRecordedAndTheReportIsImportedOnceAnyOfItsStepsIs()
    {
        var record = Record();
        var states = HostRemovalLogic.Steps(RemovalMode.Normal).ToDictionary(step => step.Code, step => HostRemovalLogic.StateOf(step, record, false));

        Assert.All(WayA, code => Assert.Equal(RemovalState.ToDo, states[code]));
        Assert.False(HostRemovalLogic.ReportImported(HostRemovalLogic.With(record, "host-tidy", "done")));
        Assert.True(HostRemovalLogic.ReportImported(HostRemovalLogic.With(record, "leftovers-check", "failed")));
        Assert.Equal(RemovalState.Waiting, HostRemovalLogic.StateOf(HostRemovalLogic.Step("drain"), record, true));
        Assert.Equal(RemovalState.Skipped, HostRemovalLogic.StateOf(HostRemovalLogic.Step("host-tidy"), HostRemovalLogic.With(record, "host-tidy", "skipped"), false));
        Assert.Equal(RemovalState.Failed, HostRemovalLogic.StateOf(HostRemovalLogic.Step("drain"), HostRemovalLogic.With(record, "drain", "failed"), true));
    }

    // ---- The start --------------------------------------------------------------------------

    [Fact]
    public void TheStartHoldsOnlyWhatTheBusAndTheFleetKnowAndNoAccountWithoutItsSid()
    {
        var body = HostRemovalLogic.StartBody("office1", "office1", [Agent1, Agent2], "office1.example.lan", RemovalMode.Normal);

        Assert.Equal(
            $$"""{"host_name":"office1","spn":"office1","agent_ids":["{{Agent1}}","{{Agent2}}"],"leaf_san":"office1.example.lan","leaf_serials":[],"ca_serials":[],"mode":"normal"}""",
            Json(body));
        Assert.Equal("lost", (string)HostRemovalLogic.StartBody("office1", "office1", [], "office1.example.lan", RemovalMode.Lost)["mode"]!);
        Assert.False(HostRemovalLogic.StartBody("office1", "office1", [], "a.lan", RemovalMode.Normal, account: "sb-office1").ContainsKey("account"));
        var both = HostRemovalLogic.StartBody("office1", "office1", [], "a.lan", RemovalMode.Normal, "sb-office1", "S-1-5-21-1-2-3-1001");
        Assert.Equal(("sb-office1", "S-1-5-21-1-2-3-1001"), ((string)both["account"]!, (string)both["sid"]!));
    }

    [Fact]
    public void AgentIdsAreTheHostsOwnActiveFirstLowerCaseAndAtMostThirtyTwo()
    {
        var agents = new[]
        {
            Agent("33333333-3333-4333-8333-333333333333", "office1-old", "retired"),
            Agent(Agent2.ToUpperInvariant(), "office1-w1"),
            Agent(Agent1, "office1-host"),
            Agent("44444444-4444-4444-8444-444444444444", "office10-host"),
            Agent("not-an-id", "office1-w2")
        };

        Assert.Equal([Agent1, Agent2, "33333333-3333-4333-8333-333333333333"], HostRemovalLogic.HostAgentIds(agents, "office1"));
        Assert.Equal(32, HostRemovalLogic.AgentIds(Enumerable.Range(0, 40).Select(n => $"{n:00000000}-0000-4000-8000-000000000000")).Count);
        Assert.Empty(HostRemovalLogic.HostAgentIds(agents, ""));
    }

    [Fact]
    public void WithThePcHereTheStartNeedsTheAccountAndSidFromThePlanAndALostPcNeither()
    {
        const string sid = "S-1-5-21-1000000001-1000000002-1000000003-1001";
        Assert.Null(HostRemovalLogic.PcProblem(RemovalMode.Normal, "sb-office1", sid));
        Assert.Null(HostRemovalLogic.PcProblem(RemovalMode.Lost, "", ""));
        Assert.Contains("Windows account", HostRemovalLogic.PcProblem(RemovalMode.Normal, "", sid));
        Assert.Contains("Windows account", HostRemovalLogic.PcProblem(RemovalMode.Normal, "sb-office1-is-far-too-long", sid));
        Assert.Contains("SID", HostRemovalLogic.PcProblem(RemovalMode.Normal, "sb-office1", ""));
        Assert.Contains("SID", HostRemovalLogic.PcProblem(RemovalMode.Normal, "sb-office1", "S-1-5-21-x"));
    }

    [Fact]
    public void ARemovalStartsOnlyForARecordableHostWithItsPrincipalAndLeafName()
    {
        Assert.Null(HostRemovalLogic.StartProblem("office1", "office1", "office1.example.lan"));
        Assert.Contains("isn't one the bus records", HostRemovalLogic.StartProblem("Office 1", "office1", "a.lan"));
        Assert.Contains("no service principal", HostRemovalLogic.StartProblem("office1", null, "a.lan"));
        Assert.Contains("leaf certificate name", HostRemovalLogic.StartProblem("office1", "office1", ""));
        Assert.NotNull(HostRemovalLogic.LeafProblem("Office1.example.lan"));
        Assert.Equal("office1", HostRemovalLogic.HostNameOf("office1-host"));
        Assert.Equal("office1", HostRemovalLogic.HostNameOf("office1"));
    }

    [Fact]
    public void WhatHappensIsSaidInPlainWordsForEachWay()
    {
        Assert.StartsWith("The PC is here.", HostRemovalLogic.Effects(RemovalMode.Normal, "office1"));
        Assert.Contains("wiped, never brought back", HostRemovalLogic.Effects(RemovalMode.Lost, "office1"));
        Assert.Equal("Start removing worker host office1 (the PC is lost)", HostRemovalLogic.StartHelloPrompt("office1", RemovalMode.Lost));
    }

    // ---- Step bodies ------------------------------------------------------------------------

    [Fact]
    public void AnOwnersTickIsDoneOnlyWithTheBusPostThatReportedIt()
    {
        Assert.Equal("""{"step":"openbao-revoked","outcome":"done","detail":{"proof":"seq-35640"}}""",
            Json(HostRemovalLogic.TickBody("openbao-revoked", "done", " 35640 ")));
        Assert.Equal(HostRemovalLogic.ProofNeeded, Assert.Throws<InvalidOperationException>(() => HostRemovalLogic.TickBody("siem-removed", "done", "")).Message);
        Assert.Throws<InvalidOperationException>(() => HostRemovalLogic.TickBody("siem-removed", "done", "seq-12"));
        Assert.Throws<InvalidOperationException>(() => HostRemovalLogic.TickBody("siem-removed", "done", "012"));
        Assert.Equal("""{"step":"old-leaf-refused","outcome":"failed"}""", Json(HostRemovalLogic.TickBody("old-leaf-refused", "failed", "")));
        Assert.Equal("""{"step":"siem-removed","outcome":"failed","detail":{"proof":"seq-9"}}""", Json(HostRemovalLogic.TickBody("siem-removed", "failed", "9")));
    }

    [Fact]
    public void TheCaRemovalCarriesItsReportAndIsDoneOnlyWhenAllThreeChecksAreYes()
    {
        var good = new CaReport(" 3 ", "ca-backup-20301201.tar", true, true, true);

        Assert.Equal(
            """{"step":"ca-revoked","outcome":"done","detail":{"serials":3,"backup":"ca-backup-20301201.tar","provisioner_absent":true,"token_mint_refused":true,"health_ok":true,"proof":"seq-77"}}""",
            Json(HostRemovalLogic.CaBody(good, "done", "77")));
        foreach (var one in new[] { good with { ProvisionerAbsent = false }, good with { TokenMintRefused = false }, good with { HealthOk = false } })
        {
            Assert.False(HostRemovalLogic.AllChecks(one));
            Assert.Equal("The CA removal is done only when all three checks are yes.",
                Assert.Throws<InvalidOperationException>(() => HostRemovalLogic.CaBody(one, "done", "77")).Message);
            Assert.Equal("failed", (string)HostRemovalLogic.CaBody(one, "failed", "")["outcome"]!);
        }
        Assert.Equal(HostRemovalLogic.ProofNeeded, HostRemovalLogic.CaProblem(good, "done", ""));
        Assert.Contains("serials", HostRemovalLogic.CaProblem(good with { Serials = "three" }, "failed", ""));
        Assert.Contains("backup", HostRemovalLogic.CaProblem(good with { Backup = "my backup" }, "failed", ""));
        Assert.False(HostRemovalLogic.CaBody(good, "failed", "")["detail"]!.AsObject().ContainsKey("proof"));
    }

    [Fact]
    public void OutsideServicesAreDoneOnlyWhenEveryServiceIsTicked()
    {
        Assert.Equal("""{"step":"outside-services","outcome":"done"}""", Json(HostRemovalLogic.OutsideBody([true, true, true, true])));
        Assert.Throws<InvalidOperationException>(() => HostRemovalLogic.OutsideBody([true, true, false, true]));
        Assert.Throws<InvalidOperationException>(() => HostRemovalLogic.OutsideBody([true]));
        Assert.Equal(4, HostRemovalLogic.OutsideServices.Count);
    }

    [Fact]
    public void EveryOtherStepIsJustItsCodeAndOutcome() =>
        Assert.Equal("""{"step":"bus-revoked","outcome":"done"}""", Json(HostRemovalLogic.StepBody("bus-revoked", "done")));

    // ---- The finish -------------------------------------------------------------------------

    [Fact]
    public void TheReportsCodeIsSentInUpperCaseAndAnythingElseIsRefused()
    {
        Assert.Equal("0A1B2C3D", HostRemovalLogic.ConfirmationOf(" 0a1b2c3d "));
        Assert.Null(HostRemovalLogic.ConfirmationOf("0a1b2c3"));
        Assert.Null(HostRemovalLogic.ConfirmationOf("0a1b2c3g"));
        Assert.Null(HostRemovalLogic.ConfirmationOf(null));
        Assert.Equal("""{"confirmation":"NONE","left":["tools","local-not-removed"]}""",
            Json(HostRemovalLogic.FinishBody("NONE", ["tools", "local-not-removed"])));
    }

    [Fact]
    public void WayAWithoutTheReportAlwaysSaysThePcStillHoldsTheHost()
    {
        Assert.Equal(["tools", "local-not-removed"], HostRemovalLogic.LeftFor(RemovalMode.Normal, false, ["local-not-removed", "tools"]));
        Assert.Equal(["local-not-removed"], HostRemovalLogic.LeftFor(RemovalMode.Normal, false, []));
        Assert.Empty(HostRemovalLogic.LeftFor(RemovalMode.Normal, true, []));
        Assert.Empty(HostRemovalLogic.LeftFor(RemovalMode.Lost, false, []));
        Assert.Empty(HostRemovalLogic.LeftOffered(RemovalMode.Lost));
        Assert.Equal(HostRemovalLogic.LeftChoices, HostRemovalLogic.LeftOffered(RemovalMode.Normal));

        var review = HostRemovalLogic.FinishReview(Record(), "NONE", ["local-not-removed"]);
        Assert.Contains(HostRemovalLogic.StillOnThePc, review);
        Assert.Contains("the confirmation code is NONE", review);
        Assert.Contains("These steps have no outcome yet: Take it out of the fleet;", review);
        Assert.Contains("Left in place: nothing.", HostRemovalLogic.FinishReview(Record(RemovalMode.Lost), "0A1B2C3D", []));
    }

    // ---- The trail --------------------------------------------------------------------------

    private const string FinishedEntry =
        """,{"seq":108,"type":"offboarding-finished","recorded_at":"2030-12-01T11:00:00Z","actor":"chris","fields":{"record":"rec-1","confirmation":"NONE","left":["local-not-removed"]}}""";

    private static JsonElement Trail(bool finished)
    {
        var finishedAt = finished ? "\"2030-12-01T11:00:00Z\"" : "null";
        var last = finished ? FinishedEntry : "";
        return JsonDocument.Parse($$$"""
        {"record":{"record":"rec-1","host_name":"office1","mode":"normal","started_at":"2030-12-01T10:00:00Z","finished_at":{{{finishedAt}}}},
         "trail":[
          {"seq":101,"type":"offboarding-started","recorded_at":"2030-12-01T10:00:00Z","actor":"chris",
           "fields":{"record":"rec-1","host_name":"office1","spn":"office1","agent_ids":["{{{Agent1}}}"],"mode":"normal","by":"chris","via":"app"}},
          {"seq":102,"type":"offboarding-step","recorded_at":"2030-12-01T10:05:00Z","actor":"chris","fields":{"record":"rec-1","step":"out-of-fleet","outcome":"done"}},
          {"seq":103,"type":"offboarding-step","recorded_at":"2030-12-01T10:06:00Z","actor":"chris","fields":{"record":"rec-1","step":"drain","outcome":"failed"}},
          {"seq":104,"type":"offboarding-step","recorded_at":"2030-12-01T10:07:00Z","actor":"chris","fields":{"record":"rec-1","step":"drain","outcome":"done"}},
          {"seq":105,"type":"offboarding-step","recorded_at":"2030-12-01T10:08:00Z","actor":"chris","fields":{"record":"rec-1","step":"openbao-revoked","outcome":"done","detail":{"proof":"seq-90"} } },
          {"seq":106,"type":"offboarding-step","recorded_at":"2030-12-01T10:09:00Z","actor":"chris","fields":{"record":"rec-1","step":"local-removal","outcome":"skipped","detail":"stopped"}},
          {"seq":107,"type":"offboarding-step","recorded_at":"2030-12-01T10:09:01Z","actor":"chris","fields":{"record":"rec-1","step":"local-removal","outcome":"skipped","detail":"task"}}
          {{{last}}}
         ]}
        """).RootElement;
    }

    [Fact]
    public void AnUnfinishedRecordResumesWhereItStoppedFromItsTrail()
    {
        var record = HostRemovalLogic.FromTrail(Trail(finished: false));

        Assert.Equal(("rec-1", "office1", "office1", RemovalMode.Normal), (record.Id, record.HostName, record.Spn, record.Mode));
        Assert.Equal([Agent1], record.AgentIds);
        Assert.False(record.IsFinished);
        Assert.Equal(new Dictionary<string, string> { ["out-of-fleet"] = "done", ["drain"] = "done", ["openbao-revoked"] = "done", ["local-removal"] = "skipped" },
            record.Outcomes);
        Assert.Equal(RemovalState.ToDo, HostRemovalLogic.StateOf(HostRemovalLogic.Step("bus-revoked"), record, false));
        Assert.EndsWith("Not finished.", HostRemovalLogic.ChecklistText(record, new HashSet<string>()));
    }

    [Fact]
    public void LocalRemovalsSubStepsAddUp()
    {
        static string Of(params string[] outcomes)
        {
            var steps = string.Join(",", outcomes.Select((outcome, n) =>
                $$$"""{"seq":{{{n}}},"type":"offboarding-step","fields":{"step":"local-removal","outcome":"{{{outcome}}}","detail":"{{{HostRemovalLogic.LocalRemoval[n]}}}"}}"""));
            return HostRemovalLogic.FromTrail(JsonDocument.Parse($$"""{"trail":[{{steps}}]}""").RootElement).Outcomes["local-removal"];
        }

        Assert.Equal("failed", Of("done", "failed", "skipped"));
        Assert.Equal("done", Of("done", "skipped"));
        Assert.Equal("skipped", Of("skipped", "skipped"));
    }

    [Fact]
    public void AFinishedRecordShowsItsWholeTrailAndSaysThePcStillHoldsTheHost()
    {
        var answer = Trail(finished: true);
        var record = HostRemovalLogic.FromTrail(answer);

        Assert.True(record.IsFinished);
        Assert.Equal(new RemovalFinish("NONE", ["local-not-removed"]).Left, record.Finished!.Left);
        var text = HostRemovalLogic.TrailText(answer).Split('\n');
        Assert.Equal(8, text.Length);
        Assert.Equal("#101  2030-12-01T10:00:00Z  started, normal, by chris", text[0]);
        Assert.Equal("#105  2030-12-01T10:08:00Z  openbao-revoked: done (proof seq-90)", text[4]);
        Assert.Equal("#106  2030-12-01T10:09:00Z  local-removal: skipped (stopped)", text[5]);
        Assert.Equal("#108  2030-12-01T11:00:00Z  finished, code NONE, left: local-not-removed", text[7]);
        var checklist = HostRemovalLogic.ChecklistText(record, new HashSet<string>()).Split('\n');
        Assert.Equal(HostRemovalLogic.StillOnThePc, checklist[1]);
        Assert.Equal("Finished: code NONE, left: local-not-removed.", checklist[^1]);
    }

    [Fact]
    public void AHostsRecordsAreListedAsTheBusSendsThem()
    {
        var records = HostRemovalLogic.Records(JsonDocument.Parse("""
            {"records":[{"record":"rec-2","host_name":"office1","mode":"lost","started_at":"2030-12-02","finished_at":null,"truncated":false},
                        {"record":"rec-1","host_name":"office1","mode":"normal","started_at":"2030-12-01","finished_at":"2030-12-01","truncated":false},
                        {"host_name":"office1"}]}
            """).RootElement);

        Assert.Equal(["rec-2", "rec-1"], records.Select(listed => listed.Id));
        Assert.Equal("Started 2030-12-02, the PC is lost: not finished", records[0].Label);
        Assert.Equal("Started 2030-12-01, the PC is here: finished 2030-12-01", records[1].Label);
        Assert.Empty(HostRemovalLogic.Records(JsonDocument.Parse("{}").RootElement));
    }

    // ---- Drain, retire, revoke --------------------------------------------------------------

    [Fact]
    public void AHostIsDrainedOnlyWhenItSaysDrainingWithNoWorkerBusy()
    {
        var status = Status("draining", 0);
        Assert.True(HostRemovalLogic.Drained(status));
        Assert.False(HostRemovalLogic.Drained(Status("draining", 1)));
        Assert.False(HostRemovalLogic.Drained(Status("online", 0)));
        Assert.False(HostRemovalLogic.Drained(null));
        Assert.Contains("draining with 1 worker busy", HostRemovalLogic.DrainWaiting(Status("draining", 1)));
        Assert.Contains("hasn't reported", HostRemovalLogic.DrainWaiting(null));
    }

    [Fact]
    public void EachRetireAndTheRevokeAreReadBackBeforeTheStepIsDone()
    {
        var agents = new[] { Agent(Agent1, "office1-host"), Agent(Agent2, "office1-w1"), Agent("x", "office10-w1") };
        var toRetire = HostRemovalLogic.ToRetire(agents.Append(Agent("y", "office1-old", "retired")), "office1");
        Assert.Equal(["office1-host", "office1-w1"], toRetire.Select(agent => agent.Name));

        var after = new[] { Agent(Agent1, "office1-host", "retired"), Agent(Agent2, "office1-w1", "retired") };
        Assert.Empty(HostRemovalLogic.NotReadBack(after, [Agent1, Agent2], Principal("revoked"), "office1"));
        Assert.Equal(["agent office1-w1 does not read retired", "the service principal office1 does not read revoked"],
            HostRemovalLogic.NotReadBack([after[0], Agent(Agent2, "office1-w1")], [Agent1, Agent2], Principal(), "office1"));
        Assert.Equal(["agent gone does not read retired", "the service principal office1 does not read revoked"],
            HostRemovalLogic.NotReadBack([], ["gone"], null, "office1"));
        Assert.Contains("Retired, permanently: office1-host, office1-w1.", HostRemovalLogic.BusRevokeReview("office1", toRetire, Principal()));
        Assert.Contains("None of its agents is still active.", HostRemovalLogic.BusRevokeReview("office1", [], Principal()));
    }

    [Fact]
    public void OnlyTheHostsOwnLiveDevicesAreRevokedAndNeverThisPc()
    {
        var devices = new[]
        {
            Device("d1", "office1"), Device("d2", "office1-phone"), Device("d3", "office10"), Device("d4", "office1-old", "revoked"),
            Device("d5", "office1-pc", thisDevice: true)
        };

        Assert.Equal(["d1", "d2"], HostRemovalLogic.HostDevices(devices, "office1").Select(device => device.Id));
        Assert.Contains("  office1-phone", HostRemovalLogic.DeviceReview("office1", HostRemovalLogic.HostDevices(devices, "office1")));
    }

    // ---- The rows ---------------------------------------------------------------------------

    [Fact]
    public void MarkDoneIsOfferedOnlyWithWhatTheBusNeedsForIt()
    {
        var tick = new RemovalRow(HostRemovalLogic.Step("siem-removed"), 10) { State = RemovalState.ToDo };
        Assert.False(tick.CanMarkDone);
        tick.ProofText = "35640";
        Assert.True(tick.CanMarkDone);
        Assert.True(tick.ShowsProofBox);

        var ca = new RemovalRow(HostRemovalLogic.Step("ca-revoked"), 8) { ProofText = "5", ProvisionerAbsent = true, TokenMintRefused = true };
        Assert.False(ca.CanMarkDone);
        ca.HealthOk = true;
        Assert.True(ca.CanMarkDone);

        var outside = new RemovalRow(HostRemovalLogic.Step("outside-services"), 11);
        Assert.Equal(4, outside.Outside.Count);
        foreach (var service in outside.Outside.Take(3)) service.IsChecked = true;
        Assert.False(outside.CanMarkDone);
        outside.Outside[3].IsChecked = true;
        Assert.True(outside.CanMarkDone);
        Assert.False(outside.ShowsProofBox);
    }

    [Fact]
    public void ARowShowsOnlyTheActionThatFitsAndNoneOnceTheRecordIsFinished()
    {
        var fleet = new RemovalRow(HostRemovalLogic.Step("out-of-fleet"), 1);
        Assert.True(fleet.ShowsFleet);
        Assert.False(fleet.ShowsDrain || fleet.ShowsTick || fleet.ShowsOffboard);
        fleet.State = RemovalState.Done;
        Assert.False(fleet.ShowsFleet);
        Assert.Equal(("done", "Ok"), (fleet.StateLabel, fleet.Tone));

        var drain = new RemovalRow(HostRemovalLogic.Step("drain"), 2) { State = RemovalState.Waiting };
        Assert.True(drain.ShowsDrainCheck);
        Assert.Equal("Warn", drain.Tone);

        var tidy = new RemovalRow(HostRemovalLogic.Step("host-tidy"), 4);
        Assert.False(tidy.ShowsOffboard);
        Assert.Equal(HostOffboardLogic.DrainFirst, tidy.Hint);
        tidy.OffboardOffered = true;
        Assert.True(tidy.ShowsOffboard);
        Assert.Equal("", tidy.Hint);
        tidy.State = RemovalState.Waiting;
        Assert.True(tidy.ShowsOffboardCheck && !tidy.ShowsOffboard);
        tidy.State = RemovalState.Skipped;
        Assert.Equal("skipped", tidy.StateLabel);
        var report = new RemovalRow(HostRemovalLogic.Step("local-removal"), 12);
        Assert.Equal(HostRemovalLogic.FromReport, report.Hint);
        report.State = RemovalState.Done;
        Assert.Equal("", report.Hint);

        var bus = new RemovalRow(HostRemovalLogic.Step("bus-revoked"), 5) { State = RemovalState.Failed };
        Assert.True(bus.ShowsBusRevoke);
        bus.ReadOnly = true;
        tidy.State = RemovalState.Waiting;
        tidy.ReadOnly = true;
        Assert.False(bus.ShowsBusRevoke || bus.IsOpen || tidy.ShowsOffboardCheck);
        Assert.True(new RemovalRow(HostRemovalLogic.Step("device-revoked"), 9).ShowsDeviceRevoke);
        Assert.True(new RemovalRow(HostRemovalLogic.Step("ca-revoked"), 8).ShowsCa);
        Assert.Equal(("8. The CA removal", "Who: prox-manager"), (new RemovalRow(HostRemovalLogic.Step("ca-revoked"), 8).Heading, new RemovalRow(HostRemovalLogic.Step("ca-revoked"), 8).Who));
    }

    [Fact]
    public void ALockedTickStaysTicked()
    {
        var changes = 0;
        var tick = new RemovalTick("local-not-removed", "words", () => changes++) { IsLocked = true };

        Assert.True(tick.IsChecked);
        Assert.False(tick.CanChange);
        tick.IsChecked = false;
        Assert.True(tick.IsChecked);
        Assert.Equal(1, changes);
    }

    // ---- host-tidy: the offboard command and the host's event --------------------------------

    private static BusLogEntry Offboarded(string subject, string detail) => new(DateTimeOffset.Parse("2030-12-05T06:00:00Z"), "host", "info", HostOffboardLogic.Event, subject, null, null, null, detail);

    [Fact]
    public void TheOffboardCommandIsOfferedOnlyOnceDrainIsDone()
    {
        Assert.False(HostOffboardLogic.Offered(Record()));
        Assert.False(HostOffboardLogic.Offered(HostRemovalLogic.With(Record(), "drain", "failed")));
        Assert.True(HostOffboardLogic.Offered(HostRemovalLogic.With(Record(), "drain", "done")));
        Assert.Equal("Send the command to offboard office1-host", HostOffboardLogic.HelloPrompt("office1-host"));
    }

    [Fact]
    public void HostTidyIsDoneOnlyWithEveryAgentConfirmedAndAllFourSignOuts()
    {
        // contracts/host-events/batch-host-offboarded.json's two events, as the bus writes them in its event log.
        var log = new BusLog("x", null, [
            Offboarded("host-box1-host", "agents_retired=1 agents_unconfirmed=1 kv_deleted=1 record=rec-2 sign_out_failed=copilot signed_out=3 unchecked_folders=2 unsaved_folders=0 at=2026-12-05T06:10:00Z"),
            Offboarded("host-box1-host", "agents_retired=3 agents_unconfirmed=0 kv_deleted=4 record=rec-1 signed_out=4 unchecked_folders=0 unsaved_folders=1 at=2026-12-05T06:00:00Z"),
            Offboarded("host-box1-host", "record=rec-3 signed_out=many"),
            Offboarded("host-other-host", "agents_retired=0 agents_unconfirmed=0 kv_deleted=0 record=rec-4 signed_out=4 unchecked_folders=0 unsaved_folders=0")
        ]);

        var done = HostOffboardLogic.Find(log, "host-box1-host", "rec-1")!;
        Assert.Equal(new HostOffboarded(1, 0, 3, 0, 4, 4, ""), done);
        Assert.Equal(("done", ""), (HostOffboardLogic.Outcome(done), HostOffboardLogic.Note(done)));

        var failed = HostOffboardLogic.Find(log, "host-box1-host", "rec-2")!;
        Assert.Equal("failed", HostOffboardLogic.Outcome(failed));
        Assert.Equal("1 agent not confirmed retired; Copilot sign-out didn't take (3 of 4 signed out).", HostOffboardLogic.Note(failed));
        Assert.Equal("2 agents not confirmed retired.", HostOffboardLogic.Note(done with { AgentsUnconfirmed = 2 }));
        Assert.Equal("failed", HostOffboardLogic.Outcome(done with { SignedOut = 2, SignOutFailed = "" }));
        Assert.Equal("2 of 4 sign-outs didn't take.", HostOffboardLogic.Note(done with { SignedOut = 2, SignOutFailed = "" }));
        Assert.Equal("the GitHub token wasn't removed (3 of 4 signed out).", HostOffboardLogic.Note(done with { SignedOut = 3, SignOutFailed = "github-token" }));

        Assert.Null(HostOffboardLogic.Find(log, "host-box1-host", "rec-3"));
        Assert.Null(HostOffboardLogic.Find(log, "host-box1-host", "rec-4"));
        Assert.Null(HostOffboardLogic.Find(new BusLog("x", null, []), "host-box1-host", "rec-1"));
    }

    [Fact]
    public void HostTidyComparesWithTheSignOutsTheHostTriedWhenItSaysHowMany()
    {
        // bus PR 310: a host with more engines (Codex, B-111) says how many sign-outs it tried.
        const string Counts = "agents_retired=2 agents_unconfirmed=0 kv_deleted=3 unchecked_folders=0 unsaved_folders=0";
        var log = new BusLog("x", null, [
            Offboarded("host-box1-host", $"{Counts} record=five sign_outs=5 signed_out=5"),
            Offboarded("host-box1-host", $"{Counts} record=four-of-five sign_outs=5 signed_out=4 sign_out_failed=codex"),
            Offboarded("host-box1-host", $"{Counts} record=zero sign_outs=0 signed_out=0"),
            Offboarded("host-box1-host", $"{Counts} record=one sign_outs=1 signed_out=1"),
            Offboarded("host-box1-host", $"{Counts} record=too-many sign_outs=99 signed_out=99"),
            Offboarded("host-box1-host", $"{Counts} record=old signed_out=4")
        ]);

        var five = HostOffboardLogic.Find(log, "host-box1-host", "five")!;
        Assert.Equal(5, five.SignOuts);
        Assert.Equal(("done", ""), (HostOffboardLogic.Outcome(five), HostOffboardLogic.Note(five)));

        var fourOfFive = HostOffboardLogic.Find(log, "host-box1-host", "four-of-five")!;
        Assert.Equal("failed", HostOffboardLogic.Outcome(fourOfFive));
        Assert.Equal("Codex sign-out didn't take (4 of 5 signed out).", HostOffboardLogic.Note(fourOfFive));

        // Fewer than the four every host tries, or more than any host makes, isn't believed: the
        // event can't be read, so a host claiming "1 of 1" is never taken as clean.
        Assert.Null(HostOffboardLogic.Find(log, "host-box1-host", "zero"));
        Assert.Null(HostOffboardLogic.Find(log, "host-box1-host", "one"));
        Assert.Null(HostOffboardLogic.Find(log, "host-box1-host", "too-many"));

        // A host that doesn't say keeps the four it always made.
        var old = HostOffboardLogic.Find(log, "host-box1-host", "old")!;
        Assert.Equal((HostOffboardLogic.DefaultSignOuts, "done"), (old.SignOuts, HostOffboardLogic.Outcome(old)));
    }

    [Fact]
    public void TheHostsAnswerIsShownAndARefusalOffersTheCommandAgain()
    {
        var sent = HostCommandLogic.ComposeOffboard("a-1", "office1-host", "worker-hosts", DateTimeOffset.UtcNow, "7c3e1a9b5d2f4e8a9b0c1d2e3f4a5b6c", "3f2c9a1e-5b7d-4c8e-9a10-2b3c4d5e6f70");
        HostLastCommand Last(string result, string reason = "", string nonce = "7c3e1a9b5d2f4e8a9b0c1d2e3f4a5b6c") => new(nonce, "offboard", result, reason);

        Assert.True(HostOffboardLogic.Refused(sent, Last("refused", "not-drained")));
        Assert.Equal("The host refused the command to offboard: it isn't drained yet: it is still running or holding work. Drain it first and wait until no worker is busy.",
            HostOffboardLogic.CheckNote(sent, Last("refused", "not-drained")));
        Assert.True(HostOffboardLogic.Refused(sent, Last("refused", "offboarding")));
        Assert.False(HostOffboardLogic.Refused(sent, Last("refused", "already-offboarding")));
        Assert.EndsWith(HostOffboardLogic.Waiting, HostOffboardLogic.CheckNote(sent, Last("refused", "already-offboarding")));
        Assert.StartsWith("The host took the offboard command", HostOffboardLogic.CheckNote(sent, Last("done")));
        Assert.False(HostOffboardLogic.Refused(sent, Last("refused", "not-drained", "0000")));
        Assert.Equal(HostOffboardLogic.Waiting, HostOffboardLogic.CheckNote(sent, Last("refused", "not-drained", "0000")));
        Assert.False(HostOffboardLogic.Refused(null, Last("refused", "not-drained")));
        Assert.Equal(HostOffboardLogic.Waiting, HostOffboardLogic.CheckNote(null, null));
    }
}