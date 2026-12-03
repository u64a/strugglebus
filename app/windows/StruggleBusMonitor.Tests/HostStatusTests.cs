using System.Text.Json;
using Xunit;

namespace StruggleBusMonitor.Tests;

public class HostStatusTests
{
    private static readonly DateTimeOffset Now = new(2026, 11, 24, 12, 0, 0, TimeSpan.Zero);

    private const string Full = """
        {"sb_host_status":{"v":1,"host":"office1","agent":"host-office1-host","version":"1.4.0","serial":12,
          "started_at":"2026-11-24T08:00:00Z","interval_s":3600,"state":"online","account":"sbworker","dedicated":true,
          "engines":[{"name":"claude","version":"2.1","signed_in":true,"default":true},{"name":"ghcp","version":"1.0","signed_in":false},{"name":"other"}],
          "workers":{"busy":2,"max":4,"claiming":0},"held_clones":1,"outbox":3,
          "fleet":{"source":"bus","serial":7,"coordinators":["coord-one"],"state":"accepted"},
          "update":null,"last_command":null,"problem":{"code":"disk-low","text":"The disk is nearly full."},
          "warnings":["not-dedicated","isolation-weak","something-new"]}}
        """;

    private static HostStatus? Parse(string json, string author = "host-office1-host") =>
        HostStatusParser.FromMetadata(JsonDocument.Parse(json).RootElement, author);

    private static BusAgent Agent(string name, DateTimeOffset? seen) => new("id-" + name, name, "", "", "seen", seen);

    [Fact]
    public void AFullStatusIsRead()
    {
        var status = Parse(Full)!;

        Assert.Equal(("office1", "host-office1-host", "1.4.0", "online", "sbworker"),
            (status.Host, status.Agent, status.Version, status.State, status.Account));
        Assert.Equal((2, 4, 1, 3, 7L), (status.Busy, status.Max, status.HeldClones, status.Outbox, status.FleetSerial));
        Assert.Equal([new HostEngine("claude", "2.1", true), new HostEngine("ghcp", "1.0", false), new HostEngine("other", "", null)], status.Engines);
        Assert.Equal("The disk is nearly full.", status.ProblemText);
        Assert.Equal(["not-dedicated", "isolation-weak", "something-new"], status.Warnings);
    }

    [Theory]
    [InlineData("""{}""")]
    [InlineData("""{"sb_host_status":"online"}""")]
    [InlineData("""{"sb_host_status":{"v":2,"agent":"host-office1-host"}}""")]
    [InlineData("""{"sb_host_status":{"v":"1","agent":"host-office1-host"}}""")]
    [InlineData("""{"sb_host_status":{"v":1}}""")]
    [InlineData("""{"sb_host_status":{"v":1,"agent":"someone-else-host"}}""")]
    [InlineData("""[1,2,3]""")]
    public void AnythingThatIsNotThisHostsOwnVersionOneStatusIsIgnored(string json) =>
        Assert.Null(Parse(json));

    [Fact]
    public void NoMetadataMeansNoStatus() =>
        Assert.Null(HostStatusParser.FromMetadata(null, "host-office1-host"));

    [Fact]
    public void WrongTypesAndHostileTextFallBackSafely()
    {
        var longText = new string('x', 500);
        var status = Parse("""
            {"sb_host_status":{"v":1,"agent":"host-office1-host","host":42,"version":"1.0\u0007\n<b>","state":"rm -rf",
              "account":"LONG","engines":"claude","workers":{"busy":-5,"max":100000},"held_clones":"many",
              "fleet":"none","problem":"broken","warnings":[7,"  spaced  ",null]}}
            """.Replace("LONG", longText))!;

        Assert.Equal("", status.Host);
        Assert.Equal("1.0<b>", status.Version);
        Assert.Equal("unknown", status.State);
        Assert.Equal(121, status.Account.Length);
        Assert.EndsWith("…", status.Account);
        Assert.Empty(status.Engines);
        Assert.Equal((0, 999, 0), (status.Busy, status.Max, status.HeldClones));
        Assert.Null(status.FleetSerial);
        Assert.Equal("", status.ProblemText);
        Assert.Equal(["spaced"], status.Warnings);
    }

    [Fact]
    public void LongListsAreCut()
    {
        var engines = string.Join(",", Enumerable.Range(0, 20).Select(index => """{"name":"engineN"}""".Replace("N", index.ToString())));
        var status = Parse("""{"sb_host_status":{"v":1,"agent":"host-office1-host","engines":[ENGINES]}}""".Replace("ENGINES", engines))!;

        Assert.Equal(8, status.Engines.Count);
    }

    [Fact]
    public void OnlyAgentsNamedAsHostsAreListed()
    {
        var agents = new[] { Agent("host-b-host", null), Agent("build-agent", null), Agent("-host", null), Agent("host-a-host", null), Agent("host-a-worker1", null) };

        Assert.Equal(["host-a-host", "host-b-host"], HostsLogic.HostAgents(agents).Select(agent => agent.Name));
        Assert.Equal(HostsLogic.MaxHosts, HostsLogic.HostAgents(Enumerable.Range(0, 100).Select(index => Agent($"host-{index:000}-host", null))).Count);
    }

    [Fact]
    public void TheNewestStatusFromThatHostWins()
    {
        var old = Parse(Full)! with { Version = "1.3.0" };
        var newest = Parse(Full)!;
        var other = Parse(Full)! with { Version = "9.9.9" };
        BusMessage Message(long seq, string agent, HostStatus? status) => new(seq, "worker-hosts", agent, "line", "status", Now, null, status);

        var messages = new[] { Message(5, "host-office1-host", newest), Message(3, "host-office1-host", old), Message(9, "host-other-host", other), Message(8, "host-office1-host", null) };

        Assert.Same(newest, HostsLogic.Latest(messages, "host-office1-host"));
        Assert.Null(HostsLogic.Latest(messages, "host-nobody-host"));
    }

    [Theory]
    [InlineData(10, true)]
    [InlineData(90, true)]
    [InlineData(91, false)]
    public void AHostIsAliveWhenTheBusSawItInTheLastNinetySeconds(int secondsAgo, bool alive) =>
        Assert.Equal(alive, HostsLogic.IsAlive(Now.AddSeconds(-secondsAgo), Now));

    [Fact]
    public void AHostNeverSeenIsNotAlive() => Assert.False(HostsLogic.IsAlive(null, Now));

    [Theory]
    [InlineData(true, "online", "ONLINE", "Ok")]
    [InlineData(true, "paused", "PAUSED", "Warn")]
    [InlineData(true, "needs-sign-in", "NEEDS SIGN-IN", "Warn")]
    [InlineData(true, "needs-fleet", "NOT IN THE FLEET YET", "Warn")]
    [InlineData(true, "unknown", "UNKNOWN STATE", "Warn")]
    [InlineData(true, null, "NO STATUS YET", "Warn")]
    [InlineData(false, "online", "NOT RESPONDING", "Off")]
    [InlineData(false, null, "NOT RESPONDING", "Off")]
    public void TheBadgePutsNotRespondingAheadOfWhatTheHostLastSaid(bool alive, string? state, string label, string tone) =>
        Assert.Equal((label, tone), HostsLogic.Badge(alive, state));

    [Fact]
    public void ARespondingHostsRowSaysWhatItIsDoing()
    {
        var row = HostsLogic.Row(Agent("host-office1-host", Now.AddSeconds(-5)), Parse(Full), Now);

        Assert.Equal(("office1", "ONLINE", "Ok"), (row.Name, row.StateLabel, row.Tone));
        Assert.Equal("2 of 4 workers busy  ·  version 1.4.0  ·  claude signed in, ghcp needs sign-in, other  ·  runs as sbworker  ·  1 kept for unsaved work  ·  3 replies waiting to post", row.Meta);
        Assert.True(row.HasAlerts);
        Assert.Equal(
            [
                "Problem: The disk is nearly full.",
                HostsLogic.WarningText("not-dedicated"),
                HostsLogic.WarningText("isolation-weak"),
                "Warning: something-new"
            ],
            row.Alerts.Split(Environment.NewLine));
        Assert.Contains("workers can reach everything that person can", row.Alerts);
    }

    [Fact]
    public void ASilentHostSaysWhenItWasLastSeenAndKeepsItsLastDetails()
    {
        var row = HostsLogic.Row(Agent("host-office1-host", Now.AddMinutes(-20)), Parse(Full), Now);

        Assert.Equal(("NOT RESPONDING", "Off"), (row.StateLabel, row.Tone));
        Assert.StartsWith(FeedLogic.PresenceLabel(Now.AddMinutes(-20), Now) + "  ·  2 of 4 workers busy", row.Meta);
    }

    [Fact]
    public void AHostWithNoStatusYetIsNamedFromItsAgent()
    {
        var row = HostsLogic.Row(Agent("host-lab2-host", Now), null, Now);

        Assert.Equal(("lab2", "NO STATUS YET", "Warn", "", false), (row.Name, row.StateLabel, row.Tone, row.Meta, row.HasAlerts));
    }

    [Fact]
    public void AQuietHealthyHostHasAShortRow()
    {
        var status = Parse("""{"sb_host_status":{"v":1,"agent":"host-office1-host","state":"online","workers":{"busy":0,"max":2}}}""");
        var row = HostsLogic.Row(Agent("host-office1-host", Now), status, Now);

        Assert.Equal(("office1", "0 of 2 workers busy", false), (row.Name, row.Meta, row.HasAlerts));
    }

    [Fact]
    public void TheConfirmationCodeIsEightHexOfAgentIdThenRequestId()
    {
        // The same value the bus's own test pins, so the three sides cannot drift apart.
        Assert.Equal("6be98e36", HostsLogic.ConfirmationCode("3b283d99-7521-4216-aceb-d39e6b5d5402", "11111111-2222-4333-8444-555555555555"));
        Assert.NotEqual(
            HostsLogic.ConfirmationCode("a", "b"),
            HostsLogic.ConfirmationCode("b", "a"));
    }

    [Fact]
    public void AHostThatJoinedWithACodeShowsItsConfirmationCodeAndWhereItCameFrom()
    {
        var agent = new BusAgent("3b283d99-7521-4216-aceb-d39e6b5d5402", "host-office1-host", "", "", "seen", Now);
        ManagedServicePrincipal Principal(string name, string? requestId, string? from) => new("spn-" + name, name, name, "enabled", 0, [], requestId, from);
        var principals = new[]
        {
            Principal("host-lab2", "99999999-2222-4333-8444-555555555555", "10.0.0.9"),
            Principal("host-office1", "11111111-2222-4333-8444-555555555555", "10.0.0.5")
        };

        var principal = HostsLogic.PrincipalFor(agent, principals);
        var row = HostsLogic.Row(agent, null, Now, principal);

        Assert.Equal("host-office1", principal?.Name);
        Assert.True(row.HasJoined);
        Assert.Equal("Confirmation code 6be98e36, redeemed from 10.0.0.5. It must match the code the installer printed on that PC.", row.Joined);
        Assert.Equal("Confirmation code 6be98e36. It must match the code the installer printed on that PC.",
            HostsLogic.JoinedText(agent.Id, "11111111-2222-4333-8444-555555555555", null));
    }

    [Fact]
    public void AHostWithoutAHostCodeHasNoConfirmationCode()
    {
        var agent = new BusAgent("id", "host-office1-host", "", "", "seen", Now);
        var byHand = new ManagedServicePrincipal("spn", "host-office1", "host-office1", "enabled", 0, []);

        Assert.Null(HostsLogic.PrincipalFor(agent, []));
        Assert.Equal("", HostsLogic.JoinedText(agent.Id, null, "10.0.0.5"));
        Assert.Equal("", HostsLogic.JoinedText(agent.Id, "", null));
        Assert.False(HostsLogic.Row(agent, null, Now, byHand).HasJoined);
        Assert.False(HostsLogic.Row(agent, null, Now).HasJoined);
    }

    [Theory]
    [InlineData("", "")]
    [InlineData("fleet", "")]
    [InlineData("https://github.com/u64a/strugglebus#worker-host", "updates from https://github.com/u64a/strugglebus#worker-host")]
    public void AReleaseSourceOtherThanTheFleetIsShown(string source, string label) =>
        Assert.Equal(label, HostsLogic.ReleaseSourceLabel(source));

    [Fact]
    public void TheReleaseSourceIsReadFromTheStatusAndShownOnTheRow()
    {
        var moved = Parse("""{"sb_host_status":{"v":1,"agent":"host-office1-host","state":"online","workers":{"busy":0,"max":2},"release":{"source":"https://github.com/u64a/strugglebus#worker-host","serial":6}}}""")!;
        var unchanged = Parse("""{"sb_host_status":{"v":1,"agent":"host-office1-host","state":"online","workers":{"busy":0,"max":2},"release":{"source":"fleet","serial":5}}}""")!;
        var hostile = Parse("""{"sb_host_status":{"v":1,"agent":"host-office1-host","release":"elsewhere"}}""")!;

        Assert.Equal("https://github.com/u64a/strugglebus#worker-host", moved.ReleaseSource);
        Assert.Equal("0 of 2 workers busy  ·  updates from https://github.com/u64a/strugglebus#worker-host",
            HostsLogic.Row(Agent("host-office1-host", Now), moved, Now).Meta);
        Assert.Equal("0 of 2 workers busy", HostsLogic.Row(Agent("host-office1-host", Now), unchanged, Now).Meta);
        Assert.Equal("", hostile.ReleaseSource);
        Assert.Equal("", Parse(Full)!.ReleaseSource);
    }

    [Theory]
    [InlineData("host-surface-host", "surface")]
    [InlineData("host-lab-pc-2-host", "lab-pc-2")]
    [InlineData("buildbox-host", "buildbox")]
    [InlineData("host--host", "host-")]
    public void AHostWithNoStatusIsNamedLikeTheOthers(string agentName, string shown) =>
        Assert.Equal(shown, HostsLogic.DisplayName(Agent(agentName, null), null));

    [Fact]
    public void TheSummaryCountsSilentHostsAndThoseNeedingAttention()
    {
        HostRow Row(string tone, string alerts = "") => new() { Name = "h", StateLabel = "S", Tone = tone, Alerts = alerts };

        Assert.Equal("No worker hosts yet. A host appears here once it has joined the bus.", HostsLogic.Summary([]));
        Assert.Equal("1 host.", HostsLogic.Summary([Row("Ok")]));
        Assert.Equal("4 hosts, 1 not responding, 2 needing attention.",
            HostsLogic.Summary([Row("Ok"), Row("Off"), Row("Warn"), Row("Ok", "Warning: x")]));
    }
}

/// <summary>The limits a host reports, and how its details word them (B-88c).</summary>
public class HostLimitsTests
{
    private static HostStatus Snapshot(string limits, string problem = "") => HostStatusParser.FromSnapshot(JsonDocument.Parse(
        "{\"agent\":\"host-box1-host\"" + (limits.Length > 0 ? ",\"limits\":" + limits : "")
        + (problem.Length > 0 ? ",\"problem\":{\"code\":\"" + problem + "\",\"text\":\"x\"}" : "") + "}").RootElement.Clone());

    private static HostLimits Limits(int most, double reserve, double floor, double installed, string profile = "", Dictionary<string, string>? chosen = null) =>
        new(most, reserve, floor, null, null, null, installed, profile, chosen ?? []);

    private const string Table16 = """
        {"max_workers":2,"worker_commit_gb":4,"min_free_ram_gb":3,"guard_free_gb":2,"max_commit_pct":80,"guard_commit_pct":85,
         "installed_gb":16,"profile":"12-24gb",
         "chosen":{"max_workers":"table","worker_commit_gb":"table","min_free_ram_gb":"table","guard_free_gb":"table"}}
        """;

    [Fact]
    public void AFullSetIsReadAndWorded()
    {
        var status = Snapshot(Table16);
        var view = HostLimitsLogic.View(status, whole: true);

        Assert.Equal(new HostLimits(2, 4, 3, 2, 80, 85, 16, "12-24gb", status.Limits!.Chosen), status.Limits);
        Assert.Equal(4, status.Limits.Chosen.Count);
        Assert.Equal(("", ""), (view.Warning, view.Note));
        Assert.Equal(
        [
            new HostLimitLine("Workers", "Up to 2 at once", "default for a 12 to 24 GB machine"),
            new HostLimitLine("Memory per worker", "4 GB set aside for each", "default for a 12 to 24 GB machine"),
            new HostLimitLine("Kept free", "3 GB of memory always left free; stops taking work above 80% memory committed", "default for a 12 to 24 GB machine"),
            new HostLimitLine("What that allows here", "This machine has 16 GB: room for 2 workers at these settings", "")
        ], view.Lines);
    }

    [Fact]
    public void AHostThatSendsNoLimitsIsSaidToNeedANewerRelease()
    {
        var status = Snapshot("");

        Assert.Null(status.Limits);
        Assert.Empty(HostLimitsLogic.View(status, whole: true).Lines);
        Assert.Equal("This host doesn't report its limits yet (it needs a newer release).", HostLimitsLogic.View(status, whole: true).Note);
        Assert.Equal(HostLimitsLogic.NeedsOperator, HostLimitsLogic.View(status, whole: false).Note);
        Assert.Null(Snapshot("\"none\"").Limits);
        Assert.Equal(HostLimitsLogic.NotReported, HostLimitsLogic.View(Snapshot("{}"), whole: true).Note);
    }

    [Fact]
    public void MissingAndOutOfBoundsFiguresAreLeftOut()
    {
        var status = Snapshot("""
            {"max_workers":0,"worker_commit_gb":"8","min_free_ram_gb":2000,"max_commit_pct":90,"installed_gb":16,
             "profile":"huge","chosen":{"max_workers":"config","worker_commit_gb":"","other":"table","min_free_ram_gb":7}}
            """);
        var limits = status.Limits!;

        Assert.Equal((null, null, null, null, 90.0, null, 16.0, ""),
            (limits.MaxWorkers, limits.WorkerCommitGb, limits.MinFreeRamGb, limits.GuardFreeGb, limits.MaxCommitPct, limits.GuardCommitPct, limits.InstalledGb, limits.Profile));
        Assert.Equal(new Dictionary<string, string> { ["max_workers"] = "config" }, limits.Chosen);
        Assert.Equal("app", Snapshot("""{"chosen":{"max_workers":"app"}}""").Limits!.Chosen["max_workers"]);
        Assert.Equal([new HostLimitLine("Kept free", "Stops taking work above 90% memory committed", "")], HostLimitsLogic.View(status, whole: true).Lines);
        Assert.Null(Snapshot("""{"max_workers":2.5}""").Limits!.MaxWorkers);
    }

    [Fact]
    public void OnlyTheFreeMemoryFloorStillReads()
    {
        var line = Assert.Single(HostLimitsLogic.Lines(new HostLimits(null, null, 2.5, null, null, null, null, "", new Dictionary<string, string>())));
        Assert.Equal(new HostLimitLine("Kept free", "2.5 GB of memory always left free", ""), line);
    }

    [Theory]
    [InlineData("table", "under-12gb", "default for a machine under 12 GB")]
    [InlineData("table", "12-24gb", "default for a 12 to 24 GB machine")]
    [InlineData("table", "24-60gb", "default for a 24 to 60 GB machine")]
    [InlineData("table", "60-96gb", "default for a 60 to 96 GB machine")]
    [InlineData("table", "96gb-up", "default for a machine of 96 GB or more")]
    [InlineData("table", "", "default for this machine's size")]
    [InlineData("config", "12-24gb", "set on the host")]
    [InlineData("migrated", "12-24gb", "accepted from the App")]
    [InlineData("app", "12-24gb", "set from the App")]
    [InlineData("something-newer", "12-24gb", "set on the host")]
    [InlineData(null, "12-24gb", "")]
    public void EachSourceIsSaidInWords(string? source, string profile, string said)
    {
        var chosen = source is null ? new Dictionary<string, string>() : new Dictionary<string, string> { ["max_workers"] = source };
        Assert.Equal(said, HostLimitsLogic.Source(Limits(2, 4, 3, 16, profile, chosen), "max_workers"));
    }

    /// <summary>
    /// Each machine size with its table defaults (worker-host capacity.TABLE): workers are admitted
    /// while installed less 3 GB at idle, less every reservation, stays at or above the floor.
    /// </summary>
    [Theory]
    [InlineData(8, 1, 3.0, 2.0, 1)]      // under-12gb: (8 - 3 - 2) / 3 = 1
    [InlineData(16, 2, 4.0, 3.0, 2)]     // 12-24gb: (16 - 3 - 3) / 4 = 2.5
    [InlineData(32, 2, 8.0, 6.0, 2)]     // 24-60gb: (32 - 3 - 6) / 8 = 2.9
    [InlineData(64, 6, 8.0, 6.0, 6)]     // 60-96gb: (64 - 3 - 6) / 8 = 6.9
    [InlineData(128, 12, 8.0, 6.0, 12)]  // 96gb-up: (128 - 3 - 6) / 8 = 14.9, never more than 12
    [InlineData(16, 2, 8.0, 6.0, 0)]     // the old settings on a 16 GB machine: no room at all
    [InlineData(17, 4, 4.0, 2.0, 3)]     // exactly 3 fit: 17 - 3 - 2 = 12
    public void RoomIsWorkedOutAsTheHostDoes(double installed, int most, double reserve, double floor, int room) =>
        Assert.Equal(room, HostLimitsLogic.Room(Limits(most, reserve, floor, installed)));

    [Fact]
    public void RoomNeedsEveryFigureAndAZeroReservationAllowsTheMaximum()
    {
        Assert.Null(HostLimitsLogic.Room(Limits(2, 4, 3, 16) with { InstalledGb = null }));
        Assert.Null(HostLimitsLogic.Room(Limits(2, 4, 3, 16) with { MaxWorkers = null }));
        Assert.Equal(2, HostLimitsLogic.Room(Limits(2, 0, 3, 16)));
        Assert.Equal("This machine has 15.8 GB: room for 1 worker at these settings",
            HostLimitsLogic.Lines(Limits(1, 4.5, 3, 15.8)).Single(line => line.Label == "What that allows here").Value);
        Assert.Equal("This machine has 16 GB: room for no workers at these settings",
            HostLimitsLogic.Lines(Limits(2, 8, 6, 16)).Single(line => line.Label == "What that allows here").Value);
    }

    [Fact]
    public void LimitsThatCannotAdmitAWorkerLeadWithTheHostsReason()
    {
        var view = HostLimitsLogic.View(Snapshot("""{"max_workers":2,"worker_commit_gb":8,"min_free_ram_gb":6,"installed_gb":16}""", "limits-cannot-admit"), whole: true);

        Assert.Equal("By estimate, this machine cannot run a worker at its memory settings; they need changing. "
            + "Until the App can change them, they're changed in the host's config.toml.", view.Warning);
        Assert.Equal(4, view.Lines.Count);
        Assert.Equal("", HostLimitsLogic.View(Snapshot(Table16, "memory-high"), whole: true).Warning);
        Assert.Equal(HostLimitsLogic.NotReported, HostLimitsLogic.View(Snapshot("", "limits-cannot-admit"), whole: true).Note);
    }
}
