using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>
/// One tool on the page: what goes in the list, and everything the owner sees about it before
/// signing (security reviewer, condition 6). A tool already on the bus's list carries what the
/// list itself says; a new one carries what the app found when it fetched it.
/// </summary>
public sealed class ToolRow : Notifier
{
    private bool _ticked;

    internal ToolRow(ToolEntry entry, ToolCandidate? found)
    {
        Entry = entry;
        Found = found;
    }

    internal ToolEntry Entry { get; }
    internal ToolCandidate? Found { get; }

    public bool IsNew => Found is not null;
    public string Title => $"{(Entry.Kind == ToolsDocument.Gallery ? "PowerShell module" : "Python package")} {Entry.Name} {Entry.Version}";
    public string State => IsNew ? "new" : "on the list now";
    public string SourcePage => Found?.SourcePage ?? ToolsEditLogic.SourcePageOf(Entry);
    public string Publisher => Found?.Publisher ?? (Entry.Publisher is { } publisher ? $"{publisher} (signed)" : "as the list on the bus states it");
    public string Released => Found?.Released ?? "as the list on the bus states it";
    public string FileName => Found?.FileName ?? ToolsEditLogic.FileNameOf(Entry);
    public string Sha256 => Entry.Sha256;
    public string PulledInBy => Found switch
    {
        null => "on the list on the bus",
        { NeededBy.Count: 0 } => "you added it",
        { } found => "needed by " + string.Join(", ", found.NeededBy)
    };

    public string Hosts => ToolsDocument.HostsText(Entry.Hosts);

    /// <summary>The project's first release and how many it has, beside its publisher; for a tool on the bus's list, nothing.</summary>
    public string History => Found?.History?.Text ?? "age not checked (already on the list)";

    /// <summary>A new tool whose project is young or has few releases, shown in the warning colour.</summary>
    public bool NewProject => Found?.NewProject == true;

    public string NewProjectText => NewProject ? $"{PackageHistory.NewWarning} ({History})." : string.Empty;

    /// <summary>The well-known name a new tool's name is close to but is not, or null.</summary>
    public string? NearMiss => IsNew ? WellKnown.NearMiss(Entry.Kind, Entry.Name) : null;

    /// <summary>Its name is not exactly what was searched for, or is close to a well-known name: a likely look-alike, shown in the warning colour.</summary>
    public bool LookAlike => Found?.LookAlike == true || NearMiss is not null;

    public string LookAlikeText => LookAlike
        ? Found!.LookAlike
            ? $"You searched for \"{Found.Searched}\", but this is \"{Entry.Name}\". Look-alike names are a common trick. Tick to say you mean this one."
            : $"Looks like \"{NearMiss}\": check the spelling. Look-alike names are a common trick. Tick to say you mean \"{Entry.Name}\"."
        : string.Empty;

    /// <summary>The owner's separate tick that he means this look-alike.</summary>
    public bool Ticked { get => _ticked; set => Set(ref _ticked, value); }
}

/// <summary>One host the list can be narrowed to, by its machine name.</summary>
public sealed class ToolHostChoice(string name) : Notifier
{
    private bool _ticked;

    public string Name { get; } = name;
    public bool Ticked { get => _ticked; set => Set(ref _ticked, value); }
}

/// <summary>
/// The decisions of the Host tools page: adding and removing tools, which dependencies nothing
/// else needs, whether the list may be signed, and the hosts it may be narrowed to.
/// </summary>
internal static partial class ToolsEditLogic
{
    [GeneratedRegex(@"\A[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\z")]
    private static partial Regex MachineForm();

    public static string SourcePageOf(ToolEntry entry) => entry.Kind == ToolsDocument.Gallery
        ? $"https://www.powershellgallery.com/packages/{Uri.EscapeDataString(entry.Name)}/{Uri.EscapeDataString(entry.Version)}"
        : PyPi.ReleasePage(entry.Name, entry.Version);

    public static string FileNameOf(ToolEntry entry) =>
        entry.File ?? $"{entry.Name.ToLowerInvariant()}.{entry.Version}.nupkg";

    /// <summary>The rows for the list on the bus.</summary>
    public static List<ToolRow> Rows(IReadOnlyList<ToolEntry> listed) => listed.Select(entry => new ToolRow(entry, null)).ToList();

    /// <summary>The rows with new tools added, each narrowed to the chosen hosts (null for every host). Throws, in words, for one already listed.</summary>
    public static List<ToolRow> Add(IReadOnlyList<ToolRow> rows, IReadOnlyList<ToolCandidate> found, IReadOnlyList<string>? hosts)
    {
        var listed = rows.Select(row => row.Entry.Key).ToHashSet(StringComparer.Ordinal);
        if (found.FirstOrDefault(candidate => listed.Contains(candidate.Entry.Key)) is { } twice)
        {
            throw new InvalidOperationException($"{twice.Entry.Name} is already on the list. Remove it first to choose another version.");
        }

        return [.. rows, .. found.Select(candidate => new ToolRow(candidate.Entry with { Hosts = hosts }, candidate))];
    }

    /// <summary>
    /// The new tools that were pulled in only for <paramref name="removed"/>, and those pulled in
    /// only for them, and so on: what can go with it because nothing else on the list needs it.
    /// </summary>
    public static IReadOnlyList<ToolRow> NeededOnlyBy(IReadOnlyList<ToolRow> rows, ToolRow removed)
    {
        var gone = new HashSet<string>(StringComparer.Ordinal) { ToolsDocument.Normalised(removed.Entry.Name) };
        var going = new List<ToolRow>();
        bool more;
        do
        {
            var next = rows.Where(row => row != removed && !going.Contains(row) && IsOnlyFor(row, gone)).ToList();
            more = next.Count > 0;
            foreach (var row in next)
            {
                going.Add(row);
                gone.Add(ToolsDocument.Normalised(row.Entry.Name));
            }
        }
        while (more);

        return going;
    }

    private static bool IsOnlyFor(ToolRow row, HashSet<string> gone) =>
        row.Found is { NeededBy.Count: > 0 } found && found.NeededBy.All(by => gone.Contains(ToolsDocument.Normalised(by)));

    /// <summary>The new tools that still need <paramref name="removed"/>, so the owner is warned before it goes.</summary>
    public static IReadOnlyList<string> StillNeeding(IReadOnlyList<ToolRow> rows, ToolRow removed, IReadOnlyCollection<ToolRow> alsoGoing) =>
        (removed.Found?.NeededBy ?? [])
            .Where(by => rows.Any(row => row != removed && !alsoGoing.Contains(row) && ToolsDocument.Normalised(row.Entry.Name) == ToolsDocument.Normalised(by)))
            .ToList();

    /// <summary>The question before removing a tool, warning when other tools still need it.</summary>
    public static string RemoveText(ToolRow removed, IReadOnlyList<string> stillNeeding)
    {
        var text = $"Remove {removed.Title} from the list?";
        return stillNeeding.Count == 0
            ? text
            : $"{text}\n\n{string.Join(", ", stillNeeding)} still need{(stillNeeding.Count == 1 ? "s" : string.Empty)} it, and will not work on the hosts without it.";
    }

    /// <summary>The second question, when tools were pulled in only for the one removed.</summary>
    public static string AlsoRemoveText(ToolRow removed, IReadOnlyList<ToolRow> alsoGoing) =>
        $"Nothing else on the list needs these, which were pulled in for {removed.Entry.Name}:\n  {string.Join("\n  ", alsoGoing.Select(row => row.Title))}\n\nRemove them as well?";

    /// <summary>Why the list cannot be signed yet, or null when Sign and publish may be pressed.</summary>
    public static string? SignProblem(IReadOnlyList<ToolRow> rows, IReadOnlyList<ToolEntry> current)
    {
        if (rows.FirstOrDefault(row => row.LookAlike && !row.Ticked) is { } unticked)
        {
            return unticked.Found!.LookAlike
                ? $"Tick {unticked.Entry.Name} to say you mean it: its name is not what you searched for."
                : $"Tick {unticked.Entry.Name} to say you mean it: its name looks like {unticked.NearMiss}.";
        }

        var tools = rows.Select(row => row.Entry).ToList();
        if (ToolsDocument.ListProblem(tools) is { } problem) return problem;
        return ToolsDocument.Changes(current, tools).Count == 0 ? "Nothing has changed from the list on the bus." : null;
    }

    /// <summary>
    /// The machine names the list can be narrowed to: the names reported by the hosts the fleet
    /// lists, lower case, sorted. A listed host that has not reported is not offered.
    /// </summary>
    public static IReadOnlyList<string> MachineNames(IReadOnlyList<FleetAgent> fleet, IReadOnlyList<HostReport> reports)
    {
        var hosts = fleet.Where(agent => agent.Kind == "host").ToList();
        return reports.Where(report => hosts.Any(agent => agent.Name == report.Agent || agent.Id == report.AgentId))
            .Select(report => report.Snapshot?.Basic.Host.ToLowerInvariant() ?? string.Empty)
            .Where(name => MachineForm().IsMatch(name))
            .Distinct(StringComparer.Ordinal)
            .Order(StringComparer.Ordinal)
            .ToList();
    }

    /// <summary>The hosts ticked, or null for every host when none is.</summary>
    public static IReadOnlyList<string>? Narrowed(IEnumerable<(string Name, bool Ticked)> choices)
    {
        var ticked = choices.Where(choice => choice.Ticked).Select(choice => choice.Name).ToList();
        return ticked.Count == 0 ? null : ticked;
    }
}
