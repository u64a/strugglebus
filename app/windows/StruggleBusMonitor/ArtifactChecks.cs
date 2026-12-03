using System.IO;
using System.IO.Compression;
using System.Text;

namespace StruggleBusMonitor;

/// <summary>
/// What the app refuses in a downloaded file before the owner can sign it (design section 4).
/// The hosts refuse the same; the app checks so that the owner never signs one. Each refusal
/// names the file and says why.
/// </summary>
internal static class ArtifactChecks
{
    /// <summary>A module package: every entry's path must stay inside the module's folder.</summary>
    public static void RequireSafeNupkg(string fileName, byte[] file)
    {
        using var zip = Open(fileName, file);
        foreach (var entry in zip.Entries) RequireSafePath(fileName, entry.FullName);
    }

    /// <summary>
    /// A wheel: safe paths, no start-up hook (a .pth file, sitecustomize or usercustomize) in its
    /// file list, no scripts, nothing in a .data folder but purelib/ and platlib/, and nothing
    /// outside its own top-level names and its .dist-info, as the hosts refuse (unsafe-content).
    /// <paramref name="name"/> is the package's name, else the file name's first part. Returns its <c>Requires-Dist</c> lines.
    /// </summary>
    public static IReadOnlyList<string> RequireSafeWheel(string fileName, byte[] file, string? name = null)
    {
        using var zip = Open(fileName, file);
        RequireSafeEntries(zip, fileName);
        var record = DistInfo(zip, fileName, "RECORD") ?? throw new InvalidOperationException($"Refused: {fileName} has no RECORD (its list of files), so the app cannot check what it installs.");
        var recorded = RecordPaths(record).ToList();
        RequireNoHooksOrScripts(fileName, recorded);
        if (DistInfo(zip, fileName, "entry_points.txt") is { } entryPoints) RequireNoEntryScripts(fileName, entryPoints);
        RequireOwnNames(fileName, zip, recorded, OwnNames(DistInfo(zip, fileName, "top_level.txt"), name ?? NameInFile(fileName)));

        var metadata = DistInfo(zip, fileName, "METADATA") ?? throw new InvalidOperationException($"Refused: {fileName} has no METADATA, so the app cannot read what it needs.");
        return Headers(metadata, "Requires-Dist");
    }

    private static void RequireNoHooksOrScripts(string fileName, IEnumerable<string> paths)
    {
        foreach (var path in paths)
        {
            RequireNoHook(fileName, path);
            RequireNoScripts(fileName, path);
        }
    }

    /// <summary>The package's name as a wheel's file name gives it: the part before the first dash.</summary>
    private static string NameInFile(string fileName) => fileName.Split('-')[0].Replace(".whl", string.Empty, StringComparison.OrdinalIgnoreCase);

    private static void RequireSafeEntries(ZipArchive zip, string fileName)
    {
        foreach (var entry in zip.Entries)
        {
            RequireNoHook(fileName, entry.FullName);
            RequireNoScripts(fileName, entry.FullName);
        }
    }

    private static ZipArchive Open(string fileName, byte[] file)
    {
        try
        {
            return new ZipArchive(new MemoryStream(file, writable: false), ZipArchiveMode.Read);
        }
        catch (InvalidDataException)
        {
            throw new InvalidOperationException($"Refused: {fileName} is not a readable zip file.");
        }
    }

    /// <summary>Why a path in a package would land outside where it is installed, or null.</summary>
    public static string? PathProblem(string path)
    {
        if (path.StartsWith('/') || path.StartsWith('\\')) return "it is an absolute path";
        if (path.Contains(':')) return "it names a drive or a stream";
        return path.Split('/', '\\').Any(part => part == "..") ? "it climbs out of the folder with .." : null;
    }

    private static void RequireSafePath(string fileName, string path)
    {
        if (PathProblem(path) is { } problem) throw new InvalidOperationException($"Refused: {fileName} holds \"{path}\": {problem}.");
    }

    private static void RequireNoScripts(string fileName, string path)
    {
        var parts = path.Split('/');
        if (parts.Length <= 2 || !parts[0].EndsWith(".data", StringComparison.OrdinalIgnoreCase)) return;
        if (parts[1].Equals("scripts", StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidOperationException($"Refused: {fileName} installs the script \"{path}\". Tools on the list may not put programs on the hosts' path.");
        }

        if (!InstallsAsLibrary(parts[1]))
        {
            throw new InvalidOperationException($"Refused: {fileName} installs \"{path}\" outside its own package: a .data/{parts[1]}/ folder goes into Python's own folders. The hosts refuse it (unsafe-content).");
        }
    }

    /// <summary>The .data folders whose files install beside the package's own: the only ones the hosts allow.</summary>
    private static bool InstallsAsLibrary(string kind) =>
        kind.Equals("purelib", StringComparison.OrdinalIgnoreCase) || kind.Equals("platlib", StringComparison.OrdinalIgnoreCase);

    /// <summary>
    /// Every file, in the zip and in RECORD, is in the wheel's .dist-info or under one of its own
    /// top-level names: those top_level.txt lists, else the package's name with dashes as
    /// underscores. A module counts by its name without .py, .pyd or the Python 3.12 tag, as the hosts read it.
    /// </summary>
    private static void RequireOwnNames(string fileName, ZipArchive zip, IEnumerable<string> recorded, IReadOnlyList<string> own)
    {
        var distInfo = DistInfoFolder(zip);
        foreach (var path in zip.Entries.Select(entry => entry.FullName).Concat(recorded))
        {
            if (TopLevelName(path, distInfo) is { } top && !own.Contains(top, StringComparer.OrdinalIgnoreCase))
            {
                throw new InvalidOperationException($"Refused: {fileName} installs \"{path}\", which is not under its own top-level names ({string.Join(", ", own)}). The hosts refuse it (unsafe-content).");
            }
        }
    }

    /// <summary>The names top_level.txt lists, else the package's name with dashes as underscores.</summary>
    private static List<string> OwnNames(string? topLevel, string name)
    {
        var own = (topLevel ?? string.Empty).Replace("\r\n", "\n").Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).ToList();
        return own.Count > 0 ? own : [ToolsDocument.Normalised(name).Replace('-', '_')];
    }

    /// <summary>The wheel's .dist-info folder, the last one in the zip as the hosts take it; null when it has none.</summary>
    private static string? DistInfoFolder(ZipArchive zip) =>
        zip.Entries.Select(entry => entry.FullName.Split('/')).Where(parts => parts.Length > 1).Select(parts => parts[0])
            .LastOrDefault(first => first.EndsWith(".dist-info", StringComparison.OrdinalIgnoreCase));

    /// <summary>The top-level name a path installs as; null for the .dist-info and for a .data folder itself.</summary>
    private static string? TopLevelName(string path, string? distInfo)
    {
        var parts = path.Split('/');
        var first = parts[0];
        if (first == distInfo) return null;
        if (first.EndsWith(".data", StringComparison.OrdinalIgnoreCase))
        {
            if (parts.Length < 3) return null;
            first = parts[2];
        }

        return ModuleName(first);
    }

    /// <summary>A module file's name as it is imported: without .py or .pyd, then without the .cp312-win_amd64 tag.</summary>
    private static string ModuleName(string first)
    {
        foreach (var suffix in new[] { ".py", ".pyd" })
        {
            if (first.EndsWith(suffix, StringComparison.OrdinalIgnoreCase))
            {
                first = first[..^suffix.Length];
                break;
            }
        }

        const string Tag = ".cp312-win_amd64";
        return first.EndsWith(Tag, StringComparison.OrdinalIgnoreCase) ? first[..^Tag.Length] : first;
    }

    /// <summary>Why a file in a wheel's RECORD would run whenever Python starts, or null.</summary>
    public static string? HookProblem(string path)
    {
        var name = path.Split('/', '\\')[^1];
        if (name.EndsWith(".pth", StringComparison.OrdinalIgnoreCase)) return "a .pth file, which Python reads every time it starts";
        var stem = path.Split('/', '\\').Select(part => part.Split('.')[0])
            .FirstOrDefault(part => part.Equals("sitecustomize", StringComparison.OrdinalIgnoreCase) || part.Equals("usercustomize", StringComparison.OrdinalIgnoreCase));
        return stem is null ? null : $"{stem}, which Python runs every time it starts";
    }

    private static void RequireNoHook(string fileName, string path)
    {
        RequireSafePath(fileName, path);
        if (HookProblem(path) is { } problem) throw new InvalidOperationException($"Refused: {fileName} lists \"{path}\", {problem}.");
    }

    /// <summary>The paths a RECORD lists: the first field of each line, quoted or not.</summary>
    public static IEnumerable<string> RecordPaths(string record) =>
        record.Replace("\r\n", "\n").Split('\n', StringSplitOptions.RemoveEmptyEntries).Select(FirstField).Where(path => path.Length > 0);

    private static string FirstField(string line)
    {
        if (!line.StartsWith('"')) return line.Split(',')[0];
        var end = line.IndexOf("\",", 1, StringComparison.Ordinal);
        return (end < 0 ? line[1..].TrimEnd('"') : line[1..end]).Replace("\"\"", "\"");
    }

    private static void RequireNoEntryScripts(string fileName, string entryPoints)
    {
        var section = string.Empty;
        foreach (var line in entryPoints.Replace("\r\n", "\n").Split('\n').Select(line => line.Trim()))
        {
            if (line.StartsWith('[')) section = line.Trim('[', ']').Trim();
            else if (IsCommand(section, line))
            {
                throw new InvalidOperationException($"Refused: {fileName} installs a command ({section}: {line}). Tools on the list may not put programs on the hosts' path.");
            }
        }
    }

    private static bool IsCommand(string section, string line) =>
        section is "console_scripts" or "gui_scripts" && line.Length > 0 && !line.StartsWith('#');

    /// <summary>A file in the wheel's one .dist-info folder, as text; null when it has none.</summary>
    private static string? DistInfo(ZipArchive zip, string fileName, string name)
    {
        var found = zip.Entries.Where(entry => IsDistInfo(entry.FullName, name)).ToList();
        if (found.Count > 1) throw new InvalidOperationException($"Refused: {fileName} has more than one {name}.");
        if (found.Count == 0) return null;
        using var reader = new StreamReader(found[0].Open(), Encoding.UTF8);
        return reader.ReadToEnd();
    }

    private static bool IsDistInfo(string path, string name)
    {
        var parts = path.Split('/');
        return parts.Length == 2 && parts[0].EndsWith(".dist-info", StringComparison.OrdinalIgnoreCase) && parts[1] == name;
    }

    /// <summary>Every value of a header in a METADATA file (an e-mail style header block), continuation lines joined.</summary>
    public static IReadOnlyList<string> Headers(string metadata, string header) =>
        HeaderLines(metadata).Select(line => HeaderValue(line, header)).OfType<string>().ToList();

    /// <summary>The header block's lines, each continuation line joined to the one before; the block ends at the first blank line.</summary>
    private static List<string> HeaderLines(string metadata)
    {
        var lines = new List<string>();
        foreach (var line in metadata.Replace("\r\n", "\n").Split('\n').TakeWhile(line => line.Length > 0))
        {
            if (IsContinuation(line, lines)) lines[^1] += " " + line.Trim();
            else lines.Add(line);
        }

        return lines;
    }

    private static bool IsContinuation(string line, List<string> lines) => line[0] is ' ' or '\t' && lines.Count > 0;

    private static string? HeaderValue(string line, string header)
    {
        var colon = line.IndexOf(':');
        return colon > 0 && line[..colon].Equals(header, StringComparison.OrdinalIgnoreCase) ? line[(colon + 1)..].Trim() : null;
    }
}
