namespace StruggleBusMonitor;

/// <summary>
/// Adds a Python package and everything it needs. Breadth first from the package the owner
/// picked: each new package gets the newest version that meets every requirement seen so far and
/// has a wheel for the hosts; its wheel is downloaded, checked against PyPI's hash and the
/// refusals, and its own requirements are read and followed. When a requirement cannot be met by
/// what is already chosen, it stops and says which, and nothing is added: it does not go back to
/// try other versions in this cut.
/// </summary>
internal sealed class PyPiResolver(IToolSources sources, IReadOnlyList<ToolEntry> listed, DateTimeOffset? now = null)
{
    /// <summary>The most packages one addition may bring in; more than this stops in words.</summary>
    public const int MostPackages = 60;

    private readonly Dictionary<string, Package> _packages = new(StringComparer.Ordinal);
    private readonly Queue<(PythonRequirement Requirement, string By)> _queue = new();
    private readonly List<(Package Package, PyPiPackage Found, PyPiFile File, string Sha256, string Asked)> _added = [];

    /// <summary>One package as the resolver knows it.</summary>
    private sealed class Package(string name)
    {
        public string Name { get; set; } = name;
        public List<(PythonRequirement Requirement, string By)> Wanted { get; } = [];
        public HashSet<string> Extras { get; } = new(StringComparer.Ordinal);
        public PythonVersion? Chosen { get; set; }
        public IReadOnlyList<PythonRequirement> Requires { get; set; } = [];
        public bool Listed { get; init; }
    }

    /// <summary>The new entries for <paramref name="name"/> at <paramref name="version"/> and what it needs. Throws, in words, when it cannot.</summary>
    public async Task<IReadOnlyList<ToolCandidate>> AddAsync(string name, string version, CancellationToken cancellationToken)
    {
        foreach (var tool in listed.Where(tool => tool.Kind == ToolsDocument.Wheel)) Pin(tool);
        var root = PythonRequirement.Parse($"{name}==={version}");
        if (_packages.ContainsKey(root.Key)) throw new InvalidOperationException($"{name} is already on the list. Remove it first to choose another version.");
        _queue.Enqueue((root, string.Empty));
        while (_queue.TryDequeue(out var next)) await TakeAsync(next.Requirement, next.By, cancellationToken);
        return _added.Select(added => Candidate(added.Package, added.Found, added.File, added.Sha256, added.Asked)).ToList();
    }

    private void Pin(ToolEntry tool)
    {
        var package = new Package(tool.Name) { Listed = true, Chosen = PythonVersion.Parse(tool.Version) };
        package.Wanted.Add((PythonRequirement.Parse($"{tool.Name}==={tool.Version}"), "the current list"));
        _packages[tool.Key[(ToolsDocument.Wheel.Length + 1)..]] = package;
    }

    private async Task TakeAsync(PythonRequirement requirement, string by, CancellationToken cancellationToken)
    {
        var package = _packages.TryGetValue(requirement.Key, out var known) ? known : Add(requirement);
        package.Wanted.Add((requirement, by));
        if (package.Chosen is { } chosen)
        {
            Keep(package, chosen, requirement, by);
            return;
        }

        await ChooseAsync(package, requirement.Name, cancellationToken);
    }

    private Package Add(PythonRequirement requirement)
    {
        if (_packages.Count(pair => !pair.Value.Listed) >= MostPackages)
        {
            throw new InvalidOperationException($"Stopped: adding this would bring in more than {MostPackages} packages. Nothing was added.");
        }

        var package = new Package(requirement.Name);
        _packages[requirement.Key] = package;
        return package;
    }

    /// <summary>A package already chosen: the new requirement must accept it, and any new extras it asks for are followed.</summary>
    private void Keep(Package package, PythonVersion chosen, PythonRequirement requirement, string by)
    {
        if (!requirement.Admits(chosen))
        {
            throw new InvalidOperationException(
                $"Stopped: {By(by)} needs {package.Name} {requirement.VersionsText}, but {package.Name} {chosen} is already chosen ({Wants(package, requirement)}). "
                + "The app does not go back to try other versions yet, so nothing was added.");
        }

        var fresh = requirement.Extras.Where(package.Extras.Add).ToList();
        if (fresh.Count == 0) return;
        if (package.Listed) throw new InvalidOperationException($"Stopped: {By(by)} needs {package.Name} with [{string.Join(",", fresh)}], and {package.Name} is already on the list without it. Nothing was added.");
        Follow(package, requirement.Extras);
    }

    private async Task ChooseAsync(Package package, string asked, CancellationToken cancellationToken)
    {
        var found = PyPi.Package(await sources.GetAsync(PyPi.PackageAddress(asked), ToolSourceRules.MostJson, cancellationToken));
        package.Name = found.Name;
        var version = Newest(package, found);
        var file = found.WheelFor(version)!;
        var bytes = await sources.GetAsync(file.Address, ToolSourceRules.MostFile, cancellationToken);
        if (PyPi.HashProblem(file, bytes) is { } problem) throw new InvalidOperationException(problem);
        package.Requires = ArtifactChecks.RequireSafeWheel(file.FileName, bytes, found.Name).Select(PythonRequirement.Parse).ToList();
        package.Chosen = version;
        foreach (var (requirement, _) in package.Wanted) package.Extras.UnionWith(requirement.Extras);
        _added.Add((package, found, file, Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(bytes)), asked));
        Follow(package, package.Extras);
    }

    /// <summary>The newest version with a wheel that meets every requirement seen for this package; throws in words when there is none.</summary>
    private static PythonVersion Newest(Package package, PyPiPackage found)
    {
        var namesPrerelease = package.Wanted.Any(want => want.Requirement.Specifiers.Any(specifier => specifier.NamesPrerelease || specifier.Operator == "==="));
        var meets = found.Versions.Where(version => package.Wanted.All(want => want.Requirement.Admits(version))).ToList();
        var usable = meets.Where(version => namesPrerelease || !version.IsPrerelease).FirstOrDefault(version => found.WheelFor(version) is not null);
        if (usable is not null) return usable;
        if (meets.Count == 0) throw new InvalidOperationException(NoVersion(package));
        throw new InvalidOperationException($"Refused: {found.Name} has no wheel for Python {ToolsDocument.Python} on 64-bit Windows at {VersionsOf(meets)}. The app never adds a source package, so nothing was added.");
    }

    private static string VersionsOf(List<PythonVersion> versions) =>
        versions.Count == 1 ? $"version {versions[0]}" : $"any version that fits ({string.Join(", ", versions.Take(3))}{(versions.Count > 3 ? ", …" : string.Empty)})";

    private static string NoVersion(Package package) =>
        package.Wanted.Count == 1
            ? $"Stopped: PyPI has no release of {package.Name} that is {package.Wanted[0].Requirement.VersionsText}. Nothing was added."
            : $"Stopped: no single version of {package.Name} meets every requirement: {string.Join("; ", package.Wanted.Select(want => $"{By(want.By)} needs {want.Requirement.VersionsText}"))}. Nothing was added.";

    /// <summary>Queue the requirements of a chosen package that apply on the hosts with these extras.</summary>
    private void Follow(Package package, IReadOnlyCollection<string> extras)
    {
        foreach (var requirement in package.Requires.Where(requirement => PythonMarker.Applies(requirement.Marker, extras)))
        {
            _queue.Enqueue((requirement, package.Name));
        }
    }

    private static string Wants(Package package, PythonRequirement except) =>
        string.Join("; ", package.Wanted.Where(want => !ReferenceEquals(want.Requirement, except)).Select(want => $"{By(want.By)} asked for {want.Requirement.VersionsText}"));

    private static string By(string by) => by.Length == 0 ? "you" : by;

    private ToolCandidate Candidate(Package package, PyPiPackage found, PyPiFile file, string sha256, string asked)
    {
        var version = package.Chosen!.Text;
        var entry = new ToolEntry(ToolsDocument.Wheel, found.Name, version, sha256, Python: ToolsDocument.Python, File: file.FileName);
        var neededBy = package.Wanted.Select(want => want.By).Where(by => by.Length > 0).Distinct(StringComparer.Ordinal).ToList();
        return new ToolCandidate(entry, PyPi.ReleasePage(found.Name, version), found.Maintainer, PyPi.DateOf(file.Uploaded), file.FileName,
            neededBy, PyPi.IsLookAlike(asked, found.Name), asked, found.History, found.History.IsNew(now ?? DateTimeOffset.UtcNow));
    }
}
