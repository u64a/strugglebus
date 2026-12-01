using System.IO;
using System.Text.Json;

namespace StruggleBusMonitor.Tests;

/// <summary>The Hosts list: its lines, the summary, finding, sorting, which host is chosen, and the chosen host's details.</summary>
public sealed class HostsListLogicTests
{
    private static readonly DateTimeOffset Now = DateTimeOffset.Parse("2026-11-27T04:01:00Z");

    private static HostSnapshot Snapshot() =>
        HostsParser.Snapshot(JsonDocument.Parse(File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", "snapshot-v2.json"))).RootElement.Clone());

    /// <summary>A host that reported <paramref name="ago"/> before now, changed as <paramref name="change"/> says.</summary>
    private static HostCard Card(string id, string host, Func<HostSnapshot, HostSnapshot>? change = null, TimeSpan? ago = null)
    {
        var snapshot = Snapshot();
        snapshot = snapshot with { Basic = snapshot.Basic with { Host = host, Warnings = [] } };
        return HostsPageLogic.Card(new HostReport(id, $"host-{host}-host", Now - (ago ?? TimeSpan.FromSeconds(20)), (change ?? (s => s))(snapshot)), Now);
    }

    private static HostSnapshot State(HostSnapshot snapshot, string state) => snapshot with { Basic = snapshot.Basic with { State = state } };

    private static HostSnapshot Busy(HostSnapshot snapshot, int busy, double? cpu, double? ram, string version) => snapshot with
    {
        Basic = snapshot.Basic with { Busy = busy, Version = version },
        Machine = snapshot.Machine with { CpuPct = cpu, RamFreeGb = ram }
    };

    private static HostCard Never(string id, string agent) => HostsPageLogic.Card(new HostReport(id, agent, null, null), Now);

    // ---- A line ----

    [Fact]
    public void ALineShowsTheHostsStateWorkersAndFigures()
    {
        var card = Card("a-1", "u64-5213", s => Busy(s, 1, 10.4, 89.46, "2026.11.30.4"));

        Assert.Equal(("u64-5213", "ONLINE", "1 / 12", "10%", "89.5 GB", "2026.11.30.4"), (card.Name, card.StateLabel, card.BusyText, card.CpuText, card.MemoryText, card.VersionText));
        Assert.Equal(4.7, card.BusyBarWidth);
        Assert.Equal(("host-u64-5213-host", "u64-5213"), (card.IdentityText, card.ComputerText));
        Assert.Equal("host-u64-5213-host, u64-5213, ONLINE", card.AutomationName);
        Assert.True(card.IsCurrent);
    }

    // ---- The two names a host goes by ----

    [Fact]
    public void TheDetailsHeadingIsTheBusIdentityWithTheComputerNameLabelledUnderIt()
    {
        var card = Card("a-1", "u64-5213");

        Assert.Equal("host-u64-5213-host", card.DetailHeading);
        Assert.Equal("Computer: u64-5213", card.ComputerLine);
        Assert.True(card.HasComputerLine);
    }

    [Fact]
    public void ANameThatIsMissingOrTheSameIsShownOnceAndTheOtherCellIsLeftEmpty()
    {
        var never = Never("a-1", "host-new-host");
        var same = HostsPageLogic.Card(new HostReport("a-2", "office1", Now, Snapshot() with { Basic = Snapshot().Basic with { Host = "OFFICE1" } }), Now);
        var noIdentity = HostsPageLogic.Card(new HostReport("a-3", "", Now, Snapshot()), Now);

        Assert.Equal(("host-new-host", "", "host-new-host", "", false), (never.IdentityText, never.ComputerText, never.DetailHeading, never.ComputerLine, never.HasComputerLine));
        Assert.Equal("host-new-host, NO REPORT YET", never.AutomationName);
        Assert.Equal(("office1", "", "office1", ""), (same.IdentityText, same.ComputerText, same.DetailHeading, same.ComputerLine));
        Assert.Equal("office1, ONLINE", same.AutomationName);
        Assert.Equal(("", "box1", "box1", ""), (noIdentity.IdentityText, noIdentity.ComputerText, noIdentity.DetailHeading, noIdentity.ComputerLine));
        Assert.Equal("box1, ONLINE", noIdentity.AutomationName);
    }

    [Fact]
    public void TheDetailsFactsBeginWithTheBusIdentityAndComputerEachOnce()
    {
        Assert.Equal([new HostFact("Bus identity", "host-x-host"), new HostFact("Computer", "x")], HostsListLogic.NameFacts("host-x-host", "x"));
        Assert.Equal([new HostFact("Bus identity", "office1")], HostsListLogic.NameFacts("office1", "Office1"));
        Assert.Equal([new HostFact("Computer", "x")], HostsListLogic.NameFacts("", "x"));
        Assert.Empty(HostsListLogic.NameFacts("", ""));
    }

    [Fact]
    public void AHostWithNoCurrentFigureShowsNotKnown()
    {
        var silent = Card("a-1", "devbox", ago: TimeSpan.FromHours(3));
        var never = Never("a-2", "host-new-host");
        var unmeasured = Card("a-3", "box", s => Busy(s, 0, null, null, ""));

        Assert.Equal(("n/a", "n/a", "n/a", 0.0), (silent.BusyText, silent.CpuText, silent.MemoryText, silent.BusyBarWidth));
        Assert.Equal("2026.11.24.2", silent.VersionText);
        Assert.Equal(("n/a", "n/a", "n/a", "n/a"), (never.BusyText, never.CpuText, never.MemoryText, never.VersionText));
        Assert.False(silent.IsCurrent || never.IsCurrent);
        Assert.Equal(("0 / 12", "n/a", "n/a", "n/a"), (unmeasured.BusyText, unmeasured.CpuText, unmeasured.MemoryText, unmeasured.VersionText));
    }

    [Fact]
    public void TheBarIsAsLongAsTheShareOfWorkersBusy()
    {
        Assert.Equal(0, HostsListLogic.BarWidth(true, 3, 0));
        Assert.Equal(0, HostsListLogic.BarWidth(false, 3, 4));
        Assert.Equal(28, HostsListLogic.BarWidth(true, 2, 4));
        Assert.Equal(56, HostsListLogic.BarWidth(true, 9, 4));
    }

    // ---- Needs a look, and the summary ----

    [Theory]
    [InlineData("online", false)]
    [InlineData("paused", false)]
    [InlineData("draining", false)]
    [InlineData("updating", false)]
    [InlineData("needs-fleet", true)]
    [InlineData("needs-sign-in", true)]
    [InlineData("error", true)]
    public void AHostNeedsALookWhenItIsNotDoingWhatItWasTold(string state, bool needsLook) =>
        Assert.Equal(needsLook, Card("a", "h", s => State(s, state)).NeedsLook);

    [Fact]
    public void NotReportingNotReportedYetAProblemOrAWarningNeedALook()
    {
        Assert.True(Card("a", "h", ago: TimeSpan.FromHours(1)).NeedsLook);
        Assert.True(Never("b", "h").NeedsLook);
        Assert.True(Card("c", "h", s => s with { Basic = s.Basic with { Warnings = ["not-dedicated"] } }).NeedsLook);
        Assert.True(Card("d", "h", s => s with { BusState = "down" }).NeedsLook);
        Assert.True(Card("e", "h", s => State(s, "paused") with { Basic = s.Basic with { State = "paused", ProblemText = "Disk full." } }).NeedsLook);
    }

    [Fact]
    public void TheSummarySaysHowManyAreTakingWorkBusyAndNeedALook()
    {
        HostCard[] four =
        [
            Card("a", "desktop", s => State(Busy(s, 0, 1, 6.1, "v"), "needs-fleet")),
            Card("b", "devbox", ago: TimeSpan.FromHours(2)),
            Card("c", "u64", s => Busy(s, 1, 10, 89.5, "v")),
            Card("d", "surface", s => Busy(s, 0, 1, 11.5, "v"))
        ];

        Assert.Equal("4 hosts. 2 are taking work, 1 is busy. 2 need a look.", HostsPageLogic.Summary(four, whole: true));
        Assert.Equal("1 host. 1 is taking work, 0 are busy. None need a look.", HostsPageLogic.Summary([four[3]], whole: true));
        Assert.Equal("1 host. 0 are taking work, 0 are busy. 1 needs a look.", HostsPageLogic.Summary([four[1]], whole: true));
        Assert.Equal("No worker hosts are marked on this bus yet. Mark one on Admin, Hosts.", HostsPageLogic.Summary([], whole: true));
        Assert.EndsWith("None need a look. Save operator access on Admin to also see each host's account, warnings and channel.", HostsPageLogic.Summary([four[3]], whole: false));
    }

    // ---- Finding and sorting ----

    private static HostCard[] Fleet() =>
    [
        Card("a-4", "surface", s => Busy(s, 0, 1, 11.5, "2026.11.30.4")),
        Card("a-1", "desktop-5nevpi5", s => State(Busy(s, 0, 1, 6.1, "2026.11.29.1"), "needs-fleet")),
        Card("a-3", "u64-5213", s => Busy(s, 1, 10, 89.5, "2026.11.30.4")),
        Card("a-2", "devbox", s => Busy(s, 0, null, null, "2026.11.28.2"), ago: TimeSpan.FromHours(2))
    ];

    private static string[] Names(IEnumerable<HostCard> cards) => cards.Select(card => card.Name).ToArray();

    [Fact]
    public void HostsThatNeedALookComeFirstThenByName() =>
        Assert.Equal(["desktop-5nevpi5", "devbox", "surface", "u64-5213"], Names(HostsListLogic.Arrange(Fleet(), "", HostSort.Default)));

    /// <summary>Hosts whose bus identities sort differently from their computer names.</summary>
    private static HostCard[] Named() =>
    [
        HostsPageLogic.Card(new HostReport("a-1", "host-zulu-host", Now, Snapshot() with { Basic = Snapshot().Basic with { Host = "alpha", Warnings = [] } }), Now),
        HostsPageLogic.Card(new HostReport("a-2", "host-mike-host", Now, Snapshot() with { Basic = Snapshot().Basic with { Host = "bravo", Warnings = [] } }), Now),
        HostsPageLogic.Card(new HostReport("a-3", "", Now, Snapshot() with { Basic = Snapshot().Basic with { Host = "aaa", Warnings = [] } }), Now),
        Never("a-4", "host-kilo-host"),
        HostsPageLogic.Card(new HostReport("a-5", "charlie", Now, Snapshot() with { Basic = Snapshot().Basic with { Host = "charlie", Warnings = [] } }), Now)
    ];

    private static string[] Identities(IEnumerable<HostCard> cards) => cards.Select(card => card.AgentId).ToArray();

    [Theory]
    [InlineData(HostColumn.None, false, "a-4,a-5,a-2,a-1,a-3")]
    [InlineData(HostColumn.Identity, false, "a-5,a-4,a-2,a-1,a-3")]
    [InlineData(HostColumn.Identity, true, "a-1,a-2,a-4,a-5,a-3")]
    [InlineData(HostColumn.Name, false, "a-3,a-1,a-2,a-5,a-4")]
    [InlineData(HostColumn.Name, true, "a-2,a-1,a-3,a-5,a-4")]
    public void AfterTheHostsThatNeedALookTheListGoesByBusIdentityAndEachNameColumnSorts(HostColumn column, bool descending, string expected) =>
        Assert.Equal(expected.Split(','), Identities(HostsListLogic.Arrange(Named(), "", new HostSort(column, descending))));

    [Theory]
    [InlineData("ZULU", "a-1")]
    [InlineData("host-", "a-1,a-2,a-4")]
    [InlineData("bravo", "a-2")]
    [InlineData("aaa", "a-3")]
    public void FindMatchesTheBusIdentityAsWellAsTheComputerName(string find, string expected) =>
        Assert.Equal(expected.Split(','), Identities(HostsListLogic.Arrange(Named(), find, new HostSort(HostColumn.Identity, false))).Order().ToArray());

    [Theory]
    [InlineData(HostColumn.Name, false, "desktop-5nevpi5,devbox,surface,u64-5213")]
    [InlineData(HostColumn.Name, true, "u64-5213,surface,devbox,desktop-5nevpi5")]
    [InlineData(HostColumn.State, false, "desktop-5nevpi5,devbox,surface,u64-5213")]
    [InlineData(HostColumn.Workers, true, "u64-5213,desktop-5nevpi5,surface,devbox")]
    [InlineData(HostColumn.Cpu, true, "u64-5213,desktop-5nevpi5,surface,devbox")]
    [InlineData(HostColumn.Cpu, false, "desktop-5nevpi5,surface,u64-5213,devbox")]
    [InlineData(HostColumn.Memory, false, "desktop-5nevpi5,surface,u64-5213,devbox")]
    [InlineData(HostColumn.Version, true, "surface,u64-5213,desktop-5nevpi5,devbox")]
    public void AHeadingSortsTheListAndHostsWithNoFigureGoLast(HostColumn column, bool descending, string expected) =>
        Assert.Equal(expected.Split(','), Names(HostsListLogic.Arrange(Fleet(), "", new HostSort(column, descending))));

    [Fact]
    public void AHostWithNoVersionGoesLastEitherWay()
    {
        HostCard[] cards = [Never("a-9", "host-aaa-host"), .. Fleet()];

        Assert.Equal("host-aaa-host", Names(HostsListLogic.Arrange(cards, "", new HostSort(HostColumn.Version, false)))[^1]);
        Assert.Equal("host-aaa-host", Names(HostsListLogic.Arrange(cards, "", new HostSort(HostColumn.Version, true)))[^1]);
    }

    [Fact]
    public void AHeadingClickedAgainTurnsTheOrderRound()
    {
        var byName = HostsListLogic.NextSort(HostSort.Default, HostColumn.Name);
        Assert.Equal(new HostSort(HostColumn.Name, false), byName);
        Assert.Equal(new HostSort(HostColumn.Name, true), HostsListLogic.NextSort(byName, HostColumn.Name));
        Assert.Equal(new HostSort(HostColumn.Cpu, false), HostsListLogic.NextSort(byName with { Descending = true }, HostColumn.Cpu));
    }

    [Fact]
    public void AHeadingSaysWhichWayTheListIsSortedByIt()
    {
        Assert.Equal("BUS IDENTITY", HostsListLogic.Heading(HostColumn.Identity, HostSort.Default));
        Assert.Equal("COMPUTER ▲", HostsListLogic.Heading(HostColumn.Name, new HostSort(HostColumn.Name, false)));
        Assert.Equal("Sort by bus identity", HostsListLogic.HeadingName(HostColumn.Identity, HostSort.Default));
        Assert.Equal("Sort by computer name", HostsListLogic.HeadingName(HostColumn.Name, HostSort.Default));
        Assert.Equal("CPU ▲", HostsListLogic.Heading(HostColumn.Cpu, new HostSort(HostColumn.Cpu, false)));
        Assert.Equal("MEMORY FREE ▼", HostsListLogic.Heading(HostColumn.Memory, new HostSort(HostColumn.Memory, true)));
        Assert.Equal("Sort by workers busy", HostsListLogic.HeadingName(HostColumn.Workers, HostSort.Default));
        Assert.Equal("Sort by state, now sorted lowest first", HostsListLogic.HeadingName(HostColumn.State, new HostSort(HostColumn.State, false)));
        Assert.Equal("Sort by version, now sorted highest first", HostsListLogic.HeadingName(HostColumn.Version, new HostSort(HostColumn.Version, true)));
    }

    [Theory]
    [InlineData("", "desktop-5nevpi5,devbox,surface,u64-5213")]
    [InlineData("  DEV ", "devbox")]
    [InlineData("not reporting", "devbox")]
    [InlineData("fleet", "desktop-5nevpi5")]
    [InlineData("11.30", "surface,u64-5213")]
    [InlineData("nothing like it", "")]
    public void FindNarrowsTheListByNameStateOrVersion(string find, string expected) =>
        Assert.Equal(expected.Split(',', StringSplitOptions.RemoveEmptyEntries), Names(HostsListLogic.Arrange(Fleet(), find, HostSort.Default)));

    [Fact]
    public void WhenNothingMatchesThePageSaysSo()
    {
        Assert.Equal("No host matches \"zz\".", HostsListLogic.NoMatch(4, 0, " zz "));
        Assert.Equal(string.Empty, HostsListLogic.NoMatch(4, 1, "zz"));
        Assert.Equal(string.Empty, HostsListLogic.NoMatch(0, 0, "zz"));
    }

    // ---- Which host is chosen ----

    [Fact]
    public void TheOwnersChoiceIsKeptWhileItIsListedOtherwiseTheFirstThatNeedsALookOrTheFirst()
    {
        var listed = HostsListLogic.Arrange(Fleet(), "", new HostSort(HostColumn.Name, true));
        var calm = HostsListLogic.Arrange(Fleet(), "11.30", HostSort.Default);

        Assert.Equal("devbox", HostsListLogic.Choose(listed, null)!.Name);
        Assert.Equal("surface", HostsListLogic.Choose(listed, "a-4")!.Name);
        Assert.Equal("devbox", HostsListLogic.Choose(listed, "a-gone")!.Name);
        Assert.Equal("surface", HostsListLogic.Choose(calm, null)!.Name);
        Assert.Null(HostsListLogic.Choose([], "a-4"));
    }

    [Fact]
    public void TheDetailsSitBesideTheListOnlyWhenThePageIsWideEnough()
    {
        Assert.True(HostsListLogic.Stacked(HostsListLogic.SideBySideFrom - 1));
        Assert.False(HostsListLogic.Stacked(HostsListLogic.SideBySideFrom));
    }

    [Fact]
    public void EachColumnIsSizedForItsLongestValueOrHeadingAndAGap()
    {
        // At 0.6 of the font's size a character: values at 12 and states at 11, headings at 11 with " ▼".
        Assert.Equal(16, HostsListLogic.Gap);
        Assert.Equal(132 + 16, HostsListLogic.StateWidth);
        Assert.Equal(56 + 8 + 65 + 16, HostsListLogic.WorkersWidth);
        Assert.Equal(40 + 16, HostsListLogic.CpuWidth);
        Assert.Equal(93 + 16, HostsListLogic.MemoryWidth);
        Assert.Equal(94 + 16, HostsListLogic.VersionWidth);
        Assert.Equal(65, HostsListLogic.Mono("1024.0 GB".Length, 12));
        Assert.Equal(HostsListLogic.Mono("n/a".Length, 12), HostsListLogic.Mono(HostsListLogic.NotKnown.Length, 12));
        Assert.True(HostsListLogic.NotKnown.Length <= HostsListLogic.LongestCpu.Length);
        Assert.True(new HostCard { AgentId = "a", Name = "n", StateLabel = "ONLINE", Tone = "Ok", HasReport = true, Busy = 256, Max = 256, CpuPct = 100, RamFreeGb = 1024 } is
            { BusyText: HostsListLogic.LongestBusy, CpuText: HostsListLogic.LongestCpu, MemoryText: HostsListLogic.LongestMemory });
    }

    [Fact]
    public void NoStateTheAppCanShowIsLongerThanTheStateColumnIsSizedFor()
    {
        var states = new[] { "online", "paused", "draining", "needs-sign-in", "needs-fleet", "updating", "error", "unknown" };
        var labels = states.Select(state => HostsLogic.Badge(true, state).Label)
            .Append(HostsLogic.Badge(false, "online").Label)
            .Append(HostsLogic.Badge(true, null).Label)
            .Append("NO REPORT YET").Append("NOT REPORTING");
        Assert.Equal(HostsListLogic.LongestState, labels.MaxBy(label => label.Length));
    }

    [Fact]
    public void OnANarrowListTheVersionGivesWayFirstThenMemoryThenTheComputer()
    {
        // The list's width before each column that can give way is shown.
        Assert.Equal(575, HostsListLogic.ListFrom(HostColumn.Name));
        Assert.Equal(684, HostsListLogic.ListFrom(HostColumn.Memory));
        Assert.Equal(794, HostsListLogic.ListFrom(HostColumn.Version));

        // Side by side at the narrowest: the list has the page less its margins and the details.
        Assert.Equal(690, HostsListLogic.ListWidth(HostsListLogic.SideBySideFrom));
        Assert.Equal(new HostsListLogic.ColumnsShown(true, true, false), HostsListLogic.Shown(HostsListLogic.SideBySideFrom));
        // Side by side the version comes back from a page of 1204.
        Assert.False(HostsListLogic.ShowsVersion(1203));
        Assert.True(HostsListLogic.ShowsVersion(1204));
        // Just under it the details go underneath and the list has room for everything again.
        Assert.Equal(1043, HostsListLogic.ListWidth(HostsListLogic.SideBySideFrom - 1));
        Assert.Equal(new HostsListLogic.ColumnsShown(true, true, true), HostsListLogic.Shown(HostsListLogic.SideBySideFrom - 1));
        // Under the list, narrower still: the version goes under 850, memory under 740, the computer under 631.
        Assert.Equal(new HostsListLogic.ColumnsShown(true, true, true), HostsListLogic.Shown(850));
        Assert.Equal(new HostsListLogic.ColumnsShown(true, true, false), HostsListLogic.Shown(849));
        Assert.Equal(new HostsListLogic.ColumnsShown(true, true, false), HostsListLogic.Shown(740));
        Assert.Equal(new HostsListLogic.ColumnsShown(true, false, false), HostsListLogic.Shown(739));
        Assert.Equal(new HostsListLogic.ColumnsShown(true, false, false), HostsListLogic.Shown(631));
        Assert.Equal(new HostsListLogic.ColumnsShown(false, false, false), HostsListLogic.Shown(630));
        Assert.True(HostsListLogic.ShowsVersion(1300));
        Assert.Equal(1500 - 354, HostsListLogic.ListWidth(3000));
    }

    // ---- The chosen host's details ----

    [Fact]
    public void EachWorkerIsABlockWithItsNameTimeRunningEngineAndModel()
    {
        var card = Card("a", "box1");

        Assert.Equal(
            [new HostWorkerBlock("w01", "running 42 min", "ghcp, claude-opus-5.5") { AgentId = card.AgentId }, new HostWorkerBlock("w02", "running 7 min", "claude, claude-sonnet-5.5") { AgentId = card.AgentId }],
            card.WorkerBlocks);
        Assert.True(card.HasWorkerBlocks);
        Assert.False(card.WorkerBlocks[0].HasTask);
        Assert.True(new HostWorkerBlock("w", "r", "e", "Reviewing B-86a").HasTask);
        Assert.Equal(new HostWorkerBlock("worker", "running 2 h 5 min", "claude"), HostsListLogic.Block(new HostWorker("", "claude", "", 125), DateTimeOffset.UnixEpoch));
        Assert.Equal("1 h 0 min", HostsListLogic.Elapsed(60));
        Assert.False(Never("b", "h").HasWorkerBlocks);
    }

    [Fact]
    public void TheFactsAreTheOldGreyLineEachNamed()
    {
        var card = Card("a", "box1", s => s with { ClaudeTokenSince = "2026-11-20", Basic = s.Basic with { Outbox = 3 } });

        Assert.Equal(
            [
                new HostFact("Bus identity", "host-box1-host"),
                new HostFact("Computer", "box1"),
                new HostFact("Machine","CPU 37%  ·  21.0 GB memory free  ·  812.6 GB disk free  ·  commit 48%"),
                new HostFact("Version", "2026.11.24.2"),
                new HostFact("Engines", "ghcp, claude signed in"),
                new HostFact("Default model", "claude-opus-5.5"),
                new HostFact("PowerShell", "7.6.10"),
                new HostFact("Runs as", "sbworker"),
                new HostFact("Channel", "#worker-hosts"),
                new HostFact("Clones kept", "1 kept for unsaved work"),
                new HostFact("Replies waiting", "3 replies waiting to post"),
                new HostFact("Next update", "2026.11.28 at 03:00"),
                new HostFact("Claude token", "Claude token given on 20 November 2026"),
                new HostFact("Updates from", "https://github.com/acme/mono#worker-host")
            ],
            card.Facts);
    }

    [Fact]
    public void FactsTheHostDidNotReportAreLeftOut()
    {
        var card = Card("a", "box1", s => s with
        {
            Model = "", Pwsh = "", Channel = "", UpdateVersion = "", ClaudeTokenSince = "",
            Machine = new HostMachine(null, null, null, null),
            Basic = s.Basic with { Version = "", Engines = [], Account = "", HeldClones = 0, Outbox = 0, ReleaseSource = "fleet" }
        });

        Assert.Equal([new HostFact("Bus identity", "host-box1-host"), new HostFact("Computer", "box1")], card.Facts);
        Assert.Equal([new HostFact("Bus identity", "h")], Never("b", "h").Facts);
    }
}
