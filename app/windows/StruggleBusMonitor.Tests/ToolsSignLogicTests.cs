using System.Text;

namespace StruggleBusMonitor.Tests;

/// <summary>Signing and publishing the tool list: its namespace, its signers, and what the owner reads.</summary>
public sealed class ToolsSignLogicTests
{
    private static readonly byte[] Key = SshSignatureMaker.Key();

    [Fact]
    public void AToolListIsSignedInItsOwnNamespaceWhichTheAppMaySignFor()
    {
        Assert.Equal("strugglebus-tools", ToolsSignLogic.Namespace);
        Assert.Equal(ToolsSignLogic.Namespace, ToolsSignLogic.Purpose.Namespace);
        Assert.Contains(ToolsSignLogic.Namespace, SshKeygen.SignablePurposes);
        Assert.Equal("tools", ToolsSignLogic.DocumentName);
    }

    [Fact]
    public void TheSignersAreTheSitesHardwareKeysInTheToolListsNamespace()
    {
        var held = FleetPublishLogic.Signers(string.Join("\n",
            SshSignatureMaker.SignerLine(Key),
            SshSignatureMaker.SignerLine(SshSignatureMaker.Key(seed: 2), namespaces: "strugglebus-host-command"),
            SshSignatureMaker.SignerLine(SshSignatureMaker.Key("ssh-ed25519", seed: 3), "ssh-ed25519")));

        var signer = Assert.Single(ToolsSignLogic.Signers(held));

        Assert.Equal(["strugglebus-tools"], signer.Namespaces);
        Assert.Equal($"chris namespaces=\"strugglebus-tools\" {FleetPublishLogic.HardwareKeyType} {Convert.ToBase64String(Key)}", signer.Line);
        Assert.Equal(held[0].Fingerprint, signer.Fingerprint);
    }

    [Fact]
    public void AFleetSignatureNeverPassesForAToolList()
    {
        var signers = ToolsSignLogic.Signers(FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(Key)));

        var error = Assert.Throws<InvalidOperationException>(() => FleetPublishLogic.SignerOf(SshSignatureMaker.File(Key), signers, ToolsSignLogic.Purpose));

        Assert.Equal("The signature was not made for a tool list (namespace strugglebus-tools). It is not published.", error.Message);
        Assert.Equal(signers[0], FleetPublishLogic.SignerOf(SshSignatureMaker.File(Key, purpose: ToolsSignLogic.Namespace), signers, ToolsSignLogic.Purpose));
    }

    [Fact]
    public void TheConfirmationListsTheWholeListWhatChangesAndTheKey()
    {
        var signer = ToolsSignLogic.Signers(FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(Key)))[0];
        IReadOnlyList<ToolEntry> tools = [ToolsDocumentTests.Pester(hosts: ["surface"]), ToolsDocumentTests.PyYaml()];
        var document = ToolsDocument.Bytes(2, tools);

        var text = ToolsSignLogic.ConfirmText(2, tools, ToolsDocument.Changes([ToolsDocumentTests.Pester()], tools), document, new SigningKey(signer, "key.pub"));

        Assert.StartsWith("Sign and publish tool list serial 2?\n\nThe new list (2):\n  psgallery Pester 5.7.1  aaaaaaaaaaaaaaaa…  surface\n  wheel PyYAML 6.0.2  bbbbbbbbbbbbbbbb…  every host\n", text);
        Assert.Contains("What changes from the list on the bus:\n  changes which hosts install psgallery Pester 5.7.1: surface\n  adds wheel PyYAML 6.0.2\n", text);
        var hash = Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(document));
        Assert.Contains($"\n\nCompare this with the one posted for you to sign:\nSHA-256:  {hash}\nSize:     {document.Length} bytes\n\nKey:      {signer.Fingerprint}\n\nWindows will ask for the key's PIN and a touch.", text);
        Assert.Contains("The new list is empty", ToolsSignLogic.ConfirmText(3, [], ["removes psgallery Pester 5.7.1"], ToolsDocument.Bytes(3, []), new SigningKey(signer, "key.pub")));
    }

    [Fact]
    public void TheSentencesAreTheBriefs()
    {
        Assert.Equal("Published tool list serial 7. Hosts install it within the hour while idle.", ToolsSignLogic.PublishedText(7));
        Assert.Equal("Publish tool list serial 7 to the bus", ToolsSignLogic.HelloPrompt(7));
        Assert.Equal("The bus holds tool list serial 7: 1 tool, signed by SHA256:x.", ToolsSignLogic.CurrentText(7, 1, "SHA256:x"));
        Assert.Equal("The bus holds tool list serial 7: 2 tools, signed by SHA256:x.", ToolsSignLogic.CurrentText(7, 2, "SHA256:x"));
        Assert.StartsWith("The bus holds tool list serial 7, but this app does not trust it: why\n", ToolsSignLogic.UncheckedText(7, "why"));
    }

    [Fact]
    public void TheReasonIsCutToTheBussLimitAndTheBodyToADocumentsSize()
    {
        Assert.Equal("Signed and published in the Windows app: tool list serial 2, adds a; adds b", ToolsSignLogic.Reason(2, ["adds a", "adds b"]));
        Assert.Equal(256, ToolsSignLogic.Reason(2, [new string('x', 400)]).Length);
        Assert.Null(ToolsSignLogic.BodyProblem(new byte[FleetPublishLogic.MaxBytes]));
        Assert.Contains("Remove some tools.", ToolsSignLogic.BodyProblem(new byte[FleetPublishLogic.MaxBytes + 1]));
    }

    [Theory]
    [InlineData(422, "unknown site document", true)]
    [InlineData(405, "", true)]
    [InlineData(422, "serial must rise", false)]
    [InlineData(409, "unknown site document", false)]
    public void ABusThatDoesNotKnowToolListsIsTooOld(int status, string detail, bool tooOld) =>
        Assert.Equal(tooOld, ToolsSignLogic.IsBusTooOld(new BusApiException(status, detail, "x")));
}

/// <summary>Adding and removing tools, what the owner sees about each, and when the list may be signed.</summary>
public sealed class ToolsEditLogicTests
{
    private static ToolCandidate Found(ToolEntry entry, string[]? neededBy = null, bool lookAlike = false, string searched = "") =>
        new(entry, "https://pypi.org/project/x/1/", "Someone", "2025-01-01", entry.File ?? "x.nupkg", neededBy ?? [], lookAlike, searched);

    private static ToolEntry Wheel(string name) =>
        new(ToolsDocument.Wheel, name, "1.0", ToolsDocumentTests.HashB, Python: "3.12", File: $"{name}-1.0-py3-none-any.whl");

    [Fact]
    public void ARowOnTheBusShowsWhatTheListItselfSays()
    {
        var gallery = ToolsEditLogic.Rows([ToolsDocumentTests.Pester(), ToolsDocumentTests.Pester(publisher: null) with { Name = "Plaster" }]);
        var wheel = ToolsEditLogic.Rows([ToolsDocumentTests.PyYaml()])[0];

        Assert.Equal(("PowerShell module Pester 5.7.1", "on the list now", false), (gallery[0].Title, gallery[0].State, gallery[0].IsNew));
        Assert.Equal("https://www.powershellgallery.com/packages/Pester/5.7.1", gallery[0].SourcePage);
        Assert.Equal(("Pester Team (signed)", "as the list on the bus states it"), (gallery[0].Publisher, gallery[1].Publisher));
        Assert.Equal(("pester.5.7.1.nupkg", "as the list on the bus states it", "on the list on the bus"), (gallery[0].FileName, gallery[0].Released, gallery[0].PulledInBy));
        Assert.Equal(("Python package PyYAML 6.0.2", "https://pypi.org/project/PyYAML/6.0.2/", "PyYAML-6.0.2-cp312-cp312-win_amd64.whl"), (wheel.Title, wheel.SourcePage, wheel.FileName));
        Assert.Equal((ToolsDocumentTests.HashB, "every host", false, ""), (wheel.Sha256, wheel.Hosts, wheel.LookAlike, wheel.LookAlikeText));
    }

    [Fact]
    public void ANewRowShowsWhatTheAppFoundAndWhoPulledItIn()
    {
        var rows = ToolsEditLogic.Add([], [Found(Wheel("requests")), Found(Wheel("idna"), ["requests", "httpx"])], ["surface"]);

        Assert.Equal(("new", "you added it", "Someone", "2025-01-01"), (rows[0].State, rows[0].PulledInBy, rows[0].Publisher, rows[0].Released));
        Assert.Equal("needed by requests, httpx", rows[1].PulledInBy);
        Assert.Equal(["surface"], rows[1].Entry.Hosts);
        Assert.Equal("https://pypi.org/project/x/1/", rows[1].SourcePage);
        Assert.Equal("idna-1.0-py3-none-any.whl", rows[1].FileName);
        Assert.Equal(["requests", "httpx"], rows[1].Found!.NeededBy);
    }

    [Fact]
    public void AToolAlreadyListedIsNotAddedTwice()
    {
        var rows = ToolsEditLogic.Rows([Wheel("idna")]);

        var error = Assert.Throws<InvalidOperationException>(() => ToolsEditLogic.Add(rows, [Found(Wheel("IDNA"))], null));

        Assert.Equal("IDNA is already on the list. Remove it first to choose another version.", error.Message);
    }

    [Fact]
    public void ALookAlikeNeedsItsOwnTickBeforeSigning()
    {
        var rows = ToolsEditLogic.Add([], [Found(Wheel("requestz"), lookAlike: true, searched: "requests")], null);

        Assert.Equal("You searched for \"requests\", but this is \"requestz\". Look-alike names are a common trick. Tick to say you mean this one.", rows[0].LookAlikeText);
        Assert.Equal("Tick requestz to say you mean it: its name is not what you searched for.", ToolsEditLogic.SignProblem(rows, []));
        rows[0].Ticked = true;
        Assert.Null(ToolsEditLogic.SignProblem(rows, []));
    }

    [Fact]
    public void ANameCloseToAWellKnownOneNeedsItsOwnTickBeforeSigning()
    {
        var rows = ToolsEditLogic.Add([], [Found(Wheel("reqeusts")), Found(ToolsDocumentTests.Pester() with { Name = "pester5" }), Found(Wheel("requests")), Found(ToolsDocumentTests.Pester())], null);

        Assert.Equal(("requests", "Pester", (string?)null, (string?)null), (rows[0].NearMiss, rows[1].NearMiss, rows[2].NearMiss, rows[3].NearMiss));
        Assert.Equal((true, true, false, false), (rows[0].LookAlike, rows[1].LookAlike, rows[2].LookAlike, rows[3].LookAlike));
        Assert.Equal("Looks like \"requests\": check the spelling. Look-alike names are a common trick. Tick to say you mean \"reqeusts\".", rows[0].LookAlikeText);
        Assert.Equal("Tick reqeusts to say you mean it: its name looks like requests.", ToolsEditLogic.SignProblem(rows, []));
        rows[0].Ticked = true;
        Assert.Equal("Tick pester5 to say you mean it: its name looks like Pester.", ToolsEditLogic.SignProblem(rows, []));
        rows[1].Ticked = true;
        Assert.Null(ToolsEditLogic.SignProblem(rows, []));
        Assert.Null(ToolsEditLogic.Rows([Wheel("reqeusts")])[0].NearMiss);
    }

    [Fact]
    public void ANewProjectIsShownAsAWarning()
    {
        var young = Found(Wheel("fresh")) with { History = new PackageHistory(new DateTimeOffset(2026, 11, 20, 0, 0, 0, TimeSpan.Zero), 2), NewProject = true };
        var rows = ToolsEditLogic.Add([], [young, Found(Wheel("idna"))], null);

        Assert.Equal((true, "New project: check this is the one you mean (first release 2026-11-20, 2 releases)."), (rows[0].NewProject, rows[0].NewProjectText));
        Assert.Equal((false, string.Empty), (rows[1].NewProject, rows[1].NewProjectText));
        Assert.Equal("age not checked (already on the list)", ToolsEditLogic.Rows([Wheel("idna")])[0].History);
    }

    [Fact]
    public void AListThatChangesNothingOrThatAHostWouldRefuseCannotBeSigned()
    {
        Assert.Equal("Nothing has changed from the list on the bus.", ToolsEditLogic.SignProblem([], []));
        Assert.Equal("Nothing has changed from the list on the bus.", ToolsEditLogic.SignProblem(ToolsEditLogic.Rows([Wheel("idna")]), [Wheel("idna")]));
        Assert.Contains("Python \"3.13\"", ToolsEditLogic.SignProblem(ToolsEditLogic.Rows([Wheel("idna") with { Python = "3.13" }]), []));
        Assert.Null(ToolsEditLogic.SignProblem([], [Wheel("idna")]));
    }

    [Fact]
    public void RemovingATellsWhatStillNeedsItAndWhatCanGoWithIt()
    {
        var rows = ToolsEditLogic.Add([], [Found(Wheel("requests")), Found(Wheel("urllib3"), ["requests"]), Found(Wheel("idna"), ["requests", "httpx"]), Found(Wheel("httpx")), Found(Wheel("certifi"), ["urllib3"])], null);

        var alsoGoing = ToolsEditLogic.NeededOnlyBy(rows, rows[0]);

        Assert.Equal(["urllib3", "certifi"], alsoGoing.Select(row => row.Entry.Name));
        Assert.Equal("Nothing else on the list needs these, which were pulled in for requests:\n  Python package urllib3 1.0\n  Python package certifi 1.0\n\nRemove them as well?", ToolsEditLogic.AlsoRemoveText(rows[0], alsoGoing));
        Assert.Equal(["requests", "httpx"], ToolsEditLogic.StillNeeding(rows, rows[2], []));
        Assert.Equal("Remove Python package idna 1.0 from the list?\n\nrequests, httpx still need it, and will not work on the hosts without it.", ToolsEditLogic.RemoveText(rows[2], ["requests", "httpx"]));
        Assert.Equal("Remove Python package urllib3 1.0 from the list?\n\nrequests still needs it, and will not work on the hosts without it.", ToolsEditLogic.RemoveText(rows[1], ["requests"]));
        Assert.Equal("Remove Python package httpx 1.0 from the list?", ToolsEditLogic.RemoveText(rows[3], []));
        Assert.Empty(ToolsEditLogic.NeededOnlyBy(rows, rows[3]));
    }

    [Fact]
    public void HostsAreOfferedByTheMachineNamesTheFleetsHostsReport()
    {
        HostReport Report(string id, string agent, string? machine) =>
            HostsParser.Status(System.Text.Json.JsonDocument.Parse(
                $$"""{"hosts":[{"agent_id":"{{id}}","agent":"{{agent}}","snapshot":{{(machine is null ? "null" : $$"""{"v":2,"host":"{{machine}}"}""")}}}]}""").RootElement.Clone()).Hosts[0];
        IReadOnlyList<FleetAgent> fleet = [new("host", "host-a-host", null), new("host", null, "id-b"), new("coordinator", "coord", null)];

        var names = ToolsEditLogic.MachineNames(fleet, [Report("1", "host-a-host", "SURFACE"), Report("id-b", "host-b-host", "desktop-5nevpi5"), Report("2", "coord", "coordpc"), Report("3", "host-a-host", null), Report("4", "host-a-host", "bad name")]);

        Assert.Equal(["desktop-5nevpi5", "surface"], names);
        Assert.Null(ToolsEditLogic.Narrowed([("a", false), ("b", false)]));
        Assert.Equal(["b"], ToolsEditLogic.Narrowed([("a", false), ("b", true)]));
        var choice = new ToolHostChoice("a") { Ticked = true };
        Assert.Equal(("a", true), (choice.Name, choice.Ticked));
    }
}
