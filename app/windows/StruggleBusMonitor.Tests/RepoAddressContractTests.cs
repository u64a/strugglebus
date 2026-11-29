using System.IO;
using System.Text.Json;

namespace StruggleBusMonitor.Tests;

/// <summary>
/// Repository addresses, held to the cases the worker host is held to
/// (contracts/repo-urls/repo-url-cases.json): what is accepted, its one lower-case form, and
/// whether it sits under a location. The owner asked that addresses always be lower case; the
/// security reviewer set the conditions that keep that from widening what a location covers.
/// </summary>
public sealed class RepoAddressContractTests
{
    private static readonly JsonElement Cases = JsonDocument.Parse(File.ReadAllText(Path.Combine(Root(), "contracts", "repo-urls", "repo-url-cases.json"))).RootElement;

    private static string Root()
    {
        var folder = new DirectoryInfo(AppContext.BaseDirectory);
        while (folder is not null && !Directory.Exists(Path.Combine(folder.FullName, "contracts"))) folder = folder.Parent;
        return folder?.FullName ?? throw new InvalidOperationException("The contracts folder was not found above the tests.");
    }

    public static TheoryData<string, string?> Canonical()
    {
        var data = new TheoryData<string, string?>();
        foreach (var one in Cases.GetProperty("canonical").EnumerateArray()) data.Add(one.GetProperty("url").GetString()!, one.GetProperty("canonical").GetString());
        return data;
    }

    public static TheoryData<string, string, bool> Under()
    {
        var data = new TheoryData<string, string, bool>();
        foreach (var one in Cases.GetProperty("under").EnumerateArray())
        {
            data.Add(one.GetProperty("url").GetString()!, one.GetProperty("prefix").GetString()!, one.GetProperty("ok").GetBoolean());
        }

        return data;
    }

    [Theory]
    [MemberData(nameof(Canonical))]
    public void AnAddressHasOneLowerCaseFormOrIsRefused(string url, string? canonical) =>
        Assert.Equal(canonical, FleetAllowList.Canonical(url));

    [Theory]
    [MemberData(nameof(Under))]
    public void ARepositoryIsUnderALocationWhateverItsCapitals(string url, string prefix, bool ok)
    {
        Assert.Equal(ok, FleetAllowList.Matches(url, prefix));
        Assert.Equal(ok, FleetAllowList.Within(url, prefix));
    }

    [Fact]
    public void TheContractHasItsCases()
    {
        Assert.True(Cases.GetProperty("canonical").GetArrayLength() >= 20);
        Assert.True(Cases.GetProperty("under").GetArrayLength() >= 13);
    }

    /// <summary>Only A to Z folds. A look-alike from outside ASCII is never turned into an ASCII letter.</summary>
    [Fact]
    public void TheFoldIsAsciiOnly()
    {
        Assert.Equal("nzcypher819/thing_x.y-z", FleetAllowList.Fold("NZCypher819/Thing_X.Y-Z"));
        Assert.Equal("\u212a\u0130\u00c9", FleetAllowList.Fold("\u212a\u0130\u00c9"));
    }

    /// <summary>What the operator types is written in lower case; an address outside ASCII is left as typed, to be refused.</summary>
    [Fact]
    public void WhatIsTypedIsWrittenInLowerCase()
    {
        Assert.Equal("https://github.com/nzcypher819/", FleetAllowList.Typed("https://GitHub.com/NZCypher819/"));
        Assert.Equal("https://github.com/nzcypher\u212a19/", FleetAllowList.Typed("https://github.com/nzcypher\u212a19/"));
        Assert.Equal(["https://github.com/u64a/", "https://github.com/nzcypher819/x"], AddHostLogic.Addresses("https://github.com/U64A/\n  https://github.com/NZCypher819/X \n"));
        Assert.Equal("https://github.com/u64a/" + Environment.NewLine + "https://github.com/acme/", AddHostLogic.AddressText("https://github.com/U64a/\nhttps://github.com/Acme/"));
    }

    /// <summary>A location respelled in other capitals is not "taken away"; one that is gone is.</summary>
    [Fact]
    public void ARespelledLocationIsNotCalledTakenAway()
    {
        var old = new CoordinatorValues("app", "https://github.com/acme/notes", "app-notes", ["https://github.com/NZCypher819/", "https://github.com/acme/app"]);
        var respelled = old with { Repos = ["https://github.com/nzcypher819/", "https://github.com/acme/app"] };
        var fewer = old with { Repos = ["https://github.com/nzcypher819/"] };

        Assert.DoesNotContain("Taken away", FleetAccessLogic.ChangeText("coord-main", old, respelled, 2, ["https://github.com/nzcypher819/"]));
        Assert.Contains("Taken away: https://github.com/acme/app.", FleetAccessLogic.ChangeText("coord-main", old, fewer, 2, ["https://github.com/nzcypher819/"]));
    }

    /// <summary>What the form holds is written in lower case: the notes repository and each repository, not the project or the channel.</summary>
    [Fact]
    public void TheFormsAddressesAreWrittenInLowerCase()
    {
        var values = FleetAccessLogic.Values(new AccessForm(null, " app ", " https://github.com/U64A/StruggleBus-Notes ", "StruggleBus-Work", "https://github.com/U64A/\nhttps://github.com/NZCypher819/X"));

        Assert.Equal("app", values.Project);
        Assert.Equal("https://github.com/u64a/strugglebus-notes", values.NotesRepo);
        Assert.Equal("StruggleBus-Work", values.NotesChannel);
        Assert.Equal(["https://github.com/u64a/", "https://github.com/nzcypher819/x"], values.Repos);
    }

    /// <summary>A space, a tab, a control character or a percent sign anywhere refuses the address.</summary>
    [Theory]
    [InlineData("https://github.com/acme/a b")]
    [InlineData("https://github.com/acme/a\tb")]
    [InlineData("https://github.com/acme/a\u0001b")]
    [InlineData("https://github.com/acme/a%20b")]
    [InlineData("https://github.com/acme/a\u007fb")]
    public void AnAddressThatIsNotPlainAsciiIsRefused(string url)
    {
        Assert.Null(FleetAllowList.Split(url));
        Assert.Null(FleetAllowList.Canonical(url));
    }

    /// <summary>A location inside a location, whatever the capitals; and never a wider one.</summary>
    [Theory]
    [InlineData("https://github.com/NZCypher819/", "https://github.com/nzcypher819/", true)]
    [InlineData("https://github.com/nzcypher819/", "https://github.com/", true)]
    [InlineData("https://github.com/", "https://github.com/NZCypher819/", false)]
    [InlineData("https://github.com/nzcypher819-evil/", "https://github.com/NZCypher819/", false)]
    [InlineData("https://github.com/nzcypher%38%31%39/", "https://github.com/nzcypher819/", false)]
    public void ALocationIsWithinALocation(string inner, string outer, bool ok) =>
        Assert.Equal(ok, FleetAllowList.Within(inner, outer));
}
