using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace StruggleBusMonitor;

/// <summary>One agent program (engine) a worker host can run, as the host reported it.</summary>
public sealed record HostEngine(string Name, string Version, bool? SignedIn);

/// <summary>
/// What a worker host last said about itself, from the <c>sb_host_status</c> metadata of its status
/// message. Everything here is the host's own word: display text only, never acted on.
/// </summary>
public sealed record HostStatus(
    string Host,
    string Agent,
    string Version,
    string State,
    string Account,
    IReadOnlyList<HostEngine> Engines,
    int Busy,
    int Max,
    int HeldClones,
    int Outbox,
    long? FleetSerial,
    string ProblemText,
    IReadOnlyList<string> Warnings,
    string ReleaseSource = "",
    string ProblemCode = "",
    HostLimits? Limits = null);

/// <summary>
/// The memory limits a host says it is using, and where it took each from. Every figure may be
/// missing: a host leaves out one it cannot send within bounds, and an older host sends none.
/// <see cref="Chosen"/> maps a limit's name to "table", "config" or "migrated".
/// </summary>
public sealed record HostLimits(
    int? MaxWorkers,
    double? WorkerCommitGb,
    double? MinFreeRamGb,
    double? GuardFreeGb,
    double? MaxCommitPct,
    double? GuardCommitPct,
    double? InstalledGb,
    string Profile,
    IReadOnlyDictionary<string, string> Chosen);

/// <summary>One line of a host's Limits: what it is, in words, and where the host took it from.</summary>
public sealed record HostLimitLine(string Label, string Value, string Source);

/// <summary>The Limits section of a host's details. <see cref="Warning"/> leads when the limits cannot admit a worker.</summary>
public sealed record HostLimitsView(string Warning, IReadOnlyList<HostLimitLine> Lines, string Note);

/// <summary>
/// The host's limits in a person's words. Display only: nothing here changes a limit.
/// </summary>
internal static class HostLimitsLogic
{
    /// <summary>What the host allows for Windows and itself at idle (worker-host capacity.IDLE_ALLOWANCE_GB).</summary>
    public const double IdleAllowanceGb = 3.0;
    public const string CannotAdmitCode = "limits-cannot-admit";
    public const string CannotAdmit = "By estimate, this machine cannot run a worker at its memory settings; they need changing.";
    public const string WhereChanged = "Until the App can change them, they're changed in the host's config.toml.";
    public const string NotReported = "This host doesn't report its limits yet (it needs a newer release).";
    public const string NeedsOperator = "Save operator access on Admin to see this host's limits.";

    /// <summary>
    /// The section for a host's status. Without operator access the bus leaves the limits out, so
    /// the note says how to see them rather than blaming the host.
    /// </summary>
    public static HostLimitsView View(HostStatus status, bool whole)
    {
        var lines = status.Limits is { } limits ? Lines(limits) : [];
        var warning = status.ProblemCode == CannotAdmitCode ? $"{CannotAdmit} {WhereChanged}" : string.Empty;
        var note = lines.Count > 0 ? string.Empty : whole ? NotReported : NeedsOperator;
        return new HostLimitsView(warning, lines, note);
    }

    internal static List<HostLimitLine> Lines(HostLimits limits) => new[]
    {
        limits.MaxWorkers is { } most ? new HostLimitLine("Workers", $"Up to {most} at once", Source(limits, "max_workers")) : null,
        limits.WorkerCommitGb is { } reserve
            ? new HostLimitLine("Memory per worker", $"{Figure(reserve)} GB set aside for each", Source(limits, "worker_commit_gb"))
            : null,
        KeptFree(limits),
        Allows(limits)
    }.OfType<HostLimitLine>().ToList();

    private static HostLimitLine? KeptFree(HostLimits limits)
    {
        var parts = new[]
        {
            limits.MinFreeRamGb is { } floor ? $"{Figure(floor)} GB of memory always left free" : string.Empty,
            limits.MaxCommitPct is { } pct ? $"stops taking work above {Figure(pct)}% memory committed" : string.Empty
        }.Where(part => part.Length > 0).ToList();
        if (parts.Count == 0) return null;
        var text = string.Join("; ", parts);
        return new HostLimitLine("Kept free", char.ToUpperInvariant(text[0]) + text[1..], Source(limits, "min_free_ram_gb"));
    }

    private static HostLimitLine? Allows(HostLimits limits) =>
        limits.InstalledGb is { } installed && Room(limits) is { } room
            ? new HostLimitLine("What that allows here", $"This machine has {Figure(installed)} GB: room for {Workers(room)} at these settings", string.Empty)
            : null;

    /// <summary>
    /// How many workers these limits let the machine run at once, as the host works it out: each
    /// worker is admitted only while the memory left after Windows at idle, less every worker's
    /// reservation, stays above the free-memory floor (worker-host capacity.cannot_admit and
    /// resources.check). Never more than the host's own maximum; null when a figure is missing.
    /// </summary>
    internal static int? Room(HostLimits limits) =>
        limits is { MaxWorkers: { } most, InstalledGb: { } installed } ? Room(limits, most, installed) : null;

    private static int? Room(HostLimits limits, int most, double installed) =>
        limits is { WorkerCommitGb: { } reserve, MinFreeRamGb: { } floor } ? Room(most, reserve, floor, installed) : null;

    private static int Room(int most, double reserve, double floor, double installed)
    {
        if (reserve <= 0) return most;
        // A hair over, so a figure that fits exactly is not lost to rounding.
        var room = (int)Math.Floor((installed - IdleAllowanceGb - floor) / reserve + 1e-9);
        return Math.Clamp(room, 0, most);
    }

    private static string Workers(int count) => count switch
    {
        0 => "no workers",
        1 => "1 worker",
        _ => $"{count} workers"
    };

    /// <summary>
    /// Where the host took a limit from, in words; empty when it did not say. A source this
    /// version does not know is taken as set on the host.
    /// </summary>
    internal static string Source(HostLimits limits, string key) =>
        limits.Chosen.GetValueOrDefault(key) switch
        {
            null => string.Empty,
            "table" => TableSource(limits.Profile),
            "migrated" => "accepted from the App",
            "app" => "set from the App",
            _ => "set on the host"
        };

    private static readonly Dictionary<string, string> TableSources = new(StringComparer.Ordinal)
    {
        ["under-12gb"] = "default for a machine under 12 GB",
        ["12-24gb"] = "default for a 12 to 24 GB machine",
        ["24-60gb"] = "default for a 24 to 60 GB machine",
        ["60-96gb"] = "default for a 60 to 96 GB machine",
        ["96gb-up"] = "default for a machine of 96 GB or more"
    };

    private static string TableSource(string profile) => TableSources.GetValueOrDefault(profile, "default for this machine's size");

    private static string Figure(double value) => value.ToString("0.#", System.Globalization.CultureInfo.InvariantCulture);
}

/// <summary>
/// Reads a host's status out of untrusted message metadata. Anything missing or of the wrong type
/// falls back to an empty value; text is cut to a short length and stripped of control characters.
/// </summary>
internal static class HostStatusParser
{
    public const string MetadataKey = "sb_host_status";
    public const int SupportedVersion = 1;
    private const int MaxText = 120;
    private const int MaxItems = 8;

    private static readonly HashSet<string> KnownStates = new(StringComparer.Ordinal)
    {
        "online", "paused", "draining", "needs-sign-in", "needs-fleet", "updating", "error"
    };

    /// <summary>
    /// The status in a message's metadata, or null. A status only counts when the agent it names is
    /// the agent that posted it, so one agent cannot report on behalf of another.
    /// </summary>
    public static HostStatus? FromMetadata(JsonElement? metadata, string author)
    {
        if (VersionOne(metadata) is not { } status) return null;
        var agent = Text(status, "agent");
        return agent.Length > 0 && string.Equals(agent, author, StringComparison.Ordinal) ? Read(status, agent) : null;
    }

    /// <summary>
    /// The same fields out of a v2 snapshot the bus stored for a host. The bus has already tied the
    /// snapshot to the agent that sent it, so there is no author to compare here.
    /// </summary>
    public static HostStatus FromSnapshot(JsonElement snapshot) => Read(snapshot, Text(snapshot, "agent"));

    /// <summary>The status object, when there is one and it is the version this app understands.</summary>
    private static JsonElement? VersionOne(JsonElement? metadata)
    {
        var status = Property(metadata, MetadataKey);
        return status?.ValueKind == JsonValueKind.Object && Number(status, "v") == SupportedVersion ? status : null;
    }

    private static HostStatus Read(JsonElement status, string agent)
    {
        var workers = Property(status, "workers");
        return new HostStatus(
            Host: Text(status, "host"),
            Agent: agent,
            Version: Text(status, "version"),
            State: State(Text(status, "state")),
            Account: Text(status, "account"),
            Engines: Items(status, "engines").Select(Engine).Where(engine => engine.Name.Length > 0).ToList(),
            Busy: Count(workers, "busy", 999),
            Max: Count(workers, "max", 999),
            HeldClones: Count(status, "held_clones", 9999),
            Outbox: Count(status, "outbox", 9999),
            FleetSerial: Number(Property(status, "fleet"), "serial"),
            ProblemText: Text(Property(status, "problem"), "text"),
            Warnings: Items(status, "warnings").Select(Clean).Where(warning => warning.Length > 0).ToList(),
            ReleaseSource: Text(Property(status, "release"), "source"),
            ProblemCode: Text(Property(status, "problem"), "code"),
            Limits: Limits(Property(status, "limits")));
    }

    private static readonly HashSet<string> LimitProfiles = new(StringComparer.Ordinal) { "under-12gb", "12-24gb", "24-60gb", "60-96gb", "96gb-up" };
    private static readonly HashSet<string> LimitKeys = new(StringComparer.Ordinal) { "max_workers", "worker_commit_gb", "min_free_ram_gb", "guard_free_gb" };

    /// <summary>
    /// Where the host took each limit from, by limit. A source this version does not know is kept,
    /// so it can still be shown (as set on the host); a value that is not text is left out.
    /// </summary>
    private static Dictionary<string, string> Chosen(JsonElement? chosen) =>
        chosen is { ValueKind: JsonValueKind.Object } element
            ? element.EnumerateObject()
                .Where(item => LimitKeys.Contains(item.Name) && Clean(item.Value).Length > 0)
                .GroupBy(item => item.Name, StringComparer.Ordinal)
                .ToDictionary(group => group.Key, group => Clean(group.First().Value), StringComparer.Ordinal)
            : [];

    /// <summary>
    /// The limits the host reports, within the bounds the bus accepts; a figure out of them is left
    /// out. Null when the host sends no limits object.
    /// </summary>
    internal static HostLimits? Limits(JsonElement? limits)
    {
        if (limits is not { ValueKind: JsonValueKind.Object }) return null;
        return new HostLimits(
            Whole(Figure(limits, "max_workers", 1, 256)),
            Figure(limits, "worker_commit_gb", 0, 1024),
            Figure(limits, "min_free_ram_gb", 0, 1024),
            Figure(limits, "guard_free_gb", 0, 1024),
            Figure(limits, "max_commit_pct", 1, 100),
            Figure(limits, "guard_commit_pct", 1, 100),
            Figure(limits, "installed_gb", 0, 65536),
            Known(Text(limits, "profile"), LimitProfiles),
            Chosen(Property(limits, "chosen")));
    }

    private static int? Whole(double? number) => number is { } value && value == Math.Floor(value) ? (int)value : null;

    private static string Known(string text, HashSet<string> known) => known.Contains(text) ? text : string.Empty;

    private static double? Figure(JsonElement? parent, string name, double least, double most) =>
        Property(parent, name) is { ValueKind: JsonValueKind.Number } value ? Within(value.GetDouble(), least, most) : null;

    /// <summary>The number when it lies within the bounds; infinity and NaN never do.</summary>
    private static double? Within(double number, double least, double most) =>
        number >= least && number <= most ? number : null;

    private static string State(string state) => KnownStates.Contains(state) ? state : "unknown";

    private static int Count(JsonElement? parent, string name, int most) =>
        (int)Math.Clamp(Number(parent, name) ?? 0, 0, most);

    private static HostEngine Engine(JsonElement engine) =>
        new(Text(engine, "name"), Text(engine, "version"), Flag(engine, "signed_in"));

    internal static JsonElement? Property(JsonElement? parent, string name) =>
        parent is { ValueKind: JsonValueKind.Object } element && element.TryGetProperty(name, out var value) ? value : null;

    internal static string Text(JsonElement? parent, string name) =>
        Property(parent, name) is { } value ? Clean(value) : string.Empty;

    internal static long? Number(JsonElement? parent, string name) =>
        Property(parent, name) is { ValueKind: JsonValueKind.Number } value && value.TryGetInt64(out var number) ? number : null;

    private static bool? Flag(JsonElement? parent, string name) => Property(parent, name)?.ValueKind switch
    {
        JsonValueKind.True => true,
        JsonValueKind.False => false,
        _ => null
    };

    private static IEnumerable<JsonElement> Items(JsonElement? parent, string name) =>
        Property(parent, name) is { ValueKind: JsonValueKind.Array } list ? list.EnumerateArray().Take(MaxItems) : [];

    /// <summary>A string value as short, single-line display text. Anything that is not a string is empty.</summary>
    private static string Clean(JsonElement value)
    {
        if (value.ValueKind != JsonValueKind.String) return string.Empty;
        var text = new string((value.GetString() ?? string.Empty).Where(character => !char.IsControl(character)).ToArray()).Trim();
        return text.Length <= MaxText ? text : text[..MaxText] + "…";
    }
}

/// <summary>One worker host on the Hosts tab.</summary>
public sealed class HostRow
{
    public required string Name { get; init; }
    public required string StateLabel { get; init; }

    /// <summary>"Ok", "Warn" or "Off": colours the state badge. The state is always written out as well.</summary>
    public required string Tone { get; init; }
    public string Meta { get; init; } = string.Empty;

    /// <summary>
    /// For a host that joined with a host code: the code to compare with the one its installer
    /// printed, and where the code was redeemed from. Empty for any other host.
    /// </summary>
    public string Joined { get; init; } = string.Empty;
    public bool HasJoined => Joined.Length > 0;

    /// <summary>Problems and standing warnings, one per line. Empty when there are none.</summary>
    public string Alerts { get; init; } = string.Empty;
    public bool HasAlerts => Alerts.Length > 0;

    public string AgentId { get; init; } = string.Empty;
    public string AgentName { get; init; } = string.Empty;

    /// <summary>Set for a host that joined with a host code: what the operator compares before adding it to the fleet.</summary>
    internal HostJoin? Join { get; init; }
    public bool CanJoinFleet => Join is not null;

    /// <summary>The fleet serial the host says it runs, when it has said.</summary>
    internal long? FleetSerial { get; init; }

    /// <summary>
    /// Whether the bus has this agent marked as a worker host, which is what lets it report to the
    /// Hosts page. Null when the bus is too old to say, and then there is nothing to offer.
    /// </summary>
    public bool? Marked { get; init; }
    public bool CanMark => Marked is not null;
    public string MarkLabel => HostsPageLogic.MarkLabel(Marked == true);

    /// <summary>What the Mark button does, in one line beside it.</summary>
    public string MarkHelp => HostsLogic.MarkHelp(Marked == true);

    /// <summary>Every fact the <see cref="Meta"/> line holds, and the bus name, as labelled rows for the details.</summary>
    public IReadOnlyList<HostFact> Facts { get; init; } = [];

    /// <summary>One or two short facts for the host's line in the list.</summary>
    public string Brief { get; init; } = string.Empty;

    /// <summary>Not marked, not responding, not in the fleet yet or otherwise not online, or with a problem or warning.</summary>
    public bool NeedsAttention => Marked == false || Tone is "Off" or "Warn" || HasAlerts;

    /// <summary>The list's group: hosts that need the owner's attention come first, under their own heading.</summary>
    public string Group => NeedsAttention ? HostsLogic.NeedsALookGroup : HostsLogic.AllWellGroup;
    public string GroupHeading => Group.ToUpperInvariant();

    public bool HasActions => CanMark || CanJoinFleet;

    /// <summary>What a screen reader says for the host's line: its name, its state and the short facts.</summary>
    public string AutomationName => Brief.Length == 0 ? $"{Name}, {StateLabel}" : $"{Name}, {StateLabel}, {Brief}";
}

/// <summary>Pure helpers for the Hosts tab, kept apart from the window so they can be tested.</summary>
internal static class HostsLogic
{
    /// <summary>A worker host's own bus name ends with this; its workers use other suffixes.</summary>
    public const string HostSuffix = "-host";

    /// <summary>An idle host calls the bus every 10 seconds, so 90 seconds of silence means it is not there.</summary>
    public static readonly TimeSpan AliveWindow = TimeSpan.FromSeconds(90);

    /// <summary>How many of a host's newest messages to read when looking for its last status.</summary>
    public const int StatusLookback = 20;
    public const int MaxHosts = 40;

    /// <summary>The agents that are worker hosts, by name, capped so a large roster cannot flood the bus with reads.</summary>
    public static IReadOnlyList<BusAgent> HostAgents(IEnumerable<BusAgent> agents) =>
        agents.Where(agent => agent.Name.EndsWith(HostSuffix, StringComparison.Ordinal) && agent.Name.Length > HostSuffix.Length)
            .OrderBy(agent => agent.Name, StringComparer.Ordinal)
            .Take(MaxHosts)
            .ToList();

    /// <summary>The newest status a host has posted, among its own messages.</summary>
    public static HostStatus? Latest(IEnumerable<BusMessage> messages, string agentName) =>
        messages.Where(message => message.HostStatus is not null && message.AgentName == agentName)
            .OrderByDescending(message => message.Seq)
            .Select(message => message.HostStatus)
            .FirstOrDefault();

    public static bool IsAlive(DateTimeOffset? lastSeen, DateTimeOffset now) =>
        lastSeen is { } seen && now - seen <= AliveWindow;

    /// <summary>
    /// What the host's installer printed if it is the host that redeemed the code: the first eight
    /// hex characters of SHA-256 over the host agent's id, a line feed and the redeem request id.
    /// Only the party that redeemed the code knows that request id.
    /// </summary>
    public static string ConfirmationCode(string agentId, string redeemRequestId) =>
        Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes($"{agentId}\n{redeemRequestId}")))[..8];

    /// <summary>The service principal a host agent belongs to: the one named as the agent, less "-host".</summary>
    public static ManagedServicePrincipal? PrincipalFor(BusAgent agent, IEnumerable<ManagedServicePrincipal> principals)
    {
        var prefix = agent.Name[..^HostSuffix.Length];
        return principals.FirstOrDefault(principal => principal.Name == prefix);
    }

    /// <summary>Empty unless the host joined with a host code, which is when the bus records a redeem request id.</summary>
    internal static string JoinedText(string agentId, string? redeemRequestId, string? redeemedFrom)
    {
        if (string.IsNullOrEmpty(redeemRequestId)) return string.Empty;
        return $"Confirmation code {ConfirmationCode(agentId, redeemRequestId)}{RedeemedFrom(redeemedFrom)}. It must match the code the installer printed on that PC.";
    }

    private static string RedeemedFrom(string? address) =>
        string.IsNullOrEmpty(address) ? string.Empty : $", redeemed from {address}";

    public static HostRow Row(BusAgent agent, HostStatus? status, DateTimeOffset now, ManagedServicePrincipal? principal = null, bool? marked = null)
    {
        var alive = IsAlive(agent.LastSeenAt, now);
        var (label, tone) = Badge(alive, status?.State);
        var parts = Parts(agent, status, alive, now).ToList();
        var alerts = Alerts(status).ToList();
        return new HostRow
        {
            Name = DisplayName(agent, status),
            AgentId = agent.Id,
            AgentName = agent.Name,
            Marked = marked,
            StateLabel = label,
            Tone = tone,
            Meta = string.Join("  ·  ", parts.Select(part => part.Meta)),
            Facts = Facts(agent, marked, parts, status),
            Brief = Brief(marked, alive, status, parts, alerts),
            Joined = JoinedText(agent.Id, principal?.HostRedeemRequestId, principal?.HostRedeemedFrom),
            Join = JoinOf(agent, status, principal),
            FleetSerial = status?.FleetSerial,
            Alerts = string.Join(Environment.NewLine, alerts)
        };
    }

    public const string NeedsALookGroup = "Needs a look";
    public const string AllWellGroup = "All well";

    public static string MarkHelp(bool marked) => marked
        ? "Takes the mark away: it can no longer report as a host, and the status the bus holds for it is removed."
        : "Lets it report its status to the bus, for the Hosts page. It gives it no other access.";

    /// <summary>The bus name, whether it is marked, every part of the <see cref="HostRow.Meta"/> line, and the fleet serial it runs.</summary>
    private static List<HostFact> Facts(BusAgent agent, bool? marked, IEnumerable<HostPart> parts, HostStatus? status)
    {
        var facts = new List<HostFact> { new("Bus name", agent.Name) };
        if (marked is { } isMarked) facts.Add(new("Marked as host", isMarked ? "yes" : "no"));
        facts.AddRange(parts.Select(part => new HostFact(part.Label, part.Value)));
        if (status?.FleetSerial is { } serial) facts.Add(new("Fleet serial", serial.ToString(CultureInfo.InvariantCulture)));
        return facts;
    }

    /// <summary>
    /// The host's line in the list says at most two things, what needs the owner first: not marked,
    /// what is wrong, how long it has been silent, waiting for the fleet. A host that is well says
    /// how busy it is and which fleet it runs.
    /// </summary>
    internal static string Brief(bool? marked, bool alive, HostStatus? status, IReadOnlyList<HostPart> parts, IReadOnlyList<string> alerts) =>
        string.Join("  ·  ", Owed(marked, alerts).Concat(Doing(alive, status, parts)).Take(2));

    private static IEnumerable<string> Owed(bool? marked, IReadOnlyList<string> alerts)
    {
        if (marked == false) yield return "not marked as a host";
        if (alerts.Count > 0) yield return $"needs a look: {Why(alerts[0])}";
    }

    private static IEnumerable<string> Doing(bool alive, HostStatus? status, IReadOnlyList<HostPart> parts)
    {
        if (!alive) yield return parts[0].Value;
        if (status is null) yield break;
        if (status.State == "needs-fleet") yield return "waiting to join the fleet";
        yield return $"{status.Busy} of {status.Max} workers busy";
        if (status.FleetSerial is { } serial) yield return $"in the fleet, serial {serial}";
    }

    private static string Why(string alert)
    {
        foreach (var start in (string[])["Problem: ", "Warning: "])
            if (alert.StartsWith(start, StringComparison.Ordinal)) return alert[start.Length..];
        return alert;
    }

    /// <summary>
    /// The hosts whose name, bus name, state, facts or alerts hold every word typed: those that need
    /// the owner's attention first, then by name.
    /// </summary>
    public static IReadOnlyList<HostRow> Arrange(IEnumerable<HostRow> rows, string? find)
    {
        var words = (find ?? string.Empty).Split(' ', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        return rows
            .Where(row => words.All(word => Mentions(row, word)))
            .OrderBy(row => row.NeedsAttention ? 0 : 1)
            .ThenBy(row => row.Name, StringComparer.OrdinalIgnoreCase)
            .ThenBy(row => row.AgentName, StringComparer.Ordinal)
            .ToList();
    }

    private static bool Mentions(HostRow row, string word) =>
        new[] { row.Name, row.AgentName, row.StateLabel, row.Meta, row.Brief, row.Alerts }
            .Any(text => text.Contains(word, StringComparison.OrdinalIgnoreCase));

    /// <summary>The host the owner chose while it is still listed; otherwise the first that needs a look, else the first.</summary>
    public static HostRow? Choose(IReadOnlyList<HostRow> shown, string? ownersChoice) =>
        shown.FirstOrDefault(row => row.AgentId == ownersChoice)
        ?? shown.FirstOrDefault(row => row.NeedsAttention)
        ?? shown.FirstOrDefault();

    /// <summary>Admin's panel this wide or wider has the details beside the list; narrower, under it.</summary>
    public const double SideBySideFrom = 720;

    public static bool Stacked(double panelWidth) => panelWidth < SideBySideFrom;

    /// <summary>What the operator compares before adding the host to the fleet; null unless it joined with a host code.</summary>
    private static HostJoin? JoinOf(BusAgent agent, HostStatus? status, ManagedServicePrincipal? principal) =>
        principal is { HostRedeemRequestId.Length: > 0 } ? new HostJoin(agent.Id, agent.Name, principal, status, agent.Host) : null;

    /// <summary>
    /// The PC's own name. A host that has not reported one is named from its bus name, without the
    /// "host-" in front and "-host" behind, so every row reads the same way.
    /// </summary>
    internal static string DisplayName(BusAgent agent, HostStatus? status)
    {
        var reported = status?.Host ?? string.Empty;
        return reported.Length > 0 ? reported : WithoutPrefix(agent.Name[..^HostSuffix.Length]);
    }

    private static string WithoutPrefix(string name)
    {
        var start = AddHostLogic.PrefixStart;
        return name.Length > start.Length && name.StartsWith(start, StringComparison.Ordinal) ? name[start.Length..] : name;
    }

    private static readonly Dictionary<string, string> StateLabels = new(StringComparer.Ordinal)
    {
        ["needs-sign-in"] = "NEEDS SIGN-IN",
        ["needs-fleet"] = "NOT IN THE FLEET YET",
        ["unknown"] = "UNKNOWN STATE"
    };

    /// <summary>Whether the host answers comes from the bus; what it is doing comes from the host.</summary>
    internal static (string Label, string Tone) Badge(bool alive, string? state)
    {
        if (!alive) return ("NOT RESPONDING", "Off");
        if (state is null) return ("NO STATUS YET", "Warn");
        return state == "online"
            ? ("ONLINE", "Ok")
            : (StateLabels.GetValueOrDefault(state, state.ToUpperInvariant()), "Warn");
    }

    /// <summary>One fact about a host: its label and value for the details, and its words on the <see cref="HostRow.Meta"/> line.</summary>
    internal sealed record HostPart(string Label, string Value, string Meta);

    private static IEnumerable<HostPart> Parts(BusAgent agent, HostStatus? status, bool alive, DateTimeOffset now)
    {
        var seen = FeedLogic.PresenceLabel(agent.LastSeenAt, now);
        var silent = alive ? [] : new[] { new HostPart("Seen", seen, seen) };
        return status is null ? silent : silent.Concat(Details(status).Where(part => part.Value.Length > 0));
    }

    private static IEnumerable<HostPart> Details(HostStatus status)
    {
        var engines = string.Join(", ", status.Engines.Select(EngineLabel));
        var source = ReleaseSourceLabel(status.ReleaseSource);
        return
        [
            new("Workers", $"{status.Busy} of {status.Max} busy", $"{status.Busy} of {status.Max} workers busy"),
            new("Version", status.Version, $"version {status.Version}"),
            new("Agent programs", engines, engines),
            new("Runs as", status.Account, $"runs as {status.Account}"),
            new("Unsaved work", When(status.HeldClones > 0, $"{status.HeldClones} kept"), $"{status.HeldClones} kept for unsaved work"),
            new("Replies", When(status.Outbox > 0, $"{status.Outbox} waiting to post"), $"{status.Outbox} replies waiting to post"),
            new("Updates from", When(source.Length > 0, status.ReleaseSource), source)
        ];
    }

    /// <summary>
    /// Where the host takes its own updates from. "fleet" is the long-standing default and is not
    /// worth a mention; anything else is, because it changes whose repository the host follows.
    /// </summary>
    internal static string ReleaseSourceLabel(string source) =>
        source.Length == 0 || source == "fleet" ? string.Empty : $"updates from {source}";

    private static string When(bool condition, string text) => condition ? text : string.Empty;

    internal static string EngineLabel(HostEngine engine) => engine.SignedIn switch
    {
        true => $"{engine.Name} signed in",
        false => $"{engine.Name} needs sign-in",
        _ => engine.Name
    };

    private static IEnumerable<string> Alerts(HostStatus? status)
    {
        if (status is null) yield break;
        if (status.ProblemText.Length > 0) yield return $"Problem: {status.ProblemText}";
        foreach (var warning in status.Warnings) yield return WarningText(warning);
    }

    /// <summary>A standing warning in words. One this version does not know is shown as the host sent it.</summary>
    internal static string WarningText(string code) => code switch
    {
        "not-dedicated" => "Warning: this host runs as a person's own Windows account, so its workers can reach everything that person can.",
        "isolation-weak" => "Warning: the host's account can change programs that other accounts run. Run the isolation check on that PC.",
        "claude-token-old" => ClaudeTokenLogic.OldWarning,
        GitHubTokenLogic.ExpiringWarning => GitHubTokenLogic.ExpiringText,
        _ => $"Warning: {code}"
    };

    public static string Summary(IReadOnlyCollection<HostRow> rows)
    {
        if (rows.Count == 0) return "No worker hosts yet. A host appears here once it has joined the bus.";
        var silent = rows.Count(row => row.Tone == "Off");
        var attention = rows.Count(row => row.Tone == "Warn" || (row.HasAlerts && row.Tone == "Ok"));
        return $"{rows.Count} host{(rows.Count == 1 ? "" : "s")}{Note(silent, "not responding")}{Note(attention, "needing attention")}.";
    }

    private static string Note(int count, string what) => count > 0 ? $", {count} {what}" : string.Empty;
}
