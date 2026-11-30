namespace StruggleBusMonitor;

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
}
