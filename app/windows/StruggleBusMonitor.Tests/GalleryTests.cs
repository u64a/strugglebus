using System.IO;
using System.Text;

namespace StruggleBusMonitor.Tests;

/// <summary>Reading the PowerShell Gallery and adding one module, with recorded answers.</summary>
public sealed class GalleryTests
{
    private static readonly byte[] Package = ToolFiles.Zip(("Pester.psd1", "@{}"), ("Pester.psm1", "# module"), ("bin/Pester.dll", "x"), ("readme.md", "hello"));

    private static FileSignature Signed(string organisation = "Pester Team", bool valid = true) => new(valid, "AB", organisation, "Issuer");

    [Fact]
    public void AddressesAreTheGallerysOwn()
    {
        Assert.Equal("https://www.powershellgallery.com/api/v2/Search()?searchTerm='Pester'&includePrerelease=false&$filter=IsLatestVersion&$top=20", Gallery.SearchAddress("Pester").ToString());
        Assert.Equal("https://www.powershellgallery.com/api/v2/FindPackagesById()?id='Pester'&$filter=IsPrerelease%20eq%20false&$orderby=Published%20desc&$top=40", Gallery.VersionsAddress("Pester").OriginalString);
        Assert.Equal("https://www.powershellgallery.com/api/v2/Packages(Id='Pester',Version='5.7.1')", Gallery.ModuleAddress("Pester", "5.7.1").ToString());
        Assert.Equal("https://www.powershellgallery.com/api/v2/package/Pester/5.7.1", Gallery.DownloadAddress("Pester", "5.7.1").ToString());
        Assert.Null(Gallery.SearchProblem("Az.Accounts"));
        Assert.Equal("Type a name: letters, digits, dots, dashes and underscores only.", Gallery.SearchProblem("Pester'&x"));
    }

    [Fact]
    public void AFeedAndASingleEntryAreRead()
    {
        var feed = Encoding.UTF8.GetBytes(GalleryFeed.Feed(GalleryFeed.Entry("Pester", "5.7.1", Package), GalleryFeed.Entry("Pester", "6.0.0-alpha1", Package, prerelease: true, published: "soon")));

        var modules = Gallery.Modules(feed);

        Assert.Equal(2, modules.Count);
        Assert.Equal(("Pester", "5.7.1", "Pester Team", "2025-01-08", false), (modules[0].Name, modules[0].Version, modules[0].Authors, modules[0].Published, modules[0].IsPrerelease));
        Assert.Equal("not stated", modules[1].Published);
        Assert.True(modules[1].IsPrerelease);
        Assert.Single(Gallery.Modules(Encoding.UTF8.GetBytes(GalleryFeed.Entry("Pester", "5.7.1", Package))));
    }

    [Theory]
    [InlineData("not xml")]
    [InlineData("<!DOCTYPE x [<!ENTITY a \"b\">]><feed xmlns=\"http://www.w3.org/2005/Atom\"/>")]
    [InlineData("<feed xmlns=\"http://www.w3.org/2005/Atom\"><entry/></feed>")]
    public void AFeedThatCannotBeReadIsRefusedInWords(string feed) =>
        Assert.Equal("The PowerShell Gallery's answer could not be read, so nothing was added.",
            Assert.Throws<InvalidOperationException>(() => Gallery.Modules(Encoding.UTF8.GetBytes(feed))).Message);

    [Fact]
    public void VersionsAreNewestFirstAndStableOnly()
    {
        GalleryModule Module(string version, bool pre = false) => new("Pester", version, "", "", "", "", "", "", pre);

        Assert.Equal(["10.0.0", "5.10.0", "5.7.1", "5.7"], Gallery.Versions([Module("5.7.1"), Module("5.10.0"), Module("6.0.0", pre: true), Module("10.0.0"), Module("5.7"), Module("5.7.1")]));
    }

    [Fact]
    public void AModuleThatNeedsOthersIsRefusedInTheBriefsWords()
    {
        var module = Gallery.Modules(Encoding.UTF8.GetBytes(GalleryFeed.Entry("Az", "12.0.0", Package, dependencies: "Az.Accounts:[3.0.0, ]:")))[0];

        Assert.Equal("This module needs other modules; that is not supported yet.", Gallery.ModuleProblem(module));
    }

    [Fact]
    public void TheDownloadMustMatchTheGallerysHash()
    {
        var good = Gallery.Modules(Encoding.UTF8.GetBytes(GalleryFeed.Entry("Pester", "5.7.1", Package)))[0];

        Assert.Null(Gallery.HashProblem(good, Package));
        Assert.Equal("Refused: Pester 5.7.1 as downloaded does not match the hash the PowerShell Gallery publishes for it. Nothing was added.", Gallery.HashProblem(good, [1, 2]));
        Assert.Contains("publishes no SHA-512 for Pester 5.7.1", Gallery.HashProblem(good with { PackageHash = "" }, Package));
        Assert.Contains("publishes no SHA-512", Gallery.HashProblem(good with { HashAlgorithm = "SHA256" }, Package));
    }

    [Fact]
    public void ThePublisherIsNamedOnlyWhenEveryFileIsValidlySignedByOneOrganisation()
    {
        Assert.Equal("Pester Team", Gallery.Publisher([Signed(), Signed()]));
        Assert.Null(Gallery.Publisher([]));
        Assert.Null(Gallery.Publisher([Signed(), Signed(valid: false)]));
        Assert.Null(Gallery.Publisher([Signed(), Signed("Other")]));
        Assert.Null(Gallery.Publisher([Signed("")]));
        Assert.Null(Gallery.Publisher([Signed("O=\"bad\"")]));
    }

    [Fact]
    public void SignaturesAreReadFromTheSignableFilesInATemporaryFolderThatIsRemoved()
    {
        var read = new List<string>();
        string? folder = null;

        var signatures = Gallery.Signatures(Package, path =>
        {
            read.Add(Path.GetFileName(path));
            folder = Path.GetDirectoryName(path);
            Assert.True(File.Exists(path));
            return Signed();
        });

        Assert.Equal(["0.psd1", "1.psm1", "2.dll"], read);
        Assert.Equal(3, signatures.Count);
        Assert.StartsWith("sb-tools-", Path.GetFileName(folder));
        Assert.False(Directory.Exists(folder));
    }

    [Fact]
    public async Task AddingAModuleDownloadsChecksAndDescribesIt()
    {
        var sources = new RecordedToolSources()
            .Answer(Gallery.ModuleAddress("Pester", "5.7.1"), GalleryFeed.Entry("Pester", "5.7.1", Package))
            .Answer(Gallery.DownloadAddress("Pester", "5.7.1"), Package);

        var found = await GalleryAdder.AddAsync(sources, _ => Signed(), "Pester", "5.7.1", "pester", CancellationToken.None);

        Assert.Equal(new ToolEntry(ToolsDocument.Gallery, "Pester", "5.7.1", ToolFiles.Sha256(Package), "Pester Team"), found.Entry);
        Assert.Equal("https://www.powershellgallery.com/packages/Pester/5.7.1", found.SourcePage);
        Assert.Equal("Pester Team (signed); authors: Pester Team", found.Publisher);
        Assert.Equal(("2025-01-08", "pester.5.7.1.nupkg", false, (string?)null), (found.Released, found.FileName, found.LookAlike, found.PulledInBy));
    }

    [Fact]
    public async Task AnUnsignedLookAlikeIsDescribedSo()
    {
        var sources = new RecordedToolSources()
            .Answer(Gallery.ModuleAddress("Pestr", "1.0.0"), GalleryFeed.Entry("Pestr", "1.0.0", Package).Replace("<d:Authors>Pester Team</d:Authors>", "<d:Authors></d:Authors>").Replace("https://www.powershellgallery.com/packages/Pestr/1.0.0", "https://evil.example/"))
            .Answer(Gallery.DownloadAddress("Pestr", "1.0.0"), Package);

        var found = await GalleryAdder.AddAsync(sources, _ => Signed(valid: false), "Pestr", "1.0.0", "Pester", CancellationToken.None);

        Assert.Null(found.Entry.Publisher);
        Assert.Equal("not stated (its files are not all signed by one publisher)", found.Publisher);
        Assert.Equal("https://www.powershellgallery.com/packages/Pestr/1.0.0", found.SourcePage);
        Assert.True(found.LookAlike);
    }

    [Fact]
    public async Task AModulesAgeComesFromTheVersionsThePageRead()
    {
        var sources = new RecordedToolSources()
            .Answer(Gallery.ModuleAddress("Pester", "5.7.1"), GalleryFeed.Entry("Pester", "5.7.1", Package))
            .Answer(Gallery.DownloadAddress("Pester", "5.7.1"), Package);
        var now = new DateTimeOffset(2025, 2, 1, 0, 0, 0, TimeSpan.Zero);
        var few = Gallery.Modules(Encoding.UTF8.GetBytes(GalleryFeed.Feed(GalleryFeed.Entry("Pester", "5.7.1", Package), GalleryFeed.Entry("Pester", "5.7.0", Package, published: "2024-12-30T10:00:00"))));
        var many = Enumerable.Range(0, Gallery.VersionsShown - 1).Select(i => few[0] with { Version = $"4.{i}.0", Published = "2020-01-01" }).Append(few[0]).ToList();

        var young = await GalleryAdder.AddAsync(sources, _ => Signed(), "Pester", "5.7.1", "Pester", CancellationToken.None, few, now);
        var old = await GalleryAdder.AddAsync(sources, _ => Signed(), "Pester", "5.7.1", "Pester", CancellationToken.None, many, now);

        Assert.Equal((true, "first release 2024-12-30, 2 releases"), (young.NewProject, young.History!.Text));
        Assert.Equal((false, "first release on or before 2020-01-01, 40 or more releases"), (old.NewProject, old.History!.Text));
    }

    [Fact]
    public async Task AddingRefusesAMissingModuleOneWithDependenciesAndABadDownload()
    {
        var sources = new RecordedToolSources()
            .Answer(Gallery.ModuleAddress("Empty", "1.0.0"), GalleryFeed.Feed())
            .Answer(Gallery.ModuleAddress("Az", "1.0.0"), GalleryFeed.Entry("Az", "1.0.0", Package, dependencies: "Az.Accounts::"))
            .Answer(Gallery.ModuleAddress("Bad", "1.0.0"), GalleryFeed.Entry("Bad", "1.0.0", Package))
            .Answer(Gallery.DownloadAddress("Bad", "1.0.0"), [9]);

        Task<ToolCandidate> Add(string name) => GalleryAdder.AddAsync(sources, _ => Signed(), name, "1.0.0", name, CancellationToken.None);

        Assert.Equal("The PowerShell Gallery has no Empty 1.0.0.", (await Assert.ThrowsAsync<InvalidOperationException>(() => Add("Empty"))).Message);
        Assert.Equal(Gallery.NeedsOtherModules, (await Assert.ThrowsAsync<InvalidOperationException>(() => Add("Az"))).Message);
        Assert.StartsWith("Refused: Bad 1.0.0 as downloaded", (await Assert.ThrowsAsync<InvalidOperationException>(() => Add("Bad"))).Message);
        Assert.DoesNotContain(Gallery.DownloadAddress("Az", "1.0.0").AbsoluteUri, sources.Asked);
    }
}
