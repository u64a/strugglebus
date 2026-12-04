# Signs, packages and publishes a StruggleBus Monitor release.
#
# The code-signing key lives in the certificate authority's cloud and only
# works on a PC where the owner is logged in to it (SimplySign Desktop, with
# a one-time code from their phone). GitHub's runners cannot sign. So the
# release is made in two halves:
#
#   1. Pushing the tag windows/vX.Y.Z makes GitHub test and build the app,
#      unsigned, and keep the build as an artifact of that run.
#   2. This script, run on the signing PC, downloads that build, signs the
#      app and its installer, packages them and publishes the release in the
#      same repository, on that same tag. That is where the installed app
#      looks for updates, from 1.7.5. Older copies look in
#      NZCypher819/StruggleApp-Privacy, so 1.7.5 itself is published there as
#      well, and is the last release there.
#
#   pwsh app/windows/release-signed.ps1 -Version 1.7.2
#
# Every signature the run makes is recorded in signing-log.json, read back
# from the signed files: each file's package, path, SHA-256, signer's
# thumbprint, and timestamp. It is published as one more file of the same
# release, so that it can be checked against the others. The run refuses to
# publish if the log leaves out a file it signed or names one the release
# does not hold.
#
# Nothing secret is stored or printed: signing uses the certificate from the
# Windows store, and publishing uses the GitHub login 'gh' already holds.
[CmdletBinding()]
param(
    # The release to make, as in the tag windows/vX.Y.Z.
    [Parameter(Mandatory)][string]$Version,
    # Publish without asking. Without it the script asks before uploading.
    [switch]$Yes,
    # Sign and package but do not upload. For trying the signing step.
    [switch]$SkipUpload,
    # Use builds already on disk (folders publish-win-x64 and publish-win-arm64)
    # instead of downloading the tag's build. Only allowed with -SkipUpload.
    [string]$ArtifactsDir,
    [string[]]$Runtimes = @('win-x64', 'win-arm64'),
    # A checkout of the worker host's signed release: release.toml, its .sig and
    # keys\allowed_signers. The installer is signed only if that release names it.
    [string]$HostRelease = 'C:\repos\strugglebus-worker-host'
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$SourceRepository = 'u64a/strugglebus'
# The same repository: the release goes on the tag GitHub built from.
$DestinationRepository = $SourceRepository
# The GitHub half: the previous release's package, and publishing. See the file.
$GitHubTool = Join-Path $PSScriptRoot 'release-github.ps1'
# Copies older than $BridgeVersion look for updates in $FormerRepository. That
# one version is published there too, so that they can reach it; from it on,
# the app looks here. No other version is ever published there.
$FormerRepository = 'NZCypher819/StruggleApp-Privacy'
$BridgeVersion = '1.7.5'
$Workflow = 'windows-release.yml'
$PackId = 'NZCypher819.StruggleBusMonitor'
$RepositoryRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$SignInstallerTool = Join-Path $RepositoryRoot 'worker-host\tools\sign-bootstrap.ps1'
$VpkVersion = '1.2.161'
$TimestampServer = 'http://time.certum.pl'
# The certificates allowed to sign a release, by thumbprint. A name is not
# enough: someone else with the same name could hold their own certificate.
# When the certificate is renewed, add the new thumbprint here before the old
# one expires. The publisher name is checked as well.
$Thumbprints = @(
    '3FF059FA28ED74ACB229CBA2E670CEA565015238'   # valid to 26 Nov 2027
)
$Publisher = 'CN=Open Source Developer Christopher Cunningham, O=Open Source Developer, L=Shell Cove, S=New South Wales, C=AU'

function Invoke-Checked {
    # Runs a program and stops if it fails. Output goes to the console.
    param([Parameter(Mandatory)][string]$Program, [string[]]$Arguments = @())
    & $Program @Arguments | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "'$Program $($Arguments -join ' ')' failed with exit code $LASTEXITCODE." }
}

function Invoke-Capture {
    # Runs a program, stops if it fails, and returns what it printed.
    param([Parameter(Mandatory)][string]$Program, [string[]]$Arguments = @())
    $output = & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "'$Program $($Arguments -join ' ')' failed with exit code $LASTEXITCODE." }
    return ($output -join "`n").Trim()
}

function Get-SigningCertificate {
    $found = @(Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert |
        Where-Object { $_.Thumbprint -in $Thumbprints -and $_.Subject -eq $Publisher -and $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) })
    if ($found.Count -eq 0) {
        throw "The signing certificate is not available. Log in to SimplySign Desktop with a one-time code from your phone, then run this again."
    }
    if ($found.Count -gt 1) { throw "More than one allowed signing certificate is in the store. Remove the old one first." }
    return $found[0]
}

function Get-Vpk {
    # The packaging tool, at the pinned version, kept in its own folder.
    $folder = Join-Path $env:LOCALAPPDATA "StruggleBus\release-tools\vpk-$VpkVersion"
    $vpk = Join-Path $folder 'vpk.exe'
    if (-not (Test-Path $vpk)) {
        Invoke-Checked dotnet @('tool', 'install', 'vpk', '--version', $VpkVersion, '--tool-path', $folder)
    }
    return $vpk
}

function Get-TagBuild {
    # Downloads the build GitHub made for the tag, after checking the tag is a
    # commit on main and that its run passed.
    param([string]$Tag, [string]$Into)
    $commit = Invoke-Capture gh @('api', "repos/$SourceRepository/commits/tags/$Tag", '--jq', '.sha')
    $position = Invoke-Capture gh @('api', "repos/$SourceRepository/compare/main...$commit", '--jq', '.status')
    if ($position -notin @('identical', 'behind')) {
        throw "Tag $Tag ($commit) is not a commit on main (GitHub says '$position'). Refusing to release it."
    }
    Assert-CheckoutIsTheTag $commit
    $runs = Invoke-Capture gh @('run', 'list', '-R', $SourceRepository, '--workflow', $Workflow, '--commit', $commit,
        '--json', 'databaseId,headBranch,status,conclusion') | ConvertFrom-Json
    $run = @($runs | Where-Object { $_.headBranch -eq $Tag }) | Select-Object -First 1
    if (-not $run) { throw "No '$Workflow' run was found for tag $Tag. Push the tag first and let it finish." }
    if ($run.status -ne 'completed') {
        Write-Host "Waiting for GitHub to finish building $Tag ..."
        Invoke-Checked gh @('run', 'watch', "$($run.databaseId)", '-R', $SourceRepository, '--exit-status', '--interval', '20')
    }
    elseif ($run.conclusion -ne 'success') {
        throw "The build for $Tag finished as '$($run.conclusion)'. Fix it and tag again."
    }
    Invoke-Checked gh @('run', 'download', "$($run.databaseId)", '-R', $SourceRepository, '-D', $Into)
    Write-Host "Using the build from run $($run.databaseId), commit $commit."
}

function Assert-CheckoutIsTheTag {
    # This script, and the installer-signing tool it calls (which holds the
    # pinned release keys), run from the checkout on this PC. They are only the
    # reviewed ones if the checkout is exactly the tagged commit with nothing
    # changed. The same goes for the installer that gets signed, which the app
    # built from that commit has inside it.
    param([string]$Commit)
    $head = Invoke-Capture git @('-C', $RepositoryRoot, 'rev-parse', 'HEAD')
    $changes = Invoke-Capture git @('-C', $RepositoryRoot, 'status', '--porcelain')
    if ($head -ne $Commit) { throw "This checkout is at $head, but the tag is $Commit. Check out the tag first, so the scripts that run are the reviewed ones." }
    if ($changes) { throw "This checkout has changes that are not in the tag:`n$changes`nRemove them first, so the scripts that run are the reviewed ones." }
    Write-Host "This checkout is the tagged commit, unchanged."
}

function Get-SignedInstaller {
    # The worker host's installer (bootstrap.ps1), signed, for Add a host to
    # hand over. The app has the unsigned file built in and uses a signed copy
    # only if it is exactly that file plus one signature block. This checkout
    # is the commit the app was built from (see Assert-CheckoutIsTheTag), so
    # the file here is that file.
    #
    # worker-host/tools/sign-bootstrap.ps1 does the signing. It refuses unless
    # the file's hash is the one in a worker host release that verifies with the
    # project's release keys, so only an installer that release approved is
    # ever signed, and it checks the signed copy afterwards.
    param([string]$Into)
    $unsigned = Join-Path $RepositoryRoot 'worker-host\tools\bootstrap.ps1'
    $signed = Join-Path $Into 'bootstrap.ps1'
    Invoke-Checked pwsh (@('-NoProfile', '-File', $SignInstallerTool) + (Get-HostReleaseArguments) + @('-Bootstrap', $unsigned, '-Out', $signed, '-Sign'))
    return $signed
}

function Get-HostReleaseArguments {
    return @('-Release', (Join-Path $HostRelease 'release.toml'), '-Signers', (Join-Path $HostRelease 'keys\allowed_signers'))
}

function Assert-Signed {
    # Every installer and the app itself must carry a valid, timestamped
    # signature from an allowed certificate before anything is uploaded.
    param([string[]]$Files)
    foreach ($file in $Files) {
        $signature = Get-AuthenticodeSignature -LiteralPath $file
        $signer = if ($signature.SignerCertificate) { $signature.SignerCertificate.Thumbprint } else { '(none)' }
        if ($signature.Status -ne 'Valid' -or $signer -notin $Thumbprints -or -not $signature.TimeStamperCertificate) {
            throw "'$file' is not correctly signed: status $($signature.Status), signer $signer."
        }
        Write-Host "signed: $(Split-Path $file -Leaf)"
    }
}

function Test-Program {
    # True for a Windows program file (an .exe or .dll, whatever it is named):
    # they all start with the two bytes 'MZ'.
    param([string]$Path)
    $stream = [IO.File]::OpenRead($Path)
    try { return $stream.ReadByte() -eq 0x4D -and $stream.ReadByte() -eq 0x5A }
    finally { $stream.Dispose() }
}

function New-SignedFileList {
    # The app checks an update before installing it. Signatures on the program
    # files are not enough by themselves: the text files beside them tell .NET
    # which libraries to load, and a library could be swapped for an older one
    # that Microsoft also signed. So the hash of every file goes in a list, the
    # list is signed, and the app refuses an update whose files do not match it.
    #
    # The project's own program files are signed first, here, so that the list
    # holds the hashes of the files as they ship. The packaging tool then finds
    # them signed and leaves them alone.
    #
    # The list is a PowerShell data file only because Windows can sign and
    # check those. It is read as text and never run.
    param([string]$Build, [string]$Version, $Certificate)
    $root = (Resolve-Path -LiteralPath $Build).Path
    $list = Join-Path $root 'signed-files.psd1'
    Remove-Item -LiteralPath $list -ErrorAction SilentlyContinue
    $lines = @('# StruggleBus Monitor signed file list. Data only; never run.', "# version $(($Version -split '[-+]')[0])")
    # The packaging tool leaves this Microsoft crash-dump helper out of the
    # package, so it must not be on the list. The app would refuse it anyway: a
    # program that can be started has to be signed by this project.
    Remove-Item -LiteralPath (Join-Path $root 'createdump.exe') -ErrorAction SilentlyContinue
    $files = Get-ChildItem -LiteralPath $root -Recurse -File | Sort-Object FullName
    foreach ($file in $files) {
        if (-not (Test-Program $file.FullName) -or (Get-AuthenticodeSignature -LiteralPath $file.FullName).Status -ne 'NotSigned') { continue }
        $signed = Set-AuthenticodeSignature -FilePath $file.FullName -Certificate $Certificate -HashAlgorithm SHA256 -TimestampServer $TimestampServer
        if ($signed.Status -ne 'Valid') { throw "'$($file.Name)' could not be signed: $($signed.StatusMessage)" }
        Write-Host "signed before listing: $($file.Name)"
    }
    foreach ($file in $files) {
        $name = $file.FullName.Substring($root.Length + 1).Replace('\', '/')
        $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $lines += "# sha256 $hash  $name"
    }
    $lines += '@{}'
    [IO.File]::WriteAllText($list, ($lines -join "`n") + "`n")
    $signed = Set-AuthenticodeSignature -FilePath $list -Certificate $Certificate -HashAlgorithm SHA256 -TimestampServer $TimestampServer
    if ($signed.Status -ne 'Valid') { throw "The file list could not be signed: $($signed.StatusMessage)" }
    Write-Host "listed $($lines.Count - 3) file(s) beside the app in signed-files.psd1"
}

function Assert-ListMatches {
    # The same comparison the app makes before installing an update, made here
    # on the packaged files, so a release whose list and contents disagree is
    # never published. Anything the packaging tool adds, drops or changes after
    # the list was signed shows up here, not on users' PCs.
    param([string]$Folder)
    $addedByPackager = @('sq.version', 'Squirrel.exe', 'StruggleBus Monitor_ExecutionStub.exe', 'signed-files.psd1')
    $listed = @{}
    foreach ($line in Get-Content -LiteralPath (Join-Path $Folder 'signed-files.psd1')) {
        if ($line.StartsWith('# SIG # Begin signature block')) { break }
        if ($line -match '^# sha256 ([0-9a-f]{64})  (.+)$') { $listed[$Matches[2]] = $Matches[1] }
    }
    $problems = @()
    foreach ($file in Get-ChildItem -LiteralPath $Folder -Recurse -File) {
        $name = $file.FullName.Substring($Folder.Length + 1).Replace('\', '/')
        if ($name -in $addedByPackager) { continue }
        if (-not $listed.ContainsKey($name)) { $problems += "$name is in the package but not on the list"; continue }
        if ($listed[$name] -ne (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()) { $problems += "$name is not the file that was listed" }
        $listed.Remove($name)
    }
    $problems += $listed.Keys | ForEach-Object { "$_ is on the list but not in the package" }
    if ($problems.Count -gt 0) { throw "The package does not match its signed list of files:`n  $($problems -join "`n  ")" }
    Write-Host 'the package matches its signed list of files'
}

function Assert-EveryProgramSigned {
    # No program file may ship unsigned. Each one in the package must be
    # validly signed either by an allowed certificate (the app's own files) or
    # by Microsoft (the .NET runtime that ships with it).
    param([string]$Folder)
    $ours = 0; $microsoft = 0; $bad = @()
    foreach ($file in Get-ChildItem -LiteralPath $Folder -Recurse -File) {
        if (-not (Test-Program $file.FullName)) { continue }
        $signature = Get-AuthenticodeSignature -LiteralPath $file.FullName
        $signer = $signature.SignerCertificate
        if ($signature.Status -eq 'Valid' -and $signer.Thumbprint -in $Thumbprints -and $signature.TimeStamperCertificate) { $ours++ }
        elseif ($signature.Status -eq 'Valid' -and $signer.Subject -match '(^|, )O=Microsoft Corporation(,|$)' -and $signer.Issuer -match '(^|, )O=Microsoft Corporation(,|$)') { $microsoft++ }
        else { $bad += "$($file.FullName.Substring($Folder.Length + 1)) ($($signature.Status))" }
    }
    if ($bad.Count -gt 0) { throw "These program files are not signed by this project or by Microsoft:`n  $($bad -join "`n  ")" }
    if ($ours -eq 0) { throw "No file in '$Folder' is signed by this project." }
    Write-Host "every program file is signed: $ours by this project, $microsoft by Microsoft"
}

function Publish-AtFormerPlace {
    # The bridging version only. The packaging tool uploads, as every release
    # before it was uploaded, and reads the token from the environment, so it
    # never appears on a command line or in this script's output.
    param([hashtable]$Outputs)
    $env:VPK_TOKEN = Invoke-Capture gh @('auth', 'token')
    try {
        # One runtime at a time: both upload into the same GitHub release.
        foreach ($runtime in $Runtimes) {
            Invoke-Checked $vpk @('upload', 'github',
                '--repoUrl', "https://github.com/$FormerRepository",
                '--channel', $runtime,
                '--outputDir', $Outputs[$runtime],
                '--tag', "v$Version",
                '--releaseName', "StruggleBus Monitor v$Version",
                '--publish',
                '--merge')
        }
    }
    finally {
        Remove-Item Env:VPK_TOKEN -ErrorAction SilentlyContinue
    }
    Write-Host "Published v$Version in $FormerRepository, for copies older than $BridgeVersion."
}

function Get-EmbeddedSignature {
    # The signature block a signed file carries, decoded. Windows finds it
    # whatever the kind of file (a program, or a PowerShell file).
    param([string]$Path)
    if (-not ('StruggleBusRelease.EmbeddedSignature' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
namespace StruggleBusRelease {
    public static class EmbeddedSignature {
        [DllImport("crypt32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern bool CryptQueryObject(int objectType, string path, int contentTypes, int formatTypes, int flags,
            IntPtr encoding, IntPtr contentType, IntPtr formatType, IntPtr store, out IntPtr message, IntPtr context);
        [DllImport("crypt32.dll", SetLastError = true)]
        static extern bool CryptMsgGetParam(IntPtr message, int parameter, int index, byte[] data, ref int size);
        [DllImport("crypt32.dll")]
        static extern bool CryptMsgClose(IntPtr message);
        // A file (1), holding an embedded PKCS #7 signature (0x400), in binary form (2); the whole message (29).
        public static byte[] Read(string path) {
            IntPtr message;
            if (!CryptQueryObject(1, path, 0x400, 2, 0, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, out message, IntPtr.Zero))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            try {
                int size = 0;
                if (!CryptMsgGetParam(message, 29, 0, null, ref size)) throw new Win32Exception(Marshal.GetLastWin32Error());
                byte[] data = new byte[size];
                if (!CryptMsgGetParam(message, 29, 0, data, ref size)) throw new Win32Exception(Marshal.GetLastWin32Error());
                return data;
            } finally { CryptMsgClose(message); }
        }
    }
}
'@
    }
    $cms = [Security.Cryptography.Pkcs.SignedCms]::new()
    $cms.Decode([StruggleBusRelease.EmbeddedSignature]::Read($Path))
    return $cms
}

function Get-TimestampTime {
    # When the timestamp server countersigned a file's signature, in UTC.
    # Get-AuthenticodeSignature names the timestamp's certificate but not its
    # time, so the time is read from the signature itself. signtool (which the
    # packaging tool runs) makes an RFC 3161 timestamp; Set-AuthenticodeSignature
    # makes the older Authenticode kind. Both are read.
    param([string]$Path)
    $signer = (Get-EmbeddedSignature $Path).SignerInfos[0]
    foreach ($attribute in $signer.UnsignedAttributes) {
        if ($attribute.Oid.Value -ne '1.3.6.1.4.1.311.3.3.1') { continue }
        $token = $null; $read = 0
        if ([Security.Cryptography.Pkcs.Rfc3161TimestampToken]::TryDecode($attribute.Values[0].RawData, [ref]$token, [ref]$read)) {
            return $token.TokenInfo.Timestamp.UtcDateTime
        }
    }
    foreach ($counter in $signer.CounterSignerInfos) {
        foreach ($attribute in $counter.SignedAttributes) {
            if ($attribute.Oid.Value -ne '1.2.840.113549.1.9.5') { continue }
            $time = [Security.Cryptography.Pkcs.Pkcs9SigningTime]::new($attribute.Values[0].RawData).SigningTime
            return [DateTime]::SpecifyKind($time, 'Utc')
        }
    }
    throw "'$Path' has no timestamp whose time could be read."
}

function Get-SigningLogEntry {
    # One line of the signing log, read back from the signed file: not what
    # was asked for, but what the file carries.
    param([string]$Package, [string]$Path, [string]$File)
    $signature = Get-AuthenticodeSignature -LiteralPath $File
    if ($signature.Status -ne 'Valid' -or -not $signature.SignerCertificate -or -not $signature.TimeStamperCertificate) {
        throw "$Path in the $Package package is not validly signed and timestamped: status $($signature.Status)."
    }
    return [ordered]@{
        path          = $Path
        package       = $Package
        sha256        = (Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash.ToLowerInvariant()
        thumbprint    = $signature.SignerCertificate.Thumbprint
        timestamp_utc = (Get-TimestampTime $File).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [Globalization.CultureInfo]::InvariantCulture)
        timestamper   = $signature.TimeStamperCertificate.Subject
    }
}

function Get-ReleaseContents {
    # Every file one runtime's release publishes, as the package (x64 or
    # arm64), the path a reviewer finds it at, and the file here. These are
    # the files release-github.ps1 uploads: the Setup program, the portable
    # package, and the full and small update packages. A package that is a zip
    # is opened, and each file in it is at "<package file>/<path inside>".
    param([string]$Runtime, [string]$Releases, [string]$Into)
    $package = $Runtime -replace '^win-', ''
    $names = @("$PackId-$Runtime-Setup.exe", "$PackId-$Runtime-Portable.zip", "$PackId-$Version-$Runtime-full.nupkg", "$PackId-$Version-$Runtime-delta.nupkg")
    $contents = @()
    foreach ($name in $names) {
        $asset = Join-Path $Releases $name
        if (-not (Test-Path -LiteralPath $asset)) { continue }
        $contents += [pscustomobject]@{ Package = $package; Path = $name; File = $asset }
        if ($name -notmatch '\.(zip|nupkg)$') { continue }
        $opened = Join-Path $Into $name
        [IO.Compression.ZipFile]::ExtractToDirectory($asset, $opened)
        foreach ($file in Get-ChildItem -LiteralPath $opened -Recurse -File) {
            $inside = $file.FullName.Substring($opened.Length + 1).Replace('\', '/')
            $contents += [pscustomobject]@{ Package = $package; Path = "$name/$inside"; File = $file.FullName }
        }
    }
    return $contents
}

function Find-OurSignatures {
    # The files that carry a signature by one of the allowed certificates.
    # The build GitHub made is unsigned, so each of them was signed by this
    # run: by this script, by the packaging tool it runs, or by sign-bootstrap.ps1.
    param([object[]]$Contents)
    return @($Contents | Where-Object {
            $signer = (Get-AuthenticodeSignature -LiteralPath $_.File).SignerCertificate
            $signer -and $signer.Thumbprint -in $Thumbprints
        })
}

function ConvertTo-SigningLog {
    # The signing log's text: UTF-8 JSON with LF line ends, its entries sorted
    # by package then path, so the same signatures always give the same file.
    param([string]$Tag, [object[]]$Entries)
    $items = [Collections.Generic.List[object]]::new()
    foreach ($entry in $Entries) { $items.Add($entry) }
    $items.Sort([Comparison[object]] {
            param($a, $b)
            $byPackage = [string]::CompareOrdinal($a.package, $b.package)
            if ($byPackage -ne 0) { return $byPackage }
            return [string]::CompareOrdinal($a.path, $b.path)
        })
    $text = [ordered]@{ tag = $Tag; entries = $items.ToArray() } | ConvertTo-Json -Depth 4
    return ($text -replace "`r`n", "`n") + "`n"
}

function Write-SigningLog {
    param([string]$Path, [string]$Text)
    [IO.File]::WriteAllText($Path, $Text, [Text.UTF8Encoding]::new($false))
}

function Assert-SigningLog {
    # The log as written, read back and compared with the release: every file
    # this run signed must be in it, and everything in it must be a file the
    # release holds, with that file's SHA-256. Otherwise nothing is published.
    param([string]$Path, [object[]]$Signed, [object[]]$Contents)
    $held = @{}
    foreach ($item in $Contents) { $held["$($item.Package): $($item.Path)"] = $item.File }
    $logged = @{}
    $problems = @()
    foreach ($entry in @((Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json).entries)) {
        $key = "$($entry.package): $($entry.path)"
        if ($logged.ContainsKey($key)) { $problems += "$key is in the signing log twice"; continue }
        $logged[$key] = $true
        if (-not $held.ContainsKey($key)) { $problems += "the signing log names $key, which the package does not hold"; continue }
        if ($entry.sha256 -ne (Get-FileHash -LiteralPath $held[$key] -Algorithm SHA256).Hash.ToLowerInvariant()) { $problems += "the signing log's hash for $key is not the file's" }
    }
    foreach ($item in $Signed) {
        $key = "$($item.Package): $($item.Path)"
        if (-not $logged.ContainsKey($key)) { $problems += "$key was signed but is not in the signing log" }
    }
    if ($problems.Count -gt 0) { throw "The signing log does not match what was signed:`n  $($problems -join "`n  ")" }
    Write-Host "the signing log holds all $($logged.Count) signatures this release carries"
}

# Dot-sourced (as the tests do), only the functions above are wanted.
if ($MyInvocation.InvocationName -eq '.') { return }

if ($Version -notmatch '^\d+\.\d+\.\d+([-.][0-9A-Za-z.-]+)?$') { throw "'$Version' is not a version like 1.7.2." }
if ($ArtifactsDir -and -not $SkipUpload) { throw '-ArtifactsDir is for trying the signing step and needs -SkipUpload. A published release is always made from the build GitHub made for the tag.' }

$tag = "windows/v$Version"
$certificate = Get-SigningCertificate
$vpk = Get-Vpk
$icon = Join-Path $PSScriptRoot 'StruggleBusMonitor\icon.ico'
$work = Join-Path ([IO.Path]::GetTempPath()) "strugglebus-release-$Version-$([Guid]::NewGuid().ToString('N').Substring(0, 8))"
New-Item -ItemType Directory -Path $work | Out-Null
# Set once publishing starts, cleared when it finishes. See the end.
$publishing = $false
Write-Host "Signing as: $($certificate.Subject)"
Write-Host "Working in: $work"

try {
    $builds = $ArtifactsDir
    if (-not $builds) {
        $builds = Join-Path $work 'builds'
        Get-TagBuild -Tag $tag -Into $builds
    }
    $installer = Get-SignedInstaller -Into $work

    $signParams = "/fd SHA256 /td SHA256 /tr $TimestampServer /sha1 $($certificate.Thumbprint)"
    $outputs = @{}
    $contents = @()
    foreach ($runtime in $Runtimes) {
        $build = Join-Path $builds "publish-$runtime"
        if (-not (Test-Path (Join-Path $build 'StruggleBusMonitor.exe'))) { throw "The $runtime build is missing from '$builds'." }
        $releases = Join-Path $work "Releases-$runtime"

        # The previous release lets the tool make a small update package. The
        # first release on a channel has none, so finding none is not fatal.
        Invoke-Checked pwsh @('-NoProfile', '-File', $GitHubTool, '-Action', 'previous', '-Version', $Version, '-Runtime', $runtime, '-Into', $releases)

        # Beside the app, and so on the signed list of files below.
        Copy-Item -LiteralPath $installer -Destination (Join-Path $build 'bootstrap.ps1') -Force
        New-SignedFileList -Build $build -Version $Version -Certificate $certificate

        Invoke-Checked $vpk @('pack',
            '--packId', $PackId,
            '--packVersion', $Version,
            '--packDir', $build,
            '--runtime', $runtime,
            '--channel', $runtime,
            '--mainExe', 'StruggleBusMonitor.exe',
            '--packTitle', 'StruggleBus Monitor',
            '--icon', $icon,
            '--signParams', $signParams,
            '--outputDir', $releases)

        Assert-Signed @(Get-ChildItem -Path $releases -Filter '*Setup.exe' | ForEach-Object FullName)
        # The tool signs a copy, not the build folder, so the app is checked
        # where a user gets it: inside the portable package.
        $portable = Get-ChildItem -Path $releases -Filter '*Portable.zip' | Select-Object -First 1
        $unpacked = Join-Path $work "portable-$runtime"
        Expand-Archive -LiteralPath $portable.FullName -DestinationPath $unpacked
        Assert-Signed @(Get-ChildItem -Path $unpacked -Recurse -Filter 'StruggleBusMonitor.exe' | ForEach-Object FullName)
        Assert-EveryProgramSigned $unpacked
        $shippedList = Get-ChildItem -Path $unpacked -Recurse -Filter 'signed-files.psd1' | Select-Object -First 1
        if (-not $shippedList) { throw "The signed list of files is missing from the $runtime package." }
        Assert-Signed @($shippedList.FullName)
        Assert-ListMatches $shippedList.Directory.FullName
        # The installer as a user gets it, checked again by the worker host's own tool.
        $shipped = Get-ChildItem -Path $unpacked -Recurse -Filter 'bootstrap.ps1' | Select-Object -First 1
        if (-not $shipped) { throw "The signed installer is missing from the $runtime package." }
        Invoke-Checked pwsh (@('-NoProfile', '-File', $SignInstallerTool) + (Get-HostReleaseArguments) + @('-Out', $shipped.FullName))
        $outputs[$runtime] = $releases
        $contents += Get-ReleaseContents -Runtime $runtime -Releases $releases -Into (Join-Path $work "contents-$runtime")
    }

    # The record of every signature this run made, uploaded with the release
    # so that it can be checked against the published files.
    $signedHere = Find-OurSignatures $contents
    $entries = @($signedHere | ForEach-Object { Get-SigningLogEntry -Package $_.Package -Path $_.Path -File $_.File })
    $signingLog = Join-Path $work 'signing-log.json'
    Write-SigningLog -Path $signingLog -Text (ConvertTo-SigningLog -Tag $tag -Entries $entries)
    Assert-SigningLog -Path $signingLog -Signed $signedHere -Contents $contents

    if ($SkipUpload) {
        Write-Host "Signed and packaged $Version. Nothing was uploaded (-SkipUpload). The packages are in $work."
        return
    }
    if (-not $Yes) {
        $where = if ($Version -eq $BridgeVersion) { "$FormerRepository and $DestinationRepository" } else { $DestinationRepository }
        $answer = Read-Host "Publish StruggleBus Monitor v$Version in $where? Type 'publish' to go ahead"
        if ($answer -ne 'publish') { Write-Host 'Stopped. Nothing was uploaded.'; return }
    }

    $publishing = $true
    if ($Version -eq $BridgeVersion) { Publish-AtFormerPlace -Outputs $outputs }
    # As a draft first, compared file by file with what is here, then
    # published: a published release here can never be changed.
    Invoke-Checked pwsh @('-NoProfile', '-File', $GitHubTool, '-Action', 'publish', '-Version', $Version, '-Packages', $work, '-Runtimes', ($Runtimes -join ','))
    $publishing = $false
    Write-Host "Published StruggleBus Monitor v$Version, signed by $($certificate.Subject)."
}
finally {
    if ($publishing) {
        # Signing again would make different files, so the signed packages are
        # kept. If the release in $DestinationRepository is what is missing,
        # the command below publishes these same files there.
        Write-Warning "Publishing did not finish. The signed packages are kept in $work."
        Write-Warning "To publish them in ${DestinationRepository}: pwsh app\windows\release-github.ps1 -Action publish -Version $Version -Packages `"$work`""
    }
    elseif (-not $SkipUpload) { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue }
}
