using System.Text;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>
/// One tool on the site's tool list, exactly as <c>tools.toml</c> states it. A module from the
/// PowerShell Gallery has a <see cref="Publisher"/> when its files are signed; a Python wheel has
/// <see cref="Python"/> and <see cref="File"/>. <see cref="Hosts"/> is null for every host.
/// </summary>
internal sealed record ToolEntry(
    string Kind,
    string Name,
    string Version,
    string Sha256,
    string? Publisher = null,
    string? Python = null,
    string? File = null,
    IReadOnlyList<string>? Hosts = null)
{
    /// <summary>What the list knows the tool by: its kind and its name, compared as the source compares names.</summary>
    public string Key => ToolsDocument.KeyOf(Kind, Name);

    /// <summary>"wheel PyYAML 6.0.2", for sentences.</summary>
    public string Label => $"{Kind} {Name} {Version}";

    public bool Equals(ToolEntry? other) =>
        other is not null && Fields.Equals(other.Fields) && ToolsDocument.SameHosts(Hosts, other.Hosts);

    private (string, string, string, string, string?, string?, string?) Fields => (Kind, Name, Version, Sha256, Publisher, Python, File);

    public override int GetHashCode() => HashCode.Combine(Kind, Name, Version, Sha256);
}

/// <summary>A tool list read from the bus: its serial and its tools.</summary>
internal sealed record ToolsList(long Serial, IReadOnlyList<ToolEntry> Tools);

/// <summary>
/// The site's tool list (<c>tools.toml</c>, design section 2): composed to exact bytes, read back
/// strictly, and checked. Every value is one of a few plain forms, so a value never needs TOML
/// escapes and never holds an address, a path or a command: hosts build every download address
/// themselves from a fixed list of sources.
/// </summary>
internal static partial class ToolsDocument
{
    public const string Gallery = "psgallery";
    public const string Wheel = "wheel";

    /// <summary>The only Python a list may name in this cut. The host's own Python (3.13) is never touched.</summary>
    public const string Python = "3.12";

    private static readonly string[] GalleryKeys = ["kind", "name", "version", "sha256", "publisher", "hosts"];
    private static readonly string[] WheelKeys = ["kind", "python", "name", "version", "file", "sha256", "hosts"];

    [GeneratedRegex(@"\A[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?\z")]
    private static partial Regex NameForm();

    [GeneratedRegex(@"\A[A-Za-z0-9](?:[A-Za-z0-9.+!_-]{0,62}[A-Za-z0-9])?\z")]
    private static partial Regex VersionForm();

    [GeneratedRegex(@"\A[0-9a-f]{64}\z")]
    private static partial Regex HashForm();

    [GeneratedRegex(@"\A[A-Za-z0-9][A-Za-z0-9._+!-]{0,194}\.whl\z")]
    private static partial Regex WheelFileForm();

    [GeneratedRegex(@"\A[\p{L}\p{N}](?:[\p{L}\p{N} .,&()'_-]{0,198}[\p{L}\p{N}.)])?\z")]
    private static partial Regex PublisherForm();

    [GeneratedRegex(@"\A[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\z")]
    private static partial Regex HostForm();

    [GeneratedRegex(@"[-_.]+")]
    private static partial Regex Separators();

    [GeneratedRegex(@"\A(?<key>[a-z0-9_]+)[ \t]*=[ \t]*(?:""(?<text>[^""\\\x00-\x1f\x7f]*)""|(?<list>\[)[ \t]*(?:""(?<item>[^""\\\x00-\x1f\x7f]*)""(?:[ \t]*,[ \t]*""(?<item>[^""\\\x00-\x1f\x7f]*)"")*[ \t]*,?)?[ \t]*\]|(?<number>[0-9]{1,15}))[ \t]*(?:#.*)?\z")]
    private static partial Regex KeyValue();

    /// <summary>A Python package's name as PyPI compares names (PEP 503): lower case, each run of - _ . as one -.</summary>
    public static string Normalised(string name) => Separators().Replace(name, "-").ToLowerInvariant();

    /// <summary>The same tool whatever the case: the Gallery ignores case and PyPI normalises names.</summary>
    public static string KeyOf(string kind, string name) => $"{kind}:{Normalised(name)}";

    public static bool SameHosts(IReadOnlyList<string>? one, IReadOnlyList<string>? other) =>
        (one ?? []).SequenceEqual(other ?? [], StringComparer.Ordinal) && (one is null) == (other is null);

    // ---- Composing ---------------------------------------------------------------------------

    /// <summary>
    /// The document, in the design's field order, one blank line before each tool, LF line
    /// endings. Throws, in words, for any value a host would refuse.
    /// </summary>
    public static string Compose(long serial, IReadOnlyList<ToolEntry> tools)
    {
        if (serial < 1) throw new InvalidOperationException("A tool list's serial starts at 1.");
        if (ListProblem(tools) is { } problem) throw new InvalidOperationException(problem);
        var text = new StringBuilder($"serial = {serial}\n");
        foreach (var tool in tools) text.Append('\n').Append(Block(tool));
        return text.ToString();
    }

    /// <summary>The exact bytes signed and published: UTF-8 with no byte-order mark.</summary>
    public static byte[] Bytes(long serial, IReadOnlyList<ToolEntry> tools) =>
        new UTF8Encoding(encoderShouldEmitUTF8Identifier: false).GetBytes(Compose(serial, tools));

    private static string Block(ToolEntry tool)
    {
        var lines = new List<string> { "[[tool]]", Line("kind", tool.Kind) };
        if (tool.Kind == Wheel) lines.Add(Line("python", tool.Python!));
        lines.Add(Line("name", tool.Name));
        lines.Add(Line("version", tool.Version));
        if (tool.Kind == Wheel) lines.Add(Line("file", tool.File!));
        lines.Add(Line("sha256", tool.Sha256));
        if (tool.Publisher is { } publisher) lines.Add(Line("publisher", publisher));
        if (tool.Hosts is { } hosts) lines.Add($"hosts = [{string.Join(", ", hosts.Select(host => $"\"{host}\""))}]");
        return string.Join("\n", lines) + "\n";
    }

    private static string Line(string key, string value) => $"{key} = \"{value}\"";

    // ---- Checking ----------------------------------------------------------------------------

    /// <summary>The first thing a host would refuse in the list, in words, or null.</summary>
    public static string? ListProblem(IReadOnlyList<ToolEntry> tools)
    {
        foreach (var tool in tools)
        {
            if (Problem(tool) is { } problem) return problem;
        }

        var twice = tools.GroupBy(tool => tool.Key).FirstOrDefault(group => group.Count() > 1);
        return twice is null ? null : $"The list names {twice.First().Kind} {twice.First().Name} twice. A tool is listed once, at one version.";
    }

    /// <summary>The first thing wrong with one tool, in words, or null.</summary>
    public static string? Problem(ToolEntry tool) => tool.Kind switch
    {
        Gallery => CommonProblem(tool) ?? GalleryProblem(tool),
        Wheel => CommonProblem(tool) ?? WheelProblem(tool),
        _ => $"\"{tool.Kind}\" is not a kind of tool hosts install. A tool is a PowerShell Gallery module (psgallery) or a Python wheel (wheel)."
    };

    private static string? CommonProblem(ToolEntry tool)
    {
        if (!NameForm().IsMatch(tool.Name)) return $"\"{tool.Name}\" is not a name hosts accept: letters, digits, dots, dashes and underscores only.";
        if (!VersionForm().IsMatch(tool.Version)) return $"{tool.Name}'s version \"{tool.Version}\" is not one hosts accept.";
        if (!HashForm().IsMatch(tool.Sha256)) return $"{tool.Name}'s sha256 is not 64 lower-case hexadecimal characters.";
        return HostsProblem(tool);
    }

    private static string? HostsProblem(ToolEntry tool)
    {
        if (tool.Hosts is not { } hosts) return null;
        if (hosts.Count == 0) return $"{tool.Name} is narrowed to no host at all. Leave the hosts out for every host.";
        if (hosts.FirstOrDefault(host => !HostForm().IsMatch(host)) is { } bad) return $"\"{bad}\" is not a machine name: lower-case letters, digits and dashes only.";
        return hosts.Distinct(StringComparer.Ordinal).Count() == hosts.Count ? null : $"{tool.Name} names the same host twice.";
    }

    private static string? GalleryProblem(ToolEntry tool)
    {
        if (tool.Python is not null || tool.File is not null) return $"{tool.Name} is a PowerShell Gallery module, which has no python or file.";
        return tool.Publisher is { } publisher && !PublisherForm().IsMatch(publisher)
            ? $"{tool.Name}'s publisher \"{publisher}\" is not a plain organisation name."
            : null;
    }

    private static string? WheelProblem(ToolEntry tool)
    {
        if (tool.Python != Python) return $"{tool.Name} is for Python \"{tool.Python}\". Tool lists install wheels for Python {Python} only.";
        if (tool.Publisher is not null) return $"{tool.Name} is a Python wheel, which has no publisher.";
        return IsWheelFile(tool.File) ? null : $"{tool.Name}'s file \"{tool.File}\" is not a wheel's file name.";
    }

    private static bool IsWheelFile(string? file) =>
        file is not null && WheelFileForm().IsMatch(file) && !file.Contains("..", StringComparison.Ordinal);

    // ---- Reading -----------------------------------------------------------------------------

    /// <summary>
    /// The list a document states, read strictly: a serial, then <c>[[tool]]</c> tables with the
    /// design's keys and nothing else. Throws, in words, for anything else, so the app never
    /// builds on a list it only partly understands.
    /// </summary>
    public static ToolsList Read(string text)
    {
        var reader = new Reader();
        var lines = text.Split('\n');
        for (var index = 0; index < lines.Length; index++) reader.Take(lines[index].Trim(' ', '\t', '\r'), index + 1);
        return reader.Finish();
    }

    /// <summary>The state of one strict reading, line by line.</summary>
    private sealed class Reader
    {
        private long? _serial;
        private Dictionary<string, Match>? _table;
        private readonly List<Dictionary<string, Match>> _tables = [];

        public void Take(string line, int number)
        {
            if (line.Length == 0 || line[0] == '#') return;
            if (line == "[[tool]]")
            {
                _table = [];
                _tables.Add(_table);
                return;
            }

            Value(KeyValue().Match(line), number);
        }

        private void Value(Match match, int number)
        {
            if (!match.Success) throw Refused($"Line {number} is not a line this app reads in a tool list.");
            var key = match.Groups["key"].Value;
            if (_table is null) Top(key, match, number);
            else if (!_table.TryAdd(key, match)) throw Refused($"Line {number} gives \"{key}\" a second time.");
        }

        private void Top(string key, Match match, int number)
        {
            if (key != "serial" || !match.Groups["number"].Success || _serial is not null) throw Refused($"Line {number} is not the one serial line before the first tool.");
            _serial = long.Parse(match.Groups["number"].Value, System.Globalization.CultureInfo.InvariantCulture);
        }

        public ToolsList Finish()
        {
            if (_serial is not ({ } serial and > 0)) throw Refused("The list has no serial line, so the app cannot tell which list it is.");
            var tools = _tables.Select(Entry).ToList();
            return ListProblem(tools) is { } problem ? throw Refused(problem) : new ToolsList(serial, tools);
        }

        private static ToolEntry Entry(Dictionary<string, Match> table)
        {
            var kind = TextOf(table, "kind") ?? throw Refused("A tool in the list has no kind.");
            var allowed = kind == Wheel ? WheelKeys : GalleryKeys;
            if (table.Keys.FirstOrDefault(key => !allowed.Contains(key)) is { } unknown) throw Refused($"A {kind} tool in the list has a key \"{unknown}\" this app does not know.");
            return new ToolEntry(
                kind, Required(table, "name"), Required(table, "version"), Required(table, "sha256"),
                TextOf(table, "publisher"), TextOf(table, "python"), TextOf(table, "file"), HostsOf(table));
        }

        private static string Required(Dictionary<string, Match> table, string key) =>
            TextOf(table, key) ?? throw Refused($"A tool in the list has no {key} given as plain text.");

        private static string? TextOf(Dictionary<string, Match> table, string key) =>
            table.TryGetValue(key, out var match) && match.Groups["text"].Success ? match.Groups["text"].Value : null;

        private static List<string>? HostsOf(Dictionary<string, Match> table)
        {
            if (!table.TryGetValue("hosts", out var match)) return null;
            if (!match.Groups["list"].Success) throw Refused("A tool's hosts are not a list of machine names.");
            return match.Groups["item"].Captures.Select(capture => capture.Value).ToList();
        }
    }

    private static InvalidOperationException Refused(string reason) =>
        new($"The tool list on the bus is not one this app reads: {reason}");

    // ---- Serials and changes ------------------------------------------------------------------

    /// <summary>The serial the next publish carries: one above what the bus holds, or 1 for the first list.</summary>
    public static long NextSerial(long? stored) => (stored ?? 0) + 1;

    /// <summary>Why this serial cannot be published over what the bus holds, or null. Hosts ignore a serial that is not higher.</summary>
    public static string? SerialProblem(long serial, long? stored) =>
        stored is { } held && serial <= held
            ? $"The bus already holds tool list serial {held}. This list is serial {serial}, which is not higher, so hosts would ignore it. It is not published."
            : null;

    /// <summary>What the new list changes from the current one, one sentence a line. Empty when nothing changes.</summary>
    public static IReadOnlyList<string> Changes(IReadOnlyList<ToolEntry> before, IReadOnlyList<ToolEntry> after)
    {
        var old = before.ToDictionary(tool => tool.Key);
        var changes = new List<string>();
        foreach (var tool in after)
        {
            if (!old.Remove(tool.Key, out var was)) changes.Add($"adds {tool.Label}");
            else if (!was.Equals(tool)) changes.Add(Changed(was, tool));
        }

        changes.AddRange(old.Values.Select(tool => $"removes {tool.Label}"));
        return changes;
    }

    private static string Changed(ToolEntry was, ToolEntry now)
    {
        if (was.Version != now.Version) return $"changes {now.Kind} {now.Name} from {was.Version} to {now.Version}";
        return SameHosts(was.Hosts, now.Hosts)
            ? $"changes {now.Label}'s file, hash or publisher"
            : $"changes which hosts install {now.Label}: {HostsText(now.Hosts)}";
    }

    /// <summary>"every host", or the machine names.</summary>
    public static string HostsText(IReadOnlyList<string>? hosts) => hosts is null ? "every host" : string.Join(", ", hosts);
}
