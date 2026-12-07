using System.ComponentModel;

namespace StruggleBusMonitor.Tests;

public class AdminNavLogicTests
{
    [Fact]
    public void ThePlacesSitInFiveGroupsInOrder()
    {
        var items = AdminNavLogic.Items();

        Assert.Equal(["This bus", "Who is on the bus", "Worker hosts", "Keeping it safe", "Records"], AdminNavLogic.Groups());
        Assert.Equal(
            [
                ("This bus", "Bus status"),
                ("Who is on the bus", "Agents"), ("Who is on the bus", "People"), ("Who is on the bus", "Devices"), ("Who is on the bus", "Service principals"), ("Who is on the bus", "Enroll someone new"),
                ("Worker hosts", "Hosts"), ("Worker hosts", "Add a host"), ("Worker hosts", "Who may task the hosts"), ("Worker hosts", "Host tools"),
                ("Keeping it safe", "Signing keys"), ("Keeping it safe", "Access and freeze"),
                ("Records", "Export")
            ],
            items.Select(item => (item.Group, item.Label)));
        Assert.Equal(Enum.GetValues<AdminPlace>().Where(place => place != AdminPlace.RemoveHost), items.Select(item => item.Place).Order());
        Assert.Equal("THIS BUS", items[0].GroupHeading);
        Assert.Equal("WORKER HOSTS", items[6].GroupHeading);
        Assert.Equal(AdminPlace.Agents, AdminNavLogic.Default);
    }

    [Fact]
    public void RemovingAHostIsReachedFromHostsAndShowsHostsChosen()
    {
        Assert.Equal(AdminPlace.Hosts, AdminNavLogic.ListedAs(AdminPlace.RemoveHost));
        Assert.Equal(AdminPlace.Devices, AdminNavLogic.ListedAs(AdminPlace.Devices));
    }

    [Theory]
    [InlineData(AdminPlace.RemoveHost, "Admin > Worker hosts", "Remove a host")]
    [InlineData(AdminPlace.Agents, "Admin > Who is on the bus", "Agents")]
    [InlineData(AdminPlace.People, "Admin > Who is on the bus", "People")]
    [InlineData(AdminPlace.Enroll, "Admin > Who is on the bus", "Enroll someone new")]
    [InlineData(AdminPlace.WhoMayTask, "Admin > Worker hosts", "Who may task the hosts")]
    [InlineData(AdminPlace.SigningKeys, "Admin > Keeping it safe", "Signing keys")]
    [InlineData(AdminPlace.Tools, "Admin > Worker hosts", "Host tools")]
    [InlineData(AdminPlace.Export, "Admin > Records", "Export")]
    [InlineData(AdminPlace.BusStatus, "Admin > This bus", "Bus status")]
    public void TheLineAboveTheHeadingSaysWhereYouAre(AdminPlace place, string where, string label)
    {
        Assert.Equal(where, AdminNavLogic.WhereYouAre(place));
        Assert.Equal(label, AdminNavLogic.LabelOf(place));
    }

    [Fact]
    public void NothingKnownShowsNothingRatherThanAZero()
    {
        var facts = new AdminFacts();

        Assert.All(Enum.GetValues<AdminPlace>(), place => Assert.Equal(AdminFigure.None, AdminNavLogic.Figure(place, facts)));
    }

    [Fact]
    public void EachCountComesFromWhatTheAppKnows()
    {
        var facts = new AdminFacts(ActiveAgents: 38, Devices: 3, ServicePrincipals: 6, Hosts: 2, HostsNeedingALook: 0, Coordinators: 2, SigningKeys: 0, Frozen: false, ActivePeople: 2);

        Assert.Equal(new AdminFigure("38", false), AdminNavLogic.Figure(AdminPlace.Agents, facts));
        Assert.Equal(new AdminFigure("2", false), AdminNavLogic.Figure(AdminPlace.People, facts));
        Assert.Equal(new AdminFigure("3", false), AdminNavLogic.Figure(AdminPlace.Devices, facts));
        Assert.Equal(new AdminFigure("6", false), AdminNavLogic.Figure(AdminPlace.ServicePrincipals, facts));
        Assert.Equal(new AdminFigure("2", false), AdminNavLogic.Figure(AdminPlace.Hosts, facts));
        Assert.Equal(new AdminFigure("2", false), AdminNavLogic.Figure(AdminPlace.WhoMayTask, facts));
        Assert.Equal(new AdminFigure("0", false), AdminNavLogic.Figure(AdminPlace.SigningKeys, facts));
        Assert.Equal(new AdminFigure("open", false), AdminNavLogic.Figure(AdminPlace.Access, facts));
        Assert.Equal(AdminFigure.None, AdminNavLogic.Figure(AdminPlace.Enroll, facts));
        Assert.Equal(AdminFigure.None, AdminNavLogic.Figure(AdminPlace.AddHost, facts));
        Assert.Equal(AdminFigure.None, AdminNavLogic.Figure(AdminPlace.Export, facts));
        Assert.Equal(AdminFigure.None, AdminNavLogic.Figure(AdminPlace.BusStatus, facts with { BusVersion = " " }));
        Assert.Equal(new AdminFigure("0.2.90", false), AdminNavLogic.Figure(AdminPlace.BusStatus, facts with { BusVersion = "0.2.90" }));
    }

    [Fact]
    public void HostsThatNeedALookAndAFreezeAreWarnings()
    {
        Assert.Equal(new AdminFigure("2 need a look", true), AdminNavLogic.HostsFigure(5, 2));
        Assert.Equal(new AdminFigure("1 needs a look", true), AdminNavLogic.HostsFigure(5, 1));
        Assert.Equal(new AdminFigure("5", false), AdminNavLogic.HostsFigure(5, 0));
        Assert.Equal(AdminFigure.None, AdminNavLogic.HostsFigure(null, null));
        Assert.Equal(new AdminFigure("frozen", true), AdminNavLogic.FreezeFigure(true));
        Assert.Equal(AdminFigure.None, AdminNavLogic.FreezeFigure(null));
    }

    [Fact]
    public void AnItemsFigureIsInItsScreenReaderName()
    {
        var item = AdminNavLogic.Items().Single(candidate => candidate.Place == AdminPlace.Hosts);
        var changed = new List<string?>();
        ((INotifyPropertyChanged)item).PropertyChanged += (_, e) => changed.Add(e.PropertyName);

        Assert.Equal("Hosts", item.AutomationName);
        AdminNavLogic.Show([item], new AdminFacts(Hosts: 4, HostsNeedingALook: 2));

        Assert.Equal(("2 need a look", true), (item.Figure, item.IsWarning));
        Assert.Equal("Hosts, 2 need a look", item.AutomationName);
        Assert.Equal("Hosts, 2 need a look", item.ToString());
        Assert.Equal(["IsWarning", "Figure", "AutomationName"], changed);

        changed.Clear();
        item.Show(new AdminFigure("2 need a look", true));
        Assert.Empty(changed);
    }

    [Fact]
    public void AHostNeedsALookWhenSilentWarnedOrAlerting()
    {
        HostRow Row(string tone, string alerts = "") => new() { Name = "h", StateLabel = "S", Tone = tone, Alerts = alerts };
        HostRow[] rows = [Row("Ok"), Row("Off"), Row("Warn"), Row("Ok", "low disk")];

        Assert.Equal([false, true, true, true], rows.Select(AdminNavLogic.NeedsALook));
        Assert.Equal(((int?)4, (int?)3), AdminNavLogic.HostCounts(true, rows));
        Assert.Equal(((int?)null, (int?)null), AdminNavLogic.HostCounts(false, rows));
    }

    [Fact]
    public void CountsAreUnknownUntilLoaded()
    {
        AdminRow Agent(string state) => new() { Kind = AdminRowKind.Agent, Id = state, Name = state, State = state };
        AdminRow[] agents = [Agent("enabled"), Agent("enabled"), Agent("blocked"), Agent("retired")];

        Assert.Equal(2, AdminNavLogic.ActiveAgents(true, agents));
        Assert.Null(AdminNavLogic.ActiveAgents(false, agents));
        Assert.Equal(3, AdminNavLogic.Listed(true, false, 3));
        Assert.Null(AdminNavLogic.Listed(true, true, 1));
        Assert.Null(AdminNavLogic.Listed(false, false, 3));
    }

    [Fact]
    public void CoordinatorsAreCountedOnlyFromAFleetTheAppCouldRead()
    {
        FleetEntryRow Entry(string kind) => new() { Kind = kind, Name = kind };
        FleetEntryRow[] fleet = [Entry("coordinator"), Entry("host"), Entry("coordinator")];

        Assert.Equal(2, AdminNavLogic.Coordinators(true, false, fleet));
        Assert.Equal(0, AdminNavLogic.Coordinators(false, false, []));
        Assert.Null(AdminNavLogic.Coordinators(true, true, []));
        Assert.Equal(2, AdminNavLogic.Coordinators(true, true, fleet));
    }

    [Theory]
    [InlineData(0, false)]
    [InlineData(500, true)]
    [InlineData(719.5, true)]
    [InlineData(720, false)]
    [InlineData(1200, false)]
    public void ANarrowPageUsesTheDropDown(double width, bool dropDown) =>
        Assert.Equal(dropDown, AdminNavLogic.UsesDropDown(width));

    [Fact]
    public void OnlyThePanelsWhoseActionsTakeTheTypedReasonShareTheAuditReason() =>
        Assert.Equal(
            [AdminPlace.Agents, AdminPlace.Devices, AdminPlace.ServicePrincipals, AdminPlace.Access],
            Enum.GetValues<AdminPlace>().Where(place => !AdminNavLogic.HasOwnInputs(place)));

    [Fact]
    public void HostsAndWhoMayTaskTheHostsBothReadTheHosts() =>
        Assert.Equal([AdminPlace.Hosts, AdminPlace.WhoMayTask], Enum.GetValues<AdminPlace>().Where(AdminNavLogic.ReadsHosts));

    [Fact]
    public void ASetupStepOpensTheSamePanelAsBefore()
    {
        Assert.Equal(AdminPlace.SigningKeys, AdminNavLogic.ForSetupStep(SetupChecklistLogic.Security));
        Assert.Equal(AdminPlace.AddHost, AdminNavLogic.ForSetupStep(SetupChecklistLogic.AddHost));
        Assert.Equal(AdminPlace.WhoMayTask, AdminNavLogic.ForSetupStep(SetupChecklistLogic.Fleet));
    }
}
