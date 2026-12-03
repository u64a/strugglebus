using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Xml;
using System.Xml.Linq;

namespace StruggleBusMonitor;

/// <summary>One module on the PowerShell Gallery at one version, as its feed describes it.</summary>
internal sealed record GalleryModule(
    string Name,
    string Version,
    string Authors,
    string Published,
    string Dependencies,
    string DetailsPage,
    string PackageHash,
    string HashAlgorithm,
    bool IsPrerelease);

/// <summary>Reading the PowerShell Gallery's feed, its addresses, and what the app decides about a module.</summary>
internal static partial class Gallery
{
    public const string NeedsOtherModules = "This module needs other modules; that is not supported yet.";

    private const string Root = "https://www.powershellgallery.com/api/v2/";
    private static readonly XNamespace Atom = "http://www.w3.org/2005/Atom";
    private static readonly XNamespace Data = "http://schemas.microsoft.com/ado/2007/08/dataservices";
    private static readonly XNamespace Meta = "http://schemas.microsoft.com/ado/2007/08/dataservices/metadata";

    /// <summary>The extensions of a module's files that can carry an Authenticode signature.</summary>
    private static readonly string[] SignedKinds = [".psd1", ".psm1", ".ps1", ".ps1xml", ".dll"];

    [GeneratedRegex(@"\A[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?\z")]
    private static partial Regex NameForm();

    /// <summary>Why the typed text cannot be searched for, or null. Names are letters, digits, dots, dashes and underscores.</summary>
    public static string? SearchProblem(string text) =>
        NameForm().IsMatch(text) ? null : "Type a name: letters, digits, dots, dashes and underscores only.";

    public static Uri SearchAddress(string text) =>
        new($"{Root}Search()?searchTerm='{Uri.EscapeDataString(text)}'&includePrerelease=false&$filter=IsLatestVersion&$top=20");

    /// <summary>The most versions of one module the page asks the Gallery for, newest first.</summary>
    public const int VersionsShown = 40;

    public static Uri VersionsAddress(string name) =>
        new($"{Root}FindPackagesById()?id='{Uri.EscapeDataString(name)}'&$filter=IsPrerelease%20eq%20false&$orderby=Published%20desc&$top={VersionsShown}");

    public static Uri ModuleAddress(string name, string version) =>
        new($"{Root}Packages(Id='{Uri.EscapeDataString(name)}',Version='{Uri.EscapeDataString(version)}')");

    public static Uri DownloadAddress(string name, string version) =>
        new($"{Root}package/{Uri.EscapeDataString(name)}/{Uri.EscapeDataString(version)}");

    /// <summary>The modules a feed lists. Throws, in words, for a feed it cannot read.</summary>
    public static IReadOnlyList<GalleryModule> Modules(byte[] feed)
    {
        try
        {
            var settings = new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit, XmlResolver = null };
            using var reader = XmlReader.Create(new MemoryStream(feed), settings);
            var root = XDocument.Load(reader).Root!;
            var entries = root.Name == Atom + "entry" ? [root] : root.Elements(Atom + "entry");
            return entries.Select(Module).ToList();
        }
        catch (Exception error) when (error is XmlException or NullReferenceException or FormatException)
        {
            throw new InvalidOperationException("The PowerShell Gallery's answer could not be read, so nothing was added.");
        }
    }

    private static GalleryModule Module(XElement entry)
    {
        var properties = entry.Element(Meta + "properties") ?? throw new FormatException();
        string Read(string name) => properties.Element(Data + name)?.Value ?? string.Empty;
        return new GalleryModule(
            NameOf(entry, Read("Id")), Either(Read("NormalizedVersion"), Read("Version")), Read("Authors"), DateOf(Read("Published")),
            Read("Dependencies"), Read("GalleryDetailsUrl"), Read("PackageHash"), Read("PackageHashAlgorithm"),
            string.Equals(Read("IsPrerelease"), "true", StringComparison.OrdinalIgnoreCase));
    }

    private static string NameOf(XElement entry, string id) =>
        id.Length > 0 ? id : entry.Element(Atom + "title")?.Value ?? throw new FormatException();

    private static string Either(string first, string second) => first.Length > 0 ? first : second;

    private static string DateOf(string published) =>
        DateTime.TryParse(published, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var when)
            ? when.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture)
            : "not stated";

    /// <summary>The versions of a module, newest first, pre-releases left out.</summary>
    public static IReadOnlyList<string> Versions(IEnumerable<GalleryModule> modules) =>
        modules.Where(module => !module.IsPrerelease).Select(module => module.Version).Distinct(StringComparer.OrdinalIgnoreCase)
            .OrderByDescending(VersionKey, Comparer<IReadOnlyList<long>>.Create(CompareParts)).ToList();

    private static IReadOnlyList<long> VersionKey(string version) =>
        version.Split('-')[0].Split('.').Select(part => long.TryParse(part, NumberStyles.None, CultureInfo.InvariantCulture, out var number) ? number : 0).ToList();

    private static int CompareParts(IReadOnlyList<long>? one, IReadOnlyList<long>? two)
    {
        var (left, right) = (one!, two!);
        var length = Math.Max(left.Count, right.Count);
        return Enumerable.Range(0, length).Select(index => Part(left, index).CompareTo(Part(right, index))).FirstOrDefault(order => order != 0);
    }

    private static long Part(IReadOnlyList<long> parts, int index) => index < parts.Count ? parts[index] : 0;

    /// <summary>Why this module cannot go on the list, before anything is downloaded, or null.</summary>
    public static string? ModuleProblem(GalleryModule module) =>
        module.Dependencies.Trim().Length > 0 ? NeedsOtherModules : null;

    /// <summary>Why the downloaded package is not the one the Gallery describes, or null. The Gallery publishes a SHA-512.</summary>
    public static string? HashProblem(GalleryModule module, byte[] package)
    {
        if (module.PackageHash.Length == 0 || !module.HashAlgorithm.Equals("SHA512", StringComparison.OrdinalIgnoreCase))
        {
            return $"The PowerShell Gallery publishes no SHA-512 for {module.Name} {module.Version}, so the app cannot check the file it downloaded. It is not added.";
        }

        return Convert.ToBase64String(SHA512.HashData(package)) == module.PackageHash
            ? null
            : $"Refused: {module.Name} {module.Version} as downloaded does not match the hash the PowerShell Gallery publishes for it. Nothing was added.";
    }

    /// <summary>
    /// The publisher the list names: the organisation of the signer when every file that can be
    /// signed is validly signed by the same organisation; null when any is not, as hosts would
    /// then refuse the module.
    /// </summary>
    public static string? Publisher(IReadOnlyList<FileSignature> signatures)
    {
        if (signatures.Count == 0 || signatures.Any(signature => !signature.Valid)) return null;
        var organisations = signatures.Select(signature => signature.SubjectOrganisation).Distinct(StringComparer.Ordinal).ToList();
        return organisations.Count == 1 && IsPlainOrganisation(organisations[0]) ? organisations[0] : null;
    }

    private static bool IsPlainOrganisation(string organisation) =>
        organisation.Length > 0 && ToolsDocument.Problem(new ToolEntry(ToolsDocument.Gallery, "probe", "1.0.0", new string('0', 64), organisation)) is null;

    /// <summary>
    /// The signatures on the module's signable files, read by writing them to a fresh folder under
    /// the app's temporary folder, which is removed afterwards.
    /// </summary>
    public static IReadOnlyList<FileSignature> Signatures(byte[] package, Func<string, FileSignature> read)
    {
        var folder = Path.Combine(Path.GetTempPath(), "sb-tools-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        try
        {
            using var zip = new ZipArchive(new MemoryStream(package, writable: false), ZipArchiveMode.Read);
            return zip.Entries.Where(IsSignable).Take(400).Select((entry, index) => ReadOne(entry, folder, index, read)).ToList();
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    private static bool IsSignable(ZipArchiveEntry entry) =>
        SignedKinds.Contains(Path.GetExtension(entry.Name), StringComparer.OrdinalIgnoreCase);

    private static FileSignature ReadOne(ZipArchiveEntry entry, string folder, int index, Func<string, FileSignature> read)
    {
        var path = Path.Combine(folder, index.ToString(CultureInfo.InvariantCulture) + Path.GetExtension(entry.Name).ToLowerInvariant());
        entry.ExtractToFile(path);
        return read(path);
    }

    /// <summary>
    /// A module's first release and how many it has, from its versions as the page already read
    /// them. When the Gallery gave as many as the page asks for, there may be older ones.
    /// </summary>
    public static PackageHistory History(IReadOnlyList<GalleryModule> versions)
    {
        var stable = versions.Where(module => !module.IsPrerelease).ToList();
        var first = stable.Select(module => PyPi.WhenOf(module.Published)).OfType<DateTimeOffset>().DefaultIfEmpty().Min();
        var count = stable.Select(module => module.Version).Distinct(StringComparer.OrdinalIgnoreCase).Count();
        return new PackageHistory(first == default ? null : first, count, count >= VersionsShown);
    }

    /// <summary>The history from the versions the page read, with the chosen one counted when the page read none.</summary>
    public static PackageHistory History(IReadOnlyList<GalleryModule>? versions, GalleryModule chosen) => History([.. versions ?? [], chosen]);

    /// <summary>The entry and everything the owner sees about it.</summary>
    public static ToolCandidate Candidate(GalleryModule module, byte[] package, string? publisher, string searched, PackageHistory? history = null, DateTimeOffset? now = null)
    {
        history ??= History([module]);
        var entry = new ToolEntry(ToolsDocument.Gallery, module.Name, module.Version, Convert.ToHexStringLower(SHA256.HashData(package)), publisher);
        var page = module.DetailsPage.StartsWith("https://www.powershellgallery.com/", StringComparison.Ordinal)
            ? module.DetailsPage
            : $"https://www.powershellgallery.com/packages/{Uri.EscapeDataString(module.Name)}/{Uri.EscapeDataString(module.Version)}";
        var who = publisher is null ? $"{Authors(module)} (its files are not all signed by one publisher)" : $"{publisher} (signed); authors: {Authors(module)}";
        return new ToolCandidate(entry, page, who, module.Published, $"{module.Name.ToLowerInvariant()}.{module.Version}.nupkg", [],
            !string.Equals(module.Name, searched, StringComparison.OrdinalIgnoreCase), searched, history, history.IsNew(now ?? DateTimeOffset.UtcNow));
    }

    private static string Authors(GalleryModule module) => module.Authors.Length > 0 ? module.Authors : "not stated";
}

/// <summary>Adding one module: look it up at the exact version, refuse one with dependencies, download, check and read its publisher.</summary>
internal static class GalleryAdder
{
    /// <summary><paramref name="versions"/> are the module's versions as the page read them, for its age; none means only this one is known.</summary>
    public static async Task<ToolCandidate> AddAsync(IToolSources sources, Func<string, FileSignature> read, string name, string version, string searched, CancellationToken cancellationToken,
        IReadOnlyList<GalleryModule>? versions = null, DateTimeOffset? now = null)
    {
        var modules = Gallery.Modules(await sources.GetAsync(Gallery.ModuleAddress(name, version), ToolSourceRules.MostJson, cancellationToken));
        var module = modules.FirstOrDefault() ?? throw new InvalidOperationException($"The PowerShell Gallery has no {name} {version}.");
        if (Gallery.ModuleProblem(module) is { } refused) throw new InvalidOperationException(refused);
        var package = await sources.GetAsync(Gallery.DownloadAddress(module.Name, module.Version), ToolSourceRules.MostFile, cancellationToken);
        if (Gallery.HashProblem(module, package) is { } problem) throw new InvalidOperationException(problem);
        var fileName = $"{module.Name.ToLowerInvariant()}.{module.Version}.nupkg";
        ArtifactChecks.RequireSafeNupkg(fileName, package);
        return Gallery.Candidate(module, package, Gallery.Publisher(Gallery.Signatures(package, read)), searched, Gallery.History(versions, module), now);
    }
}
