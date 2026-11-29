using System.IO;
using System.Text;
using System.Text.Json;

namespace StruggleBusMonitor.Tests;

/// <summary>
/// Authorising and removing coordinators, and removing hosts, against the vectors shared with the
/// worker host (contracts/fleet/compose/coordinators.json and not-a-fleet.json).
/// </summary>
public sealed class FleetAllowListVectorTests
{
    private static readonly string Folder = Path.Combine(AppContext.BaseDirectory, "Contracts", "fleet", "compose");

    private static string Read(string name) => new UTF8Encoding(false, true).GetString(File.ReadAllBytes(Path.Combine(Folder, name)));

    private static JsonElement Coordinators() => JsonDocument.Parse(Read("coordinators.json")).RootElement;

    private static JsonElement NotAFleet() => JsonDocument.Parse(Read("not-a-fleet.json")).RootElement;

    public static TheoryData<string> Cases() => new(Coordinators().GetProperty("cases").EnumerateArray().Select(entry => entry.GetProperty("name").GetString()!));

    private static readonly Dictionary<FleetRefusal, string> Names = new()
    {
        [FleetRefusal.SerialLine] = "serial-line", [FleetRefusal.UnknownKey] = "unknown-key", [FleetRefusal.DuplicateAgent] = "duplicate-agent",
        [FleetRefusal.HostListed] = "host-listed", [FleetRefusal.SerialMismatch] = "serial-mismatch", [FleetRefusal.SerialAhead] = "serial-ahead",
        [FleetRefusal.UnsafeChar] = "unsafe-char", [FleetRefusal.BadValue] = "bad-value", [FleetRefusal.OutsideRemotes] = "outside-remotes",
        [FleetRefusal.NotListed] = "not-listed", [FleetRefusal.LastCoordinator] = "last-coordinator", [FleetRefusal.HandEdited] = "hand-edited",
        [FleetRefusal.FleetExists] = "fleet-exists", [FleetRefusal.Unchanged] = "unchanged"
    };

    private static string Vector(FleetRefusedException refusal) =>
        "refuse:" + Names[refusal.Reason] + (refusal.Field is null ? string.Empty : ":" + refusal.Field);

    private static List<string> Texts(JsonElement list) => list.EnumerateArray().Select(value => value.GetString()!).ToList();

    private static CoordinatorEntry Entry(JsonElement entry) => new(
        entry.GetProperty("agent_name").GetString()!, entry.GetProperty("agent_id").GetString()!, entry.GetProperty("project").GetString()!,
        entry.GetProperty("notes_repo").GetString()!, entry.GetProperty("notes_channel").GetString()!, Texts(entry.GetProperty("repos")),
        entry.TryGetProperty("default_engine", out var engine) ? engine.GetString() : null);  // optional (PR 97)

    [Theory]
    [MemberData(nameof(Cases))]
    public void EachSharedCaseGivesItsExactBytesOrItsRefusal(string name)
    {
        var root = Coordinators();
        var entry = root.GetProperty("cases").EnumerateArray().Single(candidate => candidate.GetProperty("name").GetString() == name);
        var current = Read(entry.GetProperty("current").GetString()!);
        var busSerial = entry.GetProperty("bus_serial").GetInt64();
        var reported = entry.GetProperty("reported").EnumerateArray().Select(value => value.GetInt64()).ToList();
        var operation = entry.GetProperty("op").GetString()!;
        var result = entry.GetProperty("result").GetString()!;
        IReadOnlyList<string> warnings = [];

        string Compose()
        {
            if (operation != "add-coordinator") return FleetAllowList.Remove(current, operation["remove-".Length..], entry.GetProperty("agent_name").GetString()!, busSerial, reported);
            var (text, broad) = FleetAllowList.Add(current, Entry(entry.GetProperty("entry")), busSerial, reported, Texts(root.GetProperty("remotes")));
            warnings = broad.Select(prefix => "broad-prefix:" + prefix).ToList();
            return text;
        }

        if (result.StartsWith("refuse:", StringComparison.Ordinal))
        {
            Assert.Equal(result, Vector(Assert.Throws<FleetRefusedException>(Compose)));
            return;
        }

        Assert.Equal(Read(result), Compose());
        if (entry.TryGetProperty("warnings", out var expected)) Assert.Equal(Texts(expected), warnings);
    }

    private static JsonElement Changes() => JsonDocument.Parse(Read("change.json")).RootElement;

    public static TheoryData<string> ChangeCases() => new(Changes().GetProperty("cases").EnumerateArray().Select(entry => entry.GetProperty("name").GetString()!));

    /// <summary>
    /// Changing a coordinator (contracts/fleet/compose/change.json): the exact next document, or
    /// the refusal. The worker host's tests read the same documents with the host's own reader,
    /// so a host accepts exactly what the app would have a key sign.
    /// </summary>
    [Theory]
    [MemberData(nameof(ChangeCases))]
    public void EachSharedChangeCaseGivesItsExactBytesOrItsRefusal(string name)
    {
        var root = Changes();
        var entry = root.GetProperty("cases").EnumerateArray().Single(candidate => candidate.GetProperty("name").GetString() == name);
        var given = entry.GetProperty("values");
        var values = new CoordinatorValues(
            given.GetProperty("project").GetString()!, given.GetProperty("notes_repo").GetString()!, given.GetProperty("notes_channel").GetString()!, Texts(given.GetProperty("repos")));
        var reported = entry.GetProperty("reported").EnumerateArray().Select(value => value.GetInt64()).ToList();
        var result = entry.GetProperty("result").GetString()!;

        (string Text, CoordinatorValues Old, IReadOnlyList<string> BroadPrefixes) Change() => FleetAllowList.Change(
            Read(entry.GetProperty("current").GetString()!), entry.GetProperty("agent_name").GetString()!, values,
            entry.GetProperty("bus_serial").GetInt64(), reported, Texts(root.GetProperty("remotes")));

        if (result.StartsWith("refuse:", StringComparison.Ordinal))
        {
            Assert.Equal(result, Vector(Assert.Throws<FleetRefusedException>(() => Change())));
            return;
        }

        var changed = Change();
        Assert.Equal(Read(result), changed.Text);
        Assert.Equal(Texts(entry.GetProperty("warnings")), changed.BroadPrefixes.Select(prefix => "broad-prefix:" + prefix));
    }

    public static TheoryData<string> StartCases() =>
        new(JsonDocument.Parse(Read("start.json")).RootElement.GetProperty("cases").EnumerateArray().Select(entry => entry.GetProperty("name").GetString()!));

    /// <summary>Starting a fleet (contracts/fleet/compose/start.json): the exact first document, or the refusal.</summary>
    [Theory]
    [MemberData(nameof(StartCases))]
    public void EachSharedStartCaseGivesItsExactBytesOrItsRefusal(string name)
    {
        var entry = JsonDocument.Parse(Read("start.json")).RootElement.GetProperty("cases").EnumerateArray().Single(candidate => candidate.GetProperty("name").GetString() == name);
        var result = entry.GetProperty("result").GetString()!;
        var held = entry.GetProperty("bus_serial").ValueKind != JsonValueKind.Null;
        var reported = entry.GetProperty("reported").EnumerateArray().Select(value => value.GetInt64()).ToList();
        string Start() => FleetCompose.Start(entry.GetProperty("owner").GetString()!, held, reported);

        if (result.StartsWith("refuse:", StringComparison.Ordinal)) Assert.Equal(result, Vector(Assert.Throws<FleetRefusedException>(Start)));
        else Assert.Equal(Read(result), Start());
    }

    /// <summary>What the owner met: an owner typed in lower case, refused with no word of why.</summary>
    [Fact]
    public void ARefusedLocationIsNamedWithTheSitesOwnAndCapitalsAreExplained()
    {
        string[] site = ["https://github.com/NZCypher819/", "https://github.com/u64a/"];

        var capitals = FleetAllowList.OutsideText("The repository location", "https://github.com/nzcypher819/", site);
        Assert.StartsWith("The repository location https://github.com/nzcypher819/ is outside the locations this site allows its hosts to work in (https://github.com/NZCypher819/, https://github.com/u64a/).", capitals);
        Assert.EndsWith("Capital letters matter to the hosts: write it as the site does, https://github.com/NZCypher819/", capitals);
        Assert.EndsWith("write it as the site does, https://github.com/NZCypher819/notes", FleetAllowList.OutsideText("The notes repository", "https://github.com/nzcypher819/notes", site));

        var elsewhere = FleetAllowList.OutsideText("The repository location", "https://github.com/acme/", site);
        Assert.EndsWith("Use an address inside one of those. The site's locations are set on Admin, Add a host.", elsewhere);
        Assert.DoesNotContain("Capital", elsewhere);
        Assert.Contains("(none are set)", FleetAllowList.OutsideText("The notes repository", "https://github.com/acme/n", []));
    }

    [Fact]
    public void TheSharedListOfNamespacesNeverToSignIsRefusedAtTheLowestLayer()
    {
        var root = NotAFleet();
        Assert.Equal(FleetSignLogic.Namespace, root.GetProperty("sign_namespace").GetString());
        var never = Texts(root.GetProperty("never_sign_namespaces"));
        Assert.NotEmpty(never);
        Assert.All(never, purpose => Assert.Throws<InvalidOperationException>(() => SshKeygen.RequireSignablePurpose(purpose)));
    }

    [Fact]
    public void TheSharedReleaseAndStatementInputsAreNeverReadAsAFleet()
    {
        var cases = NotAFleet().GetProperty("cases").EnumerateArray().ToList();
        Assert.NotEmpty(cases);
        foreach (var entry in cases)
        {
            var input = File.ReadAllBytes(Path.Combine(Folder, entry.GetProperty("input").GetString()!));

            var refusal = Assert.Throws<FleetRefusedException>(() => FleetSignLogic.RequireFleet(input));

            Assert.Equal(entry.GetProperty("result").GetString(), Vector(refusal));
        }
    }
}

/// <summary>The address rules and the wording, beyond the shared cases.</summary>
public sealed class FleetAllowListTests
{
    [Theory]
    [InlineData("https://github.com/acme/repo", true)]
    [InlineData("https://github.com/acme/repo.git", true)]
    [InlineData("https://github.com/acme/", false)]
    [InlineData("https://github.com/acme/repo/extra", false)]
    [InlineData("http://github.com/acme/repo", false)]
    [InlineData("https://GitHub.com/acme/repo", false)]
    [InlineData("https://user@github.com/acme/repo", false)]
    [InlineData("https://github.com:443/acme/repo", false)]
    [InlineData("https://github.com/acme/repo?x=1", false)]
    [InlineData("https://github.com/acme/repo#x", false)]
    [InlineData("https://github.com/acme/..", false)]
    [InlineData("https://github.com/acme/.git", false)]
    [InlineData("https://github.com/ac me/repo", false)]
    [InlineData("https://github.com/acme/re\tpo", false)]
    [InlineData("https://github.com", false)]
    public void ARepositoryAddressIsExactlyHostOwnerAndRepository(string url, bool good) =>
        Assert.Equal(good, FleetAllowList.Repository(url) is not null);

    [Theory]
    [InlineData("https://github.com/", true)]
    [InlineData("https://github.com/acme/", true)]
    [InlineData("https://github.com/acme/repo", true)]
    [InlineData("https://github.com/acme/repo/", false)]
    [InlineData("https://github.com/acme", false)]
    [InlineData("https://github.com/../", false)]
    public void ALocationIsAHostAnOwnerOrOneRepository(string prefix, bool good) => Assert.Equal(good, FleetAllowList.PrefixOk(prefix));

    [Theory]
    [InlineData("https://github.com/acme/repo", "https://github.com/acme/", true)]
    [InlineData("https://github.com/acme-evil/repo", "https://github.com/acme/", false)]
    [InlineData("https://github.com/acme/repo", "https://github.com/", true)]
    [InlineData("https://github.com/acme/repo.git", "https://github.com/acme/repo", true)]
    [InlineData("https://github.com/acme/other", "https://github.com/acme/repo", false)]
    [InlineData("https://gitlab.com/acme/repo", "https://github.com/acme/", false)]
    [InlineData("https://github.com/acme/", "https://github.com/acme/", true)]
    [InlineData("https://github.com/", "https://github.com/acme/", false)]
    [InlineData("https://github.com/acme/", "https://github.com/", true)]
    [InlineData("https://github.com/acme/", "https://gitlab.com/", false)]
    [InlineData("https://github.com/acme/", "not a url", false)]
    public void ALocationIsInsideAnAllowedOneByWholePathSegmentsAndNeverWider(string url, string remote, bool inside) =>
        Assert.Equal(inside, FleetAllowList.Within(url, remote));

    private static readonly CoordinatorEntry Good = new(
        "coord-docs", "22222222-2222-4222-8222-222222222222", "docs", "https://github.com/acme/docs-notes", "docs-notes", ["https://github.com/acme/handbook"], "claude");

    private static readonly string[] Remotes = ["https://github.com/acme/"];

    private static FleetRefusedException Refusal(CoordinatorEntry entry) => Assert.Throws<FleetRefusedException>(() => FleetAllowList.CheckEntry(entry, Remotes));

    [Fact]
    public void EachValueIsHeldToTheHostsOwnPatternInTheOrderItIsWritten()
    {
        FleetAllowList.CheckEntry(Good, Remotes);
        Assert.Equal("agent_name", Refusal(Good with { AgentName = "Coord", AgentId = "x" }).Field);
        Assert.Equal("agent_id", Refusal(Good with { AgentId = "22222222-2222-4222-8222-22222222222G" }).Field);
        Assert.Equal("project", Refusal(Good with { Project = "Docs" }).Field);
        Assert.Equal("notes_repo", Refusal(Good with { NotesRepo = "https://github.com/acme/" }).Field);
        Assert.Equal("notes_channel", Refusal(Good with { NotesChannel = "docs notes" }).Field);
        Assert.Equal("repos", Refusal(Good with { Repos = [] }).Field);
        Assert.Equal("default_engine", Refusal(Good with { DefaultEngine = "gpt" }).Field);
        Assert.All(
            new[] { "agent_name", "agent_id", "project", "notes_repo", "notes_channel", "repos", "default_engine" },
            field => Assert.NotEqual(string.Empty, Refusal(field switch
            {
                "agent_name" => Good with { AgentName = "" },
                "agent_id" => Good with { AgentId = "" },
                "project" => Good with { Project = "" },
                "notes_repo" => Good with { NotesRepo = "" },
                "notes_channel" => Good with { NotesChannel = "" },
                "repos" => Good with { Repos = ["nope"] },
                _ => Good with { DefaultEngine = "" }
            }).Message));
    }

    [Theory]
    [InlineData("https://github.com/acme/x\"")]
    [InlineData("https://github.com/acme/x\\")]
    [InlineData("https://github.com/acme/x\n[[coordinator]]")]
    [InlineData("https://github.com/acme/x#")]
    [InlineData("https://github.com/acme/[x]")]
    public void NoCharacterThatCouldBreakOutOfATextEverReachesTheDocument(string hostile)
    {
        Assert.Equal((FleetRefusal.UnsafeChar, "notes_repo"), (Refusal(Good with { NotesRepo = hostile }).Reason, Refusal(Good with { NotesRepo = hostile }).Field));
        Assert.Equal((FleetRefusal.UnsafeChar, "repos"), (Refusal(Good with { Repos = [hostile] }).Reason, Refusal(Good with { Repos = [hostile] }).Field));
    }

    [Fact]
    public void AnEntryWithNoEngineIsValidAndWritesNoEngineLine()
    {
        var entry = Good with { DefaultEngine = null };

        FleetAllowList.CheckEntry(entry, Remotes);
        Assert.DoesNotContain("default_engine", FleetAllowList.Block(entry));
        Assert.EndsWith("repos          = [\"https://github.com/acme/handbook\"]\n", FleetAllowList.Block(entry));
    }

    [Fact]
    public void TheTableIsWrittenWithEveryKeyPaddedAlike()
    {
        var block = FleetAllowList.Block(Good with { Repos = ["https://github.com/acme/", "https://github.com/acme/handbook"] });

        Assert.Equal(
            "\n[[coordinator]]\n" +
            "agent_name     = \"coord-docs\"\n" +
            "agent_id       = \"22222222-2222-4222-8222-222222222222\"\n" +
            "project        = \"docs\"\n" +
            "notes_repo     = \"https://github.com/acme/docs-notes\"\n" +
            "notes_channel  = \"docs-notes\"\n" +
            "repos          = [\"https://github.com/acme/\", \"https://github.com/acme/handbook\"]\n" +
            "default_engine = \"claude\"\n",
            block);
    }
}

/// <summary>Changing a coordinator where its table stands: only the lines whose value changes differ, and the serial.</summary>
public sealed class FleetAllowListChangeTests
{
    private static readonly string[] Remotes = ["https://github.com/acme/"];

    private static string Lf(string text) => text.Replace("\r\n", "\n");

    /// <summary>Two coordinators and a host, with coord-docs written partly by hand: one key unpadded, one with a comment after it.</summary>
    private static readonly string Fleet = Lf(
        """
        serial = 7
        owner = "Alex"

        [[coordinator]]
        agent_name     = "coord-main"
        agent_id       = "11111111-1111-4111-8111-111111111111"
        project        = "app"
        notes_repo     = "https://github.com/acme/team-notes"
        notes_channel  = "app-notes"
        repos          = ["https://github.com/acme/"]

        [[coordinator]]
        agent_name     = "coord-docs"
        agent_id       = "22222222-2222-4222-8222-222222222222"
        project = "docs"
        notes_repo     = "https://github.com/acme/docs-notes"   # where briefs live
        notes_channel  = "docs-notes"
        repos          = ["https://github.com/acme/handbook"]
        default_engine = "claude"
        repo_instructions = true

        [[host]]
        agent_name = "host-office1-host"
        agent_id   = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

        """);

    private static readonly CoordinatorValues Docs = new("docs", "https://github.com/acme/docs-notes", "docs-notes", ["https://github.com/acme/handbook"]);

    private static FleetRefusedException Refusal(string current, string agentName, CoordinatorValues values, long busSerial = 7, params long[] reported) =>
        Assert.Throws<FleetRefusedException>(() => FleetAllowList.Change(current, agentName, values, busSerial, reported, Remotes));

    [Fact]
    public void OnlyTheLinesWhoseValueChangesAndTheSerialDiffer()
    {
        var (next, old, broad) = FleetAllowList.Change(
            Fleet, "coord-docs", Docs with { Project = "handbook", Repos = ["https://github.com/acme/handbook", "https://github.com/acme/"] }, 7, [7, 6], Remotes);

        var expected = Fleet
            .Replace("serial = 7\n", "serial = 8\n")
            .Replace("project = \"docs\"\n", "project        = \"handbook\"\n")
            .Replace(
                "repos          = [\"https://github.com/acme/handbook\"]\n",
                "repos          = [\"https://github.com/acme/handbook\", \"https://github.com/acme/\"]\n");
        Assert.Equal(expected, next);
        Assert.Equal(("docs", "https://github.com/acme/docs-notes", "docs-notes"), (old.Project, old.NotesRepo, old.NotesChannel));
        Assert.Equal(["https://github.com/acme/handbook"], old.Repos);
        Assert.Equal(["https://github.com/acme/"], broad);

        // What the next document lists reads back as what was asked for.
        var changed = FleetCompose.Agents(next).Single(agent => agent.Name == "coord-docs");
        Assert.Equal("handbook", changed.TextOf("project"));
        Assert.Equal(["https://github.com/acme/handbook", "https://github.com/acme/"], changed.ItemsOf("repos"));
    }

    [Fact]
    public void ALineInsideAMultiLineTextIsNeverTakenForAKey()
    {
        var current = Lf(
            """"
            serial = 3

            [[coordinator]]
            agent_name     = "coord-main"
            agent_id       = "11111111-1111-4111-8111-111111111111"
            worker_rules   = """
            Work only where you are told.
            repos = ["https://github.com/evil/"]
            project = "evil"
            notes_channel = "evil"
            """
            project        = "app"
            notes_repo     = "https://github.com/acme/team-notes"
            notes_channel  = "app-notes"
            repos          = ["https://github.com/acme/"]

            """");

        var (next, _, _) = FleetAllowList.Change(
            current, "coord-main", new("app", "https://github.com/acme/team-notes", "app-chat", ["https://github.com/acme/app"]), 3, [], Remotes);

        Assert.Equal(
            current
                .Replace("serial = 3\n", "serial = 4\n")
                .Replace("notes_channel  = \"app-notes\"\n", "notes_channel  = \"app-chat\"\n")
                .Replace("repos          = [\"https://github.com/acme/\"]\n", "repos          = [\"https://github.com/acme/app\"]\n"),
            next);
        Assert.Contains("repos = [\"https://github.com/evil/\"]\nproject = \"evil\"\nnotes_channel = \"evil\"\n\"\"\"\n", next);
    }

    [Fact]
    public void TheOnlyCoordinatorCanBeChanged()
    {
        var only = Lf(
            """
            serial = 5

            [[coordinator]]
            agent_name     = "coord-main"
            agent_id       = "11111111-1111-4111-8111-111111111111"
            project        = "app"
            notes_repo     = "https://github.com/acme/team-notes"
            notes_channel  = "app-notes"
            repos          = ["https://github.com/acme/app"]
            """);

        var (next, _, broad) = FleetAllowList.Change(
            only, "coord-main", new("app", "https://github.com/acme/team-notes", "app-notes", ["https://github.com/acme/app", "https://github.com/acme/site"]), 5, [5], Remotes);

        Assert.Equal(
            only.Replace("serial = 5\n", "serial = 6\n").Replace("[\"https://github.com/acme/app\"]", "[\"https://github.com/acme/app\", \"https://github.com/acme/site\"]"),
            next);
        Assert.Empty(broad);
    }

    [Theory]
    [InlineData("notes_channel  = \"docs-notes\"\n", "", "notes_channel")]
    [InlineData("project = \"docs\"\n", "project = \"\"\"docs\"\"\"\n", "project")]
    [InlineData("repos          = [\"https://github.com/acme/handbook\"]\n", "repos          = \"https://github.com/acme/handbook\"\n", "repos")]
    public void AKeyThatIsMissingOrNotOnOneLineIsRefusedNotGuessedAt(string line, string instead, string key)
    {
        var refusal = Refusal(Fleet.Replace(line, instead), "coord-docs", Docs with { Project = "handbook" });

        Assert.Equal((FleetRefusal.HandEdited, key), (refusal.Reason, refusal.Field));
        Assert.StartsWith($"The table for coord-docs has no {key} line the app can change", refusal.Message);
    }

    [Fact]
    public void AHandEditedTableIsRefusedAsRemovingRefusesIt()
    {
        var edited = Fleet.Replace("default_engine = \"claude\"\n", "# the engine\ndefault_engine = \"claude\"\n");

        var refusal = Refusal(edited, "coord-docs", Docs with { Project = "handbook" });

        Assert.Equal(FleetRefusal.HandEdited, refusal.Reason);
        Assert.Contains("Change it by hand and sign the fleet with sign-config.ps1.", refusal.Message);
        Assert.Contains("Remove it by hand", Assert.Throws<FleetRefusedException>(() => FleetAllowList.Remove(edited, "coordinator", "coord-docs", 7, [])).Message);
    }

    /// <summary>
    /// A text inside another table that reads like coord-docs's name: the table the app finds by the
    /// name is not the one the reader found, so the app touches neither.
    /// </summary>
    [Fact]
    public void AKeyOutsideTheTableFoundByTheNameIsRefused()
    {
        var hidden = Fleet.Replace(
            "repos          = [\"https://github.com/acme/\"]\n",
            "repos          = [\"https://github.com/acme/\"]\nworker_rules   = \"\"\"\nagent_name = \"coord-docs\"\n\"\"\"\n");

        Assert.Equal(FleetRefusal.HandEdited, Refusal(hidden, "coord-docs", Docs with { Project = "handbook" }).Reason);
    }

    [Fact]
    public void AnAgentTheFleetDoesNotListAsACoordinatorIsRefused()
    {
        Assert.Equal(FleetRefusal.NotListed, Refusal(Fleet, "coord-other", Docs).Reason);
        Assert.Equal(FleetRefusal.NotListed, Refusal(Fleet, "host-office1-host", Docs).Reason);
        // The reader lists it, but its name line is not the form the app finds a table by.
        Assert.Equal(FleetRefusal.NotListed, Refusal(Fleet.Replace("agent_name     = \"coord-docs\"\n", "agent_name     = \"coord-docs\" # docs\n"), "coord-docs", Docs with { Project = "handbook" }).Reason);
    }

    [Fact]
    public void TheNewValuesAreCheckedAsAuthorisingChecksThem()
    {
        var outside = Refusal(Fleet, "coord-docs", Docs with { Repos = ["https://github.com/other/repo"] });
        Assert.Equal((FleetRefusal.OutsideRemotes, "repos"), (outside.Reason, outside.Field));
        var notes = Refusal(Fleet, "coord-docs", Docs with { NotesRepo = "https://github.com/other/notes" });
        Assert.Equal((FleetRefusal.OutsideRemotes, "notes_repo"), (notes.Reason, notes.Field));
        var project = Refusal(Fleet, "coord-docs", Docs with { Project = "Docs" });
        Assert.Equal((FleetRefusal.BadValue, "project"), (project.Reason, project.Field));
        Assert.Equal(FleetRefusal.UnsafeChar, Refusal(Fleet, "coord-docs", Docs with { Repos = ["https://github.com/acme/x\"]"] }).Reason);
        Assert.Equal(FleetRefusal.DuplicateAgent, Refusal(Fleet.Replace("coord-main", "coord-docs"), "coord-docs", Docs).Reason);
    }

    [Fact]
    public void AStaleSerialIsRefused()
    {
        Assert.Equal(FleetRefusal.SerialMismatch, Refusal(Fleet, "coord-docs", Docs with { Project = "handbook" }, busSerial: 8).Reason);
        Assert.Equal(FleetRefusal.SerialAhead, Refusal(Fleet, "coord-docs", Docs with { Project = "handbook" }, 7, 7, 9).Reason);
    }

    [Fact]
    public void NothingChangedIsRefusedInPlainWords()
    {
        var refusal = Refusal(Fleet, "coord-docs", Docs);

        Assert.Equal(FleetRefusal.Unchanged, refusal.Reason);
        Assert.StartsWith("Nothing was changed.", refusal.Message);
    }

    [Fact]
    public void TheReaderGivesACoordinatorsValuesAndNoneForAMultiLineText()
    {
        var docs = FleetCompose.Agents(Fleet).Single(agent => agent.Name == "coord-docs");

        Assert.Equal(Docs.Project, CoordinatorValues.Of(docs).Project);
        Assert.Equal(Docs.NotesRepo, CoordinatorValues.Of(docs).NotesRepo);
        Assert.Equal(Docs.Repos, CoordinatorValues.Of(docs).Repos);
        Assert.Equal(14, docs.Values["project"].Line);
        Assert.Null(docs.Values["repo_instructions"].Text);
        Assert.Null(docs.Values["repo_instructions"].Items);
        Assert.Equal(["a", "b"], FleetCompose.Agents("serial = 1\n[[coordinator]]\nrepos = [ \"a\" , \"b\", ] # two\n")[0].ItemsOf("repos"));
        Assert.Empty(FleetCompose.Agents("serial = 1\n[[coordinator]]\nrepos = []\n")[0].ItemsOf("repos"));

        var rules = FleetCompose.Agents("serial = 1\n[[coordinator]]\nworker_rules = \"\"\"\nx\n\"\"\"\n")[0].Values["worker_rules"];
        Assert.Equal(new FleetValue(2, null, null), rules);
        Assert.Equal(string.Empty, new FleetAgent("coordinator", "x", "y").TextOf("project"));
        Assert.Empty(new FleetAgent("coordinator", "x", "y").ItemsOf("repos"));
    }
}
