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
/// One worker in the chosen host's details. <see cref="Task"/> is the task it runs, in short; it is
/// empty for a host that does not say, and then the line is not shown. <see cref="Target"/> is
/// what a Stop names, exactly as the host's status row carried it; null when the row lacks any of
/// it. <see cref="ShowStop"/>, <see cref="CanStop"/> and <see cref="StopState"/> are set by
/// <see cref="StopWorkerLogic.Offer"/>.
/// </summary>
public sealed record HostWorkerBlock(string Name, string Running, string Engine, string Task = "")
{
    public bool HasTask => Task.Length > 0;

    /// <summary>The host's agent id: which host's Stop this is.</summary>
    public string AgentId { get; init; } = string.Empty;

    /// <summary>The full task id, for the tooltip and Copy. Empty when the host does not say.</summary>
    public string TaskId => Target?.TaskId ?? string.Empty;

    public StopTarget? Target { get; init; }

    /// <summary>The Stop button is there: operator access, a channel, and a row that names its task.</summary>
    public bool ShowStop { get; init; }

    /// <summary>The Stop button can be pressed: not while a stop of this task is being signed, sent or answered.</summary>
    public bool CanStop { get; init; }

    /// <summary>What is happening to a stop of this task, in words. Empty when nothing is.</summary>
    public string StopState { get; init; } = string.Empty;
    public bool HasStopState => StopState.Length > 0;

    /// <summary>What a screen reader says for the button: which worker it stops.</summary>
    public string StopName => $"Stop {Name}";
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

    /// <summary>The workers running now, one block each. <see cref="StopWorkerLogic.Offer"/> puts each one's Stop on it.</summary>
    public IReadOnlyList<HostWorkerBlock> WorkerBlocks { get; set; } = [];
    public bool HasWorkerBlocks => WorkerBlocks.Count > 0;

    /// <summary>Said once under the workers when one of them cannot be stopped from here because the host does not say which task it runs.</summary>
    public string StopNote { get; set; } = string.Empty;
    public bool HasStopNote => StopNote.Length > 0;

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

    // ---- The list's columns ----
    //
    // One set of widths, used by the heading row and by every line (MainWindow.Hosts.cs puts them in
    // the list's resources). Each fixed column is as wide as the longest thing it can show, value or
    // heading with its sort arrow, plus a gap of 16 after it. The two names share what is left, 3 to 2.

    /// <summary>Clear space after every column.</summary>
    public const double Gap = 16;

    /// <summary>
    /// The width allowed for one character of the page's monospaced font, as a share of its size.
    /// Cascadia Code is 0.59 of its size and Consolas 0.55; 0.6 leaves room for either.
    /// </summary>
    public const double MonoAdvance = 0.6;

    /// <summary>The width of this many characters of the monospaced font at this size, rounded up.</summary>
    public static double Mono(int characters, double size) => Math.Ceiling(characters * size * MonoAdvance);

    /// <summary>The space between the workers bar and its figure.</summary>
    public const double BarGap = 8;

    /// <summary>The longest state a line can show (HostsLogic.Badge). A longer one a host makes up is cut, with the whole in a tooltip.</summary>
    public const string LongestState = "NOT IN THE FLEET YET";

    /// <summary>The longest figures: "256 / 256" workers, "100%" or "n/a" processor, "1024.0 GB" memory, "2026.11.30.10" version.</summary>
    public const string LongestBusy = "256 / 256";
    public const string LongestCpu = "100%";
    public const string LongestMemory = "1024.0 GB";
    public const string LongestVersion = "2026.11.30.10";

    /// <summary>The sizes the list's text is drawn at.</summary>
    public const double StateSize = 11;
    public const double FigureSize = 12;
    public const double HeadingSize = 11;

    /// <summary>A heading's width with its sort arrow; the arrow is counted as two characters in case it comes from a wider font.</summary>
    public static double HeadingWidth(HostColumn column) => Mono(Columns[column].Heading.Length + 3, HeadingSize);

    private static double Sized(HostColumn column, double value) => Math.Max(value, HeadingWidth(column)) + Gap;

    /// <summary>State: "NOT IN THE FLEET YET" at 11 (132), plus the gap: 148.</summary>
    public static double StateWidth => Sized(HostColumn.State, Mono(LongestState.Length, StateSize));

    /// <summary>Workers busy: the bar (56), its gap (8) and "256 / 256" at 12 (65), plus the gap: 145.</summary>
    public static double WorkersWidth => Sized(HostColumn.Workers, BarLength + BarGap + Mono(LongestBusy.Length, FigureSize));

    /// <summary>Processor: "100%" at 12 (29), but its heading "CPU ▼" (40) is wider, plus the gap: 56.</summary>
    public static double CpuWidth => Sized(HostColumn.Cpu, Mono(LongestCpu.Length, FigureSize));

    /// <summary>Memory free: "1024.0 GB" at 12 (65), but its heading "MEMORY FREE ▼" (93) is wider, plus the gap: 109.</summary>
    public static double MemoryWidth => Sized(HostColumn.Memory, Mono(LongestMemory.Length, FigureSize));

    /// <summary>Version: "2026.11.30.10" at 12 (94), plus the gap: 110.</summary>
    public static double VersionWidth => Sized(HostColumn.Version, Mono(LongestVersion.Length, FigureSize));

    /// <summary>The least the two names share (3 to 2: bus identity 108, computer 72) before a column gives way.</summary>
    public const double NamesLeast = 180;

    /// <summary>
    /// What a line is narrower than the list by: the card's border (2), the line's margins (16 each
    /// side) and room for the list's scroll bar (12), shown or not.
    /// </summary>
    public const double LineChrome = 46;

    /// <summary>Which of the columns that can give way are shown.</summary>
    public sealed record ColumnsShown(bool Computer, bool Memory, bool Version);

    /// <summary>
    /// Columns give way rather than squeeze the names below <see cref="NamesLeast"/>: the version
    /// first, then memory free, then the computer name. All three are still in the chosen host's details.
    /// </summary>
    public static ColumnsShown Shown(double pageWidth)
    {
        var names = ListWidth(pageWidth) - LineChrome - StateWidth - WorkersWidth - CpuWidth;
        var version = names - MemoryWidth - VersionWidth >= NamesLeast;
        var memory = names - MemoryWidth >= NamesLeast;
        return new ColumnsShown(names >= NamesLeast, memory, version);
    }

    /// <summary>The list is this wide or wider before each column that can give way is shown.</summary>
    public static double ListFrom(HostColumn column) => LineChrome + StateWidth + WorkersWidth + CpuWidth + NamesLeast + column switch
    {
        HostColumn.Version => MemoryWidth + VersionWidth,
        HostColumn.Memory => MemoryWidth,
        _ => 0
    };

    public static bool ShowsVersion(double pageWidth) => Shown(pageWidth).Version;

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

    /// <summary>
    /// A worker's block: its name, how long it has run, its engine and model, and the task it runs
    /// in short. A host that says which task it runs gives the worker's own name and when it
    /// started; one that does not gives its slot and its minutes, and its block looks as it did.
    /// </summary>
    public static HostWorkerBlock Block(HostWorker worker, DateTimeOffset now)
    {
        var target = worker.Target;
        return new HostWorkerBlock(
            target?.Worker ?? (worker.Slot.Length > 0 ? worker.Slot : "worker"),
            "running " + Elapsed(StopWorkerLogic.Minutes(target, worker.Minutes, now)),
            string.Join(", ", new[] { worker.Engine, worker.Model }.Where(part => part.Length > 0)),
            target is null ? string.Empty : "task " + StopWorkerLogic.Short(target.TaskId))
        {
            Target = target
        };
    }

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
