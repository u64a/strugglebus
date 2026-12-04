using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace StruggleBusMonitor.Tests;

/// <summary>
/// The release scripts' signing log (release-signed.ps1) and the files a release is published with
/// (release-github.ps1). Their functions are dot-sourced and run in PowerShell 7 with made-up files:
/// nothing is signed and no certificate is used. The one signed file read is the contracts fixture.
/// </summary>
public sealed class ReleaseScriptTests : IDisposable
{
    private const string PackId = "NZCypher819.StruggleBusMonitor";
    private readonly string folder = Directory.CreateTempSubdirectory("sbm-release-test-").FullName;

    public void Dispose() => Directory.Delete(folder, recursive: true);

    private static string Scripts()
    {
        for (var at = new DirectoryInfo(AppContext.BaseDirectory); at is not null; at = at.Parent)
        {
            if (File.Exists(Path.Combine(at.FullName, "release-signed.ps1"))) return at.FullName;
        }
        throw new InvalidOperationException("release-signed.ps1 was not found above the test folder.");
    }

    private static string Quote(string text) => "'" + text.Replace("'", "''") + "'";

    // Dot-sources the script, given as its name and then its arguments, and runs body.
    private (int Code, string Out, string Error) Run(string script, string body)
    {
        var parts = script.Split(' ', 2);
        var file = Path.Combine(folder, $"{Guid.NewGuid():N}.ps1");
        File.WriteAllText(file, "$ErrorActionPreference = 'Stop'\nSet-StrictMode -Version Latest\n" +
            $". {Quote(Path.Combine(Scripts(), parts[0]))} {(parts.Length > 1 ? parts[1] : string.Empty)}\n" +
            "try {\n" + body + "\n} catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }\n");
        var start = new ProcessStartInfo("pwsh") { RedirectStandardOutput = true, RedirectStandardError = true, UseShellExecute = false };
        foreach (var argument in new[] { "-NoProfile", "-NonInteractive", "-File", file }) start.ArgumentList.Add(argument);
        using var process = Process.Start(start)!;
        var error = process.StandardError.ReadToEndAsync();
        var output = process.StandardOutput.ReadToEnd();
        process.WaitForExit();
        return (process.ExitCode, output, error.Result);
    }

    private string Passes(string script, string body)
    {
        var (code, output, error) = Run(script, body);
        Assert.True(code == 0, error + output);
        return output;
    }

    private string Fails(string script, string body)
    {
        var (code, output, error) = Run(script, body);
        Assert.True(code != 0, "expected a refusal, got: " + output);
        return error;
    }

    private static string Entry(string package, string path, string sha256) =>
        $"[ordered]@{{ path = '{path}'; package = '{package}'; sha256 = '{sha256}'; thumbprint = '0123456789ABCDEF0123456789ABCDEF01234567'; " +
        "timestamp_utc = '2026-12-01T02:03:04Z'; timestamper = 'CN=Made-up Timestamp, O=Example, C=NZ' }";

    private string Made(string name, string text)
    {
        var path = Path.Combine(folder, name);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, text);
        return path;
    }

    private static string Sha256(string path) => Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(path)));

    [Fact]
    public void TheSigningLogIsUtf8WithoutABomWithLfLineEndsAndItsEntriesSortedByPackageThenPath()
    {
        var log = Path.Combine(folder, "signing-log.json");
        Passes("release-signed.ps1 -Version 1.0.0", $$"""
            $entries = @(
                {{Entry("x64", "b.zip/current/app.exe", new string('1', 64))}},
                {{Entry("arm64", "z-Setup.exe", new string('2', 64))}},
                {{Entry("x64", "B-Setup.exe", new string('3', 64))}},
                {{Entry("arm64", "a.zip/Update.exe", new string('4', 64))}})
            Write-SigningLog -Path {{Quote(log)}} -Text (ConvertTo-SigningLog -Tag 'windows/v1.0.0' -Entries $entries)
            """);

        var bytes = File.ReadAllBytes(log);
        Assert.False(bytes.AsSpan().StartsWith(Encoding.UTF8.Preamble), "the log starts with a byte-order mark");
        var text = Encoding.UTF8.GetString(bytes);
        Assert.DoesNotContain('\r', text);
        Assert.EndsWith("}\n", text);

        using var json = JsonDocument.Parse(text);
        Assert.Equal("windows/v1.0.0", json.RootElement.GetProperty("tag").GetString());
        var entries = json.RootElement.GetProperty("entries").EnumerateArray().ToList();
        Assert.Equal(
            ["arm64 a.zip/Update.exe", "arm64 z-Setup.exe", "x64 B-Setup.exe", "x64 b.zip/current/app.exe"],
            entries.Select(e => $"{e.GetProperty("package").GetString()} {e.GetProperty("path").GetString()}"));
        foreach (var entry in entries)
        {
            Assert.Equal(["path", "package", "sha256", "thumbprint", "timestamp_utc", "timestamper"], entry.EnumerateObject().Select(p => p.Name));
        }
        Assert.Equal(new string('4', 64), entries[0].GetProperty("sha256").GetString());
        Assert.Equal("2026-12-01T02:03:04Z", entries[0].GetProperty("timestamp_utc").GetString());
    }

    [Fact]
    public void ASigningLogWithOneEntryStillHoldsAList()
    {
        var log = Path.Combine(folder, "signing-log.json");
        Passes("release-signed.ps1 -Version 1.0.0",
            $"Write-SigningLog -Path {Quote(log)} -Text (ConvertTo-SigningLog -Tag 'windows/v1.0.0' -Entries @({Entry("x64", "a.exe", new string('5', 64))}))");

        using var json = JsonDocument.Parse(File.ReadAllText(log));
        Assert.Equal(JsonValueKind.Array, json.RootElement.GetProperty("entries").ValueKind);
    }

    [Fact]
    public void AnEntryIsReadBackFromTheSignedFileItself()
    {
        // The fixture was signed with the project's certificate and timestamped by Certum; it is only read here.
        var signed = Path.Combine(AppContext.BaseDirectory, "Contracts", "app-update", "signed-files.psd1");

        var output = Passes("release-signed.ps1 -Version 1.0.0",
            $"Get-SigningLogEntry -Package 'x64' -Path 'a.zip/current/signed-files.psd1' -File {Quote(signed)} | ConvertTo-Json");

        using var json = JsonDocument.Parse(output);
        var entry = json.RootElement;
        Assert.Equal("a.zip/current/signed-files.psd1", entry.GetProperty("path").GetString());
        Assert.Equal("x64", entry.GetProperty("package").GetString());
        Assert.Equal(Sha256(signed), entry.GetProperty("sha256").GetString());
        Assert.Equal("3FF059FA28ED74ACB229CBA2E670CEA565015238", entry.GetProperty("thumbprint").GetString());
        Assert.Equal("2026-11-26T23:10:03Z", entry.GetProperty("timestamp_utc").GetString());
        Assert.StartsWith("CN=Certum Timestamp", entry.GetProperty("timestamper").GetString());
    }

    [Fact]
    public void AnUnsignedFileIsNeverLogged()
    {
        var plain = Made("plain.ps1", "Write-Output 'not signed'\n");

        var error = Fails("release-signed.ps1 -Version 1.0.0", $"Get-SigningLogEntry -Package 'x64' -Path 'plain.ps1' -File {Quote(plain)}");

        Assert.Contains("plain.ps1 in the x64 package is not validly signed and timestamped", error);
    }

    private const string AppText = "made-up app";
    private const string SetupText = "made-up setup";

    private static string Hash(string text) => Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(text)));

    // A made-up x64 release of two files, a log written from entries, and the check that the log
    // matches the files named as signed.
    private string CheckLog(string entries, params string[] signed)
    {
        var app = Made("x64/a.zip/current/app.exe", AppText);
        var setup = Made("x64/x-Setup.exe", SetupText);
        var log = Path.Combine(folder, "signing-log.json");
        return $"$contents = @([pscustomobject]@{{ Package = 'x64'; Path = 'a.zip/current/app.exe'; File = {Quote(app)} }}, " +
            $"[pscustomobject]@{{ Package = 'x64'; Path = 'x-Setup.exe'; File = {Quote(setup)} }})\n" +
            "$signed = @(" + string.Join(", ", signed.Select(p => $"[pscustomobject]@{{ Package = 'x64'; Path = '{p}' }}")) + ")\n" +
            $"Write-SigningLog -Path {Quote(log)} -Text (ConvertTo-SigningLog -Tag 'windows/v1.0.0' -Entries @({entries}))\n" +
            $"Assert-SigningLog -Path {Quote(log)} -Signed $signed -Contents $contents";
    }

    [Fact]
    public void ALogThatMatchesWhatWasSignedPasses()
    {
        var output = Passes("release-signed.ps1 -Version 1.0.0", CheckLog(
            Entry("x64", "a.zip/current/app.exe", Hash(AppText)) + ", " + Entry("x64", "x-Setup.exe", Hash(SetupText)),
            "a.zip/current/app.exe", "x-Setup.exe"));

        Assert.Contains("the signing log holds all 2 signatures this release carries", output);
    }

    [Fact]
    public void ASignedFileMissingFromTheLogRefusesPublishing()
    {
        var error = Fails("release-signed.ps1 -Version 1.0.0", CheckLog(
            Entry("x64", "a.zip/current/app.exe", Hash(AppText)),
            "a.zip/current/app.exe", "x-Setup.exe"));

        Assert.Contains("The signing log does not match what was signed", error);
        Assert.Contains("x64: x-Setup.exe was signed but is not in the signing log", error);
    }

    [Fact]
    public void ALoggedFileThePackageDoesNotHoldRefusesPublishing()
    {
        var error = Fails("release-signed.ps1 -Version 1.0.0", CheckLog(
            Entry("x64", "a.zip/current/app.exe", Hash(AppText)) + ", " + Entry("x64", "a.zip/current/extra.dll", new string('6', 64)),
            "a.zip/current/app.exe"));

        Assert.Contains("the signing log names x64: a.zip/current/extra.dll, which the package does not hold", error);
    }

    [Fact]
    public void ALoggedHashThatIsNotTheFilesRefusesPublishing()
    {
        var error = Fails("release-signed.ps1 -Version 1.0.0", CheckLog(
            Entry("x64", "a.zip/current/app.exe", new string('7', 64)),
            "a.zip/current/app.exe"));

        Assert.Contains("the signing log's hash for x64: a.zip/current/app.exe is not the file's", error);
    }

    [Fact]
    public void TheReleaseContentsAreEachPublishedFileAndEveryFileInsideItsPackages()
    {
        var releases = Path.Combine(folder, "Releases-win-x64");
        Directory.CreateDirectory(releases);
        File.WriteAllText(Path.Combine(releases, $"{PackId}-win-x64-Setup.exe"), "made-up setup");
        File.WriteAllText(Path.Combine(releases, $"{PackId}-0.9.0-win-x64-full.nupkg"), "the previous release, not this one");
        using (var zip = System.IO.Compression.ZipFile.Open(Path.Combine(releases, $"{PackId}-win-x64-Portable.zip"), System.IO.Compression.ZipArchiveMode.Create))
        {
            using (var writer = new StreamWriter(zip.CreateEntry("current/app.exe").Open())) writer.Write("made-up app");
            using (var writer = new StreamWriter(zip.CreateEntry("Update.exe").Open())) writer.Write("made-up updater");
        }

        var output = Passes("release-signed.ps1 -Version 1.0.0",
            $"Get-ReleaseContents -Runtime 'win-x64' -Releases {Quote(releases)} -Into {Quote(Path.Combine(folder, "opened"))} | " +
            "Sort-Object Path | ForEach-Object { \"$($_.Package) $($_.Path)\" }");

        Assert.Equal(
            [$"x64 {PackId}-win-x64-Portable.zip", $"x64 {PackId}-win-x64-Portable.zip/Update.exe", $"x64 {PackId}-win-x64-Portable.zip/current/app.exe", $"x64 {PackId}-win-x64-Setup.exe"],
            output.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).Order(StringComparer.Ordinal));
    }

    private string Packages(bool withLog)
    {
        var packages = Path.Combine(folder, "packages");
        var releases = Path.Combine(packages, "Releases-win-x64");
        Directory.CreateDirectory(releases);
        var full = $"{PackId}-1.0.0-win-x64-full.nupkg";
        File.WriteAllText(Path.Combine(releases, full), "made-up full package");
        File.WriteAllText(Path.Combine(releases, $"{PackId}-win-x64-Portable.zip"), "made-up portable");
        File.WriteAllText(Path.Combine(releases, $"{PackId}-win-x64-Setup.exe"), "made-up setup");
        File.WriteAllText(Path.Combine(releases, "releases.win-x64.json"),
            $$"""{"Assets":[{"Version":"1.0.0","FileName":"{{full}}","Type":"Full","SHA256":"{{Sha256(Path.Combine(releases, full)).ToUpperInvariant()}}"}]}""");
        if (withLog) File.WriteAllText(Path.Combine(packages, "signing-log.json"), "{\"tag\":\"windows/v1.0.0\",\"entries\":[]}\n");
        Directory.CreateDirectory(Path.Combine(packages, "release-lists"));
        return packages;
    }

    private string GitHub(string packages) =>
        $"release-github.ps1 -Action publish -Version 1.0.0 -Packages {Quote(packages)} -Runtimes win-x64";

    [Fact]
    public void TheSigningLogIsOneOfTheFilesAReleaseIsPublishedWith()
    {
        var packages = Packages(withLog: true);

        var output = Passes(GitHub(packages), $"Get-PublishFiles -Staging {Quote(Path.Combine(packages, "release-lists"))} | Split-Path -Leaf");

        Assert.Equal(
            [$"{PackId}-1.0.0-win-x64-full.nupkg", $"{PackId}-win-x64-Portable.zip", $"{PackId}-win-x64-Setup.exe", "releases.win-x64.json", "signing-log.json"],
            output.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).Order(StringComparer.Ordinal));
    }

    [Fact]
    public void WithoutTheSigningLogNothingIsPublished()
    {
        var packages = Packages(withLog: false);

        var error = Fails(GitHub(packages), $"Get-PublishFiles -Staging {Quote(Path.Combine(packages, "release-lists"))}");

        Assert.Contains("'signing-log.json' is missing from", error);
    }

    [Theory]
    [InlineData(5, true)]
    [InlineData(4, false)]
    public void ThePublishedReleaseMustHoldEveryFileTheSigningLogIncluded(int assets, bool passes)
    {
        var packages = Packages(withLog: true);
        var body = $"$files = Get-PublishFiles -Staging {Quote(Path.Combine(packages, "release-lists"))}\n" +
            $"$published = [pscustomobject]@{{ draft = $false; tag_name = 'windows/v1.0.0'; immutable = $true; assets = @(1..{assets}) }}\n" +
            "Assert-Published -Published $published -Files $files";

        if (passes)
        {
            Passes(GitHub(packages), body);
        }
        else
        {
            Assert.Contains("GitHub does not show windows/v1.0.0 as published with its 5 files", Fails(GitHub(packages), body));
        }
    }
}
