using System.Globalization;
using System.Numerics;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>
/// A Python package version (PEP 440), compared as pip compares them. Release segments, an
/// epoch, a, b and rc pre-releases, post- and dev-releases and a local label.
/// </summary>
internal sealed partial class PythonVersion : IComparable<PythonVersion>
{
    [GeneratedRegex(@"\A\s*v?(?:(?<epoch>[0-9]+)!)?(?<release>[0-9]+(?:\.[0-9]+)*)(?:[-_.]?(?<pre>alpha|beta|preview|pre|rc|a|b|c)[-_.]?(?<preN>[0-9]+)?)?(?:-(?<postN1>[0-9]+)|[-_.]?(?:post|rev|r)[-_.]?(?<postN2>[0-9]+)?(?<post>))?(?:[-_.]?(?<dev>dev)[-_.]?(?<devN>[0-9]+)?)?(?:\+(?<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?\s*\z", RegexOptions.IgnoreCase)]
    private static partial Regex Form();

    private PythonVersion(string text) => Text = text;

    public string Text { get; }
    public BigInteger Epoch { get; private init; }
    public IReadOnlyList<BigInteger> Release { get; private init; } = [];
    public int PreKind { get; private init; } = 3;
    public BigInteger PreNumber { get; private init; }
    public BigInteger? Post { get; private init; }
    public BigInteger? Dev { get; private init; }
    public string Local { get; private init; } = string.Empty;

    public bool IsPrerelease => PreKind < 3 || Dev is not null;

    public static PythonVersion? Parse(string text)
    {
        var match = Form().Match(text);
        if (!match.Success) return null;
        var post = PostGroup(match);
        var hasDev = match.Groups["dev"].Success;
        return new PythonVersion(text.Trim())
        {
            Epoch = Number(match.Groups["epoch"]),
            Release = match.Groups["release"].Value.Split('.').Select(BigInteger.Parse).ToList(),
            PreKind = PreKindOf(match.Groups["pre"], post is not null, hasDev),
            PreNumber = Number(match.Groups["preN"]),
            Post = post is null ? null : Number(post),
            Dev = hasDev ? Number(match.Groups["devN"]) : null,
            Local = match.Groups["local"].Value.ToLowerInvariant()
        };
    }

    /// <summary>The group holding the post-release number, or null for no post-release.</summary>
    private static Group? PostGroup(Match match)
    {
        if (match.Groups["postN1"].Success) return match.Groups["postN1"];
        return match.Groups["post"].Success ? match.Groups["postN2"] : null;
    }

    private static BigInteger Number(Group group) => group.Success && group.Value.Length > 0 ? BigInteger.Parse(group.Value, CultureInfo.InvariantCulture) : BigInteger.Zero;

    private static readonly Dictionary<string, int> PreKinds = new(StringComparer.OrdinalIgnoreCase)
    {
        ["a"] = 0, ["alpha"] = 0, ["b"] = 1, ["beta"] = 1, ["rc"] = 2, ["c"] = 2, ["pre"] = 2, ["preview"] = 2
    };

    /// <summary>
    /// Where the pre-release part sorts: a dev release of nothing else (-1) before a (0), b (1)
    /// and rc (2), and those before the release itself (3).
    /// </summary>
    private static int PreKindOf(Group pre, bool hasPost, bool hasDev)
    {
        if (pre.Success) return PreKinds[pre.Value];
        return hasDev && !hasPost ? -1 : 3;
    }

    /// <summary>The release segments to <paramref name="length"/> places, zeros filling the gap.</summary>
    public IReadOnlyList<BigInteger> Padded(int length) =>
        Release.Concat(Enumerable.Repeat(BigInteger.Zero, Math.Max(0, length - Release.Count))).Take(Math.Max(length, Release.Count)).ToList();

    public int CompareTo(PythonVersion? other) => other is null ? 1 : ComparePublic(other) is var result and not 0 ? result : string.CompareOrdinal(Local, other.Local);

    /// <summary>No post-release sorts before any post-release.</summary>
    private BigInteger PostKey => Post ?? BigInteger.MinusOne;

    /// <summary>A dev release sorts before the same version without one.</summary>
    private (int, BigInteger) DevKey => Dev is { } dev ? (0, dev) : (1, BigInteger.Zero);

    /// <summary>The comparison without the local label: epoch, release, pre-release, post-release, dev release.</summary>
    public int ComparePublic(PythonVersion other) =>
        new Func<int>[]
        {
            () => Epoch.CompareTo(other.Epoch),
            () => CompareRelease(other),
            () => (PreKind, PreNumber).CompareTo((other.PreKind, other.PreNumber)),
            () => PostKey.CompareTo(other.PostKey),
            () => DevKey.CompareTo(other.DevKey)
        }.Select(order => order()).FirstOrDefault(order => order != 0);

    public int CompareRelease(PythonVersion other)
    {
        var length = Math.Max(Release.Count, other.Release.Count);
        return Padded(length).Zip(other.Padded(length), (one, two) => one.CompareTo(two)).FirstOrDefault(order => order != 0);
    }

    public override string ToString() => Text;
}

/// <summary>One version clause, such as <c>&gt;=2.0</c> or <c>==1.4.*</c>.</summary>
internal sealed partial record PythonSpecifier(string Operator, string Version)
{
    [GeneratedRegex(@"\A\s*(?<op>~=|===|==|!=|<=|>=|<|>)\s*(?<version>[^\s,;]+)\s*\z")]
    private static partial Regex Form();

    public static PythonSpecifier? Parse(string text)
    {
        var match = Form().Match(text);
        if (!match.Success) return null;
        var specifier = new PythonSpecifier(match.Groups["op"].Value, match.Groups["version"].Value);
        return specifier.IsValid ? specifier : null;
    }

    private bool IsWildcard => Version.EndsWith(".*", StringComparison.Ordinal);
    private PythonVersion? Target => PythonVersion.Parse(IsWildcard ? Version[..^2] : Version);

    private bool IsValid => Operator == "===" || (Target is { } target && WildcardAllowed && TildeAllowed(target));

    private bool WildcardAllowed => !IsWildcard || Operator is "==" or "!=";

    private bool TildeAllowed(PythonVersion target) => Operator != "~=" || target.Release.Count > 1;

    /// <summary>Whether this clause admits a pre-release by naming one, as pip then allows them.</summary>
    public bool NamesPrerelease => Target?.IsPrerelease == true;

    private static readonly Dictionary<string, Func<PythonVersion, PythonVersion, bool>> Exact = new(StringComparer.Ordinal)
    {
        ["=="] = Same,
        ["!="] = (candidate, target) => !Same(candidate, target),
        ["~="] = (candidate, target) => candidate.ComparePublic(target) >= 0 && Prefix(candidate, Shortened(target)),
        ["<="] = (candidate, target) => candidate.ComparePublic(target) <= 0,
        [">="] = (candidate, target) => candidate.ComparePublic(target) >= 0,
        ["<"] = Below,
        [">"] = Above
    };

    public bool Admits(PythonVersion candidate)
    {
        if (Operator == "===") return string.Equals(candidate.Text, Version, StringComparison.OrdinalIgnoreCase);
        if (IsWildcard) return Prefix(candidate, Target!) == (Operator == "==");
        return Exact[Operator](candidate, Target!);
    }

    /// <summary>Below, but not a pre-release of the very version named unless it names a pre-release.</summary>
    private static bool Below(PythonVersion candidate, PythonVersion target) =>
        candidate.ComparePublic(target) < 0 && !(candidate.IsPrerelease && !target.IsPrerelease && candidate.CompareRelease(target) == 0);

    /// <summary>Above, but not a post-release of the very version named unless it names a post-release.</summary>
    private static bool Above(PythonVersion candidate, PythonVersion target) =>
        candidate.ComparePublic(target) > 0 && !(candidate.Post is not null && target.Post is null && candidate.CompareRelease(target) == 0);

    /// <summary>Equal, ignoring the candidate's local label unless the clause names one.</summary>
    private static bool Same(PythonVersion candidate, PythonVersion target) =>
        candidate.ComparePublic(target) == 0 && (target.Local.Length == 0 || candidate.Local == target.Local);

    /// <summary>The candidate's release starts with the target's segments, in the same epoch.</summary>
    private static bool Prefix(PythonVersion candidate, PythonVersion target) =>
        candidate.Epoch == target.Epoch && candidate.Padded(target.Release.Count).Take(target.Release.Count).SequenceEqual(target.Release);

    private static PythonVersion Shortened(PythonVersion target) =>
        PythonVersion.Parse(string.Join(".", target.Release.Take(target.Release.Count - 1)))!;

    public override string ToString() => Operator + Version;
}

/// <summary>One line of a wheel's <c>Requires-Dist</c>: a package, the extras it asks for, its versions and its environment marker.</summary>
internal sealed partial record PythonRequirement(string Name, IReadOnlyList<string> Extras, IReadOnlyList<PythonSpecifier> Specifiers, string Marker, string Text)
{
    [GeneratedRegex(@"\A\s*(?<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)\s*(?:\[(?<extras>[^\]]*)\])?\s*(?<spec>\(?[^;@()]*\)?)\s*(?:;(?<marker>.*))?\z")]
    private static partial Regex Form();

    /// <summary>The requirement, or throws in words: one that names a URL is never followed.</summary>
    public static PythonRequirement Parse(string text)
    {
        var match = Form().Match(text);
        if (!match.Success) throw new InvalidOperationException($"The requirement \"{text.Trim()}\" is not one the app reads (a requirement that names an address is never followed).");
        var specifiers = match.Groups["spec"].Value.Trim().Trim('(', ')').Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Select(clause => PythonSpecifier.Parse(clause) ?? throw new InvalidOperationException($"The version \"{clause}\" in \"{text.Trim()}\" is not one the app reads."))
            .ToList();
        var extras = match.Groups["extras"].Value.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).Select(ToolsDocument.Normalised).ToList();
        return new PythonRequirement(match.Groups["name"].Value, extras, specifiers, match.Groups["marker"].Value.Trim(), text.Trim());
    }

    public string Key => ToolsDocument.Normalised(Name);

    public bool Admits(PythonVersion version) => Specifiers.All(specifier => specifier.Admits(version));

    /// <summary>"&gt;=2,&lt;3", or "any version".</summary>
    public string VersionsText => Specifiers.Count == 0 ? "any version" : string.Join(",", Specifiers);
}

/// <summary>
/// Environment markers (PEP 508), for the one place wheels are installed: CPython 3.12 on
/// Windows x64. A marker that depends on something the app cannot know there is refused in
/// words rather than guessed.
/// </summary>
internal static partial class PythonMarker
{
    private static readonly Dictionary<string, string> Environment = new(StringComparer.Ordinal)
    {
        ["os_name"] = "nt",
        ["sys_platform"] = "win32",
        ["platform_system"] = "Windows",
        ["platform_machine"] = "AMD64",
        ["python_version"] = ToolsDocument.Python,
        ["implementation_name"] = "cpython",
        ["platform_python_implementation"] = "CPython"
    };

    /// <summary>Markers whose value is any 3.12 release: an answer counts only when it is the same for 3.12.0 and for the latest 3.12.</summary>
    private static readonly string[] FullVersions = ["python_full_version", "implementation_version"];

    [GeneratedRegex(@"\G\s*(?:(?<string>'[^']*'|""[^""]*"")|(?<op>===|==|!=|<=|>=|~=|<|>|\(|\))|(?<word>[A-Za-z_][A-Za-z0-9_.]*))")]
    private static partial Regex Token();

    /// <summary>Whether a requirement with this marker applies, given the extras asked for. An empty marker always applies.</summary>
    public static bool Applies(string marker, IReadOnlyCollection<string> extras)
    {
        if (marker.Length == 0) return true;
        var low = new Evaluation(Tokens(marker), extras, "3.12.0").Run();
        var high = new Evaluation(Tokens(marker), extras, "3.12.99").Run();
        return low == high ? low : throw new InvalidOperationException($"The marker \"{marker}\" depends on which 3.12 release Python is, which the app cannot know, so it stops here.");
    }

    private static List<string> Tokens(string marker)
    {
        var tokens = new List<string>();
        var at = 0;
        while (at < marker.Length && !string.IsNullOrWhiteSpace(marker[at..]))
        {
            var match = Token().Match(marker, at);
            if (!match.Success) throw new InvalidOperationException($"The marker \"{marker}\" is not one the app reads.");
            tokens.Add(match.Value.Trim());
            at = match.Index + match.Length;
        }

        return tokens;
    }

    /// <summary>One evaluation by recursive descent: or, and, parentheses and comparisons.</summary>
    private sealed class Evaluation(List<string> tokens, IReadOnlyCollection<string> extras, string fullVersion)
    {
        private int _at;

        public bool Run()
        {
            var result = Or();
            return _at == tokens.Count ? result : throw Unreadable();
        }

        private InvalidOperationException Unreadable() => new($"The marker \"{string.Join(" ", tokens)}\" is not one the app reads.");

        private string? Peek => _at < tokens.Count ? tokens[_at] : null;

        private string Next() => _at < tokens.Count ? tokens[_at++] : throw Unreadable();

        private bool Or()
        {
            var result = And();
            while (Peek == "or") { Next(); result = And() | result; }
            return result;
        }

        private bool And()
        {
            var result = Atom();
            while (Peek == "and") { Next(); result = Atom() & result; }
            return result;
        }

        private bool Atom()
        {
            if (Peek != "(") return Comparison();
            Next();
            var result = Or();
            return Next() == ")" ? result : throw Unreadable();
        }

        private bool Comparison()
        {
            var left = Next();
            var op = Next();
            if (op == "not") op = Next() == "in" ? "not in" : throw Unreadable();
            var right = Next();
            return Compare(left, op, right);
        }

        private bool Compare(string left, string op, string right)
        {
            if (left == "extra" || right == "extra") return Extra(left == "extra" ? right : left, op);
            var (one, two) = (Value(left), Value(right));
            return Matches(one, op, two, IsVersionVariable(left) || IsVersionVariable(right));
        }

        private bool Extra(string other, string op)
        {
            var wanted = ToolsDocument.Normalised(Literal(other));
            return op switch
            {
                "==" => extras.Contains(wanted),
                "!=" => !extras.Contains(wanted),
                _ => throw Unreadable()
            };
        }

        private static bool IsVersionVariable(string token) => token is "python_version" || FullVersions.Contains(token);

        private string Value(string token)
        {
            if (IsLiteral(token)) return Literal(token);
            if (FullVersions.Contains(token)) return fullVersion;
            return Environment.TryGetValue(token, out var value)
                ? value
                : throw new InvalidOperationException($"The marker names \"{token}\", which the app cannot know for the hosts, so it stops here.");
        }

        private static bool IsLiteral(string token) => token.Length >= 2 && token[0] is '\'' or '"';

        private string Literal(string token) => IsLiteral(token) ? token[1..^1] : throw Unreadable();

        private static readonly Dictionary<string, Func<string, string, bool>> TextOps = new(StringComparer.Ordinal)
        {
            ["in"] = (one, two) => two.Contains(one, StringComparison.Ordinal),
            ["not in"] = (one, two) => !two.Contains(one, StringComparison.Ordinal),
            ["=="] = string.Equals,
            ["==="] = string.Equals,
            ["!="] = (one, two) => !string.Equals(one, two)
        };

        private bool Matches(string one, string op, string two, bool versions)
        {
            if (versions && !op.Contains("in", StringComparison.Ordinal) && VersionClause(one, op, two) is { } admits) return admits;
            return TextOps.TryGetValue(op, out var compare) ? compare(one, two) : throw Unreadable();
        }

        /// <summary>A comparison of two versions as a version clause, or null when either side is not one.</summary>
        private static bool? VersionClause(string one, string op, string two) =>
            PythonVersion.Parse(one) is { } version && PythonSpecifier.Parse(op + two) is { } clause ? clause.Admits(version) : null;
    }
}

/// <summary>Choosing the one wheel the hosts' Python 3.12 on Windows x64 installs.</summary>
internal static class WheelChoice
{
    /// <summary>
    /// The file to install among a release's files: a <c>cp312</c> wheel for <c>win_amd64</c>,
    /// else a pure <c>py3-none-any</c> wheel; null when there is neither (an sdist never counts).
    /// Among several of the same rank, the first by name, so the choice is the same every time.
    /// </summary>
    public static PyPiFile? Choose(IEnumerable<PyPiFile> files)
    {
        var wheels = files.Where(file => !file.Yanked && file.FileName.EndsWith(".whl", StringComparison.OrdinalIgnoreCase))
            .OrderBy(file => file.FileName, StringComparer.Ordinal)
            .ToList();
        return wheels.FirstOrDefault(file => Rank(file.FileName) == 1) ?? wheels.FirstOrDefault(file => Rank(file.FileName) == 2);
    }

    /// <summary>1 for a CPython 3.12 Windows x64 wheel, 2 for a pure Python 3 wheel, 0 for anything else.</summary>
    public static int Rank(string fileName)
    {
        var parts = fileName[..^".whl".Length].ToLowerInvariant().Split('-');
        if (parts.Length is not (5 or 6)) return 0;
        var (python, abi, platform) = (Tags(parts[^3]), Tags(parts[^2]), Tags(parts[^1]));
        if (IsWindows312(python, abi, platform)) return 1;
        return IsPure(python, abi, platform) ? 2 : 0;
    }

    private static bool IsWindows312(string[] python, string[] abi, string[] platform) =>
        python.Contains("cp312") && platform.Contains("win_amd64") && abi.Intersect(["cp312", "abi3", "none"]).Any();

    private static bool IsPure(string[] python, string[] abi, string[] platform) =>
        python.Contains("py3") && abi.Contains("none") && platform.Contains("any");

    private static string[] Tags(string set) => set.Split('.');
}
