using System.Globalization;

namespace StruggleBusMonitor;

/// <summary>
/// Which side of Admin's creator filter an agent falls on. Every agent whose creator is known is
/// in exactly one of <see cref="ServicePrincipal"/> and <see cref="Operator"/>; the bus itself, an
/// unrecorded creator and a kind the app does not know count with the operator.
/// </summary>
public enum CreatorGroup
{
    Unknown,
    ServicePrincipal,
    Operator
}

/// <summary>The choice beside Show retired.</summary>
public enum CreatorFilter
{
    All,
    ServicePrincipal,
    Operator
}

/// <summary>One choice in the creator filter, as the drop-down shows it.</summary>
public sealed record CreatorFilterChoice(CreatorFilter Filter, string Label)
{
    public string Figure => string.Empty;
    public string AutomationName => Label;
    public override string ToString() => Label;
}

/// <summary>Who created an agent, in a person's words: a short label for the row and a sentence for its tooltip.</summary>
internal sealed record CreatorWords(string Label, string Detail);

/// <summary>
/// The Created by column of Admin's Agents list. The bus records who created each agent; only the
/// operator's list (bus 0.2.79 and later) carries it. Kept apart from the window so it can be tested.
/// </summary>
internal static class AgentCreatorLogic
{
    public const string NeedsNewerBus = "Needs bus 0.2.79";
    public const string OperatorEnrollment = "Operator enrollment";
    public const string NotRecorded = "Not recorded";

    /// <summary>How many characters of a service principal's id are shown when the app does not know its name.</summary>
    private const int ShortIdLength = 8;

    /// <summary>The words for a creator the app does not know: empty, so the row shows no Created by line.</summary>
    public static readonly CreatorWords Unknown = new(string.Empty, string.Empty);

    private static readonly CreatorWords NoRecord = new(NotRecorded, "The bus holds no record of who created this agent.");

    private static readonly Dictionary<string, CreatorWords> Fixed = new(StringComparer.Ordinal)
    {
        ["local-admin"] = new(OperatorEnrollment, "An operator enrolled this agent on the bus's own computer (local admin)."),
        ["remote-admin"] = new(OperatorEnrollment, "An operator enrolled this agent from another computer or device (remote admin)."),
        ["system"] = new("The bus itself", "The bus created this agent for its own use.")
    };

    /// <summary>
    /// The words for <paramref name="creator"/>; <see cref="Unknown"/> when the list did not say (no
    /// operator access, or an older bus). <paramref name="principalNames"/> maps a service principal's id to its name.
    /// </summary>
    public static CreatorWords Describe(AgentCreator? creator, IReadOnlyDictionary<string, string>? principalNames) =>
        creator is null ? Unknown : Recorded(creator.Type, creator.Id, principalNames ?? new Dictionary<string, string>());

    private static CreatorWords Recorded(string? type, string? id, IReadOnlyDictionary<string, string> principalNames)
    {
        if (type is null) return NoRecord;
        if (type == "spn") return ServicePrincipal(id, principalNames);
        return Fixed.GetValueOrDefault(type) ?? new($"Other: {type}", $"The bus recorded a kind of creator this app does not know: {type}.");
    }

    private static CreatorWords ServicePrincipal(string? id, IReadOnlyDictionary<string, string> principalNames)
    {
        if (string.IsNullOrEmpty(id))
            return new("Service principal", "A service principal created this agent. The bus did not say which one.");
        if (principalNames.TryGetValue(id, out var name))
            return new($"Service principal: {name}", $"The service principal {name} created this agent. Its id is {id}.");
        return new($"Service principal: {ShortId(id)}",
            $"A service principal created this agent. It is not in Admin's list of service principals; its id is {id}.");
    }

    internal static string ShortId(string id) => id.Length > ShortIdLength ? id[..ShortIdLength] + "…" : id;

    /// <summary>What the Agents summary adds about the column: only that an older bus cannot fill it, said once.</summary>
    public static string SummaryNote(CreatorsKnown creators) =>
        creators == CreatorsKnown.BusTooOld ? $" Created by: {NeedsNewerBus}." : string.Empty;

    /// <summary>Service principal names by id, for <see cref="Describe"/>.</summary>
    public static IReadOnlyDictionary<string, string> PrincipalNames(IEnumerable<ManagedServicePrincipal> principals)
    {
        var names = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var principal in principals) names[principal.Id] = principal.Name;
        return names;
    }

    // ---- Finding, filtering and counting by creator -----------------------------------------

    public static IReadOnlyList<CreatorFilterChoice> FilterChoices { get; } =
    [
        new(CreatorFilter.All, "All"),
        new(CreatorFilter.ServicePrincipal, "Made by a service principal"),
        new(CreatorFilter.Operator, "Enrolled by an operator")
    ];

    public static CreatorGroup GroupOf(AgentCreator? creator) => creator switch
    {
        null => CreatorGroup.Unknown,
        { Type: "spn" } => CreatorGroup.ServicePrincipal,
        _ => CreatorGroup.Operator
    };

    /// <summary>The id of the service principal that created the agent, for the find box; empty for any other creator.</summary>
    public static string PrincipalId(AgentCreator? creator) =>
        creator is { Type: "spn", Id: { } id } ? id : string.Empty;

    /// <summary>The filter is offered only when the list says who created each agent; otherwise it is hidden.</summary>
    public static bool ShowFilter(bool legacy, CreatorsKnown creators) => !legacy && creators == CreatorsKnown.Yes;

    /// <summary>
    /// The rows that match the find box and the creator choice, in the list's usual order. When the
    /// app does not know the creators the choice is ignored, as the control is hidden.
    /// </summary>
    public static IReadOnlyList<AdminRow> Filter(IEnumerable<AdminRow> rows, string? text, CreatorFilter filter, CreatorsKnown creators)
    {
        var wanted = creators == CreatorsKnown.Yes ? filter : CreatorFilter.All;
        return AdminLogic.Filter(rows.Where(row => Matches(row, wanted)), text);
    }

    private static bool Matches(AdminRow row, CreatorFilter filter) => filter switch
    {
        CreatorFilter.ServicePrincipal => row.CreatorGroup == CreatorGroup.ServicePrincipal,
        CreatorFilter.Operator => row.CreatorGroup == CreatorGroup.Operator,
        _ => true
    };

    /// <summary>
    /// The line above Admin's Agents list. It counts every agent loaded, or says how many match of
    /// how many when the find box or the filter narrows the list; with the creators known it splits
    /// them by who made them; and it says when only some matching rows are on screen yet.
    /// </summary>
    public static string AgentsSummary(bool legacy, CreatorsKnown creators, IReadOnlyCollection<AdminRow> all, int matching, int showing)
    {
        if (legacy) return AdminFlow.LegacyAgents;
        var narrowed = matching != all.Count;
        return AdminFlow.AgentsSummary(false, matching, all) + CreatorCounts(creators, all, narrowed) + SummaryNote(creators) +
            StillToShow(showing, matching, narrowed);
    }

    /// <summary>" 31 made by service principals, 7 enrolled by an operator.", always of every agent loaded.</summary>
    private static string CreatorCounts(CreatorsKnown creators, IReadOnlyCollection<AdminRow> all, bool narrowed)
    {
        if (creators != CreatorsKnown.Yes || all.Count == 0) return string.Empty;
        var made = all.Count(row => row.CreatorGroup == CreatorGroup.ServicePrincipal);
        var enrolled = all.Count(row => row.CreatorGroup == CreatorGroup.Operator);
        var of = narrowed ? $"Of all {Number(all.Count)}: " : string.Empty;
        return $" {of}{Number(made)} made by {(made == 1 ? "a service principal" : "service principals")}, {Number(enrolled)} enrolled by an operator.";
    }

    /// <summary>Said only when some matching rows are not on screen yet.</summary>
    private static string StillToShow(int showing, int matching, bool narrowed) =>
        showing < matching
            ? $" Showing {Number(showing)} of the {Number(matching)} {(narrowed ? "that match" : "loaded")}; Show more for the rest."
            : string.Empty;

    /// <summary>
    /// Whether the find box's word names the agent's creator: anywhere in the Created by line (a
    /// service principal's name, "operator"), or the start of the id of the service principal that made it.
    /// </summary>
    internal static bool Mentions(AdminRow row, string word) =>
        row.CreatedBy.Contains(word, StringComparison.OrdinalIgnoreCase) ||
        row.CreatorId.StartsWith(word, StringComparison.OrdinalIgnoreCase);

    private static string Number(int value) => value.ToString(CultureInfo.InvariantCulture);
}
