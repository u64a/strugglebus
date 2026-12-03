using System.IO;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;

namespace StruggleBusMonitor.Tests;

/// <summary>Wheels and module packages built in memory, so no test downloads anything.</summary>
internal static class ToolFiles
{
    public static byte[] Zip(params (string Path, string Text)[] entries)
    {
        using var stream = new MemoryStream();
        using (var zip = new ZipArchive(stream, ZipArchiveMode.Create, leaveOpen: true))
        {
            foreach (var (path, text) in entries)
            {
                using var writer = new StreamWriter(zip.CreateEntry(path).Open(), new UTF8Encoding(false));
                writer.Write(text);
            }
        }

        return stream.ToArray();
    }

    /// <summary>A wheel with its METADATA naming these requirements, and a RECORD of its files.</summary>
    public static byte[] Wheel(string name, string version, string[]? requires = null, params (string Path, string Text)[] more)
    {
        var info = $"{name}-{version}.dist-info";
        var metadata = $"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" + string.Concat((requires ?? []).Select(line => $"Requires-Dist: {line}\n")) + "\nA description.\n";
        (string Path, string Text)[] files = [($"{name.ToLowerInvariant().Replace('-', '_')}/__init__.py", "x = 1\n"), .. more, ($"{info}/METADATA", metadata)];
        var record = string.Concat(files.Select(file => $"{file.Path},sha256=x,1\n")) + $"{info}/RECORD,,\n";
        return Zip([.. files, ($"{info}/RECORD", record)]);
    }

    public static string Sha256(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));
}

/// <summary>Recorded answers for each address; anything else is a 404, as a source would say.</summary>
internal sealed class RecordedToolSources : IToolSources
{
    public Dictionary<string, byte[]> Answers { get; } = new(StringComparer.Ordinal);
    public List<string> Asked { get; } = [];

    public RecordedToolSources Answer(Uri address, byte[] bytes)
    {
        Answers[address.AbsoluteUri] = bytes;
        return this;
    }

    public RecordedToolSources Answer(Uri address, string text) => Answer(address, Encoding.UTF8.GetBytes(text));

    public Task<byte[]> GetAsync(Uri address, long most, CancellationToken cancellationToken)
    {
        Asked.Add(address.AbsoluteUri);
        if (ToolSourceRules.AddressProblem(address) is { } problem) throw new InvalidOperationException(problem);
        return Answers.TryGetValue(address.AbsoluteUri, out var bytes)
            ? Task.FromResult(bytes)
            : throw new ToolNotFoundException($"{address.Host} has nothing at {address.AbsolutePath}.");
    }
}

/// <summary>The PowerShell Gallery's feed as it answers, cut down to what the app reads.</summary>
internal static class GalleryFeed
{
    public static string Entry(string name, string version, byte[] package, string dependencies = "", bool prerelease = false, string published = "2025-01-08T21:12:39.29", string? hash = null, string algorithm = "SHA512") =>
        $"""<entry xmlns="http://www.w3.org/2005/Atom" xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices" xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"><title type="text">{name}</title><m:properties><d:Id>{name}</d:Id><d:Version>{version}</d:Version><d:NormalizedVersion>{version}</d:NormalizedVersion><d:Authors>Pester Team</d:Authors><d:Dependencies>{dependencies}</d:Dependencies><d:GalleryDetailsUrl>https://www.powershellgallery.com/packages/{name}/{version}</d:GalleryDetailsUrl><d:IsPrerelease m:type="Edm.Boolean">{(prerelease ? "true" : "false")}</d:IsPrerelease><d:Published m:type="Edm.DateTime">{published}</d:Published><d:PackageHash>{hash ?? Convert.ToBase64String(SHA512.HashData(package))}</d:PackageHash><d:PackageHashAlgorithm>{algorithm}</d:PackageHashAlgorithm></m:properties></entry>""";

    public static string Feed(params string[] entries) =>
        $"""<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom">{string.Concat(entries)}</feed>""";
}

/// <summary>The refusals the app makes in a downloaded file before the owner can sign it.</summary>
public sealed class ArtifactChecksTests
{
    [Fact]
    public void ASafeWheelGivesItsRequirements()
    {
        var wheel = ToolFiles.Wheel("requests", "2.32.3", ["idna (<4,>=2.5)", "PySocks!=1.5.7,>=1.5.6; extra == \"socks\""], ("requests-2.32.3.dist-info/entry_points.txt", "[other]\nx = y:z\n"));

        Assert.Equal(["idna (<4,>=2.5)", "PySocks!=1.5.7,>=1.5.6; extra == \"socks\""], ArtifactChecks.RequireSafeWheel("requests.whl", wheel));
    }

    [Fact]
    public void AWheelsOwnModulesAndLibraryDataPassAsOnTheHosts()
    {
        var wheel = ToolFiles.Wheel("cffi", "1.17.1", null,
            ("cffi-1.17.1.dist-info/top_level.txt", "_cffi_backend\ncffi\n"),
            ("_cffi_backend.cp312-win_amd64.pyd", ""),
            ("cffi-1.17.1.data/platlib/cffi/x.py", ""),
            ("cffi-1.17.1.data/purelib/_cffi_backend.py", ""));

        Assert.Empty(ArtifactChecks.RequireSafeWheel("cffi-1.17.1-cp312-cp312-win_amd64.whl", wheel));
        Assert.Empty(ArtifactChecks.RequireSafeWheel("x.whl", ToolFiles.Wheel("charset-normalizer", "3.4.0"), "charset-normalizer"));
    }

    public static TheoryData<string, byte[]> RefusedWheels => new()
    {
        { "holds \"../evil.py\": it climbs out of the folder with ..", ToolFiles.Wheel("a", "1", null, ("../evil.py", "")) },
        { "holds \"/etc/x\": it is an absolute path", ToolFiles.Wheel("a", "1", null, ("/etc/x", "")) },
        { "holds \"C:/x.py\": it names a drive or a stream", ToolFiles.Wheel("a", "1", null, ("C:/x.py", "")) },
        { "\"a/evil.pth\", a .pth file", ToolFiles.Wheel("a", "1", null, ("a/evil.pth", "")) },
        { "\"sitecustomize.py\", sitecustomize, which Python runs", ToolFiles.Wheel("a", "1", null, ("sitecustomize.py", "")) },
        { "\"usercustomize/__init__.py\"", ToolFiles.Zip(("a-1.dist-info/RECORD", "usercustomize/__init__.py,,\n")) },
        { "lists \"x.pth\"", ToolFiles.Zip(("a-1.dist-info/RECORD", "\"x.pth\",,\n"), ("a-1.dist-info/METADATA", "Name: a\n")) },
        { "installs the script \"a-1.data/scripts/run.exe\"", ToolFiles.Wheel("a", "1", null, ("a-1.data/scripts/run.exe", "")) },
        { "installs \"a-1.data/data/Scripts/x.exe\" outside its own package: a .data/data/ folder goes into Python's own folders. The hosts refuse it (unsafe-content).", ToolFiles.Wheel("a", "1", null, ("a-1.data/data/Scripts/x.exe", "")) },
        { "installs \"a-1.data/headers/a.h\" outside its own package: a .data/headers/ folder", ToolFiles.Wheel("a", "1", null, ("a-1.data/headers/a.h", "")) },
        { "installs \"a-1.data/Data/x\" outside", ToolFiles.Zip(("a-1.dist-info/RECORD", "a-1.data/Data/x,,\n"), ("a-1.dist-info/METADATA", "Name: a\n")) },
        { "installs \"requests/__init__.py\", which is not under its own top-level names (a). The hosts refuse it (unsafe-content).", ToolFiles.Wheel("a", "1", null, ("requests/__init__.py", "")) },
        { "installs \"a-1.data/purelib/other.py\", which is not under its own top-level names (a)", ToolFiles.Wheel("a", "1", null, ("a-1.data/purelib/other.py", "")) },
        { "installs \"b/x.py\", which is not under its own top-level names (a, _a)", ToolFiles.Wheel("a", "1", null, ("a-1.dist-info/top_level.txt", "a\n_a\n"), ("b/x.py", "")) },
        { "installs \"zz.py\", which is not under its own top-level names (a)", ToolFiles.Zip(("a/__init__.py", ""), ("a-1.dist-info/RECORD", "a/__init__.py,,\nzz.py,,\n"), ("a-1.dist-info/METADATA", "Name: a\n")) },
        { "installs a command (console_scripts: run = a:main)", ToolFiles.Wheel("a", "1", null, ("a-1.dist-info/entry_points.txt", "# note\n[console_scripts]\nrun = a:main\n")) },
        { "installs a command (gui_scripts: win = a:main)", ToolFiles.Wheel("a", "1", null, ("a-1.dist-info/entry_points.txt", "[gui_scripts]\r\nwin = a:main\r\n")) },
        { "has no RECORD", ToolFiles.Zip(("a/__init__.py", "")) },
        { "has no METADATA", ToolFiles.Zip(("a-1.dist-info/RECORD", "a/__init__.py,,\n")) },
        { "has more than one RECORD", ToolFiles.Zip(("a-1.dist-info/RECORD", ""), ("b-1.dist-info/RECORD", "")) },
        { "is not a readable zip file", Encoding.UTF8.GetBytes("not a zip") }
    };

    [Theory]
    [MemberData(nameof(RefusedWheels))]
    public void EachUnsafeWheelIsRefusedNamingTheFileAndWhy(string words, byte[] wheel)
    {
        var error = Assert.Throws<InvalidOperationException>(() => ArtifactChecks.RequireSafeWheel("a-1-py3-none-any.whl", wheel));

        Assert.StartsWith("Refused: a-1-py3-none-any.whl ", error.Message);
        Assert.Contains(words, error.Message);
    }

    [Fact]
    public void AModulePackageWithAPathOutsideItsFolderIsRefused()
    {
        ArtifactChecks.RequireSafeNupkg("pester.5.7.1.nupkg", ToolFiles.Zip(("Pester.psd1", ""), ("bin/Pester.dll", "")));

        var error = Assert.Throws<InvalidOperationException>(() => ArtifactChecks.RequireSafeNupkg("pester.5.7.1.nupkg", ToolFiles.Zip(("Pester.psd1", ""), ("bin\\..\\..\\x.ps1", ""))));

        Assert.Equal("Refused: pester.5.7.1.nupkg holds \"bin\\..\\..\\x.ps1\": it climbs out of the folder with ...", error.Message);
    }

    [Theory]
    [InlineData("\\x.ps1", "it is an absolute path")]
    [InlineData("file.txt:stream", "it names a drive or a stream")]
    [InlineData("a/../b", "it climbs out of the folder with ..")]
    [InlineData("a/..b/c", null)]
    public void PathsThatLeaveTheFolderAreNamed(string path, string? problem) => Assert.Equal(problem, ArtifactChecks.PathProblem(path));

    [Fact]
    public void RecordPathsAndHeadersAreReadAsTheFormatsSay()
    {
        Assert.Equal(["a.py", "b,c.py", "d\"e.py", "f.py"], ArtifactChecks.RecordPaths("a.py,sha256=x,1\r\n\"b,c.py\",sha256=x,1\n\"d\"\"e.py\",,\n\"f.py\n,,\n"));
        Assert.Equal(["idna (<4) ; extra == 'x'", "b"], ArtifactChecks.Headers("Name: a\nrequires-dist: idna (<4)\n  ; extra == 'x'\nSummary: s\n continued\nRequires-Dist: b\n\nRequires-Dist: body\n", "Requires-Dist"));
        Assert.Null(ArtifactChecks.HookProblem("a/sitecustom.py"));
    }
}
