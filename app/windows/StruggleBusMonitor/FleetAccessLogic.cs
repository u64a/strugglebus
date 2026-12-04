namespace StruggleBusMonitor;

/// <summary>One coordinator or host as the fleet on the bus lists it, for the list the operator removes from.</summary>
public sealed class FleetEntryRow
{
    public required string Kind { get; init; }
    public required string Name { get; init; }
    public string KindLabel => Kind == "coordinator" ? "MAY TASK THE HOSTS" : "WORKER HOST";
    public string RemoveLabel => Kind == "coordinator" ? "Take this away" : "Remove from the fleet";

    /// <summary>A host whose identity the bus says is retired: it can never take work again, so it should leave the fleet.</summary>
    public bool Retired { get; init; }

    /// <summary>The mark beside a retired host, or empty.</summary>
    public string RetiredLabel => Retired ? FleetAccessLogic.RetiredMark : string.Empty;

    /// <summary>Only a coordinator's entry can be changed here; a host's is its name and id, which never change.</summary>
    public bool CanChange => Kind == "coordinator";

    // What the fleet the app last read gives the coordinator, to fill the form with. The change itself
    // reads and verifies the fleet on the bus again, so nothing signed is built from these.
    public string Project { get; init; } = string.Empty;
    public string NotesRepo { get; init; } = string.Empty;
    public string NotesChannel { get; init; } = string.Empty;
    public IReadOnlyList<string> Repos { get; init; } = [];
}

/// <summary>An agent the operator could authorise, with what the bus knows about it.</summary>
public sealed class AgentChoice
{
    public required string Id { get; init; }
    public required string Name { get; init; }

    /// <summary>The agent's standing on the bus, shown before it is authorised.</summary>
    public string Identity { get; init; } = string.Empty;
}

/// <summary>What the operator filled in to authorise an agent.</summary>
internal sealed record AccessForm(AgentChoice? Agent, string Project, string NotesRepo, string NotesChannel, string Repos);

/// <summary>
/// "This agent may task the hosts", in the app: which agents can be chosen, what the operator is
/// told before signing, and the words for each change. An authorised agent (a coordinator) can
/// have every worker host run code in the repositories it is given, so the confirmation says so
/// in full and calls out any location that covers more than one repository.
/// </summary>
internal static class FleetAccessLogic
{
    public const string AuthoriseCaption = "Authorise an agent to task the hosts";
    public const string RemoveCaption = "Remove from the fleet";
    public const string ChooseAgent = "Choose the agent to authorise from the list first.";

    public const string NoRemotes =
        "This PC has no repository locations for the site yet. Fill in \"Repository locations the host may work in\" on Admin, Add a host first: an agent can only be given repositories inside them.";

    /// <summary>
    /// Removing an entry changes what hosts accept from now on; it does not stop anything at once.
    /// The levers that do are named so the operator reaches for the right one.
    /// </summary>
    public const string NotInstant =
        "This is not instant. Each host takes up the new fleet at its next check, and a task already running is not stopped. To stop an agent now: block or retire it on Admin, Agents, or freeze all agent access on Admin, Access.";

    private static readonly string[] HostSuffixes = [HostsLogic.HostSuffix];

    /// <summary>
    /// The agents that can be authorised: enabled on the bus, not a worker host, and not already
    /// in the fleet. A blocked or retired agent is never offered, and nothing is ever typed.
    /// </summary>
    public static IReadOnlyList<AgentChoice> Choices(IEnumerable<ManagedAgent> agents, IReadOnlyList<FleetAgent> fleet, DateTimeOffset now) =>
        agents
            .Where(agent => agent.State == "enabled" && !HostSuffixes.Any(suffix => agent.Name.EndsWith(suffix, StringComparison.Ordinal)))
            .Where(agent => !fleet.Any(listed => listed.Name == agent.Name || listed.Id == agent.Id))
            .OrderBy(agent => agent.Name, StringComparer.Ordinal)
            .Select(agent => new AgentChoice { Id = agent.Id, Name = agent.Name, Identity = Identity(agent, now) })
            .ToList();

    /// <summary>How many matches are put on screen. A bus can hold hundreds of agents; the operator types to narrow them.</summary>
    public const int ShownMatches = 8;

    public const string SearchHint = "Type part of the agent's name to find it.";

    /// <summary>
    /// The agents whose name holds what was typed, names that start with it first, at most
    /// <see cref="ShownMatches"/>. Nothing typed shows nothing: a list of every agent on a busy
    /// bus is no use to anyone.
    /// </summary>
    public static IReadOnlyList<AgentChoice> Matching(IReadOnlyList<AgentChoice> choices, string typed)
    {
        var wanted = typed.Trim();
        if (wanted.Length == 0) return [];
        return choices
            .Where(choice => choice.Name.Contains(wanted, StringComparison.OrdinalIgnoreCase))
            .OrderBy(choice => choice.Name.StartsWith(wanted, StringComparison.OrdinalIgnoreCase) ? 0 : 1)
            .ThenBy(choice => choice.Name, StringComparer.Ordinal)
            .Take(ShownMatches)
            .ToList();
    }

    /// <summary>What to say under the search box: how to start, that nothing matches, or that there are more than are shown.</summary>
    public static string SearchText(IReadOnlyList<AgentChoice> choices, string typed)
    {
        var wanted = typed.Trim();
        if (wanted.Length == 0) return $"{SearchHint} {choices.Count} enabled agent{(choices.Count == 1 ? "" : "s")} can be authorised.";
        var matches = choices.Count(choice => choice.Name.Contains(wanted, StringComparison.OrdinalIgnoreCase));
        return matches == 0
            ? $"No enabled agent has \"{wanted}\" in its name. A blocked or retired agent, a worker host, and an agent already in the fleet are not offered."
            : MatchesText(matches);
    }

    private static string MatchesText(int matches) => matches > ShownMatches
        ? $"Showing {ShownMatches} of {matches} matches. Keep typing to narrow them."
        : $"{matches} match{(matches == 1 ? "" : "es")}. Choose one.";

    /// <summary>What the bus knows of the agent, for the operator to recognise it by.</summary>
    internal static string Identity(ManagedAgent agent, DateTimeOffset now)
    {
        string[] parts =
        [
            agent.Name,
            $"id {agent.Id}",
            agent.State,
            FeedLogic.PresenceLabel(agent.LastSeenAt, now),
            OwnWord(agent)
        ];
        return string.Join("  ·  ", parts.Where(part => part.Length > 0));
    }

    /// <summary>
    /// The host and description an agent gave for itself. The bus does not check either, so they
    /// are marked as the agent's own word: the name, id and state are what the bus vouches for.
    /// </summary>
    private static string OwnWord(ManagedAgent agent)
    {
        string[] said = [agent.Host.Length > 0 ? $"runs on {agent.Host}" : string.Empty, agent.Description];
        var claims = string.Join("; ", said.Where(claim => claim.Length > 0));
        return claims.Length == 0 ? string.Empty : $"in its own words, not checked: {claims}";
    }

    public static IReadOnlyList<FleetEntryRow> Rows(IEnumerable<FleetAgent> fleet, IReadOnlyCollection<string>? retiredHosts = null) =>
        fleet.Where(agent => agent.Name is not null).Select(agent => Row(agent, retiredHosts?.Contains(agent.Name!) == true)).ToList();

    private static FleetEntryRow Row(FleetAgent agent, bool retired)
    {
        var values = CoordinatorValues.Of(agent);
        return new FleetEntryRow
        {
            Kind = agent.Kind, Name = agent.Name!, Retired = retired,
            Project = values.Project, NotesRepo = values.NotesRepo, NotesChannel = values.NotesChannel, Repos = values.Repos
        };
    }

    public const string RetiredMark = "retired: remove from the fleet";

    /// <summary>
    /// The names of the fleet's hosts whose identity the bus says is retired, matched by agent id.
    /// A retired identity can never take work again, so such a host is only a stale entry.
    /// </summary>
    public static IReadOnlyList<string> RetiredHosts(IEnumerable<FleetAgent> fleet, IEnumerable<ManagedAgent> agents)
    {
        var retired = agents.Where(agent => agent.State == "retired").Select(agent => agent.Id).ToHashSet(StringComparer.Ordinal);
        return fleet
            .Where(agent => agent is { Kind: "host", Name: not null, Id: not null } && retired.Contains(agent.Id))
            .Select(agent => agent.Name!)
            .ToList();
    }

    /// <summary>What the operator reads before a retired host is taken out of the fleet: exactly the lines removed.</summary>
    public static string RetiredHostText(string agentName, string table) => string.Join("\n",
    [
        $"Take the retired worker host {agentName} out of the fleet?",
        "",
        "The bus says its identity is retired, so it can never take work again. Only its entry in the signed fleet is left. Taking it out of the fleet does not free its identity: it stays retired on the bus and its name stays reserved.",
        "",
        "The next fleet is the one the bus holds with the serial raised by one and these lines removed:",
        table,
        "",
        "Every other byte is kept. You sign the change next, the usual way."
    ]);

    public static string RemovesRetired(string agentName) => $"removes retired worker host {agentName}";

    /// <summary>Added to the fleet's summary when it lists retired hosts.</summary>
    public static string RetiredSummary(int retired) => retired switch
    {
        0 => string.Empty,
        1 => " One of them is retired on the bus: remove it from the fleet.",
        _ => $" {retired} of them are retired on the bus: remove them from the fleet."
    };

    /// <summary>When the operator stops before a retired host's removal is signed.</summary>
    public static string RetiredStays(string agentName) =>
        $"Nothing was signed and the fleet was not changed. {agentName} stays listed, marked \"{RetiredMark}\", and can be taken out here at any time.";

    /// <summary>The fleet entry the form describes. Throws, in words, when no agent is chosen.</summary>
    public static CoordinatorEntry Entry(AccessForm form)
    {
        var agent = form.Agent ?? throw new InvalidOperationException(ChooseAgent);
        var values = Values(form);
        return new CoordinatorEntry(agent.Name, agent.Id, values.Project, values.NotesRepo, values.NotesChannel, values.Repos);
    }

    /// <summary>The four values the form holds, as they would be written. The agent chosen plays no part: a change keeps the agent.</summary>
    public static CoordinatorValues Values(AccessForm form) =>
        new(form.Project.Trim(), FleetAllowList.Typed(form.NotesRepo.Trim()), form.NotesChannel.Trim(), AddHostLogic.Addresses(form.Repos));

    /// <summary>The form filled with a coordinator's values, to change them.</summary>
    public static AccessForm FormFor(FleetEntryRow row) =>
        new(null, row.Project, row.NotesRepo, row.NotesChannel, string.Join(Environment.NewLine, row.Repos));

    public const string ChangeCaption = "Change what an agent may work in";
    public const string AuthoriseButton = "Authorise this agent to task the hosts";
    public const string ChangeButton = "Sign the change";

    public static string Changing(string agentName) =>
        $"Changing what {agentName} may work in. Edit the values below, then sign the change, or cancel to leave {agentName} as it is.";

    public static string Changes(string agentName) => $"changes what {agentName} may work in";

    /// <summary>
    /// What the operator reads before changing a coordinator: each value that changes, as it was
    /// and as it will be; that the agent can have every host run code in the repositories it will
    /// have; any location that covers more than one; and, when a location is taken away, that it
    /// is not taken away at once.
    /// </summary>
    public static string ChangeText(string agentName, CoordinatorValues old, CoordinatorValues next, int hosts, IReadOnlyList<string> broad)
    {
        // Compared as the hosts compare them, so a location respelled in other capitals is not called taken away.
        var kept = next.Repos.Select(FleetAllowList.Fold).ToHashSet(StringComparer.Ordinal);
        var removed = old.Repos.Where(repo => !kept.Contains(FleetAllowList.Fold(repo))).ToList();
        return string.Join("\n",
        [
            $"Change what {agentName} may work in?",
            "",
            .. Differences(old, next),
            "",
            $"After the change, {agentName} will be able to have ALL {hosts} worker host{(hosts == 1 ? "" : "s")} in the fleet run agent workers, which run code, in:",
            .. Located(next.Repos, broad),
            "",
            "Only give repositories to an agent you set up and whose instructions you control.",
            .. Removed(removed)
        ]);
    }

    /// <summary>Each of the four that changes, the old value first. Repositories are listed in full both times.</summary>
    private static IEnumerable<string> Differences(CoordinatorValues old, CoordinatorValues next) =>
    [
        .. FromTo("Project", old.Project, next.Project),
        .. FromTo("Notes repository", old.NotesRepo, next.NotesRepo),
        .. FromTo("Notes channel", old.NotesChannel, next.NotesChannel),
        .. ReposBefore(old.Repos, next.Repos)
    ];

    private static IEnumerable<string> FromTo(string what, string old, string next) =>
        old == next ? Array.Empty<string>() : [$"{what}: from {old} to {next}."];

    private static IEnumerable<string> ReposBefore(IReadOnlyList<string> old, IReadOnlyList<string> next) =>
        old.SequenceEqual(next, StringComparer.Ordinal)
            ? Array.Empty<string>()
            : ["Repositories it may have the hosts work in, before the change:", .. old.Select(repo => "  " + repo)];

    private static IEnumerable<string> Located(IReadOnlyList<string> repos, IReadOnlyList<string> broad) =>
        repos.Select(repo => "  " + repo + (broad.Contains(repo) ? "   <<< WARNING: every repository under this, now and later" : string.Empty));

    /// <summary>Taking a location away changes what hosts accept from their next check; the levers that act at once are named.</summary>
    private static IEnumerable<string> Removed(IReadOnlyList<string> removed)
    {
        if (removed.Count == 0) yield break;
        yield return "";
        yield return $"Taken away: {string.Join(", ", removed)}.";
        yield return NotInstant;
    }

    /// <summary>What the operator reads before authorising: who, on how many hosts, where, and what "broad" means.</summary>
    public static string AuthoriseText(CoordinatorEntry entry, AgentChoice agent, int hosts, IReadOnlyList<string> broad) => string.Join("\n",
    [
        $"Authorise {entry.AgentName} to task the worker hosts?",
        "",
        $"On the bus:  {agent.Identity}",
        "",
        $"{entry.AgentName} will be able to have ALL {hosts} worker host{(hosts == 1 ? "" : "s")} in the fleet run agent workers, which run code, in:",
        .. Located(entry.Repos, broad),
        "",
        $"Project: {entry.Project}.  Briefs are read from {entry.NotesRepo}, channel {entry.NotesChannel}.",
        "Which agent program a worker uses is chosen by each task, or by the host: it is not part of this.",
        "",
        "Only authorise an agent you set up and whose instructions you control. Taking this away later is not instant (see below).",
        "",
        NotInstant
    ]);

    public static string RemoveText(FleetEntryRow row) => string.Join("\n",
    [
        row.Kind == "coordinator"
            ? $"Take away {row.Name}'s authority to task the worker hosts?"
            : $"Remove worker host {row.Name} from the fleet? It stops taking work, and the other hosts stop counting it.",
        "",
        NotInstant
    ]);

    public static string Starts(string owner) =>
        owner.Trim().Length == 0 ? "starts this site's fleet, empty" : $"starts this site's fleet, empty, owned by {owner.Trim()}";

    public const string StartCaption = "Start this site's fleet";

    public const string StartText =
        "Start this site's fleet?\n\n" +
        "The bus holds no fleet and no worker host reports one, so this is a first fleet: serial 1, listing no hosts and no agents yet. " +
        "You then add each worker host on Admin, Add a host, and each agent that may task them here, one signed change at a time.\n\n" +
        "Your hardware key signs it and Windows Hello confirms before it is published.";

    public static string Authorises(string agentName) => $"authorises {agentName} to task the hosts";

    public static string Removes(FleetEntryRow row) =>
        row.Kind == "coordinator" ? $"takes away {row.Name}'s authority to task the hosts" : $"removes worker host {row.Name}";

    /// <summary>The words for a refusal, with a way forward that is not a dead end in the app.</summary>
    public static string RefusalText(FleetRefusedException refusal) =>
        refusal.Reason == FleetRefusal.HandEdited ? refusal.Message + " Or ask for help on #humans." : refusal.Message;

    /// <summary>What to do with a document saved for signing on a PC where the app cannot ask a key.</summary>
    public static string SavedText(string path, long serial, string change) => string.Join("\n",
    [
        $"Saved fleet serial {serial} ({change}) as {path}",
        $"Saved the signer lines this PC holds as {FleetJoinLogic.SignersPath(path)}",
        "",
        "1. Sign it with the site's hardware key (touch and PIN). From a checkout of the project:",
        $"   pwsh -File worker-host\\tools\\sign-config.ps1 -File \"{path}\" -Signers \"{FleetJoinLogic.SignersPath(path)}\" -KeyFile $HOME\\.ssh\\<your hardware key file>",
        "2. Then open " + FleetPublishLogic.AdvancedWhere + ", choose Publish a signed fleet document and pick the saved file.",
        "",
        "Nothing has been sent to the bus yet."
    ]);
}
