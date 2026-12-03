using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;

namespace StruggleBusMonitor;

/// <summary>
/// One tool the owner is about to put on the list, with everything he sees before signing
/// (security reviewer, condition 6): where it is described, who publishes it, when it was
/// released, the exact file and its hash, and which entry pulled it in.
/// </summary>
internal sealed record ToolCandidate(
    ToolEntry Entry,
    string SourcePage,
    string Publisher,
    string Released,
    string FileName,
    IReadOnlyList<string> NeededBy,
    bool LookAlike,
    string Searched,
    PackageHistory? History = null,
    bool NewProject = false)
{
    /// <summary>The entry that first pulled this one in; null for one the owner added himself.</summary>
    public string? PulledInBy => NeededBy.Count > 0 ? NeededBy[0] : null;
}

/// <summary>
/// How old a project is: its first release and how many releases it has, from the data already
/// fetched. <paramref name="AtLeast"/> when the source listed only the newest releases, so the
/// first may be earlier and there may be more.
/// </summary>
internal sealed record PackageHistory(DateTimeOffset? FirstRelease, int Releases, bool AtLeast = false)
{
    public const int NewDays = 90;
    public const int FewReleases = 3;
    public const string NewWarning = "New project: check this is the one you mean";

    /// <summary>A first release under 90 days before <paramref name="now"/>, none stated, or fewer than 3 releases.</summary>
    public bool IsNew(DateTimeOffset now) =>
        Releases < FewReleases || FirstRelease is not { } first || now - first < TimeSpan.FromDays(NewDays);

    /// <summary>"first release 2024-08-06, 12 releases", as the owner reads it beside the publisher.</summary>
    public string Text => $"{FirstText}, {Releases}{(AtLeast ? " or more releases" : Releases == 1 ? " release" : " releases")}";

    private string FirstText => FirstRelease is { } when
        ? $"first release {(AtLeast ? "on or before " : string.Empty)}{when.UtcDateTime.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture)}"
        : "first release not stated";
}

/// <summary>
/// Well-known package names, and names close enough to one to be a likely typosquat: within two
/// edits of it, compared case-insensitively after PyPI's name normalisation, but not exactly it.
/// </summary>
internal static class WellKnown
{
    public static readonly string[] Python =
    [
        "requests", "pytest", "pyyaml", "numpy", "pandas", "urllib3", "certifi", "idna", "charset-normalizer",
        "setuptools", "wheel", "packaging", "cryptography", "pydantic", "httpx"
    ];

    public static readonly string[] PowerShell = ["Pester", "PSScriptAnalyzer", "PowerShellGet", "PackageManagement"];

    public const int MostEdits = 2;

    /// <summary>The well-known name <paramref name="name"/> looks like but is not, or null.</summary>
    public static string? NearMiss(string kind, string name)
    {
        var known = kind == ToolsDocument.Gallery ? PowerShell : Python;
        var typed = ToolsDocument.Normalised(name);
        if (known.Any(one => ToolsDocument.Normalised(one) == typed)) return null;
        return known.FirstOrDefault(one => Distance(ToolsDocument.Normalised(one), typed) <= MostEdits);
    }

    /// <summary>The Levenshtein distance: the fewest single-character insertions, deletions and substitutions.</summary>
    public static int Distance(string one, string two)
    {
        var row = Enumerable.Range(0, two.Length + 1).ToArray();
        for (var i = 1; i <= one.Length; i++)
        {
            var previous = row[0];
            row[0] = i;
            for (var j = 1; j <= two.Length; j++)
            {
                var above = row[j];
                row[j] = Math.Min(Math.Min(row[j] + 1, row[j - 1] + 1), previous + (one[i - 1] == two[j - 1] ? 0 : 1));
                previous = above;
            }
        }

        return row[two.Length];
    }
}

/// <summary>One file of a release on PyPI.</summary>
internal sealed record PyPiFile(string FileName, Uri Address, string Sha256, string Uploaded, bool Yanked, string? RequiresPython);

/// <summary>A package on PyPI: its name as PyPI spells it, who keeps it, and its releases' files.</summary>
internal sealed record PyPiPackage(string Name, string Maintainer, IReadOnlyDictionary<string, IReadOnlyList<PyPiFile>> Releases)
{
    /// <summary>The release that is a version the app reads, newest first, yanked releases left out.</summary>
    public IReadOnlyList<PythonVersion> Versions =>
        Releases.Where(release => release.Value.Count > 0 && release.Value.Any(file => !file.Yanked))
            .Select(release => PythonVersion.Parse(release.Key))
            .OfType<PythonVersion>()
            .OrderDescending()
            .ToList();

    /// <summary>The newest version that is not a pre-release, or else the newest of all; null when there is none.</summary>
    public PythonVersion? Newest => Versions.FirstOrDefault(version => !version.IsPrerelease) ?? Versions.FirstOrDefault();

    /// <summary>The project's first upload and how many releases have any file, yanked or not.</summary>
    public PackageHistory History
    {
        get
        {
            var released = Releases.Values.Where(files => files.Count > 0).ToList();
            var first = released.SelectMany(files => files).Select(file => PyPi.WhenOf(file.Uploaded)).OfType<DateTimeOffset>().DefaultIfEmpty().Min();
            return new PackageHistory(first == default ? null : first, released.Count);
        }
    }

    /// <summary>The wheel the hosts would install for this version, or null.</summary>
    public PyPiFile? WheelFor(PythonVersion version) =>
        Releases.TryGetValue(version.Text, out var files) ? WheelChoice.Choose(files.Where(PyPi.RunsOn312)) : null;
}

/// <summary>Reading PyPI's JSON API and the rules for its addresses.</summary>
internal static class PyPi
{
    /// <summary>The JSON describing a package and all its releases.</summary>
    public static Uri PackageAddress(string name) => new($"https://pypi.org/pypi/{Uri.EscapeDataString(name)}/json");

    /// <summary>The page a person reads about one release.</summary>
    public static string ReleasePage(string name, string version) =>
        $"https://pypi.org/project/{Uri.EscapeDataString(name)}/{Uri.EscapeDataString(version)}/";

    /// <summary>The package a reply from PyPI's JSON API describes. Throws, in words, for a reply it cannot read.</summary>
    public static PyPiPackage Package(byte[] json)
    {
        try
        {
            using var document = JsonDocument.Parse(json);
            var info = document.RootElement.GetProperty("info");
            var releases = document.RootElement.GetProperty("releases").EnumerateObject()
                .ToDictionary(release => release.Name, release => (IReadOnlyList<PyPiFile>)release.Value.EnumerateArray().Select(File).ToList(), StringComparer.Ordinal);
            return new PyPiPackage(Text(info, "name") ?? throw new FormatException(), Maintainer(info), releases);
        }
        catch (Exception error) when (error is JsonException or KeyNotFoundException or InvalidOperationException or FormatException or UriFormatException)
        {
            throw new InvalidOperationException("PyPI's answer could not be read, so nothing was added.");
        }
    }

    private static PyPiFile File(JsonElement file) => new(
        Text(file, "filename") ?? throw new FormatException(),
        new Uri(Text(file, "url") ?? throw new FormatException()),
        Sha256(file),
        UploadTime(file),
        IsYanked(file),
        Text(file, "requires_python"));

    private static string Sha256(JsonElement file) =>
        file.TryGetProperty("digests", out var digests) ? Text(digests, "sha256") ?? string.Empty : string.Empty;

    private static string UploadTime(JsonElement file) =>
        Text(file, "upload_time_iso_8601") ?? Text(file, "upload_time") ?? string.Empty;

    private static bool IsYanked(JsonElement file) =>
        file.TryGetProperty("yanked", out var yanked) && yanked.ValueKind == JsonValueKind.True;

    private static string? Text(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String && value.GetString() is { Length: > 0 } text ? text : null;

    /// <summary>Who keeps the package, as PyPI states it: the maintainer, else the author, else their e-mail.</summary>
    private static string Maintainer(JsonElement info) =>
        new[] { "maintainer", "author", "maintainer_email", "author_email" }.Select(name => Text(info, name)).FirstOrDefault(text => text is not null)
        ?? "not stated on PyPI";

    /// <summary>Whether a file's Requires-Python admits every 3.12 release. A file that says nothing runs anywhere.</summary>
    public static bool RunsOn312(PyPiFile file)
    {
        if (string.IsNullOrWhiteSpace(file.RequiresPython)) return true;
        var clauses = file.RequiresPython.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).Select(PythonSpecifier.Parse).ToList();
        return clauses.All(clause => clause is not null)
            && new[] { "3.12.0", "3.12.99" }.All(text => clauses.All(clause => clause!.Admits(PythonVersion.Parse(text)!)));
    }

    /// <summary>The date part of an upload time, or "not stated".</summary>
    public static string DateOf(string uploaded) =>
        WhenOf(uploaded) is { } when ? when.UtcDateTime.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) : "not stated";

    /// <summary>An upload time, read as UTC when it names no offset; null when it cannot be read.</summary>
    public static DateTimeOffset? WhenOf(string uploaded) =>
        DateTimeOffset.TryParse(uploaded, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var when) ? when : null;

    /// <summary>Why a downloaded file cannot be used, comparing its hash with the one PyPI publishes; null when they match.</summary>
    public static string? HashProblem(PyPiFile file, byte[] bytes)
    {
        if (file.Sha256.Length == 0) return $"PyPI publishes no sha256 for {file.FileName}, so the app cannot check the file it downloaded. It is not added.";
        var computed = Convert.ToHexStringLower(SHA256.HashData(bytes));
        return string.Equals(computed, file.Sha256, StringComparison.OrdinalIgnoreCase)
            ? null
            : $"Refused: {file.FileName} as downloaded does not match the sha256 PyPI publishes for it. Nothing was added.";
    }

    /// <summary>Whether a package PyPI returned is not exactly the one asked for: a likely look-alike.</summary>
    public static bool IsLookAlike(string asked, string found) => ToolsDocument.Normalised(asked) != ToolsDocument.Normalised(found);
}
