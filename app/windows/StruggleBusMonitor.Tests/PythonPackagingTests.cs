namespace StruggleBusMonitor.Tests;

/// <summary>Python versions, version clauses, requirements, environment markers and the choice of wheel.</summary>
public sealed class PythonPackagingTests
{
    private static PythonVersion V(string text) => PythonVersion.Parse(text) ?? throw new InvalidOperationException(text);

    [Theory]
    [InlineData("1.0.dev1", "1.0a1")]
    [InlineData("1.0a1", "1.0a2")]
    [InlineData("1.0a2", "1.0b1")]
    [InlineData("1.0b1", "1.0rc1")]
    [InlineData("1.0rc1", "1.0")]
    [InlineData("1.0", "1.0.post1")]
    [InlineData("1.0.post1.dev1", "1.0.post1")]
    [InlineData("1.0", "1.0+local")]
    [InlineData("1.9", "1.10")]
    [InlineData("2.0", "1!0.1")]
    [InlineData("1.0", "1.0-1")]
    public void VersionsSortAsPipSortsThem(string lower, string higher)
    {
        Assert.True(V(lower).CompareTo(V(higher)) < 0);
        Assert.True(V(higher).CompareTo(V(lower)) > 0);
    }

    [Fact]
    public void VersionsReadTheirPartsAndKnowPreReleases()
    {
        Assert.Equal(0, V("1.0").CompareTo(V("1.0.0")));
        Assert.Equal(1, V("1.0").CompareTo(null));
        Assert.True(V("1.0rc1").IsPrerelease);
        Assert.True(V("1.0.dev0").IsPrerelease);
        Assert.False(V("1.0.post2").IsPrerelease);
        Assert.Equal("v2.0", V(" v2.0 ").ToString());
        Assert.Equal([1, 2, 0, 0], V("1.2").Padded(4).Select(part => (int)part));
        Assert.Null(PythonVersion.Parse("not a version"));
        Assert.Equal(2, V("1.0preview2").PreKind);
        Assert.Equal(0, V("1.0alpha").PreKind);
        Assert.Equal(1, V("1.0beta").PreKind);
        Assert.Equal(5, (int)V("1.0-r5").Post!.Value);
    }

    [Theory]
    [InlineData(">=2.0", "2.0", true)]
    [InlineData(">=2.0", "1.9", false)]
    [InlineData("<=2.0", "2.0", true)]
    [InlineData("<2.0", "2.0rc1", false)]
    [InlineData("<2.0", "1.9", true)]
    [InlineData(">2.0", "2.0.post1", false)]
    [InlineData(">2.0", "2.1", true)]
    [InlineData("==2.0", "2.0+local", true)]
    [InlineData("==2.0+a", "2.0+b", false)]
    [InlineData("==2.*", "2.5", true)]
    [InlineData("==2.*", "3.0", false)]
    [InlineData("!=2.*", "3.0", true)]
    [InlineData("!=2.0", "2.0", false)]
    [InlineData("~=2.2", "2.9", true)]
    [InlineData("~=2.2", "3.0", false)]
    [InlineData("~=2.2.1", "2.3", false)]
    [InlineData("===2.0", "2.0", true)]
    [InlineData("===2.0", "2.0.0", false)]
    public void ClausesAdmitAsPipAdmits(string clause, string version, bool admits) =>
        Assert.Equal(admits, PythonSpecifier.Parse(clause)!.Admits(V(version)));

    [Theory]
    [InlineData("~=2")]
    [InlineData(">=2.*")]
    [InlineData(">=nonsense")]
    [InlineData("2.0")]
    public void ClausesThatMeanNothingAreNotRead(string clause) => Assert.Null(PythonSpecifier.Parse(clause));

    [Fact]
    public void AClauseNamingAPreReleaseSaysSo()
    {
        Assert.True(PythonSpecifier.Parse(">=2.0b1")!.NamesPrerelease);
        Assert.False(PythonSpecifier.Parse(">=2.0")!.NamesPrerelease);
        Assert.Equal(">=2.0", PythonSpecifier.Parse(" >= 2.0 ")!.ToString());
    }

    [Fact]
    public void RequirementsReadTheirNameExtrasVersionsAndMarker()
    {
        var requirement = PythonRequirement.Parse("Requests[Socks, Security_x] (>=2.0,<3) ; python_version >= \"3.8\"");

        Assert.Equal("Requests", requirement.Name);
        Assert.Equal("requests", requirement.Key);
        Assert.Equal(["socks", "security-x"], requirement.Extras);
        Assert.Equal(">=2.0,<3", requirement.VersionsText);
        Assert.Equal("python_version >= \"3.8\"", requirement.Marker);
        Assert.True(requirement.Admits(V("2.5")));
        Assert.False(requirement.Admits(V("3.0")));
        Assert.Equal("any version", PythonRequirement.Parse("idna").VersionsText);
    }

    [Theory]
    [InlineData("pip @ https://example.com/pip.whl", "names an address is never followed")]
    [InlineData("foo >=", "The version \">=\"")]
    public void RequirementsTheAppCannotReadAreRefusedInWords(string text, string words) =>
        Assert.Contains(words, Assert.Throws<InvalidOperationException>(() => PythonRequirement.Parse(text)).Message);

    [Theory]
    [InlineData("", true)]
    [InlineData("sys_platform == \"win32\"", true)]
    [InlineData("sys_platform != 'win32'", false)]
    [InlineData("os_name == 'nt' and platform_machine == 'AMD64'", true)]
    [InlineData("platform_system == 'Linux' or platform_system == 'Darwin'", false)]
    [InlineData("python_version < '3.11'", false)]
    [InlineData("python_version >= '3.8'", true)]
    [InlineData("'3.8' <= python_version", true)]
    [InlineData("python_full_version >= '3.9.1'", true)]
    [InlineData("implementation_name == 'pypy'", false)]
    [InlineData("platform_python_implementation == 'CPython'", true)]
    [InlineData("extra == 'socks'", true)]
    [InlineData("extra == \"Other\"", false)]
    [InlineData("extra != 'socks'", false)]
    [InlineData("(sys_platform == 'win32' or os_name == 'posix') and extra == 'socks'", true)]
    [InlineData("'win' in sys_platform", true)]
    [InlineData("'linux' not in sys_platform", true)]
    public void MarkersAreJudgedForCPython312OnWindows(string marker, bool applies) =>
        Assert.Equal(applies, PythonMarker.Applies(marker, ["socks"]));

    [Theory]
    [InlineData("python_full_version < '3.12.4'", "depends on which 3.12 release")]
    [InlineData("platform_release == '10'", "names \"platform_release\"")]
    [InlineData("sys_platform == 'win32' sys_platform", "is not one the app reads")]
    [InlineData("sys_platform ==", "is not one the app reads")]
    [InlineData("sys_platform not == 'x'", "is not one the app reads")]
    [InlineData("(sys_platform == 'win32'", "is not one the app reads")]
    [InlineData("sys_platform == 'win32' $", "is not one the app reads")]
    [InlineData("extra >= 'socks'", "is not one the app reads")]
    [InlineData("os_name < 'nt'", "is not one the app reads")]
    [InlineData("extra == socks", "is not one the app reads")]
    public void MarkersTheAppCannotJudgeAreRefusedInWords(string marker, string words) =>
        Assert.Contains(words, Assert.Throws<InvalidOperationException>(() => PythonMarker.Applies(marker, [])).Message);

    private static PyPiFile File(string name, bool yanked = false) =>
        new(name, new Uri("https://files.pythonhosted.org/packages/" + name), new string('a', 64), "2025-01-01T00:00:00Z", yanked, null);

    [Theory]
    [InlineData("PyYAML-6.0.2-cp312-cp312-win_amd64.whl", 1)]
    [InlineData("cryptography-44.0.0-cp312-abi3-win_amd64.whl", 1)]
    [InlineData("thing-1.0-1-cp312-none-win_amd64.whl", 1)]
    [InlineData("idna-3.10-py3-none-any.whl", 2)]
    [InlineData("six-1.16.0-py2.py3-none-any.whl", 2)]
    [InlineData("PyYAML-6.0.2-cp313-cp313-win_amd64.whl", 0)]
    [InlineData("PyYAML-6.0.2-cp312-cp312-win32.whl", 0)]
    [InlineData("PyYAML-6.0.2-cp312-cp312-manylinux_2_17_x86_64.whl", 0)]
    [InlineData("thing-1.0-py3-abi3-any.whl", 0)]
    [InlineData("broken.whl", 0)]
    public void EachWheelIsRankedForTheHosts(string fileName, int rank) => Assert.Equal(rank, WheelChoice.Rank(fileName));

    [Fact]
    public void TheWindowsWheelIsChosenOverThePureOneAndNeverAnSdist()
    {
        PyPiFile[] files =
        [
            File("PyYAML-6.0.2.tar.gz"), File("PyYAML-6.0.2-py3-none-any.whl"),
            File("PyYAML-6.0.2-cp312-cp312-win_amd64.whl"), File("PyYAML-6.0.2-cp312-abi3-win_amd64.whl", yanked: true)
        ];

        Assert.Equal("PyYAML-6.0.2-cp312-cp312-win_amd64.whl", WheelChoice.Choose(files)!.FileName);
        Assert.Equal("PyYAML-6.0.2-py3-none-any.whl", WheelChoice.Choose(files.Where(file => !file.FileName.Contains("cp312")))!.FileName);
        Assert.Null(WheelChoice.Choose([File("PyYAML-6.0.2.tar.gz"), File("PyYAML-6.0.2-cp313-cp313-win_amd64.whl")]));
    }
}
