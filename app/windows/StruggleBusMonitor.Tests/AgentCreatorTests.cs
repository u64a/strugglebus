using System.Net;
using System.Text.Json;

namespace StruggleBusMonitor.Tests;

/// <summary>Who created each agent: the words, and how the list is fetched on new and older buses.</summary>
public sealed class AgentCreatorTests
{
    private static readonly IReadOnlyDictionary<string, string> Names = new Dictionary<string, string> { ["spn-1"] = "nightly-audit" };

    [Theory]
    [InlineData("spn", "spn-1", "Service principal: nightly-audit", "The service principal nightly-audit created this agent. Its id is spn-1.")]
    [InlineData("spn", "0123456789abcdef", "Service principal: 01234567…", "A service principal created this agent. It is not in Admin's list of service principals; its id is 0123456789abcdef.")]
    [InlineData("spn", "short", "Service principal: short", "A service principal created this agent. It is not in Admin's list of service principals; its id is short.")]
    [InlineData("spn", null, "Service principal", "A service principal created this agent. The bus did not say which one.")]
    [InlineData("local-admin", "local-cli", "Operator enrollment", "An operator enrolled this agent on the bus's own computer (local admin).")]
    [InlineData("remote-admin", "device-1", "Operator enrollment", "An operator enrolled this agent from another computer or device (remote admin).")]
    [InlineData("system", null, "The bus itself", "The bus created this agent for its own use.")]
    [InlineData(null, null, "Not recorded", "The bus holds no record of who created this agent.")]
    [InlineData("robot", "r1", "Other: robot", "The bus recorded a kind of creator this app does not know: robot.")]
    public void EachKindOfCreatorIsSaidInWords(string? type, string? id, string label, string detail) =>
        Assert.Equal(new CreatorWords(label, detail), AgentCreatorLogic.Describe(new AgentCreator(type, id), Names));

    [Fact]
    public void AnAgentFromThePlainListSaysNothingAboutItsCreator()
    {
        Assert.Equal(AgentCreatorLogic.Unknown, AgentCreatorLogic.Describe(null, Names));
        Assert.Equal("Service principal: spn-1", AgentCreatorLogic.Describe(new AgentCreator("spn", "spn-1"), null).Label);
        var row = AdminLogic.AgentRow(Agent(creator: null), DateTimeOffset.UnixEpoch);
        Assert.Equal((false, "", ""), (row.HasCreatedBy, row.CreatedBy, row.CreatedByDetail));
    }

    [Fact]
    public void AnAgentRowCarriesItsCreatorAndTheFilterFindsIt()
    {
        var made = AdminLogic.AgentRow(Agent(new AgentCreator("spn", "spn-1")), DateTimeOffset.UnixEpoch, Names);
        var enrolled = AdminLogic.AgentRow(Agent(new AgentCreator("local-admin", "local-cli"), name: "b"), DateTimeOffset.UnixEpoch);

        Assert.Equal((true, "Service principal: nightly-audit"), (made.HasCreatedBy, made.CreatedBy));
        Assert.Equal([made], AdminLogic.Filter([made, enrolled], "nightly"));
        Assert.Equal([enrolled], AdminLogic.Filter([made, enrolled], "operator enrollment"));
    }

    [Fact]
    public void OnlyAnOlderBusAddsANoteToTheSummary()
    {
        Assert.Equal(" Created by: Needs bus 0.2.79.", AgentCreatorLogic.SummaryNote(CreatorsKnown.BusTooOld));
        Assert.Equal("", AgentCreatorLogic.SummaryNote(CreatorsKnown.Yes));
        Assert.Equal("", AgentCreatorLogic.SummaryNote(CreatorsKnown.NoOperatorAccess));
    }

    // ---- Finding, filtering and counting by creator -------------------------------------------

    private static readonly IReadOnlyDictionary<string, string> TwoNames =
        new Dictionary<string, string> { ["spn-1"] = "nightly-audit", ["0a1b2c3d4e5f"] = "old-builder" };

    /// <summary>Two agents made by service principals (one of them retired), and one each for the other kinds of creator.</summary>
    private static AdminRow[] Mixed() =>
    [
        AdminLogic.AgentRow(Agent(new AgentCreator("spn", "spn-1"), name: "audit-1"), DateTimeOffset.UnixEpoch, TwoNames),
        AdminLogic.AgentRow(Agent(new AgentCreator("spn", "9f8e7d6c5b4a"), name: "stray-1", state: "retired"), DateTimeOffset.UnixEpoch, TwoNames),
        AdminLogic.AgentRow(Agent(new AgentCreator("remote-admin", "device-1"), name: "desk"), DateTimeOffset.UnixEpoch, TwoNames),
        AdminLogic.AgentRow(Agent(new AgentCreator("system", null), name: "bus-self"), DateTimeOffset.UnixEpoch, TwoNames),
        AdminLogic.AgentRow(Agent(new AgentCreator(null, null), name: "unknown"), DateTimeOffset.UnixEpoch, TwoNames),
        AdminLogic.AgentRow(Agent(new AgentCreator("robot", "r1"), name: "robot"), DateTimeOffset.UnixEpoch, TwoNames)
    ];

    private static string[] NamesOf(IEnumerable<AdminRow> rows) => rows.Select(row => row.Name).ToArray();

    [Theory]
    [InlineData(CreatorFilter.All, new[] { "audit-1", "bus-self", "desk", "robot", "unknown", "stray-1" })]
    [InlineData(CreatorFilter.ServicePrincipal, new[] { "audit-1", "stray-1" })]
    [InlineData(CreatorFilter.Operator, new[] { "bus-self", "desk", "robot", "unknown" })]
    public void EachFilterChoiceKeepsItsAgentsAndEveryAgentIsInExactlyOneOfTheLastTwo(CreatorFilter filter, string[] names)
    {
        Assert.Equal(names, NamesOf(AgentCreatorLogic.Filter(Mixed(), null, filter, CreatorsKnown.Yes)));
        Assert.All(Mixed(), row => Assert.NotEqual(CreatorGroup.Unknown, row.CreatorGroup));
    }

    [Theory]
    [InlineData("nightly-audit", new[] { "audit-1" })]
    [InlineData("NIGHTLY", new[] { "audit-1" })]
    [InlineData("9f8e7d", new[] { "stray-1" })]
    [InlineData("9f8e7d6c5b4a", new[] { "stray-1" })]
    [InlineData("spn-1", new[] { "audit-1" })]
    [InlineData("operator", new[] { "desk" })]
    [InlineData("desk", new[] { "desk" })]
    [InlineData("device-1", new string[0])]
    public void TheFindBoxMatchesAServicePrincipalsNameOrTheStartOfItsId(string text, string[] names) =>
        Assert.Equal(names, NamesOf(AgentCreatorLogic.Filter(Mixed(), text, CreatorFilter.All, CreatorsKnown.Yes)));

    [Fact]
    public void TheIdIsMatchedOnlyFromItsStart() =>
        Assert.Empty(AgentCreatorLogic.Filter(Mixed(), "5b4a", CreatorFilter.All, CreatorsKnown.Yes));

    [Fact]
    public void TheFindBoxTheFilterAndShowRetiredCombine()
    {
        var withRetired = Mixed();
        var withoutRetired = withRetired.Where(row => row.State != "retired").ToArray();

        Assert.Equal(["stray-1"], NamesOf(AgentCreatorLogic.Filter(withRetired, "stray", CreatorFilter.ServicePrincipal, CreatorsKnown.Yes)));
        Assert.Empty(AgentCreatorLogic.Filter(withoutRetired, "stray", CreatorFilter.ServicePrincipal, CreatorsKnown.Yes));
        Assert.Empty(AgentCreatorLogic.Filter(withRetired, "stray", CreatorFilter.Operator, CreatorsKnown.Yes));
        Assert.Equal(["audit-1"], NamesOf(AgentCreatorLogic.Filter(withoutRetired, "service principal", CreatorFilter.ServicePrincipal, CreatorsKnown.Yes)));
    }

    [Theory]
    [InlineData(CreatorsKnown.NoOperatorAccess)]
    [InlineData(CreatorsKnown.BusTooOld)]
    public void WhenTheCreatorsAreUnknownTheFilterIsHiddenAndIgnored(CreatorsKnown creators)
    {
        AdminRow[] rows = [AdminLogic.AgentRow(Agent(null, name: "a"), DateTimeOffset.UnixEpoch), AdminLogic.AgentRow(Agent(null, name: "b"), DateTimeOffset.UnixEpoch)];

        Assert.False(AgentCreatorLogic.ShowFilter(false, creators));
        Assert.Equal(CreatorGroup.Unknown, rows[0].CreatorGroup);
        Assert.Equal(["a", "b"], NamesOf(AgentCreatorLogic.Filter(rows, null, CreatorFilter.ServicePrincipal, creators)));
        Assert.Equal("2 agents." + AgentCreatorLogic.SummaryNote(creators), AgentCreatorLogic.AgentsSummary(false, creators, rows, 2, 2));
    }

    [Fact]
    public void TheFilterIsShownOnlyWhenTheCreatorsAreKnownOnABusThatListsAgents()
    {
        Assert.True(AgentCreatorLogic.ShowFilter(false, CreatorsKnown.Yes));
        Assert.False(AgentCreatorLogic.ShowFilter(true, CreatorsKnown.Yes));
    }

    [Fact]
    public void TheSummaryCountsWhoMadeTheAgents()
    {
        var rows = Mixed();
        Assert.Equal("6 agents, 1 no longer active. 2 made by service principals, 4 enrolled by an operator.",
            AgentCreatorLogic.AgentsSummary(false, CreatorsKnown.Yes, rows, 6, 6));
        Assert.Equal("1 agent. 1 made by a service principal, 0 enrolled by an operator.",
            AgentCreatorLogic.AgentsSummary(false, CreatorsKnown.Yes, rows.Take(1).ToArray(), 1, 1));
        Assert.Equal("No agents.", AgentCreatorLogic.AgentsSummary(false, CreatorsKnown.Yes, [], 0, 0));
    }

    [Fact]
    public void WhenTheListIsNarrowedTheSummarySaysHowManyOfHowMany() =>
        Assert.Equal("2 of 6 agents match. Of all 6: 2 made by service principals, 4 enrolled by an operator.",
            AgentCreatorLogic.AgentsSummary(false, CreatorsKnown.Yes, Mixed(), 2, 2));

    [Fact]
    public void TheSummarySaysWhenMoreAreStillToShow()
    {
        var rows = Mixed();
        Assert.Equal("6 agents, 1 no longer active. 2 made by service principals, 4 enrolled by an operator. Showing 4 of the 6 loaded; Show more for the rest.",
            AgentCreatorLogic.AgentsSummary(false, CreatorsKnown.Yes, rows, 6, 4));
        Assert.Equal("5 of 6 agents match. Of all 6: 2 made by service principals, 4 enrolled by an operator. Showing 3 of the 5 that match; Show more for the rest.",
            AgentCreatorLogic.AgentsSummary(false, CreatorsKnown.Yes, rows, 5, 3));
        AdminRow[] unknowing = [AdminLogic.AgentRow(Agent(null, name: "a"), DateTimeOffset.UnixEpoch), AdminLogic.AgentRow(Agent(null, name: "b"), DateTimeOffset.UnixEpoch)];
        Assert.Equal("2 agents. Created by: Needs bus 0.2.79. Showing 1 of the 2 loaded; Show more for the rest.",
            AgentCreatorLogic.AgentsSummary(false, CreatorsKnown.BusTooOld, unknowing, 2, 1));
    }

    [Fact]
    public void AnOlderBusKeepsItsOwnSummary() =>
        Assert.Equal(AdminFlow.LegacyAgents, AgentCreatorLogic.AgentsSummary(true, CreatorsKnown.Yes, Mixed(), 6, 6));

    [Fact]
    public void TheChoicesAreSaidInWords()
    {
        Assert.Equal(["All", "Made by a service principal", "Enrolled by an operator"], AgentCreatorLogic.FilterChoices.Select(choice => choice.ToString()));
        Assert.All(AgentCreatorLogic.FilterChoices, choice => Assert.Equal((choice.Label, ""), (choice.AutomationName, choice.Figure)));
        Assert.Equal("", AgentCreatorLogic.PrincipalId(new AgentCreator("remote-admin", "device-1")));
        Assert.Equal("", AgentCreatorLogic.PrincipalId(null));
    }

    [Fact]
    public void PrincipalNamesAreKeyedById()
    {
        var names = AgentCreatorLogic.PrincipalNames([new ManagedServicePrincipal("s1", "audit", "audit-", "enabled", 1, [])]);
        Assert.Equal("audit", names["s1"]);
    }

    private static ManagedAgent Agent(AgentCreator? creator, string name = "a", string state = "enabled") =>
        new("id-" + name, name, "", "", state, 1, null, [], creator);

    // ---- Fetching ----------------------------------------------------------------------------

    private const string WithCreators = """
        [{"id":"a1","name":"one","state":"enabled","credential_epoch":1,"creator_principal_type":"spn","creator_principal_id":"spn-1"},
         {"id":"a2","name":"two","state":"enabled","credential_epoch":1,"creator_principal_type":null,"creator_principal_id":null}]
        """;

    [Fact]
    public async Task WithOperatorAccessTheListIsPostedWithTheGrantInTheBody()
    {
        var harness = new BusHarness();
        var api = harness.Enrolled(withGrant: true);
        harness.Bus.Json(WithCreators);

        var list = await api.GetManagedAgentsWithCreatorsAsync(includeRetired: true, operatorAccess: true, CancellationToken.None);

        Assert.Equal(CreatorsKnown.Yes, list.Creators);
        Assert.Equal([new AgentCreator("spn", "spn-1"), new AgentCreator(null, null)], list.Agents.Select(agent => agent.Creator));
        var request = Assert.Single(harness.Bus.Requests);
        Assert.Equal(("POST", "/api/mobile/admin/agents?state=all&limit=200"), (request.Method, request.PathAndQuery));
        Assert.DoesNotContain("grant", request.Url.ToString(), StringComparison.OrdinalIgnoreCase);
        using var body = JsonDocument.Parse(request.Body!);
        Assert.Equal("grant-secret", body.RootElement.GetProperty("grant_secret").GetString());
    }

    [Fact]
    public async Task TheOperatorsListFollowsPagesAsThePlainOneDoes()
    {
        var harness = new BusHarness();
        var api = harness.Enrolled(withGrant: true);
        var fullPage = Enumerable.Range(0, BusApi.ManagedPageSize)
            .Select(index => new { id = $"id-{index:000}", name = $"agent {index:000}", state = "enabled", credential_epoch = 1, creator_principal_type = "system" });
        harness.Bus.Json(JsonSerializer.Serialize(fullPage)).Json("[]");

        var list = await api.GetManagedAgentsWithCreatorsAsync(includeRetired: false, operatorAccess: true, CancellationToken.None);

        Assert.Equal(BusApi.ManagedPageSize, list.Agents.Count);
        Assert.Equal(
            ["/api/mobile/admin/agents?state=managed&limit=200", "/api/mobile/admin/agents?state=managed&limit=200&after=agent%20199"],
            harness.Bus.Requests.Select(request => request.PathAndQuery));
        Assert.All(harness.Bus.Requests, request => Assert.Equal("POST", request.Method));
    }

    [Fact]
    public async Task WithoutOperatorAccessThePlainListIsUsedAndHasNoCreators()
    {
        var harness = new BusHarness();
        var api = harness.Enrolled();
        harness.Bus.Json(WithCreators);

        var list = await api.GetManagedAgentsWithCreatorsAsync(includeRetired: false, operatorAccess: false, CancellationToken.None);

        Assert.Equal(CreatorsKnown.NoOperatorAccess, list.Creators);
        Assert.All(list.Agents, agent => Assert.Null(agent.Creator));
        Assert.Equal("GET", Assert.Single(harness.Bus.Requests).Method);
    }

    [Theory]
    [InlineData(HttpStatusCode.Forbidden, """{"detail":"route declares no capability"}""")]
    [InlineData(HttpStatusCode.MethodNotAllowed, """{"detail":"Method Not Allowed"}""")]
    [InlineData(HttpStatusCode.NotFound, """{"detail":"Not Found"}""")]
    public async Task AnOlderBusIsAskedWithTheGetForTheRestOfTheSession(HttpStatusCode refusal, string body)
    {
        var harness = new BusHarness();
        var api = harness.Enrolled(withGrant: true);
        harness.Bus.Json(body, refusal).Json(WithCreators).Json(WithCreators);

        var first = await api.GetManagedAgentsWithCreatorsAsync(includeRetired: false, operatorAccess: true, CancellationToken.None);
        var second = await api.GetManagedAgentsWithCreatorsAsync(includeRetired: false, operatorAccess: true, CancellationToken.None);

        Assert.Equal((CreatorsKnown.BusTooOld, CreatorsKnown.BusTooOld), (first.Creators, second.Creators));
        Assert.All(first.Agents.Concat(second.Agents), agent => Assert.Null(agent.Creator));
        Assert.Equal(["POST", "GET", "GET"], harness.Bus.Requests.Select(request => request.Method));
    }

    [Fact]
    public async Task ARefusedGrantIsReportedNotTakenForAnOlderBus()
    {
        var harness = new BusHarness();
        var api = harness.Enrolled(withGrant: true);
        harness.Bus.Json("""{"detail":"write grant is not valid"}""", HttpStatusCode.Unauthorized);

        await Assert.ThrowsAsync<BusApiException>(() =>
            api.GetManagedAgentsWithCreatorsAsync(includeRetired: false, operatorAccess: true, CancellationToken.None));
        Assert.Equal("POST", Assert.Single(harness.Bus.Requests).Method);
    }

    [Fact]
    public async Task EnrollingAgainAsksTheNewBusWithThePostOnceMore()
    {
        var harness = new BusHarness();
        var api = harness.Enrolled(withGrant: true);
        harness.Bus.Json("""{"detail":"route declares no capability"}""", HttpStatusCode.Forbidden).Json("[]");
        await api.GetManagedAgentsWithCreatorsAsync(includeRetired: false, operatorAccess: true, CancellationToken.None);

        harness.Bus.Json("""{"credential_secret":"new-credential","device_id":"device-1","device_label":"Test PC"}""");
        await api.EnrollAsync(BusHarness.EnrollmentPayload(), CancellationToken.None);
        harness.Bus.Json(WithCreators);
        var list = await api.GetManagedAgentsWithCreatorsAsync(includeRetired: false, operatorAccess: true, CancellationToken.None);

        Assert.Equal(CreatorsKnown.Yes, list.Creators);
        Assert.Equal("POST", harness.Bus.Requests[^1].Method);
    }
}
