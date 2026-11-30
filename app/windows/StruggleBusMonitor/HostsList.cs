using System.Globalization;

namespace StruggleBusMonitor;

/// <summary>
/// A column of the Hosts list that its heading sorts by. <see cref="None"/> is the page's own order.
/// <see cref="Identity"/> is the host's bus identity; <see cref="Name"/> is its computer name.
/// </summary>
public enum HostColumn { None, Identity, Name, State, Workers, Cpu, Memory, Version }

/// <summary>How the Hosts list is sorted: by a column, either way, or the page's own order.</summary>
public sealed record HostSort(HostColumn Column, bool Descending)
{
    /// <summary>Hosts that need a look first, then by bus identity.</summary>
    public static readonly HostSort Default = new(HostColumn.None, false);
}

/// <summary>
/// One worker in the chosen host's details. <see cref="Task"/> is what it is working on; the host
/// does not report that yet (backlog B-87), so it is always empty and the line is not shown.
/// </summary>
public sealed record HostWorkerBlock(string Name, string Running, string Engine, string Task = "")
{
    public bool HasTask => Task.Length > 0;
}

/// <summary>One fact about a host in its details, with what it is: "Runs as", "sbworker".</summary>
public sealed record HostFact(string Label, string Value);

/// <summary>What one line of the Hosts list shows. Worked out from the card; nothing here is the window's.</summary>
public sealed partial class HostCard
{
    /// <summary>Whether the host has reported at all. A host that has not has no figures.</summary>
    public bool HasReport { get; init; }
    public int Busy { get; init; }
    public int Max { get; init; }
    public double? CpuPct { get; init; }
    public double? RamFreeGb { get; init; }
    public string Version { get; init; } = string.Empty;

    /// <summary>The workers running now, one block each.</summary>
    public IReadOnlyList<HostWorkerBlock> WorkerBlocks { get; init; } = [];
    public bool HasWorkerBlocks => WorkerBlocks.Count > 0;

    /// <summary>The facts the old card's small grey line held, each with what it is.</summary>
    public IReadOnlyList<HostFact> Facts { get; init; } = [];

    /// <summary>Its figures are current: it has reported and has not stopped.</summary>
    public bool IsCurrent => HasReport && Tone != "Off";
    public bool NeedsLook => HostsListLogic.NeedsLook(this);
    public string BusyText => IsCurrent ? $"{Busy} / {Max}" : HostsListLogic.NotKnown;
    public double BusyBarWidth => HostsListLogic.BarWidth(IsCurrent, Busy, Max);
    public string CpuText => HostsListLogic.Figure(IsCurrent ? CpuPct : null, "0", "%");
    public string MemoryText => HostsListLogic.Figure(IsCurrent ? RamFreeGb : null, "0.0", " GB");
    public string VersionText => Version.Length > 0 ? Version : HostsListLogic.NotKnown;

    /// <summary>The computer's own name as the host reported it; empty until it has reported one.</summary>
    public string Computer { get; init; } = string.Empty;

    /// <summary>The bus identity column: the host's agent name on the bus.</summary>
    public string IdentityText => Agent;

    /// <summary>The computer column: empty when it is missing or the same as the bus identity, so a name is shown once.</summary>
    public string ComputerText => HostsListLogic.ComputerText(Agent, Computer);

    /// <summary>The details' heading: the bus identity, or the computer name when the bus sent no identity.</summary>
    public string DetailHeading => Agent.Length > 0 ? Agent : Computer;

    /// <summary>Under the heading: the computer name, labelled. Empty when the heading already says all there is.</summary>
    public string ComputerLine => HostsListLogic.ComputerLine(Agent, Computer);
    public bool HasComputerLine => ComputerLine.Length > 0;

    /// <summary>What a screen reader says for the line: the bus identity, the computer name, then the state.</summary>
    public string AutomationName => HostsListLogic.AutomationName(this);
}

/// <summary>Pure decisions for the Hosts list and the chosen host's details, kept apart from the window so they can be tested.</summary>
internal static class HostsListLogic
{
    /// <summary>Shown where a host has no current figure.</summary>
    public const string NotKnown = "n/a";

    /// <summary>The page is this wide or wider before the details sit beside the list; narrower, they go under it.</summary>
    public const double SideBySideFrom = 1100;
    public const double DetailWidth = 340;
    public const double BarLength = 56;

    /// <summary>States a person chose or that pass by themselves; a host in one of them does not need a look for that.</summary>
    private static readonly HashSet<string> Chosen = new(StringComparer.Ordinal) { "paused", "draining", "updating" };

    /// <summary>
    /// Not reporting, not reported yet, not in the fleet, signed out, in error, or with a problem or
    /// warning. A host paused, draining or updating is doing what it was told.
    /// </summary>
    public static bool NeedsLook(HostCard card) =>
        card.HasAlerts || card.Tone == "Off" || (card.Tone == "Warn" && !Chosen.Contains(card.State));

    public static bool Stacked(double pageWidth) => pageWidth < SideBySideFrom;

    /// <summary>
    /// The list's width for a page this wide: the page's margins and widest width, less the details
    /// beside it when they sit there.
    /// </summary>
    public static double ListWidth(double pageWidth) =>
        Math.Min(pageWidth - PageMargins, PageMostWidth) - (Stacked(pageWidth) ? 0 : DetailWidth + DetailGap);

    private const double PageMargins = 56;
    private const double PageMostWidth = 1500;
    private const double DetailGap = 14;

    /// <summary>
    /// The list is this wide or wider before the version column is shown: the bus identity (150 at
    /// least) and computer (100 at least), state, workers, processor and memory (380), version (104),
    /// and the line's margins and border (about 40). Narrower, the version gives way first; it is
    /// still in the chosen host's details.
    /// </summary>
    public const double VersionFrom = 774;
    public const double VersionWidth = 104;

    public static bool ShowsVersion(double pageWidth) => ListWidth(pageWidth) >= VersionFrom;

    // ---- The two names a host goes by ----

    /// <summary>The computer name, unless it is missing or the same as the bus identity: then the cell is left empty.</summary>
    public static string ComputerText(string identity, string computer) =>
        string.Equals(identity, computer, StringComparison.OrdinalIgnoreCase) ? string.Empty : computer;

    /// <summary>"Computer: u64-5213" under a heading that shows the bus identity. Empty when there is nothing else to say.</summary>
    public static string ComputerLine(string identity, string computer) =>
        identity.Length > 0 && ComputerText(identity, computer).Length > 0 ? $"Computer: {computer}" : string.Empty;

    /// <summary>The bus identity, then the computer name, then the state; a name that is missing or the same is said once.</summary>
    public static string AutomationName(HostCard card) =>
        string.Join(", ", new[] { card.IdentityText, card.ComputerText, card.StateLabel }.Where(part => part.Length > 0));

    /// <summary>The details' first facts: the bus identity and the computer name, each once and only when known.</summary>
    public static IReadOnlyList<HostFact> NameFacts(string identity, string computer) => new HostFact[]
    {
        new("Bus identity", identity),
        new("Computer", ComputerText(identity, computer))
    }.Where(fact => fact.Value.Length > 0).ToList();

    public static double BarWidth(bool current, int busy, int max) =>
        current && max > 0 ? Math.Round(BarLength * Math.Clamp(busy, 0, max) / max, 1) : 0;

    public static string Figure(double? value, string format, string after) =>
        value is { } number ? number.ToString(format, CultureInfo.InvariantCulture) + after : NotKnown;

    // ---- The summary sentence ----

    public static string Counted(IReadOnlyCollection<HostCard> cards)
    {
        var taking = cards.Count(card => card.Tone == "Ok");
        var busy = cards.Count(card => card.IsCurrent && card.Busy > 0);
        var look = cards.Count(NeedsLook);
        return $"{cards.Count} host{Plural(cards.Count)}. {taking} {Is(taking)} taking work, {busy} {Is(busy)} busy. {Look(look)}";
    }

    private static string Plural(int count) => count == 1 ? "" : "s";

    private static string Is(int count) => count == 1 ? "is" : "are";

    private static string Look(int count) => count switch
    {
        0 => "None need a look.",
        1 => "1 needs a look.",
        _ => $"{count} need a look."
    };

    // ---- Finding and sorting ----

    /// <summary>The hosts to list: those matching what was typed, in the order chosen.</summary>
    public static IReadOnlyList<HostCard> Arrange(IEnumerable<HostCard> cards, string find, HostSort sort) =>
        Sorted(cards.Where(card => Matches(card, find.Trim())), sort).ToList();

    /// <summary>What was typed is found anywhere in the host's bus identity, computer name, state or version, in any case.</summary>
    public static bool Matches(HostCard card, string find) =>
        find.Length == 0
        || card.Agent.Contains(find, StringComparison.OrdinalIgnoreCase)
        || card.Name.Contains(find, StringComparison.OrdinalIgnoreCase)
        || card.StateLabel.Contains(find, StringComparison.OrdinalIgnoreCase)
        || card.Version.Contains(find, StringComparison.OrdinalIgnoreCase);

    /// <summary>Whatever the column, hosts alike in it go by bus identity (a host with none last), then computer name.</summary>
    private static IOrderedEnumerable<HostCard> Sorted(IEnumerable<HostCard> cards, HostSort sort) =>
        By(cards, sort)
            .ThenBy(card => card.Agent.Length == 0)
            .ThenBy(card => card.Agent, StringComparer.OrdinalIgnoreCase)
            .ThenBy(card => card.Name, StringComparer.OrdinalIgnoreCase)
            .ThenBy(card => card.AgentId, StringComparer.Ordinal);

    /// <summary>How each column orders the list, either way.</summary>
    private static readonly Dictionary<HostColumn, Func<IEnumerable<HostCard>, bool, IOrderedEnumerable<HostCard>>> Orders = new()
    {
        [HostColumn.Identity] = (cards, descending) => Words(cards, card => card.IdentityText, descending),
        [HostColumn.Name] = (cards, descending) => Words(cards, card => card.ComputerText, descending),
        [HostColumn.State] = (cards, descending) => Words(cards, card => card.StateLabel, descending),
        [HostColumn.Version] = (cards, descending) => Words(cards, card => card.Version, descending),
        [HostColumn.Workers] = (cards, descending) => Figures(cards, card => card.IsCurrent ? card.Busy : null, descending),
        [HostColumn.Cpu] = (cards, descending) => Figures(cards, card => card.IsCurrent ? card.CpuPct : null, descending),
        [HostColumn.Memory] = (cards, descending) => Figures(cards, card => card.IsCurrent ? card.RamFreeGb : null, descending)
    };

    /// <summary>By the column chosen, or with no column the page's own order: hosts that need a look first.</summary>
    private static IOrderedEnumerable<HostCard> By(IEnumerable<HostCard> cards, HostSort sort) =>
        Orders.TryGetValue(sort.Column, out var order) ? order(cards, sort.Descending) : cards.OrderBy(card => card.NeedsLook ? 0 : 1);

    /// <summary>Text either way; an empty value goes last both ways.</summary>
    private static IOrderedEnumerable<HostCard> Words(IEnumerable<HostCard> cards, Func<HostCard, string> key, bool descending)
    {
        var known = cards.OrderBy(card => key(card).Length == 0);
        return descending
            ? known.ThenByDescending(key, StringComparer.OrdinalIgnoreCase)
            : known.ThenBy(key, StringComparer.OrdinalIgnoreCase);
    }

    /// <summary>A figure either way; a host with no current figure goes last both ways.</summary>
    private static IOrderedEnumerable<HostCard> Figures(IEnumerable<HostCard> cards, Func<HostCard, double?> key, bool descending)
    {
        var known = cards.OrderBy(card => key(card) is null);
        return descending ? known.ThenByDescending(key) : known.ThenBy(key);
    }

    /// <summary>A heading clicked again turns the order round; another heading sorts by its column, first way first.</summary>
    public static HostSort NextSort(HostSort current, HostColumn column) =>
        current.Column == column ? current with { Descending = !current.Descending } : new HostSort(column, false);

    private static readonly Dictionary<HostColumn, (string Heading, string Words)> Columns = new()
    {
        [HostColumn.Identity] = ("BUS IDENTITY", "bus identity"),
        [HostColumn.Name] = ("COMPUTER", "computer name"),
        [HostColumn.State] = ("STATE", "state"),
        [HostColumn.Workers] = ("WORKERS BUSY", "workers busy"),
        [HostColumn.Cpu] = ("CPU", "processor use"),
        [HostColumn.Memory] = ("MEMORY FREE", "memory free"),
        [HostColumn.Version] = ("VERSION", "version")
    };

    /// <summary>A column's heading, with an arrow when the list is sorted by it.</summary>
    public static string Heading(HostColumn column, HostSort sort) =>
        Columns[column].Heading + (sort.Column != column ? "" : sort.Descending ? " ▼" : " ▲");

    /// <summary>What a screen reader says for a heading: what it sorts by, and how the list is sorted by it now.</summary>
    public static string HeadingName(HostColumn column, HostSort sort) =>
        $"Sort by {Columns[column].Words}" + (sort.Column != column ? "" : sort.Descending ? ", now sorted highest first" : ", now sorted lowest first");

    /// <summary>Said when hosts are marked but none matches what was typed. Empty otherwise.</summary>
    public static string NoMatch(int marked, int shown, string find) =>
        marked > 0 && shown == 0 ? $"No host matches \"{find.Trim()}\"." : string.Empty;

    // ---- Which host is chosen ----

    /// <summary>
    /// The host the owner chose while it is still listed; otherwise the first that needs a look,
    /// else the first. Null for an empty list.
    /// </summary>
    public static HostCard? Choose(IReadOnlyList<HostCard> shown, string? ownersChoice) =>
        shown.FirstOrDefault(card => card.AgentId == ownersChoice)
        ?? shown.FirstOrDefault(card => card.NeedsLook)
        ?? shown.FirstOrDefault();

    // ---- The chosen host's details ----

    /// <summary>A worker's block: its name, how long it has run, and its engine and model.</summary>
    public static HostWorkerBlock Block(HostWorker worker) => new(
        worker.Slot.Length > 0 ? worker.Slot : "worker",
        "running " + Elapsed(worker.Minutes),
        string.Join(", ", new[] { worker.Engine, worker.Model }.Where(part => part.Length > 0)));

    public static string Elapsed(int minutes) =>
        minutes < 60 ? $"{minutes} min" : $"{minutes / 60} h {minutes % 60} min";

    /// <summary>The facts of the old card's grey line, in its order, each named. Those the host did not report are left out.</summary>
    public static IReadOnlyList<HostFact> Facts(HostSnapshot snapshot) => new HostFact[]
    {
        new("Machine", HostsPageLogic.MachineLine(snapshot.Machine)),
        new("Version", snapshot.Basic.Version),
        new("Engines", string.Join(", ", snapshot.Basic.Engines.Select(GitHubTokenLogic.EngineLabel))),
        new("Default model", snapshot.Model),
        new("PowerShell", snapshot.Pwsh),
        new("Runs as", snapshot.Basic.Account),
        new("Channel", When(snapshot.Channel.Length > 0, "#" + snapshot.Channel)),
        new("Clones kept", When(snapshot.Basic.HeldClones > 0, $"{snapshot.Basic.HeldClones} kept for unsaved work")),
        new("Replies waiting", When(snapshot.Basic.Outbox > 0, $"{snapshot.Basic.Outbox} replies waiting to post")),
        new("Next update", When(snapshot.UpdateVersion.Length > 0, $"{snapshot.UpdateVersion} at {snapshot.UpdateWhen}")),
        new("Claude token", ClaudeTokenLogic.SinceText(snapshot.ClaudeTokenSince)),
        new("GitHub token", GitHubTokenLogic.SinceText(snapshot.GitHubTokenSince, snapshot.GitHubTokenExpires)),
        new("Updates from", When(HostsLogic.ReleaseSourceLabel(snapshot.Basic.ReleaseSource).Length > 0, snapshot.Basic.ReleaseSource))
    }.Where(fact => fact.Value.Length > 0).ToList();

    private static string When(bool condition, string text) => condition ? text : string.Empty;
}
