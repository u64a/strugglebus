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

    [Fact]
    public void PrincipalNamesAreKeyedById()
    {
        var names = AgentCreatorLogic.PrincipalNames([new ManagedServicePrincipal("s1", "audit", "audit-", "enabled", 1, [])]);
        Assert.Equal("audit", names["s1"]);
    }

    private static ManagedAgent Agent(AgentCreator? creator, string name = "a") =>
        new("id-" + name, name, "", "", "enabled", 1, null, [], creator);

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
