namespace StruggleBusMonitor;

/// <summary>
/// The places on the Admin page. Each shows one panel, as each tab did before. Thirteen are listed;
/// <see cref="RemoveHost"/> is reached only from a host's details.
/// </summary>
public enum AdminPlace { Agents, Devices, ServicePrincipals, Enroll, Hosts, AddHost, WhoMayTask, SigningKeys, Access, Export, Tools, RemoveHost, People, BusStatus }

/// <summary>
/// What the app already knows about each place, without asking the bus again. Null means it does
/// not know yet, and the item then shows nothing rather than a zero.
/// </summary>
internal sealed record AdminFacts(
    int? ActiveAgents = null,
    int? Devices = null,
    int? ServicePrincipals = null,
    int? Hosts = null,
    int? HostsNeedingALook = null,
    int? Coordinators = null,
    int? SigningKeys = null,
    bool? Frozen = null,
    int? ActivePeople = null,
    string? BusVersion = null);

/// <summary>The short figure on the right of an item. Empty text shows nothing.</summary>
internal sealed record AdminFigure(string Text, bool IsWarning)
{
    public static readonly AdminFigure None = new(string.Empty, false);

    public static AdminFigure Count(int? count) => count is { } known ? new(known.ToString(System.Globalization.CultureInfo.InvariantCulture), false) : None;
}

/// <summary>One item in the Admin list. Its place, group and name never change; its figure does.</summary>
public sealed class AdminNavItem(AdminPlace place, string group, string label) : Notifier
{
    private string _figure = string.Empty;
    private bool _isWarning;

    public AdminPlace Place { get; } = place;
    public string Group { get; } = group;
    public string Label { get; } = label;

    /// <summary>The group's heading as shown, in capitals like the page's other labels. Screen readers are given <see cref="Group"/>.</summary>
    public string GroupHeading => Group.ToUpperInvariant();

    public string Figure => _figure;
    public bool IsWarning { get => _isWarning; private set => Set(ref _isWarning, value); }

    /// <summary>What a screen reader says for the item: its name, and its figure when it has one.</summary>
    public string AutomationName => AdminNavLogic.AutomationName(Label, Figure);

    internal void Show(AdminFigure figure)
    {
        IsWarning = figure.IsWarning;
        if (Set(ref _figure, figure.Text, nameof(Figure))) Raise(nameof(AutomationName));
    }

    public override string ToString() => AutomationName;
}

/// <summary>
/// The decisions behind the Admin page's list down the side: the groups and their order, each
/// item's figure and whether it is a warning, the "where you are" line, and when the list
/// becomes a drop-down. The window only shows what these return.
/// </summary>
internal static class AdminNavLogic
{
    public const string ThisBus = "This bus";
    public const string WhoIsOnTheBus = "Who is on the bus";
    public const string WorkerHosts = "Worker hosts";
    public const string KeepingItSafe = "Keeping it safe";
    public const string Records = "Records";

    /// <summary>The item chosen when the app starts.</summary>
    public const AdminPlace Default = AdminPlace.Agents;

    /// <summary>Below this width of the Admin page (in device-independent pixels), the list becomes a drop-down above the panel.</summary>
    public const double DropDownBelow = 720;

    private static readonly (string Group, (AdminPlace Place, string Label)[] Items)[] Layout =
    [
        (ThisBus, [(AdminPlace.BusStatus, "Bus status")]),
        (WhoIsOnTheBus, [(AdminPlace.Agents, "Agents"), (AdminPlace.People, "People"), (AdminPlace.Devices, "Devices"), (AdminPlace.ServicePrincipals, "Service principals"), (AdminPlace.Enroll, "Enroll someone new")]),
        (WorkerHosts, [(AdminPlace.Hosts, "Hosts"), (AdminPlace.AddHost, "Add a host"), (AdminPlace.WhoMayTask, "Who may task the hosts"), (AdminPlace.Tools, "Host tools")]),
        (KeepingItSafe, [(AdminPlace.SigningKeys, "Signing keys"), (AdminPlace.Access, "Access and freeze")]),
        (Records, [(AdminPlace.Export, "Export")])
    ];

    /// <summary>Places not in the list, each with its group, its name, and the item the list shows chosen while it is open.</summary>
    private static readonly (AdminPlace Place, string Group, string Label, AdminPlace ListedAs)[] Unlisted =
    [
        (AdminPlace.RemoveHost, WorkerHosts, "Remove a host", AdminPlace.Hosts)
    ];

    /// <summary>The item the list shows chosen for a place: itself, or for an unlisted place the one it is reached from.</summary>
    public static AdminPlace ListedAs(AdminPlace place) =>
        Unlisted.Where(item => item.Place == place).Select(item => item.ListedAs).DefaultIfEmpty(place).First();

    /// <summary>The group names, in the order they are shown.</summary>
    public static IReadOnlyList<string> Groups() => Layout.Select(group => group.Group).ToList();

    /// <summary>Every item, group by group, in the order they are shown.</summary>
    public static IReadOnlyList<AdminNavItem> Items() =>
        Layout.SelectMany(group => group.Items.Select(item => new AdminNavItem(item.Place, group.Group, item.Label))).ToList();

    public static string GroupOf(AdminPlace place) =>
        Unlisted.Where(item => item.Place == place).Select(item => item.Group).FirstOrDefault()
        ?? Layout.First(group => group.Items.Any(item => item.Place == place)).Group;

    public static string LabelOf(AdminPlace place) =>
        Unlisted.Where(item => item.Place == place).Select(item => item.Label).FirstOrDefault()
        ?? Layout.SelectMany(group => group.Items).First(item => item.Place == place).Label;

    /// <summary>The line above the panel's heading: "Admin > Who is on the bus".</summary>
    public static string WhereYouAre(AdminPlace place) => $"Admin > {GroupOf(place)}";

    public static string AutomationName(string label, string figure) => figure.Length == 0 ? label : $"{label}, {figure}";

    /// <summary>The figure an item shows, from what the app already knows. Places with nothing to count show nothing.</summary>
    public static AdminFigure Figure(AdminPlace place, AdminFacts facts) =>
        Figures.TryGetValue(place, out var figure) ? figure(facts) : AdminFigure.None;

    private static readonly Dictionary<AdminPlace, Func<AdminFacts, AdminFigure>> Figures = new()
    {
        [AdminPlace.Agents] = facts => AdminFigure.Count(facts.ActiveAgents),
        [AdminPlace.People] = facts => AdminFigure.Count(facts.ActivePeople),
        [AdminPlace.Devices] = facts => AdminFigure.Count(facts.Devices),
        [AdminPlace.ServicePrincipals] = facts => AdminFigure.Count(facts.ServicePrincipals),
        [AdminPlace.Hosts] = facts => HostsFigure(facts.Hosts, facts.HostsNeedingALook),
        [AdminPlace.WhoMayTask] = facts => AdminFigure.Count(facts.Coordinators),
        [AdminPlace.SigningKeys] = facts => AdminFigure.Count(facts.SigningKeys),
        [AdminPlace.Access] = facts => FreezeFigure(facts.Frozen),
        [AdminPlace.BusStatus] = facts => VersionFigure(facts.BusVersion)
    };

    /// <summary>The bus's version, as "0.2.90"; nothing until the app has read it.</summary>
    public static AdminFigure VersionFigure(string? version) =>
        string.IsNullOrWhiteSpace(version) ? AdminFigure.None : new(version, false);

    /// <summary>"2 need a look", in the warning colour, when any host does; otherwise how many hosts there are.</summary>
    public static AdminFigure HostsFigure(int? hosts, int? needingALook)
    {
        if (needingALook is > 0) return new($"{needingALook} need{(needingALook == 1 ? "s" : "")} a look", true);
        return AdminFigure.Count(hosts);
    }

    /// <summary>"frozen" is a warning: every agent is being refused. "open" is the usual state.</summary>
    public static AdminFigure FreezeFigure(bool? frozen) => frozen switch
    {
        true => new("frozen", true),
        false => new("open", false),
        _ => AdminFigure.None
    };

    /// <summary>Puts each item's figure up to date.</summary>
    public static void Show(IEnumerable<AdminNavItem> items, AdminFacts facts)
    {
        foreach (var item in items) item.Show(Figure(item.Place, facts));
    }

    /// <summary>A host needs a look when it is not marked, not responding, in a warning state, or reported a problem: as Admin, Hosts groups it.</summary>
    public static bool NeedsALook(HostRow row) => row.NeedsAttention;

    /// <summary>Hosts listed, and how many need a look; both unknown until the hosts were loaded.</summary>
    public static (int? Hosts, int? NeedingALook) HostCounts(bool loaded, IReadOnlyCollection<HostRow> rows) =>
        loaded ? (rows.Count, rows.Count(NeedsALook)) : (null, null);

    /// <summary>Agents that are active (enabled), once the lists were loaded.</summary>
    public static int? ActiveAgents(bool loaded, IEnumerable<AdminRow> rows) =>
        loaded ? rows.Count(row => row.State == "enabled") : null;

    /// <summary>
    /// Agents the fleet lets task the hosts: none when the bus holds no fleet, unknown when it
    /// holds one this app cannot read.
    /// </summary>
    public static int? Coordinators(bool held, bool unreadable, IReadOnlyCollection<FleetEntryRow> rows)
    {
        if (!held) return 0;
        return rows.Count == 0 && unreadable ? null : rows.Count(row => row.Kind == "coordinator");
    }

    /// <summary>Rows listed, once loaded from a bus that keeps the list. An older bus has no list to count.</summary>
    public static int? Listed(bool loaded, bool legacy, int count) => loaded && !legacy ? count : null;

    /// <summary>True when the page is too narrow for the list down the side. A width of zero means not laid out yet.</summary>
    public static bool UsesDropDown(double pageWidth) => pageWidth > 0 && pageWidth < DropDownBelow;

    /// <summary>
    /// The places whose panels carry their own inputs and reasons, so the shared audit reason is not
    /// shown on them. On Hosts neither action takes a typed reason: marking records its own, and
    /// adding to the fleet is a signed change.
    /// </summary>
    public static bool HasOwnInputs(AdminPlace place) =>
        place is AdminPlace.Enroll or AdminPlace.Export or AdminPlace.Hosts or AdminPlace.AddHost or AdminPlace.WhoMayTask or AdminPlace.SigningKeys or AdminPlace.Tools
            or AdminPlace.RemoveHost or AdminPlace.People or AdminPlace.BusStatus;

    /// <summary>The places that read the worker hosts: Hosts lists them, and Who may task the hosts compares their fleet serials with the fleet on the bus.</summary>
    public static bool ReadsHosts(AdminPlace place) => place is AdminPlace.Hosts or AdminPlace.WhoMayTask;

    /// <summary>The place a step of the setup checklist opens.</summary>
    public static AdminPlace ForSetupStep(string step) => step switch
    {
        SetupChecklistLogic.Security => AdminPlace.SigningKeys,
        SetupChecklistLogic.AddHost => AdminPlace.AddHost,
        _ => AdminPlace.WhoMayTask
    };
}
