using System.Text.Json;

namespace StruggleBusMonitor.Tests;

/// <summary>A recorded PyPI: each package's JSON and its wheels, as the app would download them.</summary>
internal sealed class RecordedPyPi
{
    private readonly Dictionary<string, Dictionary<string, List<object>>> _releases = new(StringComparer.Ordinal);
    private readonly Dictionary<string, string> _names = new(StringComparer.Ordinal);

    public RecordedToolSources Sources { get; } = new();

    /// <summary>A release with one wheel built from <paramref name="requires"/>. The published hash is the wheel's own unless given.</summary>
    public RecordedPyPi Release(string name, string version, string[]? requires = null, string? file = null, string? publishedHash = null, bool yanked = false, string? requiresPython = null, params (string Path, string Text)[] more)
    {
        var wheel = ToolFiles.Wheel(name, version, requires, more);
        file ??= $"{name}-{version}-py3-none-any.whl";
        var address = new Uri($"https://files.pythonhosted.org/packages/xx/{file}");
        Sources.Answer(address, wheel);
        _names[name.ToLowerInvariant()] = name;
        var releases = _releases.TryGetValue(name.ToLowerInvariant(), out var known) ? known : _releases[name.ToLowerInvariant()] = new();
        if (!releases.TryGetValue(version, out var files)) releases[version] = files = [];
        files.Add(new Dictionary<string, object?>
        {
            ["filename"] = file,
            ["url"] = address.AbsoluteUri,
            ["digests"] = new Dictionary<string, string> { ["sha256"] = publishedHash ?? ToolFiles.Sha256(wheel) },
            ["upload_time_iso_8601"] = "2024-08-06T20:31:50.123456Z",
            ["yanked"] = yanked,
            ["requires_python"] = requiresPython,
        });
        Publish(name);
        return this;
    }

    /// <summary>A release with only a source package.</summary>
    public RecordedPyPi SourceOnly(string name, string version)
    {
        _names[name.ToLowerInvariant()] = name;
        var releases = _releases.TryGetValue(name.ToLowerInvariant(), out var known) ? known : _releases[name.ToLowerInvariant()] = new();
        releases[version] = [new Dictionary<string, object> { ["filename"] = $"{name}-{version}.tar.gz", ["url"] = $"https://files.pythonhosted.org/packages/xx/{name}-{version}.tar.gz", ["digests"] = new Dictionary<string, string> { ["sha256"] = ToolsDocumentTests.HashA } }];
        Publish(name);
        return this;
    }

    private void Publish(string name)
    {
        var key = name.ToLowerInvariant();
        var json = JsonSerializer.Serialize(new { info = new { name = _names[key], maintainer = "", author = $"{_names[key]} authors" }, releases = _releases[key] });
        Sources.Answer(PyPi.PackageAddress(name), json);
        if (name != key) Sources.Answer(PyPi.PackageAddress(key), json);
    }
}

/// <summary>Adding a Python package: the wheel, its hash, its dependencies and where the resolver stops.</summary>
public sealed class PyPiResolverTests
{
    private static Task<IReadOnlyList<ToolCandidate>> Add(RecordedPyPi pypi, string name, string version, IReadOnlyList<ToolEntry>? listed = null) =>
        new PyPiResolver(pypi.Sources, listed ?? []).AddAsync(name, version, CancellationToken.None);

    private static async Task<string> Refusal(RecordedPyPi pypi, string name, string version, IReadOnlyList<ToolEntry>? listed = null) =>
        (await Assert.ThrowsAsync<InvalidOperationException>(() => Add(pypi, name, version, listed))).Message;

    [Fact]
    public async Task EachDependencyBecomesItsOwnEntryAtTheNewestVersionThatFits()
    {
        var pypi = new RecordedPyPi()
            .Release("requests", "2.32.3", ["idna<4,>=2.5", "urllib3<3,>=1.21.1", "PySocks>=1.5.6; extra == \"socks\"", "colorama; sys_platform != \"win32\"", "win-only; platform_system == \"Windows\""])
            .Release("idna", "3.10").Release("idna", "4.0")
            .Release("urllib3", "2.2.3", ["idna>=3"]).Release("urllib3", "3.0.0a1")
            .Release("win-only", "1.0");

        var found = await Add(pypi, "requests", "2.32.3");

        Assert.Equal(["requests 2.32.3", "idna 3.10", "urllib3 2.2.3", "win-only 1.0"], found.Select(c => $"{c.Entry.Name} {c.Entry.Version}"));
        var idna = found[1];
        Assert.Equal(["requests", "urllib3"], idna.NeededBy);
        Assert.Equal(("idna-3.10-py3-none-any.whl", "3.12", "https://pypi.org/project/idna/3.10/"), (idna.Entry.File, idna.Entry.Python, idna.SourcePage));
        Assert.Equal(("idna authors", "2024-08-06", false), (idna.Publisher, idna.Released, idna.LookAlike));
        Assert.Equal(ToolFiles.Sha256(pypi.Sources.Answers["https://files.pythonhosted.org/packages/xx/idna-3.10-py3-none-any.whl"]), idna.Entry.Sha256);
        Assert.Empty(found[0].NeededBy);
        Assert.DoesNotContain(pypi.Sources.Asked, address => address.Contains("pysocks", StringComparison.OrdinalIgnoreCase) || address.Contains("colorama", StringComparison.Ordinal));
    }

    [Fact]
    public async Task ExtrasAskedForAreFollowed()
    {
        var pypi = new RecordedPyPi()
            .Release("app", "1.0", ["requests[socks]>=2"])
            .Release("requests", "2.32.3", ["PySocks>=1.5.6; extra == \"socks\""])
            .Release("PySocks", "1.7.1");

        var found = await Add(pypi, "app", "1.0");

        Assert.Equal(["app", "requests", "PySocks"], found.Select(c => c.Entry.Name));
    }

    [Fact]
    public async Task TheWheelForCpython312OnWindowsIsChosenAndASourceOnlyReleaseIsRefused()
    {
        var pypi = new RecordedPyPi()
            .Release("PyYAML", "6.0.2", file: "PyYAML-6.0.2-cp312-cp312-win32.whl")
            .Release("PyYAML", "6.0.2", file: "PyYAML-6.0.2-cp312-cp312-win_amd64.whl")
            .Release("PyYAML", "6.0.2", file: "PyYAML-6.0.2-cp313-cp313-win_amd64.whl")
            .SourceOnly("lxml", "5.0");

        Assert.Equal("PyYAML-6.0.2-cp312-cp312-win_amd64.whl", Assert.Single(await Add(pypi, "pyyaml", "6.0.2")).FileName);
        Assert.Equal("Refused: lxml has no wheel for Python 3.12 on 64-bit Windows at version 5.0. The app never adds a source package, so nothing was added.", await Refusal(pypi, "lxml", "5.0"));
    }

    [Fact]
    public async Task TwoRequirementsThatCannotBothBeMetStopInWords()
    {
        var pypi = new RecordedPyPi()
            .Release("app", "1.0", ["a", "b"])
            .Release("a", "1.0", ["idna<3"]).Release("b", "1.0", ["idna>=3"])
            .Release("idna", "2.10").Release("idna", "3.10");

        Assert.Equal("Stopped: b needs idna >=3, but idna 2.10 is already chosen (a asked for <3). The app does not go back to try other versions yet, so nothing was added.", await Refusal(pypi, "app", "1.0"));
    }

    [Fact]
    public async Task ARequirementNoReleaseMeetsStopsInWords()
    {
        var pypi = new RecordedPyPi().Release("app", "1.0", ["idna>=9"]).Release("idna", "3.10");

        Assert.Equal("Stopped: PyPI has no release of idna that is >=9. Nothing was added.", await Refusal(pypi, "app", "1.0"));
    }

    [Fact]
    public async Task AToolAlreadyListedIsKeptAndChecked()
    {
        var pypi = new RecordedPyPi().Release("app", "1.0", ["idna<3"]).Release("app", "2.0", ["idna>=3"]).Release("other", "1.0", ["idna[x]"]);
        IReadOnlyList<ToolEntry> listed = [new(ToolsDocument.Wheel, "idna", "3.10", ToolsDocumentTests.HashA, Python: "3.12", File: "idna-3.10-py3-none-any.whl")];

        Assert.Equal(["app"], (await Add(pypi, "app", "2.0", listed)).Select(c => c.Entry.Name));
        Assert.StartsWith("Stopped: app needs idna <3, but idna 3.10 is already chosen (the current list asked for ===3.10).", await Refusal(pypi, "app", "1.0", listed));
        Assert.Equal("Stopped: other needs idna with [x], and idna is already on the list without it. Nothing was added.", await Refusal(pypi, "other", "1.0", listed));
        Assert.Equal("IDNA is already on the list. Remove it first to choose another version.", await Refusal(pypi, "IDNA", "3.10", listed));
    }

    [Fact]
    public async Task AWheelWhoseHashDiffersFromPyPisIsRefused()
    {
        var pypi = new RecordedPyPi().Release("idna", "3.10", publishedHash: ToolsDocumentTests.HashA).Release("six", "1.0", publishedHash: "");

        Assert.Equal("Refused: idna-3.10-py3-none-any.whl as downloaded does not match the sha256 PyPI publishes for it. Nothing was added.", await Refusal(pypi, "idna", "3.10"));
        Assert.Equal("PyPI publishes no sha256 for six-1.0-py3-none-any.whl, so the app cannot check the file it downloaded. It is not added.", await Refusal(pypi, "six", "1.0"));
    }

    [Fact]
    public async Task AnUnsafeWheelIsRefusedBeforeItsDependenciesAreRead()
    {
        var pypi = new RecordedPyPi().Release("evil", "1.0", ["idna"], more: ("evil.pth", "import os"));

        Assert.StartsWith("Refused: evil-1.0-py3-none-any.whl ", await Refusal(pypi, "evil", "1.0"));
        Assert.DoesNotContain(pypi.Sources.Asked, address => address.Contains("idna", StringComparison.Ordinal));
    }

    [Fact]
    public async Task ALookAlikeIsFlagged()
    {
        var pypi = new RecordedPyPi().Release("requestz", "1.0");
        pypi.Sources.Answer(PyPi.PackageAddress("requests"), pypi.Sources.Answers[PyPi.PackageAddress("requestz").AbsoluteUri]);

        var found = Assert.Single(await Add(pypi, "requests", "1.0"));

        Assert.Equal((true, "requests"), (found.LookAlike, found.Searched));
    }

    [Fact]
    public async Task ANewProjectIsWarnedAndAnOldOneIsNot()
    {
        var pypi = new RecordedPyPi().Release("fresh", "1.0").Release("idna", "3.8").Release("idna", "3.9").Release("idna", "3.10");
        var later = new DateTimeOffset(2026, 12, 1, 0, 0, 0, TimeSpan.Zero);
        var soon = new DateTimeOffset(2024, 9, 1, 0, 0, 0, TimeSpan.Zero);

        var fresh = Assert.Single(await new PyPiResolver(pypi.Sources, [], later).AddAsync("fresh", "1.0", CancellationToken.None));
        var old = Assert.Single(await new PyPiResolver(pypi.Sources, [], later).AddAsync("idna", "3.10", CancellationToken.None));
        var recent = Assert.Single(await new PyPiResolver(pypi.Sources, [], soon).AddAsync("idna", "3.10", CancellationToken.None));

        Assert.Equal((true, "first release 2024-08-06, 1 release"), (fresh.NewProject, fresh.History!.Text));
        Assert.Equal((false, "first release 2024-08-06, 3 releases"), (old.NewProject, old.History!.Text));
        Assert.True(recent.NewProject);
    }

    [Fact]
    public async Task TooManyPackagesStop()
    {
        var pypi = new RecordedPyPi();
        for (var i = 0; i <= PyPiResolver.MostPackages; i++) pypi.Release($"p{i}", "1.0", i < PyPiResolver.MostPackages ? [$"p{i + 1}"] : null);

        Assert.Equal("Stopped: adding this would bring in more than 60 packages. Nothing was added.", await Refusal(pypi, "p0", "1.0"));
    }

    [Fact]
    public async Task APackagePyPiDoesNotKnowStopsInWords()
    {
        var error = await Assert.ThrowsAnyAsync<Exception>(() => Add(new RecordedPyPi(), "nothing-here", "1.0"));

        Assert.False(string.IsNullOrWhiteSpace(error.Message));
    }
}

/// <summary>Reading PyPI's JSON API and its files.</summary>
public sealed class PyPiTests
{
    [Fact]
    public void APackageIsReadWithItsVersionsNewestFirst()
    {
        var json = """
            {"info":{"name":"PyYAML","maintainer":null,"author":"","maintainer_email":"keeper@example.invalid"},
             "releases":{"6.0.2":[{"filename":"a.whl","url":"https://files.pythonhosted.org/a.whl","digests":{"sha256":"ab"},"upload_time":"2024-08-06T20:31:50"}],
                         "7.0rc1":[{"filename":"b.whl","url":"https://files.pythonhosted.org/b.whl","digests":{},"yanked":false}],
                         "5.0":[{"filename":"c.whl","url":"https://files.pythonhosted.org/c.whl","yanked":true}],
                         "4.0":[], "not a version":[{"filename":"d.whl","url":"https://files.pythonhosted.org/d.whl"}]}}
            """u8.ToArray();

        var package = PyPi.Package(json);

        Assert.Equal(("PyYAML", "keeper@example.invalid"), (package.Name, package.Maintainer));
        Assert.Equal(["7.0rc1", "6.0.2"], package.Versions.Select(v => v.Text));
        Assert.Equal("6.0.2", package.Newest!.Text);
        Assert.Equal(("ab", "2024-08-06T20:31:50"), (package.Releases["6.0.2"][0].Sha256, package.Releases["6.0.2"][0].Uploaded));
        Assert.Equal(string.Empty, package.Releases["7.0rc1"][0].Sha256);
        Assert.Equal("7.0rc1", PyPi.Package("""{"info":{"name":"x"},"releases":{"7.0rc1":[{"filename":"b.whl","url":"https://files.pythonhosted.org/b.whl"}]}}"""u8.ToArray()).Newest!.Text);
        Assert.Equal("not stated on PyPI", PyPi.Package("""{"info":{"name":"x"},"releases":{}}"""u8.ToArray()).Maintainer);
        Assert.Null(PyPi.Package("""{"info":{"name":"x"},"releases":{}}"""u8.ToArray()).Newest);
    }

    [Theory]
    [InlineData("not json")]
    [InlineData("""{"releases":{}}""")]
    [InlineData("""{"info":{"name":""},"releases":{}}""")]
    [InlineData("""{"info":{"name":"x"},"releases":{"1":[{"url":"https://files.pythonhosted.org/a"}]}}""")]
    [InlineData("""{"info":{"name":"x"},"releases":{"1":[{"filename":"a"}]}}""")]
    [InlineData("""{"info":{"name":"x"},"releases":{"1":[{"filename":"a","url":"not a url"}]}}""")]
    [InlineData("""{"info":{"name":"x"},"releases":[]}""")]
    public void AnAnswerThatCannotBeReadIsSaidInWords(string json)
    {
        var error = Assert.Throws<InvalidOperationException>(() => PyPi.Package(System.Text.Encoding.UTF8.GetBytes(json)));

        Assert.Equal("PyPI's answer could not be read, so nothing was added.", error.Message);
    }

    [Theory]
    [InlineData(null, true)]
    [InlineData(">=3.8", true)]
    [InlineData(">=3.8, <4", true)]
    [InlineData(">=3.13", false)]
    [InlineData("<3.12.5", false)]
    [InlineData("~=3.12", true)]
    [InlineData("nonsense", false)]
    public void AFileRunsOn312WhenItsRequiresPythonAdmitsEvery312Release(string? requiresPython, bool runs) =>
        Assert.Equal(runs, PyPi.RunsOn312(new PyPiFile("a.whl", new Uri("https://files.pythonhosted.org/a.whl"), "", "", false, requiresPython)));

    [Fact]
    public void DatesNamesAndAddressesAreAsTheOwnerReadsThem()
    {
        Assert.Equal("2024-08-06", PyPi.DateOf("2024-08-06T23:31:50+02:00"));
        Assert.Equal("not stated", PyPi.DateOf(""));
        Assert.True(PyPi.IsLookAlike("requests", "requestz"));
        Assert.False(PyPi.IsLookAlike("PyYAML", "pyyaml"));
        Assert.False(PyPi.IsLookAlike("typing_extensions", "typing-extensions"));
        Assert.Equal(("requests", "pyyaml", (string?)null, (string?)null), (WellKnown.NearMiss(ToolsDocument.Wheel, "reqeusts"), WellKnown.NearMiss(ToolsDocument.Wheel, "Py_Yamll"), WellKnown.NearMiss(ToolsDocument.Wheel, "Requests"), WellKnown.NearMiss(ToolsDocument.Wheel, "flask")));
        Assert.Equal("Pester", WellKnown.NearMiss(ToolsDocument.Gallery, "pester5"));
        Assert.Null(WellKnown.NearMiss(ToolsDocument.Gallery, "pester"));
        Assert.Equal("https://pypi.org/pypi/a%20b/json", PyPi.PackageAddress("a b").AbsoluteUri);
    }
}
