namespace StruggleBusMonitor.Tests;

/// <summary>The site's tool list: exact bytes, strict reading, the checks a host makes, serials and changes.</summary>
public sealed class ToolsDocumentTests
{
    internal static readonly string HashA = new('a', 64);
    internal static readonly string HashB = new('b', 64);

    internal static ToolEntry Pester(string version = "5.7.1", string? publisher = "Pester Team", IReadOnlyList<string>? hosts = null) =>
        new(ToolsDocument.Gallery, "Pester", version, HashA, Publisher: publisher, Hosts: hosts);

    internal static ToolEntry PyYaml(string version = "6.0.2", string hash = "") =>
        new(ToolsDocument.Wheel, "PyYAML", version, hash.Length > 0 ? hash : HashB, Python: "3.12", File: $"PyYAML-{version}-cp312-cp312-win_amd64.whl");

    [Fact]
    public void TheDocumentIsTheDesignsExactBytes()
    {
        var text = ToolsDocument.Compose(3, [Pester(hosts: ["surface", "desktop-5nevpi5"]), PyYaml()]);

        Assert.Equal(
            "serial = 3\n\n"
            + "[[tool]]\nkind = \"psgallery\"\nname = \"Pester\"\nversion = \"5.7.1\"\nsha256 = \"" + HashA + "\"\npublisher = \"Pester Team\"\nhosts = [\"surface\", \"desktop-5nevpi5\"]\n\n"
            + "[[tool]]\nkind = \"wheel\"\npython = \"3.12\"\nname = \"PyYAML\"\nversion = \"6.0.2\"\nfile = \"PyYAML-6.0.2-cp312-cp312-win_amd64.whl\"\nsha256 = \"" + HashB + "\"\n",
            text);
        Assert.Equal(System.Text.Encoding.UTF8.GetBytes(text), ToolsDocument.Bytes(3, [Pester(hosts: ["surface", "desktop-5nevpi5"]), PyYaml()]));
        Assert.Equal("serial = 1\n", ToolsDocument.Compose(1, []));
    }

    /// <summary>The owner's first real list (Pester 6.2.0 for the VM only): the exact bytes the host and the updater check.</summary>
    [Fact]
    public void TheFirstRealListIsTheseExactBytes()
    {
        var pester = new ToolEntry(
            ToolsDocument.Gallery, "Pester", "6.2.0", "e6ac7418d4f12500269aaca58ae56cf1caafbbf1afa2cec334e289d1cf50a239",
            Publisher: "Jakub Jare\u0161", Hosts: ["desktop-5nevpi5"]);

        var bytes = ToolsDocument.Bytes(1, [pester]);

        Assert.Equal(205, bytes.Length);
        Assert.Equal("8aa8ba89cb46b28bc5db9c52237caa37c4bd19b2949ffa37b9ad40d074c65fe8", ToolsSignLogic.Sha256(bytes));
    }

    [Fact]
    public void WhatIsComposedReadsBackTheSame()
    {
        IReadOnlyList<ToolEntry> tools = [Pester(publisher: null, hosts: ["surface"]), PyYaml()];

        var list = ToolsDocument.Read(ToolsDocument.Compose(9, tools));

        Assert.Equal(9, list.Serial);
        Assert.Equal(tools, list.Tools);
    }

    [Fact]
    public void ComposingRefusesASerialBelowOneAndABadList()
    {
        Assert.Contains("starts at 1", Assert.Throws<InvalidOperationException>(() => ToolsDocument.Compose(0, [])).Message);
        Assert.Contains("twice", Assert.Throws<InvalidOperationException>(() => ToolsDocument.Compose(1, [Pester(), Pester("5.6.0")])).Message);
    }

    public static TheoryData<string, string> BadTools => new()
    {
        { "kind=msi", "is not a kind of tool" },
        { "name=../x", "is not a name hosts accept" },
        { "version=1 0", "version \"1 0\" is not one" },
        { "sha256=ABC", "64 lower-case hexadecimal" },
        { "hosts=", "no host at all" },
        { "hosts=Surface", "is not a machine name" },
        { "hosts=a,a", "the same host twice" },
        { "gallery-file", "has no python or file" },
        { "publisher=O=\"x\"", "not a plain organisation name" },
        { "python=3.13", "Python \"3.13\"" },
        { "wheel-publisher", "a Python wheel, which has no publisher" },
        { "file=https://x/y.whl", "is not a wheel's file name" },
        { "file=a..b.whl", "is not a wheel's file name" },
        { "file=", "is not a wheel's file name" }
    };

    [Theory]
    [MemberData(nameof(BadTools))]
    public void EachValueAHostWouldRefuseIsRefusedInWords(string change, string words)
    {
        var tool = change switch
        {
            "kind=msi" => Pester() with { Kind = "msi" },
            "name=../x" => Pester() with { Name = "../x" },
            "version=1 0" => Pester("1 0"),
            "sha256=ABC" => Pester() with { Sha256 = "ABC" },
            "hosts=" => Pester(hosts: []),
            "hosts=Surface" => Pester(hosts: ["Surface"]),
            "hosts=a,a" => Pester(hosts: ["a", "a"]),
            "gallery-file" => Pester() with { File = "x.whl" },
            "publisher=O=\"x\"" => Pester(publisher: "O=\"x\""),
            "python=3.13" => PyYaml() with { Python = "3.13" },
            "wheel-publisher" => PyYaml() with { Publisher = "Someone" },
            "file=https://x/y.whl" => PyYaml() with { File = "https://x/y.whl" },
            "file=a..b.whl" => PyYaml() with { File = "a..b.whl" },
            _ => PyYaml() with { File = null }
        };

        Assert.Contains(words, ToolsDocument.Problem(tool));
    }

    [Fact]
    public void AGoodListHasNoProblemAndTheSameToolTwiceIsRefused()
    {
        Assert.Null(ToolsDocument.ListProblem([Pester(), PyYaml()]));
        Assert.Contains("twice", ToolsDocument.ListProblem([PyYaml(), PyYaml("6.0.1") with { Name = "pyyaml" }]));
    }

    [Theory]
    [InlineData("", "no serial line")]
    [InlineData("serial = 0\n", "no serial line")]
    [InlineData("serial = 1\nserial = 2\n", "the one serial line")]
    [InlineData("owner = \"x\"\n", "the one serial line")]
    [InlineData("serial = 1\n[[host]]\n", "Line 2 is not a line")]
    [InlineData("serial = 1\n[[tool]]\nname = \"a\"\nname = \"b\"\n", "a second time")]
    [InlineData("serial = 1\n[[tool]]\nname = \"a\"\n", "has no kind")]
    [InlineData("serial = 1\n[[tool]]\nkind = \"psgallery\"\nurl = \"x\"\n", "key \"url\"")]
    [InlineData("serial = 1\n[[tool]]\nkind = \"psgallery\"\nname = \"a\"\n", "has no version")]
    [InlineData("serial = 1\n[[tool]]\nkind = \"psgallery\"\nname = \"a\"\nversion = \"1\"\nsha256 = \"x\"\nhosts = \"a\"\n", "not a list of machine names")]
    [InlineData("serial = 1\n[[tool]]\nkind = \"psgallery\"\nname = \"a\\u0041\"\n", "is not a line")]
    [InlineData("serial = 1\n[[tool]]\nkind = \"exe\"\nname = \"a\"\nversion = \"1\"\nsha256 = \"x\"\n", "is not a kind of tool")]
    public void ReadingRefusesAnythingItDoesNotFullyUnderstand(string text, string words)
    {
        var error = Assert.Throws<InvalidOperationException>(() => ToolsDocument.Read(text));
        Assert.StartsWith("The tool list on the bus is not one this app reads: ", error.Message);
        Assert.Contains(words, error.Message);
    }

    [Fact]
    public void ReadingSkipsCommentsBlankLinesAndCarriageReturns()
    {
        var list = ToolsDocument.Read("# the site's tools\r\nserial = 4  # fourth\r\n\r\n[[tool]]\r\nkind = \"psgallery\"\r\nname = \"Pester\"\r\nversion = \"5.7.1\"\r\nsha256 = \"" + HashA + "\"\r\nhosts = [ \"surface\" , ]\r\n");

        Assert.Equal(4, list.Serial);
        Assert.Equal(Pester(publisher: null, hosts: ["surface"]), Assert.Single(list.Tools));
    }

    [Fact]
    public void TheSerialRisesByOneAndANewListMustBeHigher()
    {
        Assert.Equal(1, ToolsDocument.NextSerial(null));
        Assert.Equal(8, ToolsDocument.NextSerial(7));
        Assert.Null(ToolsDocument.SerialProblem(1, null));
        Assert.Null(ToolsDocument.SerialProblem(8, 7));
        Assert.Equal(
            "The bus already holds tool list serial 8. This list is serial 8, which is not higher, so hosts would ignore it. It is not published.",
            ToolsDocument.SerialProblem(8, 8));
    }

    [Fact]
    public void ChangesSayWhatIsAddedChangedAndRemoved()
    {
        IReadOnlyList<ToolEntry> before = [Pester(), PyYaml(), Pester() with { Name = "PSScriptAnalyzer" }, Pester() with { Name = "Plaster" }];
        IReadOnlyList<ToolEntry> after =
        [
            Pester("5.7.2"), PyYaml(hash: new string('c', 64)), Pester(hosts: ["surface"]) with { Name = "PSScriptAnalyzer" },
            Pester() with { Name = "Plaster" }, PyYaml() with { Name = "requests", File = "requests-2-py3-none-any.whl" }
        ];

        Assert.Equal(
            [
                "changes psgallery Pester from 5.7.1 to 5.7.2",
                "changes wheel PyYAML 6.0.2's file, hash or publisher",
                "changes which hosts install psgallery PSScriptAnalyzer 5.7.1: surface",
                "adds wheel requests 6.0.2"
            ],
            ToolsDocument.Changes(before, after));
        Assert.Equal(["removes psgallery Pester 5.7.1"], ToolsDocument.Changes([Pester()], []));
        Assert.Empty(ToolsDocument.Changes([Pester()], [Pester()]));
    }

    [Fact]
    public void NamesCompareAsTheirSourcesCompareThem()
    {
        Assert.Equal("zope-interface", ToolsDocument.Normalised("Zope__.Interface"));
        Assert.Equal(ToolsDocument.KeyOf("wheel", "PyYAML"), ToolsDocument.KeyOf("wheel", "pyyaml"));
        Assert.NotEqual(Pester(hosts: ["a"]), Pester());
        Assert.Equal(Pester().GetHashCode(), Pester(hosts: ["a"]).GetHashCode());
        Assert.False(Pester().Equals(null));
        Assert.Equal("every host", ToolsDocument.HostsText(null));
        Assert.Equal("a, b", ToolsDocument.HostsText(["a", "b"]));
    }
}
