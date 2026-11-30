# Signs an Android app release with the upload key, ready to upload to Google Play.
#
# The upload key is only on the owner's PC, so a release is made in two halves:
#
#   1. Pushing the tag android/vX.Y makes GitHub test the app, build an
#      unsigned release bundle and keep it, with its SHA-256, as an artifact of
#      that run (.github/workflows/android-release.yml).
#   2. This script, run on the owner's PC, finds that run by its tag, checks it
#      passed and that the tag is a commit on main, downloads the bundle, checks
#      its SHA-256, signs it with the upload key and checks the signature.
#
#   pwsh app/release-signed.ps1 -Version 1.9
#
# Then the owner uploads the signed file to the internal testing track in the
# Play Console, by hand. This script uploads nothing to Google and needs no
# Google login. See app/docs/RELEASE_SIGNING.md.
#
# Passwords: jarsigner asks for the keystore password itself, in this console.
# This script never takes a password, never reads one from anywhere and never
# prints one.
#
# Java: it needs jarsigner and keytool, which come with any JDK 17. Nothing has
# to be installed: unpack a JDK zip to a folder and pass -Jdk <folder>.
[CmdletBinding()]
param(
    # The release to sign, as in the tag android/vX.Y and versionName in app/app/build.gradle.kts.
    [string]$Version = '',
    # The upload keystore and the key's alias in it.
    [string]$Keystore = (Join-Path $HOME '.android\struggleapp-upload.jks'),
    [string]$Alias = 'struggleapp-upload',
    # A JDK folder (the one with bin\jarsigner.exe in it), if jarsigner is not on the PATH.
    [string]$Jdk = '',
    # Where the signed bundle is written.
    [string]$OutDir = (Join-Path $HOME 'StruggleBus-releases'),
    # Sign a bundle already on disk (a folder holding the unsigned .aab and its
    # .sha256) instead of downloading the tag's build. For trying the signing
    # step only: a release is always made from the build GitHub made for the tag.
    [string]$BundleDir = ''
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Repository = 'u64a/strugglebus'
$Workflow = 'android-release.yml'
$ArtifactName = 'android-bundle'
$TagPrefix = 'android/v'
$VersionPattern = '^\d+\.\d+(\.\d+)?$'

function Get-ReleaseTag {
    # The tag for a version: 1.9 is android/v1.9.
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Version)
    if ($Version -notmatch $VersionPattern) { throw "'$Version' is not a version like 1.9. Give the versionName from app/app/build.gradle.kts, without the 'v'." }
    return "$TagPrefix$Version"
}

function Get-BuildVersionName {
    # The versionName in the app's build file. There must be exactly one.
    param([Parameter(Mandatory)][string]$BuildFile)
    $found = @([regex]::Matches((Get-Content -LiteralPath $BuildFile -Raw), '(?m)^\s*versionName\s*=\s*"([^"]*)"\s*$'))
    if ($found.Count -ne 1) { throw "Expected one versionName in '$BuildFile', found $($found.Count)." }
    return $found[0].Groups[1].Value
}

function Assert-TagMatchesBuild {
    # The release workflow's check: the tag must be android/v<versionName>.
    # Returns the version.
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Tag, [Parameter(Mandatory)][string]$BuildFile)
    $versionName = Get-BuildVersionName $BuildFile
    if (-not $Tag.StartsWith($TagPrefix)) { throw "Tag '$Tag' does not start with '$TagPrefix'. A release tag is $TagPrefix<versionName>, for example ${TagPrefix}1.9." }
    $version = $Tag.Substring($TagPrefix.Length)
    if ($version -ne $versionName) {
        throw "Tag '$Tag' says version '$version', but app/app/build.gradle.kts says versionName = `"$versionName`". Delete the tag, and tag $TagPrefix$versionName, or change versionName first."
    }
    $null = Get-ReleaseTag $version
    return $version
}

function Read-HashFile {
    # A file written by sha256sum: '<64 hex digits>  <file name>'.
    param([Parameter(Mandatory)][string]$HashFile)
    $text = [IO.File]::ReadAllText((Resolve-Path -LiteralPath $HashFile).Path).Trim()
    if ($text -notmatch '^([0-9a-fA-F]{64}) [ *]?(\S.*)$') { throw "'$HashFile' is not a SHA-256 line ('<hash>  <file name>')." }
    return [pscustomobject]@{ Hash = $Matches[1].ToLowerInvariant(); Name = $Matches[2].Trim() }
}

function Assert-BundleHash {
    # The bundle must be the file GitHub built: the name and the SHA-256 in
    # the hash file kept beside it must both match.
    param([Parameter(Mandatory)][string]$Bundle, [Parameter(Mandatory)][string]$HashFile)
    $expected = Read-HashFile $HashFile
    $name = Split-Path -Leaf $Bundle
    if ($expected.Name -ne $name) { throw "'$HashFile' is the SHA-256 of '$($expected.Name)', not of '$name'." }
    $actual = (Get-FileHash -LiteralPath $Bundle -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected.Hash) { throw "'$name' is not the file GitHub built: its SHA-256 is $actual, but the build recorded $($expected.Hash). Do not sign it. Download it again." }
    return $actual
}

function Find-BundleFiles {
    # The one unsigned bundle for this version in a folder, and its hash file.
    param([Parameter(Mandatory)][string]$Folder, [Parameter(Mandatory)][string]$Version)
    $name = "strugglebus-android-$Version-unsigned.aab"
    $bundle = Join-Path $Folder $name
    $hashFile = "$bundle.sha256"
    if (-not (Test-Path -LiteralPath $bundle -PathType Leaf)) { throw "'$name' is not in '$Folder'." }
    if (-not (Test-Path -LiteralPath $hashFile -PathType Leaf)) { throw "'$name.sha256' is not in '$Folder'." }
    return [pscustomobject]@{ Bundle = $bundle; HashFile = $hashFile }
}

function Select-TagRun {
    # The release workflow's run for this tag, from 'gh run list' (newest
    # first). Only a run that a push of this very tag started counts.
    param([object[]]$Runs = @(), [Parameter(Mandatory)][string]$Tag)
    return @($Runs | Where-Object { $_.headBranch -eq $Tag -and $_.event -eq 'push' }) | Select-Object -First 1
}

function Find-JavaTool {
    # jarsigner or keytool: from -Jdk if given, else from the PATH.
    param([Parameter(Mandatory)][string]$Name, [string]$Jdk = '')
    if ($Jdk) {
        foreach ($candidate in @("bin\$Name.exe", "bin/$Name", "$Name.exe", $Name)) {
            $path = Join-Path $Jdk $candidate
            if (Test-Path -LiteralPath $path -PathType Leaf) { return (Resolve-Path -LiteralPath $path).Path }
        }
        throw "There is no $Name in '$Jdk'. Give -Jdk the folder the JDK zip unpacked to: the one with a 'bin' folder inside."
    }
    $command = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Source }
    throw @"
$Name is not on the PATH. It comes with Java (a JDK 17). Nothing needs installing, and no administrator rights:
  1. Download a JDK 17 zip for Windows x64:
       Microsoft:  https://learn.microsoft.com/java/openjdk/download  (OpenJDK 17, Windows x64, .zip)
       Adoptium:   https://adoptium.net/temurin/releases/?version=17&os=windows  (JDK, .zip)
  2. Unpack it to a folder of your own, for example $HOME\jdk-17.
  3. Run this again with that folder, for example:
       pwsh app\release-signed.ps1 -Version <version> -Jdk "$HOME\jdk-17\jdk-17.0.13+11"
     (the folder that has 'bin' inside).
"@
}

function Get-SignArguments {
    # What jarsigner is given to sign. No password: jarsigner asks for it.
    param([Parameter(Mandatory)][string]$Bundle, [Parameter(Mandatory)][string]$SignedBundle,
        [Parameter(Mandatory)][string]$Keystore, [Parameter(Mandatory)][string]$Alias)
    return @('-sigalg', 'SHA256withRSA', '-digestalg', 'SHA-256', '-keystore', $Keystore, '-signedjar', $SignedBundle, $Bundle, $Alias)
}

function Get-VerifyArguments {
    param([Parameter(Mandatory)][string]$SignedBundle)
    return @('-verify', $SignedBundle)
}

function Get-CertificateArguments {
    # keytool reads the certificate from the signed file, so it needs no password.
    param([Parameter(Mandatory)][string]$SignedBundle)
    return @('-printcert', '-jarfile', $SignedBundle)
}

function Get-CertificateSha256 {
    # The signing certificate's SHA-256 fingerprint, from keytool -printcert,
    # as the Play Console shows it (AA:BB:...).
    param([Parameter(Mandatory)][AllowEmptyString()][string]$KeytoolOutput)
    $found = @([regex]::Matches($KeytoolOutput, '(?m)^\s*SHA256:\s*([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){31})\s*$'))
    if ($found.Count -ne 1) { throw "Expected one SHA-256 certificate fingerprint from keytool, found $($found.Count)." }
    return $found[0].Groups[1].Value.ToUpperInvariant()
}

function Invoke-Interactive {
    # Runs a program in this console, its input and output not redirected, so
    # that it can ask for a password itself without the password being shown.
    # Returns the exit code.
    param([Parameter(Mandatory)][string]$Program, [string[]]$Arguments = @())
    $start = [Diagnostics.ProcessStartInfo]::new($Program)
    foreach ($argument in $Arguments) { $start.ArgumentList.Add($argument) }
    $start.UseShellExecute = $false
    $process = [Diagnostics.Process]::Start($start)
    try { $process.WaitForExit(); return $process.ExitCode }
    finally { $process.Dispose() }
}

function Invoke-Capture {
    # Runs a program, stops if it fails, and returns what it printed.
    param([Parameter(Mandatory)][string]$Program, [string[]]$Arguments = @())
    $output = & $Program @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) { throw "'$(Split-Path -Leaf $Program) $($Arguments -join ' ')' failed with exit code $LASTEXITCODE.`n$($output -join "`n")" }
    return ($output -join "`n").Trim()
}

function Get-TagBundle {
    # Downloads the bundle GitHub built for the tag, after checking the tag is
    # a commit on main and that its run passed. Returns the folder.
    param([Parameter(Mandatory)][string]$Tag, [Parameter(Mandatory)][string]$Into)
    $null = Invoke-Capture gh @('auth', 'status')
    $commit = Invoke-Capture gh @('api', "repos/$Repository/commits/tags/$Tag", '--jq', '.sha')
    $position = Invoke-Capture gh @('api', "repos/$Repository/compare/main...$commit", '--jq', '.status')
    if ($position -notin @('identical', 'behind')) {
        throw "Tag $Tag ($commit) is not a commit on main (GitHub says '$position'). Refusing to sign it."
    }
    Write-Host "Tag $Tag is commit $commit, on main."
    $runs = Invoke-Capture gh @('run', 'list', '-R', $Repository, '--workflow', $Workflow, '--commit', $commit,
        '--json', 'databaseId,headBranch,event,status,conclusion') | ConvertFrom-Json
    $run = Select-TagRun -Runs @($runs) -Tag $Tag
    if (-not $run) { throw "No '$Workflow' run was found for tag $Tag. Push the tag first and let GitHub build it." }
    if ($run.status -ne 'completed') {
        Write-Host "Waiting for GitHub to finish building $Tag (run $($run.databaseId)) ..."
        $code = Invoke-Interactive gh @('run', 'watch', "$($run.databaseId)", '-R', $Repository, '--exit-status', '--interval', '20')
        if ($code -ne 0) { throw "The build for $Tag did not pass. Look at run $($run.databaseId) on GitHub, fix it and tag again." }
    }
    elseif ($run.conclusion -ne 'success') {
        throw "The build for $Tag finished as '$($run.conclusion)'. Look at run $($run.databaseId) on GitHub, fix it and tag again."
    }
    $null = Invoke-Capture gh @('run', 'download', "$($run.databaseId)", '-R', $Repository, '-n', $ArtifactName, '-D', $Into)
    Write-Host "Downloaded the bundle from run $($run.databaseId)."
    return $Into
}

if ($MyInvocation.InvocationName -eq '.') { return }

$tag = Get-ReleaseTag $Version
if (-not (Test-Path -LiteralPath $Keystore -PathType Leaf)) {
    throw "The upload keystore is not at '$Keystore'. Restore it from your backup (see app/docs/RELEASE_SIGNING.md), or give its place with -Keystore."
}
$jarsigner = Find-JavaTool jarsigner $Jdk
$keytool = Find-JavaTool keytool $Jdk

$work = Join-Path ([IO.Path]::GetTempPath()) "strugglebus-android-$Version-$([Guid]::NewGuid().ToString('N').Substring(0, 8))"
New-Item -ItemType Directory -Path $work | Out-Null
try {
    $folder = if ($BundleDir) { $BundleDir } else { Get-TagBundle -Tag $tag -Into (Join-Path $work 'download') }
    $files = Find-BundleFiles -Folder $folder -Version $Version
    $hash = Assert-BundleHash -Bundle $files.Bundle -HashFile $files.HashFile
    Write-Host "The unsigned bundle matches the SHA-256 recorded when GitHub built it ($hash)."

    $signed = Join-Path $work "strugglebus-android-$Version.aab"
    Write-Host ''
    Write-Host "Signing with key '$Alias' from $Keystore."
    Write-Host 'jarsigner will now ask for the keystore password (and the key password, if it is different). What you type is not shown.'
    $code = Invoke-Interactive $jarsigner (Get-SignArguments -Bundle $files.Bundle -SignedBundle $signed -Keystore $Keystore -Alias $Alias)
    if ($code -ne 0 -or -not (Test-Path -LiteralPath $signed)) { throw "jarsigner could not sign the bundle (exit code $code). Nothing was written to $OutDir." }

    # jarsigner warns that the certificate is self-signed and the signature has no timestamp. Both are
    # normal for an upload key: Google checks the upload certificate itself, not a chain to an authority.
    $verified = Invoke-Capture $jarsigner (Get-VerifyArguments -SignedBundle $signed)
    if ($verified -notmatch '(?m)^jar verified\.') { throw "jarsigner did not verify the signed bundle:`n$verified" }
    $fingerprint = Get-CertificateSha256 (Invoke-Capture $keytool (Get-CertificateArguments -SignedBundle $signed))

    New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
    $final = Join-Path $OutDir (Split-Path -Leaf $signed)
    Move-Item -LiteralPath $signed -Destination $final -Force
    Write-Host ''
    Write-Host "Signed and verified: StruggleBus Monitor for Android, version $Version."
    Write-Host '(A warning above that the certificate is self-signed is normal for an upload key.)'
    Write-Host ''
    Write-Host 'The upload certificate it is signed with has this SHA-256 fingerprint:'
    Write-Host "  $fingerprint"
    Write-Host 'Compare it with the Play Console: the app''s App integrity page, App signing, "Upload key certificate",'
    Write-Host 'SHA-256 certificate fingerprint. They must be the same. If they are not, do not upload: Google will refuse the file.'
    Write-Host ''
    Write-Host 'The file to upload:'
    Write-Host "  $final"
    Write-Host 'Nothing has been uploaded. Upload this file by hand, to the internal testing track:'
    Write-Host '  Play Console > StruggleBus Monitor > Internal testing > Create new release, then add this file.'
}
finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
