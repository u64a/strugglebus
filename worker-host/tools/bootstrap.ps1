<#
.SYNOPSIS
  Puts a StruggleBus worker host on this PC from the App's data file (docs/app-host-integration.md section 2).

.DESCRIPTION
  Code and data are separate (security review). This file is a fixed release file that the App ships
  unchanged and never edits. Check it before running it: its Authenticode signature once releases are signed, until
  then its SHA-256 with `Get-FileHash -Algorithm SHA256 .\bootstrap.ps1` against what the App shows. The App's output
  is a data file (sbhost-enrol.json) that is never executed: this script reads it, refuses anything that is not
  exactly the canonical form (tests/data/vectors/sbhost-enrol.json), and prints its digest and every signer
  fingerprint to compare with the App (M2).

  STATUS: the checks are built and tested; the install steps that change the machine are not wired yet and stop
  with "not built yet". Run nothing from this file on a real host until it says otherwise.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\bootstrap.ps1 -DataFile .\sbhost-enrol.json
  (-NoProfile: otherwise the operator's own profile.ps1, which any program they run can write, runs elevated first.)

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\bootstrap.ps1 -EngineUpdater [-HostHome <an owner-account host's home>]
  On a PC with a host already: installs or refreshes the machine's engine updater from the verified release and lets
  the site's keys sign the tool list (B-106). Nothing else: no account, enrolment, sign-in or host file is touched.
#>
[CmdletBinding()]
param(
    [string]$DataFile = '',
    [switch]$Yes,
    [switch]$SingleSigner,
    [ValidateSet('', 'device', 'browser')][string]$SignIn = '',  # how the sign-ins are approved; asked if not given
    [switch]$EngineUpdater,   # only the machine's updater and its tools key, on a PC that has a host (see .EXAMPLE)
    [string]$HostHome = '',   # with -EngineUpdater: an owner-account host's home for the updater to serve (the Surface)
    [switch]$AdminOwnedHome,  # with -EngineUpdater: make each dedicated host's home admin-owned (B-104 part 2, P3b)
    [string]$Offboard = '',   # remove the host whose account this is, the PC side (B-30, docs/host-offboarding.md)
    [switch]$DiscardUnsaved,  # with -Offboard: discard unsaved work in its worker folders (each listed in the report)
    [switch]$LastHost,        # with -Offboard: also the machine's updater and pins (refused if another host remains)
    [switch]$PlanOnly,        # with -Offboard: print the plan and change nothing
    [string]$WorkersRoot = '', # with -Offboard: where its worker folders are, when an admin says so (else its record)
    [string]$ConfirmAccount = '', # with -Offboard: the account's name, for a script (else it's typed); -Yes never confirms
    [switch]$PerAccountWorkers   # with -EngineUpdater: move each dedicated host into its own workers folder (B-127)
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# The data file's keys, in their canonical order.
$Keys = 'v', 'written_at', 'device', 'bus_url', 'bus_ca_pem', 'host_prefix', 'enrol_code', 'engines', 'dedicated',
        'signers', 'fleet_source', 'remotes'
$MaxDataBytes = 65536

$Patterns = @{
  written_at  = '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}Z$'
  device      = '^(?=.{1,63}$)[a-z0-9]+(?:-[a-z0-9]+)*$'
  bus_url     = '^https://[a-z0-9][a-z0-9.-]{0,252}(:[0-9]{1,5})?/?$'
  host_prefix = '^(?=.{2,31}$)[a-z0-9]+(?:-[a-z0-9]+)*$'
  enrol_code  = '^(sbhe1_[A-Za-z0-9_-]{22}_[A-Za-z0-9_-]{43})?$'   # empty once redeemed
  engine      = '^(ghcp|claude)$'
  remote      = '^https://[a-z0-9][a-z0-9.-]{0,252}/([A-Za-z0-9_.-]{1,100}/)?$'
  base64      = '^[A-Za-z0-9+/]+={0,2}$'
  signer      = '^[A-Za-z0-9][A-Za-z0-9._@-]{0,63} namespaces="(strugglebus-fleet|strugglebus-host-command|strugglebus-tools)(,(strugglebus-fleet|strugglebus-host-command|strugglebus-tools)){0,2}" (ssh-ed25519|sk-ssh-ed25519@openssh\.com|ecdsa-sha2-nistp256|sk-ecdsa-sha2-nistp256@openssh\.com|ssh-rsa) [A-Za-z0-9+/]+={0,2}( [A-Za-z0-9._@-]{1,64})?$'
}

function Format-SbJsonValue($v) {
    # Values have passed their patterns, so the only character JSON must escape is the signer lines' double quote.
    if ($v -is [bool]) { if ($v) { return 'true' } else { return 'false' } }
    if ($v -is [int] -or $v -is [long]) { return "$v" }
    if ($v -is [array]) { return '[' + ((@($v) | ForEach-Object { Format-SbJsonValue $_ }) -join ',') + ']' }
    return '"' + "$v".Replace('"', '\"') + '"'
}

function Format-SbData($data) {
    # Pure: the canonical bytes of the data file as text: one line of JSON, the keys in $Keys order, no spaces,
    # ASCII only, then one LF. The same as Python's json.dumps(obj, separators=(",", ":"), ensure_ascii=True) + "\n".
    return '{' + (($Keys | ForEach-Object { '"' + $_ + '":' + (Format-SbJsonValue $data[$_]) }) -join ',') + "}`n"
}

function ConvertFrom-SbJson([string]$text) {
    # The data file's JSON as a hashtable (ConvertFrom-Json gives an object; Windows PowerShell 5.1 has no -AsHashtable).
    $o = $text | ConvertFrom-Json
    $h = @{}
    foreach ($p in $o.PSObject.Properties) {
        $h[$p.Name] = if ($p.Value -is [array]) { , @($p.Value) } else { $p.Value }
    }
    return $h
}

function Test-SbData($data, [switch]$SingleSigner) {
    # Pure: the list of problems with the data (empty = good). Every value must match its pattern; site keys may only
    # sign the fleet and host commands, never releases.
    $bad = [System.Collections.Generic.List[string]]::new()
    foreach ($k in $data.Keys) { if ($k -cnotin $Keys) { $bad.Add("unknown key $k") } }
    foreach ($k in $Keys) { if (-not $data.ContainsKey($k)) { $bad.Add("missing $k") } }
    if ($bad.Count) { return , $bad.ToArray() }
    if (-not (($data.v -is [int] -or $data.v -is [long]) -and $data.v -eq 1)) { $bad.Add('v') }
    foreach ($k in 'written_at', 'device', 'bus_url', 'host_prefix', 'enrol_code') {
        if ($data[$k] -isnot [string] -or $data[$k] -cnotmatch $Patterns[$k]) { $bad.Add($k) }
    }
    $pem = $data.bus_ca_pem
    if ($pem -isnot [string] -or $pem -cnotmatch $Patterns.base64 -or $pem.Length -gt 16384) { $bad.Add('bus_ca_pem') }
    else {
        try {
            if ([Text.Encoding]::ASCII.GetString([Convert]::FromBase64String($pem)) -notmatch '^-----BEGIN CERTIFICATE-----') {
                $bad.Add('bus_ca_pem')
            }
        } catch { $bad.Add('bus_ca_pem') }
    }
    $engines = @($data.engines)
    if ($engines.Count -lt 1 -or $engines.Count -gt 2 -or @($engines | Where-Object { $_ -isnot [string] -or $_ -cnotmatch $Patterns.engine }).Count -or
        @($engines | Select-Object -Unique).Count -ne $engines.Count) { $bad.Add('engines') }
    if ($data.dedicated -isnot [bool]) { $bad.Add('dedicated') }
    if ($data.fleet_source -isnot [string] -or $data.fleet_source -cnotin 'bus', 'git', 'either') { $bad.Add('fleet_source') }
    $remotes = @($data.remotes)
    if ($remotes.Count -lt 1 -or @($remotes | Where-Object { $_ -isnot [string] -or $_ -cnotmatch $Patterns.remote }).Count) { $bad.Add('remotes') }
    $signers = @($data.signers)
    # One hardware key is the minimum; a second means losing one doesn't lock the owner out (Chris, 30 Nov 2026,
    # #humans 29691; "App should only enforce 1", 29 Nov). -SingleSigner, which once allowed one, is still accepted
    # and changes nothing, so an older App's instructions keep working.
    if (@($signers | Where-Object { $_ -isnot [string] -or $_ -cnotmatch $Patterns.signer }).Count) { $bad.Add('signers') }
    elseif ($signers.Count -lt 1) { $bad.Add('signers: at least one') }
    return , $bad.ToArray()
}

function Read-SbData([byte[]]$bytes, [switch]$SingleSigner) {
    # The data file's values, or a throw naming what is wrong. The bytes must be exactly Format-SbData of the values
    # read from them, so a repeated key, a comment, spacing, CRLF, a BOM or anything else is refused.
    if ($bytes.Length -gt $MaxDataBytes) { throw 'the data file is too large' }
    if (@($bytes | Where-Object { $_ -gt 127 }).Count) { throw 'the data file is not ASCII' }
    $text = [Text.Encoding]::ASCII.GetString($bytes)
    try { $data = ConvertFrom-SbJson $text } catch { throw 'the data file is not JSON' }
    $bad = Test-SbData $data -SingleSigner:$SingleSigner
    if ($bad.Count) { throw "the data file's values are not valid ($($bad -join ', '))" }
    if ((Format-SbData $data) -cne $text) { throw 'the data file is not in the canonical form' }
    return $data
}

function Get-FileDigest([byte[]]$bytes) {
    # Pure: the first 16 hex of SHA-256 over the bytes, as four groups of four (M2).
    $hex = -join ([Security.Cryptography.SHA256]::Create().ComputeHash($bytes) | ForEach-Object { $_.ToString('x2') })
    return ($hex.Substring(0, 16) -split '(.{4})' | Where-Object { $_ }) -join ' '
}

function Get-SignerFingerprint([string]$line) {
    # Pure: the SHA256:... fingerprint of an allowed_signers line's key, as ssh-keygen -lf prints it.
    $blob = ($line -split ' ')[3]
    $hash = [Security.Cryptography.SHA256]::Create().ComputeHash([Convert]::FromBase64String($blob))
    return 'SHA256:' + [Convert]::ToBase64String($hash).TrimEnd('=')
}

function Clear-EnrolCode($data) {
    # Pure: the data file's canonical text with the one-time code blanked (Q1), to write back once it is redeemed.
    $copy = @{} + $data
    $copy.enrol_code = ''
    return Format-SbData $copy
}

# --- verifying the host code before any of it runs (2.2 step 3) ---------------------------------------------------

# The project's release keys: YubiKeys A, B and C, the keys tools\sign-bootstrap.ps1 pins by fingerprint. Only
# these may sign the host code this script installs, whatever the data file says (its signers may sign only the
# fleet and host commands). Public keys: nothing secret here.
$ReleaseKeys = @(
    'sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29tAAAAIN56hk/clV5r0XsK7JkOlTLz0Zyri/QEhaIqCnmd+5yOAAAAF3NzaDpzdHJ1Z2dsZWJ1cy1zaWduaW5n',
    'sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29tAAAAIMLHD9G3fCyGMJ8RlHGYzaB7P3efJFqoQoQZ1AxivmUFAAAAF3NzaDpzdHJ1Z2dsZWJ1cy1zaWduaW5n',
    'sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29tAAAAIMOObxkek5mGgpHJVUzS8mkKtGYyaazmUArYEWj3whC7AAAAF3NzaDpzdHJ1Z2dsZWJ1cy1zaWduaW5n'
)

# The oldest release this script installs (prox-manager, #humans 28901: an older signed release must be refused). A
# new PC has no installed serial to compare with, so this floor stands in for it: raise it when this file changes.
$MinReleaseSerial = 9

function Test-ReleaseFloor($release) {
    # Pure: the release is not older than this script allows, and carries installer_sha256 (needed for step 6).
    return [int]$release.serial -ge $MinReleaseSerial -and $release.ContainsKey('installer_sha256')
}

function Get-ReleaseSigners {
    # Pure: an allowed_signers file for ssh-keygen: the release keys, principal "release", release namespace only.
    return (($ReleaseKeys | ForEach-Object { 'release namespaces="strugglebus-release" ' + $_ }) -join "`n") + "`n"
}

function Read-SshField([byte[]]$buf, [int]$at) {
    # Pure: one SSH wire string at $at: @(bytes, the next offset). Throws past the end.
    if ($at + 4 -gt $buf.Length) { throw 'signature too short' }
    $n = ([int]$buf[$at] -shl 24) -bor ([int]$buf[$at + 1] -shl 16) -bor ([int]$buf[$at + 2] -shl 8) -bor [int]$buf[$at + 3]
    if ($n -lt 0 -or $at + 4 + $n -gt $buf.Length) { throw 'signature too short' }
    $out = New-Object byte[] $n
    [Array]::Copy($buf, $at + 4, $out, 0, $n)
    return @(, $out), ($at + 4 + $n)
}

function Get-SkFlags([string]$armoured) {
    # Pure: a security-key SSHSIG signature's flags byte (0x01 touch, 0x04 PIN), or -1 for any other key type. The
    # flags are part of what the key signs, so they are genuine once ssh-keygen has verified the signature.
    $b64 = (($armoured -split "`n") | Where-Object { $_ -and $_ -notmatch '^-----' } | ForEach-Object { $_.Trim() }) -join ''
    $blob = [Convert]::FromBase64String($b64)
    if ($blob.Length -lt 10 -or [Text.Encoding]::ASCII.GetString($blob, 0, 6) -cne 'SSHSIG') { throw 'not an SSH signature' }
    $at = 10
    foreach ($skip in 1..4) { $f, $at = Read-SshField $blob $at }  # public key, namespace, reserved, hash
    $inner, $at = Read-SshField $blob $at
    $type, $j = Read-SshField $inner[0] 0
    if (-not [Text.Encoding]::ASCII.GetString($type[0]).StartsWith('sk-')) { return -1 }
    $sig, $j = Read-SshField $inner[0] $j
    # exactly one flags byte and a four-byte counter, and nothing after them (as selfcheck._sk_parts; u64-security 34503)
    if ($inner[0].Length -ne $j + 5) { throw 'not a flags byte and a counter' }
    return [int]$inner[0][$j]
}

function Test-InstalledPath([string]$path) {
    # Pure: the host's own rule (workerhost/update.py wanted): the files a host runs, which tree_sha256 covers.
    if ($path -cin 'wh.py', 'config.template.toml', 'README.md') { return $true }
    return $path -cmatch '^workerhost/[A-Za-z0-9_]+\.py$'
}

function Test-InstallerPath([string]$path) {
    # Pure: what this script runs as administrator, which installer_sha256 covers (tools/make-release.py INSTALLER_RE).
    return $path -ceq 'install.ps1' -or $path -cmatch '^setup/[A-Za-z0-9_.-]+\.(ps1|txt)$'
}

function Get-TreeSha256($files) {
    # Pure: the host's tree_sha256 (workerhost/update.py): SHA-256 over "<sha256 of the file>  <path>`n" for each
    # file, sorted by path ORDINALLY (as Python sorts; PowerShell's own sort ignores case).
    $paths = [string[]]@($files.Keys)
    [Array]::Sort($paths, [StringComparer]::Ordinal)
    $sha = [Security.Cryptography.SHA256]::Create()
    $lines = ($paths | ForEach-Object {
            (-join ($sha.ComputeHash([byte[]]$files[$_]) | ForEach-Object { $_.ToString('x2') })) + '  ' + $_ + "`n"
        }) -join ''
    return -join ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($lines)) | ForEach-Object { $_.ToString('x2') })
}

function Read-ReleaseText([string]$text) {
    # Pure: the top-level keys of a signed release.toml this script needs, each checked strictly, or a throw. Only
    # the part before the first [table] counts (moved_to is a table, and not used here).
    $head = ($text -split '(?m)^\s*\[', 2)[0]
    $want = [ordered]@{
        serial = '^serial = ([0-9]{1,9})$'; version = '^version = "([0-9][0-9A-Za-z.+-]{0,31})"$'
        commit = '^commit = "([0-9a-f]{40})"$'; tree_sha256 = '^tree_sha256 = "([0-9a-f]{64})"$'
        installer_sha256 = '^installer_sha256 = "([0-9a-f]{64})"$'
    }
    $out = @{}
    foreach ($k in $want.Keys) {
        $m = [regex]::Matches($head, '(?m)' + $want[$k].TrimEnd('$') + '\r?$')
        if ($m.Count -gt 1) { throw "release.toml: $k twice" }
        if ($m.Count -eq 1) { $out[$k] = $m[0].Groups[1].Value }
    }
    foreach ($k in 'serial', 'version', 'commit', 'tree_sha256') { if (-not $out.ContainsKey($k)) { throw "release.toml: no $k" } }
    $out.serial = [int]$out.serial
    return $out
}

function Test-ReleaseSignature([byte[]]$data, [string]$sig, [string]$keygen, [string]$work) {
    # The release's signature by one of the built-in release keys, namespace strugglebus-release, with the PIN
    # (0x05): @(ok, why). Runs Windows' own ssh-keygen with the signed bytes as a FILE on stdin (a pipe changes them).
    $signers = Join-Path $work 'release_signers'
    $dataFile = Join-Path $work 'release.toml'
    $sigFile = Join-Path $work 'release.toml.sig'
    [IO.File]::WriteAllText($signers, (Get-ReleaseSigners), [Text.Encoding]::ASCII)
    [IO.File]::WriteAllBytes($dataFile, $data)
    [IO.File]::WriteAllText($sigFile, $sig, [Text.Encoding]::ASCII)
    $out = & cmd.exe /d /c "`"$keygen`" -Y verify -f `"$signers`" -I release -n strugglebus-release -s `"$sigFile`" < `"$dataFile`" 2>&1"
    $line = ($out | Select-Object -First 1)
    if ($LASTEXITCODE -ne 0 -or "$line" -notlike 'Good "strugglebus-release" signature for release with *') { return $false, 'bad-signature' }
    try { $flags = Get-SkFlags $sig } catch { return $false, 'sig-shape' }
    # Touch AND PIN, read here: ssh-keygen accepts a security key's signature whatever its flags (twb-dev 33889).
    # A key that isn't a security key (Get-SkFlags -1) carries no flags and is refused too (u64-security 33891.2).
    if ($flags -eq -1 -or ($flags -band 5) -ne 5) { return $false, 'no-pin' }
    return $true, 'good'
}

function Say([string]$text) { Write-Host "[bootstrap] $text" }

# --- the machine: checks, prerequisites (2.2 steps 1 and 2) -----------------------------------------------------

# Where the host code comes from, built in (like the release keys): the data file can't point the install elsewhere.
$ReleaseRepo = 'https://github.com/u64a/strugglebus'
$ReleaseFolder = 'worker-host'
$Keygen = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\OpenSSH\ssh-keygen.exe'   # Windows' own, never another on PATH

# What step 2 installs, only where missing, with winget (signed packages only), machine-wide so the host's account
# sees them too. The first existing path wins.
$Prereqs = [ordered]@{
    python = @{ id = 'Python.Python.3.13'; paths = @('C:\Program Files\Python313\python.exe', 'C:\Program Files\Python312\python.exe') }
    git    = @{ id = 'Git.Git'; paths = @('C:\Program Files\Git\cmd\git.exe') }
    pwsh   = @{ id = ''; paths = @('C:\Program Files\PowerShell\7\pwsh.exe') }   # not winget: see $PwshZip
    gh     = @{ id = 'GitHub.cli'; paths = @('C:\Program Files\GitHub CLI\gh.exe') }
    # Copilot CLI's package declares a dependency on the PowerShell MSIX, which won't install machine-wide (the test
    # VM): skipped, because PowerShell 7 is already in place from its pinned, checked zip by then.
    ghcp   = @{ id = 'GitHub.Copilot'; paths = @('C:\Program Files\WinGet\Links\copilot.exe'); skipDeps = $true }
    claude = @{ id = 'Anthropic.ClaudeCode'; paths = @('C:\Program Files\WinGet\Links\claude.exe') }
}

function Get-NeededPrereqs($engines) {
    # Pure: the tools this host needs: the four always, plus each chosen engine.
    return @('python', 'git', 'pwsh', 'gh') + @(@($engines) | Where-Object { $_ -cin 'ghcp', 'claude' })
}

function Test-Windows11 { return [Environment]::OSVersion.Version.Build -ge 22000 }

function Test-Elevated {
    $p = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Find-Prereq([string]$name) {
    foreach ($p in $Prereqs[$name].paths) { if (Test-Path -LiteralPath $p -PathType Leaf) { return $p } }
    return $null
}

# PowerShell 7 is the one tool not from winget: winget has only an MSIX for it, which won't install machine-wide, and
# the host's own account needs pwsh. So: PowerShell's own release zip, the LTS line, pinned by size and SHA-256 (three
# independent sources agreed, #humans 28927-28929), every program and script file in it Authenticode-signed by
# Microsoft. Updating it means a new pin here, in a signed host release.
$PwshZip = @{
    version = '7.6.10'; line = 'LTS'; file = 'PowerShell-7.6.10-win-x64.zip'; size = 109626781
    sha256 = '7D871531806EB1646264E4BBABD9F0C30C23355591BC756BB9909448C29AE166'
    url = 'https://github.com/PowerShell/PowerShell/releases/download/v7.6.10/PowerShell-7.6.10-win-x64.zip'
}
$PwshHome = 'C:\Program Files\PowerShell\7'
$SignedExtensions = '.exe', '.dll', '.ps1', '.psm1', '.psd1'

function Test-MicrosoftName([string]$dn) {
    # Pure: an X.500 name whose organisation (O=) is exactly Microsoft Corporation (not text found anywhere in it).
    return $dn -cmatch '(^|,\s*)O=Microsoft Corporation(,|$)'
}

function Get-UnsignedByMicrosoft([string]$dir) {
    # Every file under $dir with a signable extension whose signature is not Valid with a Microsoft signer AND
    # issuer. Empty means all good.
    $bad = @()
    foreach ($f in (Get-ChildItem -LiteralPath $dir -Recurse -File | Where-Object { $SignedExtensions -contains $_.Extension.ToLowerInvariant() })) {
        $s = Get-AuthenticodeSignature -LiteralPath $f.FullName
        $c = $s.SignerCertificate
        if ($s.Status -ne 'Valid' -or -not $c -or -not (Test-MicrosoftName $c.Subject) -or -not (Test-MicrosoftName $c.Issuer)) {
            $bad += "$($f.FullName.Substring($dir.Length).TrimStart('\')) ($($s.Status))"
        }
    }
    return , $bad
}

$UserSids = 'S-1-1-0', 'S-1-5-11', 'S-1-5-32-545', 'S-1-5-4'   # Everyone, Authenticated Users, Users, Interactive

function Test-UserWritable([string]$dir) {
    # True if an ordinary user could add or change files in $dir (a folder that doesn't exist counts as writable:
    # whoever creates it decides).
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $true }
    $write = [Security.AccessControl.FileSystemRights]'WriteData, AppendData, WriteExtendedAttributes, WriteAttributes, Delete, ChangePermissions, TakeOwnership'
    # .NET directly, not Get-Acl: the same in Windows PowerShell 5.1 (.NET Framework) and PowerShell 7 (.NET).
    $info = New-Object IO.DirectoryInfo $dir
    $acl = if ($PSVersionTable.PSVersion.Major -ge 6) { [IO.FileSystemAclExtensions]::GetAccessControl($info) } else { $info.GetAccessControl() }
    foreach ($r in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($r.AccessControlType -ne 'Allow' -or ($r.FileSystemRights -band $write) -eq 0) { continue }
        if ($UserSids -contains $r.IdentityReference.Value) { return $true }
    }
    return $false
}

function Install-Pwsh([string]$work) {
    # Step 2, PowerShell 7 (u64-security's conditions, #humans 28927): download into the admin-only stage, check
    # size and SHA-256, extract there, check every signature, then move into Program Files with an ACL of
    # Administrators and SYSTEM full, Users read and execute; the machine PATH only if no user-writable folder
    # comes before it.
    $exe = Join-Path $PwshHome 'pwsh.exe'
    if (Test-Path -LiteralPath $exe) {
        $have = (& $exe -NoProfile -Command '$PSVersionTable.PSVersion.ToString()' 2>$null | Select-Object -First 1)
        if ("$have" -eq $PwshZip.version) { Say "pwsh $have already at $PwshHome"; return $exe }
        throw "a different PowerShell ($have) is already at ${PwshHome}: remove it first, or update this bootstrap's pin"
    }
    $zip = Join-Path $work $PwshZip.file
    Say "downloading PowerShell $($PwshZip.version) ($($PwshZip.line)), pinned by SHA-256"
    $old = $ProgressPreference; $ProgressPreference = 'SilentlyContinue'
    try { Invoke-WebRequest -UseBasicParsing -Uri $PwshZip.url -OutFile $zip } finally { $ProgressPreference = $old }
    if ((Get-Item -LiteralPath $zip).Length -ne $PwshZip.size) { throw 'the PowerShell zip is not the pinned size: refused' }
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -cne $PwshZip.sha256) { throw 'the PowerShell zip does not match the pinned SHA-256: refused' }
    $unpacked = Join-Path $work 'pwsh'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $unpacked)
    $bad = Get-UnsignedByMicrosoft $unpacked
    if ($bad.Count) { throw "PowerShell files not signed by Microsoft: $(($bad | Select-Object -First 5) -join ', '): refused" }
    New-Item -ItemType Directory -Path (Split-Path $PwshHome) -Force | Out-Null
    Move-Item -LiteralPath $unpacked -Destination $PwshHome
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    & $icacls $PwshHome /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
    if ($LASTEXITCODE -ne 0 -or (Test-UserWritable $PwshHome)) { throw "could not make $PwshHome writable by administrators only" }
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $before = @($machine -split ';' | Where-Object { $_ })
    $writable = @($before | Where-Object { Test-UserWritable ([Environment]::ExpandEnvironmentVariables($_)) })
    if ($writable.Count) {
        Say "NOT adding $PwshHome to the machine PATH: these folders before it are user-writable: $($writable -join '; ')"
    } elseif ($before -notcontains $PwshHome) {
        [Environment]::SetEnvironmentVariable('Path', (($before + $PwshHome) -join ';'), 'Machine')
        Say "added $PwshHome to the machine PATH"
    }
    Say "PowerShell $($PwshZip.version) installed at ${PwshHome}: size, SHA-256 and every signature checked"
    return $exe
}

$WingetExe = $null   # set by Get-Winget once found and checked

function Get-Winget {
    # The real winget.exe by full path, never the PATH alias: that lives in the user-writable
    # %LOCALAPPDATA%\Microsoft\WindowsApps, which any unelevated program of the operator's can replace (u64-security,
    # #humans 28966). The App Installer package's own folder under Program Files\WindowsApps is admin-protected; the
    # file must also carry a valid Microsoft signature. Found once, then remembered.
    if ($script:WingetExe) { return $script:WingetExe }
    $pkg = Get-AppxPackage -Name 'Microsoft.DesktopAppInstaller' -ErrorAction SilentlyContinue |
        Sort-Object { [version]$_.Version } -Descending | Select-Object -First 1
    if (-not $pkg) { throw 'App Installer (winget) is not installed: get "App Installer" from the Microsoft Store, then run this again' }
    $exe = Join-Path $pkg.InstallLocation 'winget.exe'
    $programFilesApps = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'WindowsApps'
    if (-not $exe.StartsWith($programFilesApps + '\', [StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $exe)) {
        throw "winget.exe is not where App Installer keeps it ($exe): refused"
    }
    $s = Get-AuthenticodeSignature -LiteralPath $exe
    if ($s.Status -ne 'Valid' -or -not $s.SignerCertificate -or -not (Test-MicrosoftName $s.SignerCertificate.Subject) -or
        -not (Test-MicrosoftName $s.SignerCertificate.Issuer)) { throw "winget.exe is not signed by Microsoft ($($s.Status)): refused" }
    $script:WingetExe = $exe
    return $exe
}

$WingetPackages = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'WinGet\Packages'

function Get-WingetPackageDir([string]$target, [string]$root = $WingetPackages) {
    # Pure: the winget package folder (root\<package>) holding this file, or $null if it isn't under the root.
    $r = $root.TrimEnd('\') + '\'
    if (-not $target.StartsWith($r, [StringComparison]::OrdinalIgnoreCase)) { return $null }
    $package = $target.Substring($r.Length).Split('\')[0]
    if (-not $package -or $package -eq '..' -or $package -eq '.') { return $null }
    return $r + $package
}

$TrustedSids = @('S-1-5-32-544', 'S-1-5-18', 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464')  # Administrators, SYSTEM, TrustedInstaller
$CreatorOwner = 'S-1-3-0'
$WriteRights = [Security.AccessControl.FileSystemRights]'WriteData, AppendData, WriteExtendedAttributes, WriteAttributes, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'

function Get-AclProblem([string]$ownerSid, $aces) {
    # Pure: why this folder is NOT safe to inherit from, or $null. Owner Administrators, SYSTEM or TrustedInstaller;
    # write (any of $WriteRights) allowed to nobody else. CREATOR OWNER as an inherit-only entry is what Program Files
    # itself has: it grants nothing on the folder, only the creator of something inside (here, an administrator).
    # $aces: @{ sid; rights (int); allow (bool); inheritOnly (bool) }.
    if ($TrustedSids -notcontains $ownerSid) { return "owned by $ownerSid" }
    foreach ($a in @($aces)) {
        if (-not $a.allow -or ($a.rights -band [int]$WriteRights) -eq 0) { continue }
        if ($TrustedSids -contains $a.sid) { continue }
        if ($a.sid -eq $CreatorOwner -and $a.inheritOnly) { continue }
        return "$($a.sid) may write to it"
    }
    return $null
}

$EngineUpdateTask = 'StrugglebusEngineUpdate'

function Get-EngineUpdateAction([string]$script) {
    # Pure: the task's one fixed action. Windows' own PowerShell by full path, the admin-only copy of the script, and
    # nothing else: no argument from anywhere (u64-security, #humans 29444 condition 6).
    $ps = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\WindowsPowerShell\v1.0\powershell.exe'
    return @{ execute = $ps; arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script`"" }
}

function Install-EngineUpdateTask([string]$stage) {
    # The machine updates the machine-wide agent programs, as SYSTEM, in the hosts' window (#humans 29443/29444): the
    # host's standard account can't, and mustn't be able to change its own tools. The script comes from the VERIFIED
    # stage (covered by installer_sha256) into ProgramData\strugglebus\engine-update, which inherits Protect-SbRoot's
    # ACL (administrators and SYSTEM write, users read), so the account can read the result but change nothing. One
    # task per PC, whichever host installed it last.
    $dir = Join-Path $SbRoot 'engine-update'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    if (Test-UserWritable $dir) { throw "$dir can be written by users: refused" }
    $script = Join-Path $dir 'Update-Engines.ps1'
    Copy-Item -LiteralPath (Join-Path $stage 'setup\Update-Engines.ps1') -Destination $script -Force
    # u64-security's isolation check too, from the same verified stage: -Offboard runs it once more for the account it
    # removes, and must never run it from the host's own folder (B-30, 35665.2).
    Copy-Item -LiteralPath (Join-Path $stage 'setup\Get-WorkerIsolationHits.ps1') -Destination (Join-Path $dir 'Get-WorkerIsolationHits.ps1') -Force
    $a = Get-EngineUpdateAction $script
    $action = New-ScheduledTaskAction -Execute $a.execute -Argument $a.arguments
    # The window (every 15 min, 04:00-06:00), and every 5 minutes all day: recovery (only on an interrupted marker), the
    # about-hourly check of each host's code, and a host's request to update (B-104 part 2, P3; u64-security 34242.4).
    # No one else may start it: its security descriptor is SET, administrators and SYSTEM only, never left to
    # Windows' default (u64-security, #humans 29459, 29540).
    $trigger = New-ScheduledTaskTrigger -Daily -At '04:00'
    $trigger.Repetition = (New-ScheduledTaskTrigger -Once -At '04:00' -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Hours 2)).Repetition
    $poll = New-ScheduledTaskTrigger -Daily -At '00:02'
    $poll.Repetition = (New-ScheduledTaskTrigger -Once -At '00:02' -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Hours 24)).Repetition
    $trigger = @($trigger, $poll)
    $principal = New-ScheduledTaskPrincipal -UserId 'S-1-5-18' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew -StartWhenAvailable
    Register-ScheduledTask -TaskName $EngineUpdateTask -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Description 'StruggleBus: updates the machine-wide agent programs (Copilot CLI, Claude Code) for dedicated worker hosts' `
        -Force | Out-Null
    Set-EngineTaskOwnersOnly
    Say "the agent programs are updated by the machine: task $EngineUpdateTask (SYSTEM, 04:00-06:00, when no host is busy)"
}

$EngineTaskSddl = 'O:BAG:SYD:P(A;;FA;;;BA)(A;;FA;;;SY)'   # administrators and SYSTEM, full; nobody else anything

function Get-TaskSddlProblem([string]$sddl) {
    # Pure: why a task's security descriptor lets anyone but administrators and SYSTEM in, or $null. Any allow entry
    # for another principal is a problem, whatever its rights: run, read or write.
    # D: then its flags (P, AI...), then the entries; a SID's own "S-1-..." never ends it (only "S:", the SACL, would).
    if ($sddl -notmatch 'D:[A-Z]*((?:\([^)]*\))*)') { return 'no-dacl' }
    foreach ($ace in [regex]::Matches($Matches[1], '\(([^)]*)\)')) {
        $f = $ace.Groups[1].Value -split ';'
        if ($f.Count -lt 6 -or $f[0] -ne 'A') { continue }
        if (@('BA', 'SY', 'S-1-5-32-544', 'S-1-5-18') -notcontains $f[5]) { return "$($f[5]) has $($f[2])" }
    }
    return $null
}

function Set-EngineTaskOwnersOnly {
    # Through the Task Scheduler service: the security descriptor set outright, then read back and checked, so the host
    # account (or anyone not an administrator) can't start, read or change the task.
    $svc = New-Object -ComObject 'Schedule.Service'
    $svc.Connect()
    $task = $svc.GetFolder('\').GetTask($EngineUpdateTask)
    $task.SetSecurityDescriptor($EngineTaskSddl, 0)
    $problem = Get-TaskSddlProblem ($svc.GetFolder('\').GetTask($EngineUpdateTask).GetSecurityDescriptor(4))
    if ($problem) { throw "the $EngineUpdateTask task is open to others ($problem): refused" }
}

function Remove-WorkFolder([string]$work, [string]$root = ([Environment]::GetFolderPath('CommonApplicationData'))) {
    # Only ever this run's own folder: a bootstrap-<32 hex> folder directly under ProgramData\strugglebus. A git
    # mirror's files are read-only, hence -Force. A failure is said, never thrown: the folder is admin-only.
    $parent = Join-Path $root 'strugglebus'
    $leaf = Split-Path -Leaf $work
    if ((Split-Path -Parent $work) -ne $parent -or $leaf -notmatch '^bootstrap-[0-9a-f]{32}$') { return }
    if (-not (Test-Path -LiteralPath $work)) { return }
    try {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction Stop
        Say "removed the work folder $work"
    } catch {
        Say "could not remove the work folder $work ($($_.Exception.Message)): it is admin-only; delete it by hand"
    }
}

function Assert-WingetRootSafe([string]$root = $WingetPackages) {
    # u64-security (#humans 29070): a reset package folder inherits from the root, which winget created; so the root
    # must be right first, or the reset would hand its flaw down. Refused, not fixed: an administrator looks at it.
    # PowerShell 7 (.NET Core) has no DirectoryInfo.GetAccessControl (the DevBox, 28 Nov); and not Get-Acl, whose
    # module Windows PowerShell 5.1 can't load when started from a PowerShell 7 window. As at Get-AclProblem's caller.
    $info, $sections = (Get-Item -LiteralPath $root), [Security.AccessControl.AccessControlSections]'Owner, Access'
    $acl = if ($PSVersionTable.PSVersion.Major -ge 6) { [IO.FileSystemAclExtensions]::GetAccessControl($info, $sections) } else { $info.GetAccessControl($sections) }
    $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
    $aces = foreach ($r in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        @{ sid = $r.IdentityReference.Value; rights = [int]$r.FileSystemRights
           allow = ($r.AccessControlType -eq 'Allow'); inheritOnly = [bool]($r.PropagationFlags -band 'InheritOnly') }
    }
    $problem = Get-AclProblem $owner $aces
    if ($problem) { throw "$root is not safe to inherit from ($problem): fix its permissions, then run this again" }
}

function Repair-WingetPackageAcl([string]$path) {
    # winget unpacks a portable package in the installing user's TEMP and moves it, so its files keep that folder's
    # ACL: the installer has full control and other users (the host's account) get "Access is denied" (seen on the
    # test VM, copilot.exe and claude.exe). Reset to what Program Files gives: Users read and run, nobody else writes.
    $item = Get-Item -LiteralPath $path -ErrorAction SilentlyContinue
    if (-not $item) { return }
    $target = if ($item.LinkType -eq 'SymbolicLink') { @($item.Target)[0] } else { $item.FullName }
    $dir = Get-WingetPackageDir $target
    if (-not $dir -or -not (Test-Path -LiteralPath $dir)) { return }
    Assert-WingetRootSafe
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    & $icacls $dir /reset /T /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not reset the permissions of $dir" }
    Say "permissions of $dir reset to Program Files' (users read and run, administrators write)"
}

function Install-Prereqs($engines, [string]$work) {
    # Step 2: each missing tool from winget, machine-wide (PowerShell 7 from its pinned zip). Returns name -> path;
    # throws if one is still missing.
    $found = [ordered]@{}
    foreach ($name in (Get-NeededPrereqs $engines)) {
        $path = Find-Prereq $name
        if ($name -eq 'pwsh') { $path = Install-Pwsh $work }
        if (-not $path) {
            $id = $Prereqs[$name].id
            Say "installing $id (winget, machine-wide)"
            # --force: only reached when no machine-wide copy exists. A per-user copy (the DevBox's devhost01 had
            # Copilot for its agents) makes winget say "already installed" and put nothing in WinGet\Links. --force
            # installs the machine copy anyway and leaves the per-user one alone (checked on the DevBox, 28 Nov).
            $wingetArgs = @('install', '--id', $id, '--exact', '--scope', 'machine', '--force', '--silent',
                            '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
            if ($Prereqs[$name].ContainsKey('skipDeps') -and $Prereqs[$name].skipDeps) { $wingetArgs += '--skip-dependencies' }
            & (Get-Winget) @wingetArgs | Out-Host
            $path = Find-Prereq $name
            if (-not $path) { throw "$id did not install where expected ($($Prereqs[$name].paths -join ', '))" }
        }
        Repair-WingetPackageAcl $path
        Say "$name`: $path"
        $found[$name] = $path
    }
    return $found
}

# --- -EngineUpdater: the machine's updater and its tools key, on a PC with a host already (B-106) ------------------
# The DevBox and the Surface were installed before the SYSTEM engine updater existed (33180), and every pinned
# allowed_signers predates strugglebus-tools. This mode does those two things and nothing else (sbworkerhost-project
# 33596; u64-security 33595.1). The updater's script comes from the verified, signed release, as at install, never
# from a host's own folder; no account, enrolment, sign-in or host file is touched.

$ToolsNamespace = 'strugglebus-tools'
# B-121 phase 3a: the namespace a site's signers document is signed in. SYSTEM's updater applies such a document only
# with a key pinned for it, so until this rerun gives the site's keys this namespace, a PC applies none (design section
# 3: one admin rerun per PC, after which a PC's trust never changes without a signers document).
$SignersNamespace = 'strugglebus-signers'
# namespaces= first, then any further options as written (B-121 phase 3: SYSTEM writes a new key with
# ,valid-after="<applied + 24h>", and OpenSSH refuses that key until then): kept byte for byte.
$SignerLineRe = '^(\S+) namespaces="([a-z0-9,-]+)"((?:,[a-z-]+="[^"]*")*) (\S+ \S+.*)$'

function Add-ToolsNamespace([string]$text) {
    # Pure: the pinned allowed_signers with strugglebus-tools and strugglebus-signers added to every key that may sign
    # the fleet (the site's keys: the App signs the tool list and the signers document with them), and nothing else
    # changed: no key added or removed, the release keys and every other line as they were, the line endings kept.
    # @{ text; added (each changed line, as it now reads) }.
    $nl = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
    $added = New-Object System.Collections.Generic.List[string]
    $out = foreach ($line in ($text -split "`r?`n")) {
        $m = [regex]::Match($line, $SignerLineRe)
        if ($m.Success) {
            $ns = @($m.Groups[2].Value -split ',')
            $missing = @($ToolsNamespace, $SignersNamespace | Where-Object { $ns -cnotcontains $_ })
            if ($ns -ccontains 'strugglebus-fleet' -and $missing.Count) {
                $line = '{0} namespaces="{1}"{2} {3}' -f $m.Groups[1].Value, (@($ns + $missing) -join ','),
                    $m.Groups[3].Value, $m.Groups[4].Value
                $added.Add($line)
            }
        }
        $line
    }
    return @{ text = (@($out) -join $nl); added = @($added) }
}

function Test-OwnerHostHome([string]$path) {
    # Pure but for one file check: an owner-account host's home is a full local path (no . or .. part) to a folder
    # holding that host's config.toml. The updater only reads its tool list and busy state there; nothing is run.
    if ($path -notmatch '^[A-Za-z]:\\[^"*?<>|]+$' -or $path -match '\\\.\.?(\\|$)') { return $false }
    return (Test-Path -LiteralPath (Join-Path $path 'config.toml') -PathType Leaf)
}

function Get-UpdaterSettingsText([string]$current, [string]$hostHome) {
    # Pure: the admin-only engine-update\settings.json with $hostHome in host_homes, every other field as the
    # administrator left it. tools_dry_run is never set here, so the machine stays on dry runs until an administrator
    # has read one (33207.10).
    $s = [ordered]@{}
    if ($current.Trim()) {
        foreach ($p in ($current | ConvertFrom-Json).PSObject.Properties) { $s[$p.Name] = $p.Value }
    }
    $homes = @(@($s['host_homes']) | Where-Object { $_ })
    if ($homes -notcontains $hostHome) { $homes += $hostHome }
    $s['host_homes'] = $homes
    return ($s | ConvertTo-Json -Depth 4)
}

function Write-PinnedSignersText([string]$text) {
    # As Write-PinnedFiles: the previous file kept beside it, both owned by Administrators with the folder's ACL.
    $bytes = [Text.Encoding]::ASCII.GetBytes($text)
    $kept = Save-IfDifferent $PinnedSigners $bytes ((Get-Date).ToString('yyyyMMdd-HHmmss'))
    [IO.File]::WriteAllBytes($PinnedSigners, $bytes)
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    foreach ($f in @($PinnedSigners) + @($kept | Where-Object { $_ })) {
        & $icacls $f /reset /Q | Out-Null
        & $icacls $f /setowner '*S-1-5-32-544' /Q | Out-Null
    }
}

function Test-SameBytes([string]$file, [byte[]]$want) {
    # Is the file on disk exactly these bytes?
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return $false }
    return [Linq.Enumerable]::SequenceEqual([byte[]][IO.File]::ReadAllBytes($file), $want)
}

# --- -AdminOwnedHome: B-104 part 2, P3b (host-code-integrity.md 4.2) ------------------------------------------------
# A dedicated host's home becomes admin-owned: the account may read and run it, nothing else, so it can't rename app\
# or config.toml away and put its own in place. It keeps full control of its own working folders only, made here
# first, because it can't create them afterwards. Only after the host runs a release that ASKS the machine's SYSTEM
# task to apply (P3b), with that task installed (P3a): from then on SYSTEM applies its releases.
$AccountFolders = @('state', 'logs', 'creds', 'ghcp-backup', 'release-mirrors', 'vaults', 'vault.git', 'fleet.git', 'salvage', 'leaf')
# Removed by the flip, not kept or reset: B-110's old shared vault exports (u64-security 34275.2).
$RemovedFolders = @('vault-export')
$AccountStopSeconds = 120

function Remove-TreeNoFollow([string]$path) {
    # Delete a folder tree without ever entering a junction or symbolic link (u64-security 34256.1): Windows
    # PowerShell 5.1's Remove-Item -Recurse can descend into a junction's target. A reparse point is removed AS a link,
    # its target untouched; anything else depth-first, read-only attributes cleared.
    $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    if (-not $item) { return }
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        if ($item.PSIsContainer) { [IO.Directory]::Delete($item.FullName, $false) } else { [IO.File]::Delete($item.FullName) }
        return
    }
    if ($item.PSIsContainer) {
        foreach ($child in @(Get-ChildItem -LiteralPath $item.FullName -Force)) { Remove-TreeNoFollow $child.FullName }
        $item.Attributes = [IO.FileAttributes]::Directory
        [IO.Directory]::Delete($item.FullName, $false)
    } else {
        $item.Attributes = [IO.FileAttributes]::Normal
        [IO.File]::Delete($item.FullName)
    }
}

function Get-HostTask([string]$homeDir) {
    # The host's scheduled task, exactly (u64-security 34256.2), or $null: in the root folder, named as the bootstrap
    # names it (StrugglebusWorkerHost, or StrugglebusWorkerHost-<account>), run as that home's account, with ONE action
    # starting the admin-only Program Files python.exe with --home "<this home>". Anything else, or two that fit, is
    # refused: the account could register a task of its own that merely mentions the home.
    $account = Split-Path $homeDir -Leaf
    $pythons = @('Python313', 'Python312') | ForEach-Object { Join-Path ([Environment]::GetFolderPath('ProgramFiles')) "$_\python.exe" }
    $quoted = '--home "' + $homeDir + '"'
    $found = @(Get-ScheduledTask -TaskPath '\' -ErrorAction SilentlyContinue | Where-Object {
        ($_.TaskName -ceq 'StrugglebusWorkerHost' -or $_.TaskName -ceq "StrugglebusWorkerHost-$account") -and
        ((("$($_.Principal.UserId)") -split '\\')[-1] -ieq $account) -and
        @($_.Actions).Count -eq 1 -and ($pythons -contains "$(@($_.Actions)[0].Execute)".Trim('"')) -and
        "$(@($_.Actions)[0].Arguments)".IndexOf($quoted, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    if ($found.Count -ne 1) { return $null }
    return $found[0]
}

function Test-AccountRunning([string]$sid) {
    # Is any process, of any image, running as this account?
    foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
        $o = Invoke-CimMethod -InputObject $p -MethodName GetOwnerSid -ErrorAction SilentlyContinue
        if ($o -and $o.Sid -eq $sid) { return $true }
    }
    return $false
}


function Test-NoReparseUnder([string]$dir) {
    # Is there no reparse point anywhere under $dir? It walks the tree itself and never enters one (the same function
    # as setup\Update-Engines.ps1's; a test keeps them identical).
    foreach ($e in @(Get-ChildItem -LiteralPath $dir -Force -ErrorAction Stop)) {
        if ($e.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
        if ($e.PSIsContainer -and -not (Test-NoReparseUnder $e.FullName)) { return $false }
    }
    return $true
}

function Get-HomeFlipPlan([string]$hostHome) {
    # Pure but for reading the folder: @{ make; reset; problem }. make: the account's working folders (each kept or
    # made, never recursed into); reset: everything else at the home's root, which is reset to inherit the home's ACL
    # and handed to Administrators recursively. Refused if the home, or anything to be reset, holds a reparse point:
    # icacls /T would follow it.
    $item = Get-Item -LiteralPath $hostHome -Force -ErrorAction SilentlyContinue
    if (-not $item -or -not $item.PSIsContainer) { return @{ problem = 'no-home' } }
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return @{ problem = 'reparse-point' } }
    $reset = New-Object System.Collections.Generic.List[string]
    $remove = New-Object System.Collections.Generic.List[string]
    foreach ($e in @(Get-ChildItem -LiteralPath $hostHome -Force)) {
        if ($RemovedFolders -contains $e.Name) { $remove.Add($e.Name); continue }   # deleted without following links
        if ($AccountFolders -contains $e.Name) {
            if (($e.Attributes -band [IO.FileAttributes]::ReparsePoint) -or -not $e.PSIsContainer) { return @{ problem = "not-a-folder: $($e.Name)" } }
            continue
        }
        if ($e.Attributes -band [IO.FileAttributes]::ReparsePoint) { return @{ problem = "reparse-point: $($e.Name)" } }
        if ($e.PSIsContainer -and -not (Test-NoReparseUnder $e.FullName)) { return @{ problem = "reparse-point under $($e.Name)" } }
        $reset.Add($e.Name)
    }
    return @{ make = @($AccountFolders); reset = @($reset); remove = @($remove); problem = $null }
}

function Get-HomeAclProblem([string]$path) {
    # The home or an admin-owned part of it, read back: owned by Administrators, SYSTEM or TrustedInstaller, and no
    # write for anyone else (Get-AclProblem, the winget root's own rule).
    $acl = Get-DaclSecurity $path
    $aces = foreach ($r in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        @{ sid = $r.IdentityReference.Value; rights = [int]$r.FileSystemRights; allow = ($r.AccessControlType -eq 'Allow')
           inheritOnly = [bool]($r.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) }
    }
    return Get-AclProblem $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value @($aces)
}

$FullMask = 0x1f01ff   # FullControl: every right a working folder's account and Administrators and SYSTEM hold

function Get-FlipGrants([string]$path, [string]$sid, [string]$accountRights) {
    # The grants for one entry. A folder's carry (OI)(CI); a FILE's must not: icacls drops (OI)(CI) grants on a file
    # and still exits 0, leaving an empty DACL (the VM, 4 Dec 2026: the host couldn't read its config.toml, 34353).
    $i = if ((Get-Item -LiteralPath $path -Force).PSIsContainer) { '(OI)(CI)' } else { '' }
    return @("*S-1-5-32-544:${i}F", "*S-1-5-18:${i}F", "*${sid}:${i}$accountRights")
}

function Test-SidRight([string]$path, [string]$sid, [int]$mask) {
    # Does $sid hold every right in $mask on $path itself, read back from its ACL (icacls' exit code isn't enough)?
    # A deny touching $mask, for anyone, counts against it.
    $held = 0
    foreach ($r in (Get-DaclSecurity $path).GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($r.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) { continue }
        $rights = [int]$r.FileSystemRights
        if ($r.AccessControlType -ne 'Allow') { if ($rights -band $mask) { return $false }; continue }
        if ($r.IdentityReference.Value -eq $sid) { $held = $held -bor $rights }
    }
    return (($held -band $mask) -eq $mask)
}

function Test-AccountOnly([string]$path) {
    # Is $path one that Administrators can't even read (the host's owner_only folders: creds)? Such an entry doesn't
    # follow the home's ACL, and the flip leaves it exactly as it is (u64-security 34355.2).
    try { $null = Get-DaclSecurity $path; return $false }
    catch {
        if ($_.Exception -is [UnauthorizedAccessException] -or $_.Exception.InnerException -is [UnauthorizedAccessException]) { return $true }
        throw
    }
}

function Get-DaclInfo([string]$path) {
    $item = Get-Item -LiteralPath $path -Force
    if ($item.PSIsContainer) { return New-Object IO.DirectoryInfo $item.FullName }
    return New-Object IO.FileInfo $item.FullName
}

function Get-DaclSecurity([string]$path) {
    # The owner and DACL of $path (.NET directly, not Get-Acl: the same in Windows PowerShell 5.1 and PowerShell 7).
    $info = Get-DaclInfo $path
    $sections = [Security.AccessControl.AccessControlSections]'Access, Owner'
    if ($PSVersionTable.PSVersion.Major -ge 6) { return [IO.FileSystemAclExtensions]::GetAccessControl($info, $sections) }
    return $info.GetAccessControl($sections)
}

function Get-DaclSddl([string]$path) {
    # The DACL alone, as SDDL.
    return (Get-DaclSecurity $path).GetSecurityDescriptorSddlForm('Access')
}

function Set-DaclSddl([string]$path, [string]$sddl) {
    # Writes the DACL only: an SDDL set with 'Access' marks only the DACL as changed, so neither the owner nor the
    # audit ACL is written (that would need SeSecurityPrivilege). Needs only WRITE_DAC, not icacls /restore's
    # SeRestorePrivilege, so the same code runs as an administrator on a host and as a non-admin in the tests.
    $info = Get-DaclInfo $path
    $sec = if ($info -is [IO.DirectoryInfo]) { New-Object Security.AccessControl.DirectorySecurity } else { New-Object Security.AccessControl.FileSecurity }
    $sec.SetSecurityDescriptorSddlForm($sddl, 'Access')
    if ($PSVersionTable.PSVersion.Major -ge 6) { [IO.FileSystemAclExtensions]::SetAccessControl($info, $sec) } else { $info.SetAccessControl($sec) }
}

function Save-FlipAcls([string]$hostHome, [string]$saveDir, $plan) {
    # Before anything changes: the DACL of the home and of every entry at its root, without recursing, kept in memory
    # and written to $saveDir, the SYSTEM updater's admin-only folder, never anywhere the account writes (a restore
    # from such a file would hand it the ACL; u64-security 34355.3). Entries to be removed, and account-only ones
    # (creds), are left out: the flip never changes the latter.
    $dacls = [ordered]@{}
    $dacls[$hostHome] = Get-DaclSddl $hostHome
    foreach ($e in @(Get-ChildItem -LiteralPath $hostHome -Force)) {
        if (@($plan.remove) -contains $e.Name -or (Test-AccountOnly $e.FullName)) { continue }
        $dacls[$e.FullName] = Get-DaclSddl $e.FullName
    }
    $file = Join-Path $saveDir ('acl-before-flip-' + (Split-Path -Leaf $hostHome) + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.json')
    [IO.File]::WriteAllText($file, ($dacls | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding($false)))
    return @{ file = $file; dacls = $dacls }
}

function Restore-FlipAcls($saved) {
    # A failed flip undone: the home's DACL first, then each saved entry's, as they were. A reset entry's contents
    # inherit from it again, so its top decides. Owners stay with Administrators, which takes nothing from the account.
    $failed = @()
    foreach ($p in @($saved.dacls.Keys)) {
        try { Set-DaclSddl $p $saved.dacls[$p] } catch { $failed += $p }
    }
    if ($failed.Count) { Say "COULD NOT restore the ACL of $($failed -join ', '): restore it by hand from $($saved.file)" }
    else { Say "the flip failed, and every ACL it changed is restored as it was ($($saved.file))" }
}

function Lock-FlipItem([string]$path, [string]$sid) {
    # One entry at the home's root taken out of the account's hands WITHOUT recursing (34275.1): inheritance cut,
    # Administrators and SYSTEM full, the account read and execute; read back.
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    & $icacls $path /inheritance:r /grant:r @(Get-FlipGrants $path $sid 'RX') /Q | Out-Null
    if ($LASTEXITCODE -ne 0 -or -not (Test-SidRight $path $sid 1)) { throw "could not take $path out of the account's hands" }
}

function Set-AccountFolder([string]$path, [string]$sid) {
    # One of the account's working folders (u64-security 34355.2): made if missing (then owned by Administrators, full
    # control for the account); left exactly as it is if it's the account's alone (creds: Administrators can't even
    # read it) or already cut from the home's ACL; otherwise its inherited ACEs are copied onto it (/inheritance:d,
    # not recursing), so the home's change to read-only can't take the account's rights away (vaults inherits them on the VM).
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    if (-not (Test-Path -LiteralPath $path)) {
        New-Item -ItemType Directory -Path $path | Out-Null
        & $icacls $path /inheritance:r /grant:r @(Get-FlipGrants $path $sid 'F') /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "could not make $path for the account" }
        return
    }
    if (Test-AccountOnly $path) { return }
    if ((Get-DaclSecurity $path).AreAccessRulesProtected) { return }
    & $icacls $path /inheritance:d /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not keep the account's rights on $path" }
}

function Reset-FlipItem([string]$path) {
    # Ownership to Administrators all the way down first (an owner may always rewrite its own ACL), then reset to
    # inherit the home's ACL.
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    & $icacls $path /setowner '*S-1-5-32-544' /T /C /Q | Out-Null
    & $icacls $path /reset /T /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not reset $path to the home's ACL" }
}

function Get-FlipAccessProblem([string]$hostHome, [string]$sid, $plan, $saved) {
    # The flip read back as access (u64-security 34355.1): the account reads the home and every reset entry and writes
    # none of them (Get-HomeAclProblem: Administrators own each, nobody else writes). A working folder the flip LEFT AS
    # IT WAS (cut from the home's ACL before the flip) must still have exactly its saved DACL: creds is the account's
    # alone, and an elevated administrator may still read it (backup semantics), so "Administrators can't read it"
    # can't be what tells it apart (the VM's preview, 34464). Every other working folder, made or with its inherited
    # rights copied on, gives the account, Administrators and SYSTEM full control. One Administrators can't read at
    # all is skipped: the flip never touches it.
    $why = @()
    foreach ($p in @($hostHome) + @($plan.reset | ForEach-Object { Join-Path $hostHome $_ })) {
        if (-not (Test-SidRight $p $sid 1)) { $why += "the account can't read $p" }
        $problem = Get-HomeAclProblem $p
        if ($problem) { $why += "$p is not admin-owned ($problem)" }
        foreach ($s in 'S-1-5-32-544', 'S-1-5-18') { if (-not (Test-SidRight $p $s $FullMask)) { $why += "$s lost full control of $p" } }
    }
    foreach ($d in $plan.make) {
        $p = Join-Path $hostHome $d
        if (Test-AccountOnly $p) { continue }
        $before = if ($saved -and $saved.dacls.Contains($p)) { $saved.dacls[$p] } else { $null }
        if ($before -and $before.StartsWith('D:P')) {
            if ((Get-DaclSddl $p) -cne $before) { $why += "$p was to be left as it was, and its ACL changed" }
            continue
        }
        foreach ($s in $sid, 'S-1-5-32-544', 'S-1-5-18') { if (-not (Test-SidRight $p $s $FullMask)) { $why += "$s lacks full control of $p" } }
    }
    return $why
}

function Set-HomeAdminOwned([string]$hostHome, [string]$sid, [string]$saveDir) {
    # The flip, with the account's code stopped (Invoke-HomeFlip). Every DACL it may change is saved first; any failure
    # after that puts them all back and rethrows (34352). Every top-level entry to be reset is taken out of the
    # account's hands WITHOUT recursing, so nothing new can appear under it; only then is the plan made again, walking
    # every tree for reparse points, and only then does icacls recurse (u64-security 34275.1). The result is read
    # back as access, not as exit codes.
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    $first = Get-HomeFlipPlan $hostHome
    if ($first.problem) { throw "$hostHome can't be made admin-owned ($($first.problem)): nothing changed" }
    $saved = Save-FlipAcls $hostHome $saveDir $first
    try {
        foreach ($name in $first.reset) {
            $p = Join-Path $hostHome $name
            if ((Get-Item -LiteralPath $p -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "$p became a reparse point: stopped" }
            & $icacls $p /setowner '*S-1-5-32-544' /Q | Out-Null
            Lock-FlipItem $p $sid
        }
        $plan = Get-HomeFlipPlan $hostHome
        if ($plan.problem) { throw "$hostHome can't be made admin-owned ($($plan.problem)): stopped after locking its top folders" }
        foreach ($name in $plan.remove) { Remove-TreeNoFollow (Join-Path $hostHome $name) }
        foreach ($d in $plan.make) { Set-AccountFolder (Join-Path $hostHome $d) $sid }
        & $icacls $hostHome /setowner '*S-1-5-32-544' /Q | Out-Null
        & $icacls $hostHome /inheritance:r /grant:r @(Get-FlipGrants $hostHome $sid 'RX') /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "could not make $hostHome admin-owned" }
        foreach ($name in $plan.reset) { Reset-FlipItem (Join-Path $hostHome $name) }
        $why = @(Get-FlipAccessProblem $hostHome $sid $plan $saved)
        if ($why.Count) { throw "$hostHome didn't read back as flipped: $($why -join '; ')" }
        foreach ($up in @((Split-Path -Parent $hostHome), $SbRoot)) {
            $problem = Get-HomeAclProblem $up
            if ($problem) { throw "$up is not admin-only ($problem): the account could rename the home" }
        }
    } catch {
        Restore-FlipAcls $saved
        throw
    }
}

function Invoke-HomeFlip([string]$hostHome, [string]$sid) {
    # One home's flip with the account's code stopped (u64-security 34275.1): its task stopped, then a bounded wait until
    # no process at all runs as the account (else refused), the flip, and the task started again whatever happens.
    # The DACLs it saves go to the SYSTEM updater's own folder, refused unless only administrators can write there.
    $saveDir = Join-Path $SbRoot 'engine-update'
    if (Test-UserWritable $saveDir) { throw "${saveDir}: not admin-only, so the flip's saved ACLs can't go there: nothing changed" }
    $task = Get-HostTask $hostHome
    if (-not $task) { throw "${hostHome}: its scheduled task isn't the bootstrap's (name, account, Program Files python, --home): nothing changed" }
    Stop-ScheduledTask -InputObject $task
    try {
        $end = (Get-Date).AddSeconds($AccountStopSeconds)
        while (Test-AccountRunning $sid) {
            if ((Get-Date) -gt $end) { throw "${hostHome}: something still runs as its account: nothing changed" }
            Start-Sleep -Seconds 3
        }
        Set-HomeAdminOwned $hostHome $sid $saveDir
    } finally {
        Start-ScheduledTask -InputObject $task
    }
}

function Get-AccountSid([string]$account) {
    # The local account a dedicated home is named for (the bootstrap names the home after its account).
    return (New-Object Security.Principal.NTAccount([Environment]::MachineName, $account)).Translate([Security.Principal.SecurityIdentifier]).Value
}

# --- B-127: one workers folder per host account (u64-security 35690/35695, sbworkerhost-project 35694) ---------------
# Before B-127 each dedicated host's clones sat directly in the shared root, C:\sb-workers, which granted the account
# full control, inherited by everything in it: with two dedicated hosts on one PC, each could change the other's
# clones. Now each has <root>\<account> (owner Administrators, cut from inheritance, the account, SYSTEM and
# Administrators full), and the root is Administrators and SYSTEM only. -EngineUpdater -PerAccountWorkers moves a host
# from before: its top-level entries renamed into its folder (never copied), config.toml and its record pointed there,
# its grant taken off the root.

function Get-WorkersMovePlan([string]$hostHome) {
    # Read-only: moving one dedicated host into its own workers folder. @{ problem; skip; account; sid; root; target;
    # moves (names); refused (why, per entry); config }. A problem stops the whole run, before anything changes.
    $account = Split-Path -Leaf $hostHome
    $p = @{ problem = ''; skip = ''; account = $account; sid = ''; root = ''; target = ''; moves = @(); refused = @()
            config = (Join-Path $hostHome 'config.toml') }
    $recPath = Get-AccountRecordPath $account
    if (-not (Test-Path -LiteralPath $recPath -PathType Leaf)) { $p.problem = "no account record for $account"; return $p }
    $rec = Get-Content -LiteralPath $recPath -Raw | ConvertFrom-Json
    if (-not (Get-JsonField $rec 'created_by_bootstrap')) { $p.problem = "$account wasn't made by the bootstrap"; return $p }
    $p.sid = "$(Get-JsonField $rec 'sid')"
    $now = try { Get-AccountSid $account } catch { '' }
    if ($now -cne $p.sid) { $p.problem = "${account}: its SID isn't its record's"; return $p }
    $recorded = "$(Get-JsonField $rec 'workers_root')"
    $root = $(if ($recorded) { $recorded } else { $BootstrapWorkersRoot }).TrimEnd('\')
    if ((Split-Path -Leaf $root) -ieq $account) { $p.skip = "already in its own folder ($root)"; return $p }
    $p.root = $root
    $cfg = try { Read-OffboardSmallFile $p.config } catch { $null }
    $m = [regex]::Match("$cfg", "(?m)^workers_root\s*=\s*['""]([^'""]+)['""]")
    if (-not $m.Success -or $m.Groups[1].Value.TrimEnd('\') -ne $root) { $p.problem = "${account}: its config.toml doesn't say workers_root = $root"; return $p }
    $why = Get-WorkersRootProblem $root ''
    if ($why) { $p.problem = "${root}: $why"; return $p }
    if (-not (Test-Path -LiteralPath $root -PathType Container)) { $p.problem = "$root doesn't exist"; return $p }
    $p.target = Join-Path $root $account
    if ($p.target.Contains("'")) { $p.problem = "$($p.target) can't be written in config.toml"; return $p }
    if (Test-Path -LiteralPath $p.target) { $p.problem = "$($p.target) exists already: refused (it's made here, never taken over)"; return $p }
    $volume = [IO.Path]::GetPathRoot($p.target)
    foreach ($e in @(Get-ChildItem -LiteralPath $root -Force)) {
        if ($e.Attributes -band [IO.FileAttributes]::ReparsePoint) { $p.refused += "$($e.Name): a link, left where it is"; continue }
        $owner = try { (Get-DaclSecurity $e.FullName).GetOwner([Security.Principal.SecurityIdentifier]).Value } catch { $null }
        if ($null -eq $owner) { $p.refused += "$($e.Name): its owner can't be read"; continue }
        if ($owner -cne $p.sid) { continue }                       # not this host's
        # a rename never leaves the volume (u64-security 35695.1): Move-NoCopy refuses rather than copy anyway
        if ([IO.Path]::GetPathRoot($e.FullName) -ne $volume) { $p.refused += "$($e.Name): on another volume"; continue }
        $p.moves += $e.Name
    }
    return $p
}

function Move-NoCopy([string]$from, [string]$to) {
    # One rename, never a copy: MoveFileEx with no flags fails across volumes rather than copy and delete, and fails if
    # the destination exists. A link is renamed as a link.
    if ([IO.Path]::GetPathRoot($from) -ne [IO.Path]::GetPathRoot($to)) { throw "$from and $to are on different volumes: refused" }
    Initialize-OffboardNative
    $e = [SbOffboardNative]::MoveNoCopy($from, $to)
    if ($e) { throw "could not move $from to $to (win32 $e)" }
}

function New-AccountWorkersFolder([string]$target, [string]$sid) {
    # The host's own workers folder: owner Administrators, cut from inheritance; the account, SYSTEM and Administrators
    # full control (as install.ps1 makes it). Made empty, so icacls touches it alone.
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    New-Item -ItemType Directory -Path $target | Out-Null
    & $icacls $target /setowner '*S-1-5-32-544' /Q | Out-Null
    & $icacls $target /inheritance:r /grant:r "*${sid}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not set $target's ACL" }
}

function Set-ConfigWorkersRoot([string]$config, [string]$target) {
    # Pure on the file: config.toml's workers_root line, and nothing else, pointed at the host's own folder.
    $text = [IO.File]::ReadAllText($config)
    $new = [regex]::Replace($text, "(?m)^workers_root\s*=\s*['""][^'""]+['""]", "workers_root = '$target'", 1)
    if ($new -ceq $text) { throw "${config}: no workers_root line changed" }
    Write-FileReplacing $config $new
}

function Set-RecordWorkersRoot([string]$account, [string]$target) {
    # The account record (admin-only) says where its workers folder is: -Offboard takes it from there (35631.2).
    $path = Get-AccountRecordPath $account
    $rec = [ordered]@{}
    foreach ($prop in (Get-Content -LiteralPath $path -Raw | ConvertFrom-Json).PSObject.Properties) { $rec[$prop.Name] = $prop.Value }
    $rec['workers_root'] = $target
    Write-FileReplacing $path ((ConvertTo-Json $rec) + "`n")
}

function Get-WorkersRootLeftovers([string]$root) {
    # After a move (u64-security 35695.2): the root should hold only per-account folders. Anything else a host account
    # owns there, any link, and any grant the root still gives beyond Administrators and SYSTEM is reported, never kept
    # silently.
    $hostSids = @{}
    foreach ($f in @(Get-ChildItem -LiteralPath $SbRoot -Filter 'host-account-*.json' -File -ErrorAction SilentlyContinue)) {
        $r = try { Get-Content -LiteralPath $f.FullName -Raw | ConvertFrom-Json } catch { $null }
        if ($r -and (Get-JsonField $r 'sid')) { $hostSids["$($r.sid)"] = "$(Get-JsonField $r 'account')" }
    }
    $out = @()
    foreach ($e in @(Get-ChildItem -LiteralPath $root -Force)) {
        if ($e.Attributes -band [IO.FileAttributes]::ReparsePoint) { $out += "$($e.Name): a link"; continue }
        $owner = try { (Get-DaclSecurity $e.FullName).GetOwner([Security.Principal.SecurityIdentifier]).Value } catch { '?' }
        if ($hostSids.ContainsKey($owner)) {
            if ($e.PSIsContainer -and $e.Name -ieq $hostSids[$owner]) { continue }   # its own per-account folder: as it should be
            $out += "$($e.Name): owned by host account $($hostSids[$owner])"
        }
    }
    foreach ($a in (Get-DaclSecurity $root).GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier])) {
        if (@('S-1-5-32-544', 'S-1-5-18') -notcontains $a.IdentityReference.Value) { $out += "the root grants $($a.IdentityReference.Value)" }
    }
    return $out
}

function Move-HostWorkers([string]$hostHome) {
    # One host's move, with its code stopped (as the flip: its task stopped, a bounded wait until nothing runs as the
    # account, the task started again whatever happens). The plan is made again once it's stopped. A failure before
    # config.toml points at the new folder moves everything back. Returns what's left at the root (reported).
    $first = Get-WorkersMovePlan $hostHome
    if ($first.problem) { throw "$($first.problem): nothing changed" }
    if ($first.skip) { return @() }
    $task = Get-HostTask $hostHome
    if (-not $task) { throw "${hostHome}: its scheduled task isn't the bootstrap's: nothing changed" }
    Stop-ScheduledTask -InputObject $task
    try {
        $end = (Get-Date).AddSeconds($AccountStopSeconds)
        while (Test-AccountRunning $first.sid) {
            if ((Get-Date) -gt $end) { throw "${hostHome}: something still runs as its account: nothing changed" }
            Start-Sleep -Seconds 3
        }
        $p = Get-WorkersMovePlan $hostHome
        if ($p.problem) { throw "$($p.problem): nothing changed" }
        New-AccountWorkersFolder $p.target $p.sid
        $moved = New-Object Collections.Generic.List[string]
        try {
            foreach ($n in $p.moves) { Move-NoCopy (Join-Path $p.root $n) (Join-Path $p.target $n); $moved.Add($n) }
            Set-ConfigWorkersRoot $p.config $p.target
        } catch {
            $moved.Reverse()
            foreach ($n in $moved) {
                try { Move-NoCopy (Join-Path $p.target $n) (Join-Path $p.root $n) } catch { Say "COULD NOT move $n back to $($p.root): move it by hand" }
            }
            try { [IO.Directory]::Delete($p.target, $false) } catch { Say "$($p.target) is left behind" }
            throw
        }
        Set-RecordWorkersRoot $p.account $p.target
        Say "$($p.account): $($moved.Count) entries moved into $($p.target); config.toml and its record point there"
        Say "$($p.account): $(Remove-SidFromWorkersRoot $p.root $p.sid)"
        foreach ($r in $p.refused) { Say "  NOT MOVED: $r" }
        $left = @(Get-WorkersRootLeftovers $p.root)
        foreach ($l in $left) { Say "  STILL AT THE ROOT: $l" }
        return $left
    } finally {
        Start-ScheduledTask -InputObject $task
    }
}

function Invoke-EngineUpdaterMode([string]$hostHome, [bool]$yes, [bool]$adminOwnedHome = $false, [bool]$perAccountWorkers = $false) {
    # Everything is checked and shown before anything changes; the operator compares the fingerprints with the App's.
    if (Test-UserWritable $SbRoot) { throw "$SbRoot can be written by users: refused" }
    if (-not (Test-Path -LiteralPath $PinnedSigners -PathType Leaf)) { throw "this PC has no pinned signers ($PinnedSigners): install a host with the App's data file instead" }
    if ($hostHome -and -not (Test-OwnerHostHome $hostHome)) { throw "-HostHome ${hostHome}: not a host's home (a full path to the folder with its config.toml)" }
    $git = Find-Prereq 'git'
    if (-not $git) { throw 'git is missing (C:\Program Files\Git): this PC has no host installed' }
    $text = [IO.File]::ReadAllText($PinnedSigners)
    if ($text -match '[^\x00-\x7f]') { throw "$PinnedSigners is not plain ASCII: refused, nothing changed" }
    $pin = Add-ToolsNamespace $text
    # -AdminOwnedHome: every dedicated home's plan, checked before anything changes; any problem stops the whole run.
    $flips = @()
    if ($adminOwnedHome) {
        foreach ($d in @(Get-ChildItem -LiteralPath (Join-Path $SbRoot 'host') -Directory -ErrorAction SilentlyContinue)) {
            $plan = Get-HomeFlipPlan $d.FullName
            if ($plan.problem) { throw "$($d.FullName) can't be made admin-owned ($($plan.problem)): nothing changed" }
            $flips += @{ home = $d.FullName; sid = (Get-AccountSid $d.Name); plan = $plan }
        }
        if (-not $flips.Count) { throw '-AdminOwnedHome: no dedicated host home on this PC' }
    }
    # -PerAccountWorkers (B-127): every dedicated host's move, planned before anything changes; any problem stops it all.
    $moves = @()
    if ($perAccountWorkers) {
        foreach ($d in @(Get-ChildItem -LiteralPath (Join-Path $SbRoot 'host') -Directory -ErrorAction SilentlyContinue)) {
            $mp = Get-WorkersMovePlan $d.FullName
            if ($mp.problem) { throw "$($mp.problem): nothing changed" }
            $moves += @{ home = $d.FullName; plan = $mp }
        }
        if (-not $moves.Count) { throw '-PerAccountWorkers: no dedicated host home on this PC' }
    }
    $work = New-AdminOnlyFolder (Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) ('strugglebus\bootstrap-' + [guid]::NewGuid().ToString('n')))
    try {
        $verified = Get-VerifiedRelease $git $work
        # The script the task will run: exactly the signed release's bytes (installer_sha256 covers them, checked just
        # now), here in the stage and, below, once copied (u64-security 33599).
        $signed = [byte[]]$verified.installer['setup/Update-Engines.ps1']
        $staged = Join-Path $verified.stage 'setup\Update-Engines.ps1'
        if (-not $signed -or -not (Test-SameBytes $staged $signed)) { throw "the staged Update-Engines.ps1 is not the signed release's: nothing changed" }
        $installed = Join-Path $SbRoot 'engine-update\Update-Engines.ps1'
        $a = Get-EngineUpdateAction $installed
        $digest = ([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($signed)) -replace '-', '').ToLowerInvariant()
        Say "will register task $EngineUpdateTask as SYSTEM (S-1-5-18), every 5 minutes (and 04:00-06:00 every 15 minutes):"
        Say "  program:   $($a.execute)"
        Say "  arguments: $($a.arguments)"
        Say "  script:    $installed, sha256 $digest (release $($verified.release.version), serial $($verified.release.serial))"
        foreach ($l in $pin.added) { Say "will let this key sign the tool list: $(($l -split ' ')[0]) $(Get-SignerFingerprint $l)" }
        if (-not $pin.added.Count) { Say 'the pinned keys stay as they are (each key that signs the fleet signs tools already)' }
        if ($hostHome) { Say "will serve the owner-account host at $hostHome (its tool list and busy state are read; nothing there runs)" }
        foreach ($f in $flips) {
            Say "will make $($f.home) admin-owned, with its host stopped meanwhile: its account ($($f.sid)) reads it, with full control of $($f.plan.make -join ', ') only (existing ones kept as they are, creds untouched); every ACL it changes saved first and restored if it fails; reset to the home's ACL and owned by Administrators: $($f.plan.reset -join ', '); removed: $(@($f.plan.remove) -join ', ')"
        }
        foreach ($mv in $moves) {
            $mp = $mv.plan
            if ($mp.skip) { Say "$($mp.account): $($mp.skip): nothing to move"; continue }
            Say "will move $($mp.account)'s $($mp.moves.Count) entries from $($mp.root) into its own $($mp.target) (renamed, never copied), with its host stopped meanwhile; then point config.toml and its record there and take its grant off $($mp.root)"
            foreach ($r in $mp.refused) { Say "  will NOT move $r" }
        }
        Say 'compare the fingerprints with the site keys the App shows.'
        if (-not $yes) { Read-Host '[bootstrap] press Enter to continue, or close this window to stop' | Out-Null }
        Install-EngineUpdateTask $verified.stage
        if (-not (Test-SameBytes $installed $signed)) { throw "$installed is not the signed release's script after the copy: check this PC" }
        $isolation = [byte[]]$verified.installer['setup/Get-WorkerIsolationHits.ps1']
        if (-not $isolation -or -not (Test-SameBytes (Join-Path $SbRoot 'engine-update\Get-WorkerIsolationHits.ps1') $isolation)) {
            throw "the isolation check beside the updater is not the signed release's after the copy: check this PC"
        }
        if ($pin.added.Count) {
            Write-PinnedSignersText $pin.text
            Say "pinned $ToolsNamespace and $SignersNamespace for $($pin.added.Count) key(s) in $PinnedSigners"
        }
        if ($hostHome) {
            $file = Join-Path $SbRoot 'engine-update\settings.json'
            $current = if (Test-Path -LiteralPath $file) { [IO.File]::ReadAllText($file) } else { '' }
            [IO.File]::WriteAllText($file, (Get-UpdaterSettingsText $current $hostHome), (New-Object Text.UTF8Encoding($false)))
            Say "the updater serves $hostHome ($file)"
        }
        foreach ($f in $flips) {
            Invoke-HomeFlip $f.home $f.sid
            Say "$($f.home) is admin-owned (read back: the home, $($f.plan.reset -join ', '), and the two folders above it)"
        }
        foreach ($mv in $moves) { if (-not $mv.plan.skip) { [void](Move-HostWorkers $mv.home) } }
        Say 'The tools stay on DRY RUNS until an administrator has read result.json and set "tools_dry_run": false.'
    } finally {
        Remove-WorkFolder $work
    }
}

# --- the host code: fetched, verified, staged (2.2 step 3) -------------------------------------------------------

function New-AdminOnlyFolder([string]$path) {
    # A new folder only Administrators and SYSTEM can write (inheritance cut, a fresh ACL), so nothing running as the
    # operator unelevated can swap a file between the check and the run (u64-security, #humans 28905). Throws if it
    # exists already: a fresh folder every run.
    if (Test-Path -LiteralPath $path) { throw "$path exists already" }
    New-Item -ItemType Directory -Path $path -Force | Out-Null
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    & $icacls $path /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not restrict $path to Administrators and SYSTEM" }
    return $path
}

# Git runs ELEVATED here, but reads the operator's own ~/.gitconfig (and XDG config), which any unelevated program of
# theirs can write: `url.<ext::cmd>.insteadOf` would run a command as administrator at the clone (u64-security, #humans
# 28966). So no system or user config at all, HOME pointed at the admin-only work folder, only https, no credential
# helper, no prompts. $GitTestAllow is for the tests' local clone only and is empty in real use.
$GitSafeConfig = @('-c', 'protocol.allow=never', '-c', 'protocol.https.allow=always', '-c', 'credential.helper=',
                   '-c', 'core.askPass=')
$GitTestAllow = @()

function Invoke-GitBytes([string]$git, [string[]]$arguments, [string]$isolatedHome) {
    # git's stdout as exact bytes (PowerShell's own capture would decode and re-encode it), with a clean environment
    # (above): $isolatedHome is the admin-only work folder, holding an empty config file and an empty hooks folder.
    # Throws on failure.
    if (-not $isolatedHome) { throw 'git needs the admin-only work folder' }
    $emptyConfig = Join-Path $isolatedHome 'empty.gitconfig'
    $noHooks = Join-Path $isolatedHome 'no-hooks'
    if (-not (Test-Path -LiteralPath $emptyConfig)) { [IO.File]::WriteAllText($emptyConfig, '') }
    if (-not (Test-Path -LiteralPath $noHooks)) { New-Item -ItemType Directory -Path $noHooks | Out-Null }
    $psi = New-Object Diagnostics.ProcessStartInfo $git
    $all = @($GitSafeConfig) + @('-c', "core.hooksPath=$noHooks") + @($GitTestAllow) + @($arguments)
    $psi.Arguments = ($all | ForEach-Object { if ($_ -match '[\s"]' -or $_ -eq '') { '"' + $_.Replace('"', '\"') + '"' } else { $_ } }) -join ' '
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    foreach ($kv in @{ GIT_CONFIG_NOSYSTEM = '1'; GIT_CONFIG_GLOBAL = $emptyConfig; GIT_TERMINAL_PROMPT = '0'; GIT_ASKPASS = '';
                        HOME = $isolatedHome; XDG_CONFIG_HOME = $isolatedHome; GCM_INTERACTIVE = 'never' }.GetEnumerator()) {
        $psi.EnvironmentVariables[$kv.Key] = $kv.Value
    }
    foreach ($name in 'GIT_DIR', 'GIT_WORK_TREE', 'GIT_CONFIG', 'GIT_CONFIG_PARAMETERS', 'GIT_CONFIG_COUNT', 'GIT_EXEC_PATH',
                      'GIT_SSH', 'GIT_SSH_COMMAND', 'GIT_PROXY_COMMAND', 'GIT_TEMPLATE_DIR', 'HTTPS_PROXY', 'HTTP_PROXY', 'ALL_PROXY') {
        $psi.EnvironmentVariables.Remove($name)
    }
    $p = [Diagnostics.Process]::Start($psi)
    $err = $p.StandardError.ReadToEndAsync()
    $ms = New-Object IO.MemoryStream
    $p.StandardOutput.BaseStream.CopyTo($ms)
    $p.WaitForExit()
    if ($p.ExitCode -ne 0) { throw "git $($arguments[0]) failed: $($err.Result.Trim())" }
    return , $ms.ToArray()
}

function Get-VerifiedRelease([string]$git, [string]$work, [string]$repo = $ReleaseRepo, [string]$folder = $ReleaseFolder) {
    # Step 3: the newest release on main, checked before ANY of it runs: the signature by a built-in release key with
    # touch and PIN, not older than $MinReleaseSerial, then tree_sha256 and installer_sha256 over the exact bytes.
    # Returns @{ release; stage } with the staged files (the host's and the installer's) under $work\stage.
    $mirror = Join-Path $work 'release.git'
    Invoke-GitBytes $git @('clone', '--quiet', '--bare', '--filter=blob:none', '--single-branch', '--branch', 'main', $repo, $mirror) $work | Out-Null
    $g = { param([string[]]$a) Invoke-GitBytes $git (@('--git-dir', $mirror) + $a) $work }
    $data = & $g @('cat-file', 'blob', "main:$folder/release.toml")
    $sig = [Text.Encoding]::ASCII.GetString((& $g @('cat-file', 'blob', "main:$folder/release.toml.sig")))
    $ok, $why = Test-ReleaseSignature $data $sig $Keygen $work
    if (-not $ok) { throw "the release is not signed by a project release key with touch and PIN ($why): nothing installed" }
    $release = Read-ReleaseText ([Text.Encoding]::UTF8.GetString($data))
    if (-not (Test-ReleaseFloor $release)) {
        if (-not $release.ContainsKey('installer_sha256')) { throw "release serial $($release.serial) has no installer_sha256 (it predates what this bootstrap needs): nothing installed" }
        throw "release serial $($release.serial) is older than this bootstrap allows (at least $MinReleaseSerial): nothing installed"
    }
    $listing = [Text.Encoding]::UTF8.GetString((& $g @('ls-tree', '-r', '-z', '--full-tree', $release.commit, '--', $folder)))
    $hostFiles = @{}; $installerFiles = @{}
    foreach ($entry in ($listing -split "`0")) {
        if (-not $entry) { continue }
        $meta, $full = $entry -split "`t", 2
        if (($meta -split ' ')[1] -ne 'blob' -or -not $full.StartsWith("$folder/")) { continue }
        $rel = $full.Substring($folder.Length + 1)
        if (Test-InstalledPath $rel) { $hostFiles[$rel] = & $g @('cat-file', 'blob', "$($release.commit):$full") }
        elseif (Test-InstallerPath $rel) { $installerFiles[$rel] = & $g @('cat-file', 'blob', "$($release.commit):$full") }
        elseif ($rel.StartsWith('setup/')) {
            # Anything else in setup\ could be loaded by a script run as administrator without being hashed: refused
            # (u64-security, #humans 28905), so a new helper needs installer_sha256 to cover it first.
            throw "setup\ holds $rel, which installer_sha256 does not cover: nothing installed"
        }
    }
    if ((Get-TreeSha256 $hostFiles) -cne $release.tree_sha256) { throw 'the host files do not match the signed tree_sha256: nothing installed' }
    if ((Get-TreeSha256 $installerFiles) -cne $release.installer_sha256) { throw 'install.ps1 or setup\ does not match the signed installer_sha256: nothing installed' }
    $stage = Join-Path $work 'stage'
    foreach ($set in $hostFiles, $installerFiles) {
        foreach ($rel in $set.Keys) {
            $to = Join-Path $stage ($rel -replace '/', '\')
            New-Item -ItemType Directory -Force (Split-Path $to) | Out-Null
            [IO.File]::WriteAllBytes($to, [byte[]]$set[$rel])
        }
    }
    Say "release $($release.version) (serial $($release.serial), $($release.commit.Substring(0, 12))): signature, PIN, tree and installer hashes all good"
    return @{ release = $release; stage = $stage; installer = $installerFiles }
}

# --- the host's own account, the pinned keys, the install (2.2 steps 4 to 6) ---------------------------------------
# u64-security's review of the design, #humans 28966: a standard account with a random password held in memory only;
# recorded so offboarding deletes only an account made here; hidden from the sign-in screen, kept out of the remote
# groups, and (after the engine sign-in, step 7) denied every logon but the scheduled task's.

$SbRoot = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'strugglebus'
$BootstrapWorkersRoot = 'C:\sb-workers'   # the shared root (install.ps1's -WorkersRoot); each host has <root>\<account> (B-127)
function Get-AccountRecordPath([string]$account, [string]$root = $SbRoot) {
    # Pure: one offboarding record PER ACCOUNT. One shared host-account.json was overwritten by a second host's install
    # on the same PC (seen on the test VM, 28 Nov), losing the first host's record.
    return Join-Path $root "host-account-$account.json"
}
$PinnedSigners = Join-Path $SbRoot 'allowed_signers'
$PinnedCa = Join-Path $SbRoot 'bus-ca.crt'

function Protect-SbRoot {
    # C:\ProgramData\strugglebus: ProgramData lets Users create files and folders by default, so inheritance is cut and
    # the folder owned by Administrators: Administrators and SYSTEM full, Users read and execute, nothing else.
    New-Item -ItemType Directory -Force -Path $SbRoot | Out-Null
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    & $icacls $SbRoot /setowner '*S-1-5-32-544' /Q | Out-Null
    & $icacls $SbRoot /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' /Q | Out-Null
    if ($LASTEXITCODE -ne 0 -or (Test-UserWritable $SbRoot)) { throw "could not lock down $SbRoot" }
}

function New-RandomPassword([int]$length = 32) {
    # A SecureString of random characters (upper, lower, digit and symbol, so any password policy accepts it). It never
    # exists as a plain string here; the bytes are cleared after use.
    $sets = 'ABCDEFGHJKLMNPQRSTUVWXYZ', 'abcdefghijkmnopqrstuvwxyz', '23456789', '!#%+-.:=?@^_~'
    $all = -join $sets
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $bytes = New-Object byte[] ($length * 2)
    $rng.GetBytes($bytes)
    $secure = New-Object Security.SecureString
    for ($i = 0; $i -lt $length; $i++) {
        $pool = if ($i -lt $sets.Count) { $sets[$i] } else { $all }   # one of each set first, then any
        $secure.AppendChar($pool[(([int]$bytes[2 * $i] -shl 8) -bor $bytes[2 * $i + 1]) % $pool.Length])
    }
    [Array]::Clear($bytes, 0, $bytes.Length)
    $secure.MakeReadOnly()
    return $secure
}

function Get-FreeAccountName([string]$base = 'sbworker') {
    # Pure on its input: sbworker, else sbworker2, sbworker3 ... (Get-LocalUser decides what exists).
    for ($n = 1; $n -lt 100; $n++) {
        $name = if ($n -eq 1) { $base } else { "$base$n" }
        if (-not (Get-LocalUser -Name $name -ErrorAction SilentlyContinue)) { return $name }
    }
    throw 'no free sbworker account name'
}

function New-HostAccount([string]$hostPrefix, $password) {
    # Step 4: a standard local user, not an administrator, recorded in host-account-<name>.json for offboarding.
    $name = Get-FreeAccountName
    $user = New-LocalUser -Name $name -Password $password -PasswordNeverExpires -UserMayNotChangePassword `
        -AccountNeverExpires -Description "StruggleBus worker host $hostPrefix" -ErrorAction Stop
    $users = Get-LocalGroup -SID 'S-1-5-32-545'
    if (-not (Get-LocalGroupMember -Group $users -ErrorAction SilentlyContinue | Where-Object { $_.SID -eq $user.SID })) {
        Add-LocalGroupMember -Group $users -Member $user -ErrorAction Stop
    }
    foreach ($remote in 'S-1-5-32-555', 'S-1-5-32-580', 'S-1-5-32-544') {   # Remote Desktop Users, Remote Management Users, Administrators
        $g = Get-LocalGroup -SID $remote -ErrorAction SilentlyContinue
        if ($g -and (Get-LocalGroupMember -Group $g -ErrorAction SilentlyContinue | Where-Object { $_.SID -eq $user.SID })) {
            Remove-LocalGroupMember -Group $g -Member $user -ErrorAction Stop
        }
    }
    # Hidden from the sign-in screen.
    $list = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\SpecialAccounts\UserList'
    New-Item -Path $list -Force | Out-Null
    New-ItemProperty -Path $list -Name $name -Value 0 -PropertyType DWord -Force | Out-Null
    $record = [ordered]@{ account = $name; sid = $user.SID.Value; created_by_bootstrap = $true; host_prefix = $hostPrefix
                          workers_root = (Join-Path $BootstrapWorkersRoot $name)   # its own folder (B-127); admin-owned, for offboarding (35631.2)
                          created_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
    [IO.File]::WriteAllText((Get-AccountRecordPath $name), ((ConvertTo-Json $record) + "`n"), (New-Object Text.UTF8Encoding($false)))
    Say "created the host's account $name (standard user, hidden from sign-in, password random and never stored)"
    return $user
}

function Get-PinnedSignersText($signerLines) {
    # Pure: the site's keys (fleet, host commands and the tool list only, as the data file's patterns allow) and the
    # built-in release keys (releases only).
    $site = @($signerLines)
    return (($site + @($ReleaseKeys | ForEach-Object { 'release namespaces="strugglebus-release" ' + $_ })) -join "`n") + "`n"
}

function Save-IfDifferent([string]$file, [byte[]]$new, [string]$stamp) {
    # This machine's trust root may already be there (a host installed before, beside the new one: the DevBox): a
    # different one is kept as <file>.before-<stamp>, with the folder's ACL, and said, never replaced silently
    # (u64-security, #humans 29129). Returns the copy's path, or $null.
    if (-not (Test-Path -LiteralPath $file)) { return $null }
    $old = [IO.File]::ReadAllBytes($file)
    if ([Linq.Enumerable]::SequenceEqual($old, $new)) { return $null }
    $copy = "$file.before-$stamp"
    [IO.File]::WriteAllBytes($copy, $old)
    Say "KEPT the previous $(Split-Path $file -Leaf) as ${copy}: this machine trusted it before this install"
    return $copy
}

function Write-PinnedFiles($data) {
    # Step 5: allowed_signers and the bus CA in the locked-down folder (inherited: Administrators write, Users read).
    $signers = [Text.Encoding]::ASCII.GetBytes((Get-PinnedSignersText $data.signers))
    $ca = [Convert]::FromBase64String($data.bus_ca_pem)
    $stamp = (Get-Date).ToString('yyyyMMdd-HHmmss')
    $kept = @(Save-IfDifferent $PinnedSigners $signers $stamp) + @(Save-IfDifferent $PinnedCa $ca $stamp) | Where-Object { $_ }
    [IO.File]::WriteAllBytes($PinnedSigners, $signers)
    [IO.File]::WriteAllBytes($PinnedCa, $ca)
    $icacls = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe'
    foreach ($f in @($PinnedSigners, $PinnedCa) + @($kept)) {
        & $icacls $f /reset /Q | Out-Null
        & $icacls $f /setowner '*S-1-5-32-544' /Q | Out-Null
    }
    Say "pinned $(@($data.signers).Count) site key(s) and the 3 release keys in $PinnedSigners"
}

function Get-HostTaskName([string[]]$existing, [string]$account) {
    # Pure: the scheduled task's name. The usual one, unless another host on this PC has it (the DevBox's devhost01
    # host while the sbworker one is set up beside it): then one named for the account, so neither replaces the other.
    $default = 'StrugglebusWorkerHost'
    if (@($existing) -notcontains $default) { return $default }
    $name = "$default-$account"
    if (@($existing) -contains $name) { throw "a task named $name already exists: remove that host first" }
    return $name
}

function Get-SiteText($data) {
    # Pure: the site file install.ps1 reads (workerhost/sitefile.py), from the checked data file.
    $remotes = (@($data.remotes) | ForEach-Object { '"' + $_ + '"' }) -join ', '
    return "bus_url = `"$($data.bus_url)`"`nfleet_source = `"$($data.fleet_source)`"`nremotes = [$remotes]`n"
}

function Get-ReleaseRecordText($release, [string]$repo = $ReleaseRepo, [string]$folder = $ReleaseFolder) {
    # Pure: app\RELEASE.json for the release step 3 verified, in workerhost/update.py's own form (what apply() writes),
    # with where it came from as the source for its updates. install.ps1 on its own writes "manual", serial 0, and no
    # source; a host from this script would then never update itself (it has no fleet repository to fall back on).
    $record = [ordered]@{ version = $release.version; serial = [int]$release.serial; commit = $release.commit
                          tree_sha256 = $release.tree_sha256; moved_to = [ordered]@{ repo = $repo; path = $folder } }
    return (ConvertTo-Json $record -Depth 3) + "`n"
}

function Write-ReleaseRecord([string]$hostHome, $release) {
    $file = Join-Path $hostHome 'app\RELEASE.json'
    [IO.File]::WriteAllText($file, (Get-ReleaseRecordText $release), (New-Object Text.UTF8Encoding($false)))
    Say "recorded release $($release.version) (serial $($release.serial)) from $ReleaseRepo, $ReleaseFolder as installed: the host updates from there"
}

function Invoke-Install([string]$pwsh, [string]$stage, [string]$work, $data, [string]$account, $password, $tools) {
    # Step 6: the staged, verified install.ps1, by full path, without the operator's profile, for the account; its
    # password goes on stdin and nowhere else.
    $site = Join-Path $work 'site.toml'
    [IO.File]::WriteAllText($site, (Get-SiteText $data), [Text.Encoding]::ASCII)
    $installer = Join-Path $stage 'install.ps1'
    $psi = New-Object Diagnostics.ProcessStartInfo $pwsh
    $taskName = Get-HostTaskName @(Get-ScheduledTask -ErrorAction SilentlyContinue | ForEach-Object TaskName) $account
    if ($taskName -ne 'StrugglebusWorkerHost') { Say "another host on this PC has the usual task name: this one's task is $taskName" }
    $parts = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $installer, '-Account', $account,
               '-PasswordStdin', '-SiteFile', $site, '-BusCa', $PinnedCa, '-AgentPrefix', $data.host_prefix,
               '-DefaultEngine', @($data.engines)[0], '-TaskName', $taskName)
    $psi.Arguments = ($parts | ForEach-Object { if ($_ -match '[\s"]') { '"' + $_ + '"' } else { $_ } }) -join ' '
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.WorkingDirectory = $stage
    # A fresh PATH: this process started before step 2 installed the tools, so its own PATH is stale. The machine's
    # PATH plus the tools' own folders, never the user's PATH (folders the operator can write, run elevated here).
    $toolDirs = @($tools.Values | ForEach-Object { Split-Path $_ } | Select-Object -Unique)
    $psi.EnvironmentVariables['Path'] = (@($toolDirs) + @([Environment]::GetEnvironmentVariable('Path', 'Machine') -split ';' |
        Where-Object { $_ })) -join ';'
    $p = [Diagnostics.Process]::Start($psi)
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($password)
    try { $p.StandardInput.WriteLine([Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr); $p.StandardInput.Close() }
    $p.WaitForExit()
    if ($p.ExitCode -ne 0) { throw "install.ps1 failed (exit $($p.ExitCode)): see its output above" }
}

# --- sign-in, logon rights, enrolment, start (2.2 steps 7 to 9 and 12) ---------------------------------------------

function New-AccountCredential([string]$account, $password) {
    return New-Object Management.Automation.PSCredential("$env:COMPUTERNAME\$account", $password)
}

function Stop-AccountProcesses([string]$account) {
    # Whatever a sign-in left running as the host's account (a browser, mostly): closed, so nothing interactive keeps
    # running under it. Its scheduled task isn't started yet.
    $left = @(Get-Process -IncludeUserName -ErrorAction SilentlyContinue |
        Where-Object { $_.UserName -eq "$env:COMPUTERNAME\$account" })
    if ($left.Count) {
        Say "closing what the sign-in left running as ${account}: $(($left.ProcessName | Sort-Object -Unique) -join ', ')"
        $left | Stop-Process -Force -ErrorAction SilentlyContinue
    }
}

function Get-SignInCommand([string]$engine, [string]$exe, [string]$mode) {
    # Pure: the command a sign-in window runs, and what to tell the operator. 'device': a code shown here, approved
    # in a browser on ANY PC (a passkey or a signed-in browser elsewhere works; nothing opens here). 'browser': a
    # browser opens on THIS PC (Copilot's needs the passkey or sign-in to reach this PC).
    $device = $mode -ne 'browser'
    switch ($engine) {
        'gh' {
            # gh shows the code either way; in device mode GH_BROWSER only prints the link instead of opening it.
            $quiet = if ($device) { 'set "GH_BROWSER=cmd /c echo Open on any PC:" && ' } else { '' }
            return @{ cmd = "$quiet`"$exe`" auth login --hostname github.com --git-protocol https --web && `"$exe`" auth setup-git"
                      hint = 'copy the one-time code, open https://github.com/login/device, approve, then close this window' }
        }
        'ghcp' {
            if ($device) {
                return @{ cmd = "`"$exe`" login --device-code"
                          hint = 'open https://github.com/login/device on any PC, enter the code shown, then close this window' }
            }
            return @{ cmd = "`"$exe`" login"; hint = 'approve in the browser that opens here, then close this window' }
        }
        default {
            # Claude Code's /login shows a link and takes the code back by paste, so it works from any PC either way.
            return @{ cmd = "`"$exe`""; hint = 'type /login, open the link it shows, paste the code back, then /exit and close this window' }
        }
    }
}

function Read-SignInMode([string]$given, [bool]$yes) {
    if ($given) { return $given }
    if ($yes) { return 'device' }
    Say 'How will you approve the sign-ins (GitHub, and each engine)?'
    Say '  1 = a device code: approve on any PC or phone where you are already signed in (recommended; works for VMs)'
    Say '  2 = a browser on this PC'
    $a = Read-Host '[bootstrap] 1 or 2 (Enter = 1)'
    if ($a -eq '2') { return 'browser' }
    return 'device'
}

function Invoke-SignIn([string]$account, $password, $engines, $tools, [string]$mode = 'device') {
    # Step 7: each sign-in must run AS the host's account (its tokens are stored in that profile), so a window opens
    # under it; the operator approves it (Get-SignInCommand), then closes the window.
    # Skipped or failed: the host shows needs-sign-in, and `wh signin <engine>` finishes it later.
    $cred = New-AccountCredential $account $password
    # gh first: the host uses it (whether a worker's branch was merged before its clone is deleted; the probe checks
    # `gh auth status`), and `gh auth setup-git` makes it git's GitHub credential for this account.
    foreach ($engine in @('gh') + @($engines)) {
        $exe = $tools[$engine]
        $how = Get-SignInCommand $engine $exe $mode
        $cmd = $how.cmd
        $hint = $how.hint
        Say "signing $engine in as $account in a new window: $hint"
        try {
            # HOME: git takes its home from HOME, then HOMEDRIVE+HOMEPATH, which a window opened this way leaves at
            # C:\Windows (seen on the test VM: gh auth setup-git could not lock C:/WINDOWS/.gitconfig).
            # Wait for the window only: -Wait also waits for everything it started, and a browser the sign-in opened
            # as the account keeps running after the window closes (seen on the test VM: the script hung).
            $p = Start-Process -FilePath (Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\cmd.exe') `
                -ArgumentList '/d', '/k', "title Sign in $engine as $account && set `"HOME=%USERPROFILE%`" && $cmd" `
                -Credential $cred -LoadUserProfile -WorkingDirectory ([Environment]::GetFolderPath('Windows')) -PassThru -ErrorAction Stop
            $p.WaitForExit()
            Stop-AccountProcesses $account
        } catch {
            Say "the $engine sign-in window could not open ($($_.Exception.Message)): finish later with 'wh signin $engine'"
        }
    }
}

$DeniedRights = 'SeDenyInteractiveLogonRight', 'SeDenyRemoteInteractiveLogonRight', 'SeDenyNetworkLogonRight', 'SeDenyServiceLogonRight'

function Update-UserRightsInf([string]$inf, [string]$sid, [string[]]$rights) {
    # Pure: a secedit export (its [Privilege Rights] section) with *SID added to each right, once; a missing right is
    # added. Other rights and other holders are left exactly as they were.
    $entry = "*$sid"
    $lines = [Collections.Generic.List[string]]($inf -split "`r?`n")
    $start = $lines.FindIndex([Predicate[string]] { param($l) $l.Trim() -eq '[Privilege Rights]' })
    if ($start -lt 0) { $lines.Add('[Privilege Rights]'); $start = $lines.Count - 1 }
    $end = $start + 1
    while ($end -lt $lines.Count -and -not $lines[$end].TrimStart().StartsWith('[')) { $end++ }
    foreach ($right in $rights) {
        $found = $false
        for ($i = $start + 1; $i -lt $end; $i++) {
            if ($lines[$i] -match "^\s*$right\s*=\s*(.*)$") {
                $holders = @($Matches[1].Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
                if ($holders -notcontains $entry) { $holders += $entry }
                $lines[$i] = "$right = " + ($holders -join ',')
                $found = $true
            }
        }
        if (-not $found) { $lines.Insert($end, "$right = $entry"); $end++ }
    }
    return ($lines -join "`r`n")
}

function Add-UserRights([string]$sid, [string[]]$rights) {
    # Adds the SID to these user rights (secedit export, Update-UserRightsInf, import); other holders are kept.
    $secedit = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\secedit.exe'
    $tag = [guid]::NewGuid().ToString('n')
    $infFile = Join-Path $work "rights-$tag.inf"
    $db = Join-Path $work "rights-$tag.sdb"
    & $secedit /export /cfg $infFile /areas USER_RIGHTS /quiet | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'could not read the user rights (secedit /export)' }
    $updated = Update-UserRightsInf ([IO.File]::ReadAllText($infFile)) $sid $rights
    [IO.File]::WriteAllText($infFile, $updated, [Text.Encoding]::Unicode)
    & $secedit /configure /db $db /cfg $infFile /areas USER_RIGHTS /quiet | Out-Null
    $code = $LASTEXITCODE
    Remove-Item -LiteralPath $infFile, $db, ([IO.Path]::ChangeExtension($db, '.jfm')) -Force -ErrorAction SilentlyContinue
    if ($code -ne 0) { throw "could not set $($rights -join ', ') (secedit /configure)" }
}

function Grant-BatchLogon([string]$sid) {
    # Step 4: a standard user doesn't hold "log on as a batch job", and registering a task doesn't grant it: without it
    # the scheduled task's logon is refused (0xC000015B, seen on the test VM). The existing hosts run as administrators,
    # who hold it already.
    Add-UserRights $sid @('SeBatchLogonRight')
    Say "the host's account may log on as a batch job (its scheduled task)"
}

function Set-HostLogonRights([string]$sid) {
    # After the sign-in and the enrolment: the account may run its scheduled task and nothing else: no sign-in at the
    # PC, no Remote Desktop, no network logon (SMB, WinRM), no services (u64-security, #humans 28966).
    Add-UserRights $sid $DeniedRights
    Say "the host's account is now denied sign-in at the PC, Remote Desktop, network and service logon"
}

function Invoke-AsAccount([string]$exe, [string[]]$arguments, [string]$account, $password, [string]$stdinLine = '') {
    # Runs a program as the host's account (its profile loaded), with an optional stdin line; returns its output.
    $psi = New-Object Diagnostics.ProcessStartInfo $exe
    $psi.Arguments = ($arguments | ForEach-Object { if ($_ -match '[\s"]') { '"' + $_ + '"' } else { $_ } }) -join ' '
    $psi.UserName = $account
    $psi.Domain = $env:COMPUTERNAME
    $psi.Password = $password
    $psi.LoadUserProfile = $true
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.WorkingDirectory = ([Environment]::GetFolderPath('Windows'))
    $p = [Diagnostics.Process]::Start($psi)
    $err = $p.StandardError.ReadToEndAsync()
    if ($stdinLine) { $p.StandardInput.WriteLine($stdinLine) }
    $p.StandardInput.Close()
    $out = $p.StandardOutput.ReadToEnd()
    $p.WaitForExit()
    return @{ code = $p.ExitCode; out = $out; err = $err.Result }
}

function Invoke-Enrol([string]$python, [string]$hostHome, [string]$account, $password, [byte[]]$bytes, [string]$dataFile) {
    # Step 8: `wh enrol --code-stdin` as the account (its credentials are stored as that account): the one-time code
    # goes on stdin, never on a command line or in a log, and is blanked in the data file straight after (Q1).
    $data = Read-SbData $bytes -SingleSigner:$SingleSigner
    if (-not $data.enrol_code) { throw 'the data file has no enrolment code left (already used): get a new one from the App' }
    $wh = Join-Path $hostHome 'app\wh.py'
    $r = Invoke-AsAccount $python @('-I', $wh, '--home', $hostHome, 'enrol', '--code-stdin') $account $password $data.enrol_code
    [IO.File]::WriteAllText((Resolve-Path -LiteralPath $dataFile).Path, (Clear-EnrolCode $data), [Text.Encoding]::ASCII)
    Say 'the one-time code is blanked in the data file'
    $r.out -split "`r?`n" | Where-Object { $_ } | ForEach-Object { Say "  $_" }
    if ($r.code -ne 0) { throw "enrolment failed (exit $($r.code)): get a new code from the App and run this again" }
    $m = [regex]::Match($r.out, 'CONFIRMATION CODE ([0-9a-f]{8})')
    $id = [regex]::Match($r.out, 'host identity (\S+)')
    if (-not $m.Success) { throw 'enrolment printed no confirmation code' }
    return @{ code = $m.Groups[1].Value; identity = $id.Groups[1].Value }
}

function Start-Host([string]$python, [string]$hostHome) {
    # Step 9: `wh start` (enables and starts the scheduled task), then wait for the host's first status.
    & $python -I (Join-Path $hostHome 'app\wh.py') --home $hostHome start | ForEach-Object { Say "  $_" }
    $status = Join-Path $hostHome 'state\status.json'
    $deadline = (Get-Date).AddMinutes(3)
    while ((Get-Date) -lt $deadline -and -not (Test-Path -LiteralPath $status)) { Start-Sleep -Seconds 5 }
    if (Test-Path -LiteralPath $status) { Say 'the host is running and reporting' }
    else { Say 'the host has not reported within 3 minutes: check Task Scheduler and its log under the home folder' }
}

function Invoke-IsolationCheck([string]$stage, [string]$account, [string]$hostHome, [string]$workersRoot) {
    # Step 11 (u64-security's check, vendored as setup\Get-WorkerIsolationHits.ps1, so it arrives in the verified stage
    # under installer_sha256): anything the host's account could change that runs as someone else. The paths are shown
    # here only; the host gets the counts (state\isolation.json), which raise its standing "isolation-weak" warning.
    $check = Join-Path $stage 'setup\Get-WorkerIsolationHits.ps1'
    if (-not (Test-Path -LiteralPath $check)) { Say 'this release has no isolation check: skipped'; return }
    $execCount = -1; $info = @()
    try {
        . $check   # strict-mode safe from u64-security 08662d3; if it still throws, the catch counts it as weak
        $hits = @(Get-WorkerIsolationHits -Account $account -Exclude @($hostHome, $workersRoot))
        $exec = @($hits | Where-Object { $_.Severity -eq 'exec' })
        $info = @($hits | Where-Object { $_.Severity -ne 'exec' })
        $execCount = $exec.Count
    } catch {
        # Unknown is not clean: the host shows isolation-weak (exec_hits -1) until the check is run again.
        Say "ISOLATION CHECK FAILED ($($_.Exception.Message)): the host will show the isolation-weak warning"
    }
    if ($execCount -lt 0) {
    } elseif ($exec.Count) {
        Say "ISOLATION: $($exec.Count) thing(s) the host's account can change would run as someone else:"
        foreach ($h in $exec) { Say "  [$($h.Kind)] $($h.Source): $($h.Path) ($($h.Why))" }
        Say 'Fix their permissions; until then the host shows the isolation-weak warning.'
    } else {
        Say 'isolation check: nothing the host''s account can change runs as anyone else'
    }
    if ($info.Count) { Say "  (and $($info.Count) writable top-level folder(s), lower severity)" }
    $record = [ordered]@{ exec_hits = $execCount; info_hits = $info.Count
                          checked_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
    $state = Join-Path $hostHome 'state'
    New-Item -ItemType Directory -Force -Path $state | Out-Null
    [IO.File]::WriteAllText((Join-Path $state 'isolation.json'), ((ConvertTo-Json $record) + "`n"), (New-Object Text.UTF8Encoding($false)))
}

$StrayGitConfig = Join-Path ([Environment]::GetFolderPath('Windows')) '.gitconfig'

function Test-StrayGitConfig([switch]$Remove) {
    # Any git run with no HOME and no profile (SYSTEM, a service, another account's batch job) takes
    # C:\Windows\.gitconfig as its global config, so a file there quietly steers git for them (u64-security, 29049).
    # Before the install: refuse (someone else's file; an administrator decides). After the sign-ins: ours, removed.
    if (-not (Test-Path -LiteralPath $StrayGitConfig)) { Say "checked: no $StrayGitConfig"; return }
    if (-not $Remove) {
        throw "$StrayGitConfig exists: git run without a profile (SYSTEM, services) reads it. Look at it, remove it, then run this again."
    }
    Remove-Item -LiteralPath $StrayGitConfig -Force
    Say "removed $StrayGitConfig (left by a sign-in; git without a profile would read it)"
}

function Show-SignInKey([string]$python, [string]$hostHome, [string]$account, $password) {
    # Spec 4a (u64-security, #humans 29120): the host's key for a sealed Claude token, made now as the account (its
    # private half is DPAPI, so only that account can make or use it), and its fingerprint printed here, so the App's
    # first pin is compared with what the machine itself showed, not trusted on first use.
    try {
        $r = Invoke-AsAccount $python @('-I', (Join-Path $hostHome 'app\wh.py'), '--home', $hostHome, 'sign-in-key') $account $password
        $m = [regex]::Match($r.out, 'sign-in key: (SHA256:[A-Za-z0-9+/]{43})')
        if ($r.code -eq 0 -and $m.Success) {
            Say "this host's sign-in key: $($m.Groups[1].Value)"
            Say '  (the App shows this the first time it signs Claude Code in here: check they match)'
        } else {
            Say "could not make the sign-in key (exit $($r.code)): 'wh sign-in-key', as the host's account, makes it later"
        }
    } catch {
        Say "could not make the sign-in key ($($_.Exception.Message))"
    }
}

function Show-SignInResult([string]$python, [string]$hostHome, [string]$account, $password) {
    # After the sign-ins, still able to run as the account: its probe, so a skipped or failed sign-in shows now
    # (on the test VM a cancelled Claude sign-in otherwise went unnoticed).
    try {
        $r = Invoke-AsAccount $python @('-I', (Join-Path $hostHome 'app\wh.py'), '--home', $hostHome, 'probe') $account $password
        $lines = @($r.out -split "`r?`n" | Where-Object { $_ -match 'signed in|gh auth|copilot' })
        Say 'sign-ins, as the host sees them:'
        foreach ($l in $lines) { Say "  $($l.Trim())" }
        if ($lines -match '^\s*FAIL') { Say 'A sign-in is missing: the host runs without it (that engine is not offered) until it is added.' }
    } catch {
        Say "could not check the sign-ins ($($_.Exception.Message))"
    }
}

function Remove-DataFileOffer([string]$dataFile, [bool]$yes) {
    # Step 12: the data file's code is spent and blanked; offer to delete it.
    if ($yes) { Say "the data file $dataFile is no longer needed (its code is spent); delete it when you like"; return }
    if ((Read-Host '[bootstrap] delete the data file now? (yes/no)') -ceq 'yes') {
        Remove-Item -LiteralPath $dataFile -Force
        Say 'data file deleted'
    }
}

# --- -Offboard: removing a host, the PC side (B-30, docs/host-offboarding.md) ----------------------------------------
# Part 1 is read-only: it finds what would be removed and prints the plan (-PlanOnly). It never runs git in a worker's
# repository as an administrator (its .git/config could make git run a program the worker chose: filters, fsmonitor,
# hooks; u64-security 35610): the host reports its own unsaved work as its account, and this only reads refs as files.

$OffboardFileMax = 1MB
$OffboardEntryMax = 10000   # entries walked under a worker's refs, so a huge refs tree can't stall the plan
$OffboardIdRe = '^(?:[0-9a-f]{40}|[0-9a-f]{64})$'
$OffboardRefRe = '^refs/(?:heads|remotes)/[A-Za-z0-9._/-]{1,240}$'
$OffboardNameRe = '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'
# A remote in the bus's own form (offboarding.py _REMOTES, https only; workerhost/offboard.py REMOTE_RE): lower-case host
# labels, an optional port, path segments with none empty. Anything else is left out (sbworkerhost-project 35889).
$OffboardRemoteRe = '^https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*(?::[0-9]{1,5})?/[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)*$'

function Test-OffboardRefName([string]$ref) {
    # Pure: git's ref-name rules, narrowly: only refs/heads/ and refs/remotes/, no "..", no component starting with "."
    # or ending in ".lock", no "//", no trailing "/" or ".".
    if ($ref -cnotmatch $OffboardRefRe) { return $false }
    if ($ref.Contains('..') -or $ref.Contains('//') -or $ref.EndsWith('/') -or $ref.EndsWith('.')) { return $false }
    foreach ($part in $ref.Split('/')) { if ($part.StartsWith('.') -or $part.EndsWith('.lock')) { return $false } }
    return $true
}

function Read-OffboardSmallFile([string]$path) {
    # A file's text, or $null: never through a link, never over the cap.
    $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    if (-not $item -or $item.PSIsContainer) { return $null }
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "a-link:$($item.Name)" }
    if ($item.Length -gt $OffboardFileMax) { throw "too-big:$($item.Name)" }
    return [IO.File]::ReadAllText($item.FullName, [Text.Encoding]::ASCII)
}

function Get-OffboardLooseRefs([string]$dir, [string]$prefix, [ref]$walked) {
    # Loose refs under $dir as @{ ref = id }, walked by hand so a link is never entered (it throws instead), $dir itself
    # included (u64-security 35631), and at most $OffboardEntryMax entries in all.
    $out = @{}
    $self = Get-Item -LiteralPath $dir -Force -ErrorAction SilentlyContinue
    if (-not $self) { return $out }
    if ($self.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "a-link:$prefix" }
    if (-not $self.PSIsContainer) { return $out }
    foreach ($e in @(Get-ChildItem -LiteralPath $dir -Force)) {
        $walked.Value++
        if ($walked.Value -gt $OffboardEntryMax) { throw 'too-many-refs' }
        if ($e.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "a-link:$prefix" }
        $ref = "$prefix/$($e.Name)"
        if ($e.PSIsContainer) { foreach ($k in (Get-OffboardLooseRefs $e.FullName $ref $walked).GetEnumerator()) { $out[$k.Key] = $k.Value } }
        elseif (Test-OffboardRefName $ref) {
            $id = (Read-OffboardSmallFile $e.FullName).Trim()
            if ($id -cmatch $OffboardIdRe) { $out[$ref] = $id }
        }
    }
    return $out
}

function Get-OffboardGitRefs([string]$folder) {
    # A worker folder's branch and tips from its .git, read as FILES (nothing executed), u64-security 35610:
    # @{ finding; branch; local; remotes }. finding: in-sync, differs, no-remote-ref, detached, possibly-unsaved
    # (no .git directory, or a .git FILE, a worktree pointer that isn't followed), refused:<why> (a link anywhere read).
    $r = @{ finding = ''; branch = ''; local = ''; remotes = @() }
    try {
        $f = Get-Item -LiteralPath $folder -Force
        if ($f.Attributes -band [IO.FileAttributes]::ReparsePoint) { $r.finding = 'refused:folder-is-a-link'; return $r }
        $git = Get-Item -LiteralPath (Join-Path $folder '.git') -Force -ErrorAction SilentlyContinue
        if (-not $git) { $r.finding = 'possibly-unsaved:no-git'; return $r }
        if ($git.Attributes -band [IO.FileAttributes]::ReparsePoint) { $r.finding = 'refused:git-is-a-link'; return $r }
        if (-not $git.PSIsContainer) { $r.finding = 'possibly-unsaved:git-file'; return $r }
        # the refs folders themselves: a junction there would have the admin walk some other folder (u64-security 35631)
        foreach ($sub in 'refs', 'refs\heads', 'refs\remotes') {
            $d = Get-Item -LiteralPath (Join-Path $git.FullName $sub) -Force -ErrorAction SilentlyContinue
            if ($d -and ($d.Attributes -band [IO.FileAttributes]::ReparsePoint)) { $r.finding = 'refused:refs-is-a-link'; return $r }
        }
        $refs = @{}
        $walked = 0
        $packed = Read-OffboardSmallFile (Join-Path $git.FullName 'packed-refs')
        if ($packed) {
            foreach ($line in ($packed -split "`n")) {
                $p = $line.Trim().Split(' ')
                if ($p.Count -eq 2 -and $p[0] -cmatch $OffboardIdRe -and (Test-OffboardRefName $p[1])) { $refs[$p[1]] = $p[0] }
            }
        }
        foreach ($k in (Get-OffboardLooseRefs (Join-Path $git.FullName 'refs\heads') 'refs/heads' ([ref]$walked)).GetEnumerator()) { $refs[$k.Key] = $k.Value }
        foreach ($k in (Get-OffboardLooseRefs (Join-Path $git.FullName 'refs\remotes') 'refs/remotes' ([ref]$walked)).GetEnumerator()) { $refs[$k.Key] = $k.Value }
        $head = Read-OffboardSmallFile (Join-Path $git.FullName 'HEAD')
        $head = if ($head) { $head.Trim() } else { '' }
        if ($head -cmatch $OffboardIdRe) { $r.finding = 'detached'; $r.local = $head; return $r }
        if ($head -cnotmatch '^ref: (refs/heads/.+)$' -or -not (Test-OffboardRefName $Matches[1])) { $r.finding = 'possibly-unsaved:head-unreadable'; return $r }
        $branch = $Matches[1].Substring('refs/heads/'.Length)
        $r.branch = $branch
        $r.local = if ($refs.ContainsKey("refs/heads/$branch")) { $refs["refs/heads/$branch"] } else { '' }
        $r.remotes = @($refs.Keys | Where-Object { $_ -like 'refs/remotes/*' -and $_.EndsWith("/$branch") } | Sort-Object | ForEach-Object { "$_=$($refs[$_])" })
        if (-not $r.local) { $r.finding = 'possibly-unsaved:no-local-tip' }
        elseif (-not $r.remotes.Count) { $r.finding = 'no-remote-ref' }
        elseif (@($r.remotes | Where-Object { $_.EndsWith("=$($r.local)") }).Count) { $r.finding = 'in-sync' }
        else { $r.finding = 'differs' }
    } catch { $r.finding = 'refused:' + ($_.Exception.Message -replace '[^A-Za-z0-9:._/-]', '') }
    return $r
}

function Get-JsonField($o, [string]$name) {
    # A field of a parsed JSON object or a hashtable, or $null if it's missing (StrictMode throws on a missing one).
    if ($null -eq $o) { return $null }
    if ($o -is [Collections.IDictionary]) { if ($o.Contains($name)) { return $o[$name] }; return $null }
    $p = $o.PSObject.Properties[$name]
    if ($p) { return $p.Value }
    return $null
}

function Read-HostReportedWork([string]$homeDir) {
    # The host's own statement of its unsaved work (state\offboard-unsaved.json, written by the host as its account in
    # the signed offboard step, workerhost/offboard.py): strict and bounded, labelled host-reported. $null when it's
    # missing, malformed or truncated (then every folder counts as possibly unsaved). A folder the host couldn't check
    # is marked unchecked, and counts as unsaved.
    try { $text = Read-OffboardSmallFile (Join-Path $homeDir 'state\offboard-unsaved.json') } catch { return $null }
    if (-not $text) { return $null }
    try { $j = $text | ConvertFrom-Json } catch { return $null }
    if ((Get-JsonField $j 'v') -ne 1 -or $null -eq (Get-JsonField $j 'folders')) { return $null }
    if ((Get-JsonField $j 'truncated') -ne $false) { return $null }
    $all = @(Get-JsonField $j 'folders')
    if ($all.Count -gt 256) { return $null }
    $out = @()
    foreach ($f in $all) {
        $name, $remote, $branch, $head = "$(Get-JsonField $f 'folder')", "$(Get-JsonField $f 'remote')", "$(Get-JsonField $f 'branch')", "$(Get-JsonField $f 'head')"
        if ($name -cnotmatch $OffboardNameRe) { continue }
        if ((Get-JsonField $f 'unchecked') -eq $true) { $out += @{ folder = $name; unchecked = $true; remote = ''; branch = ''; head = ''; unpushed = @(); unpushed_count = 0; uncommitted = 0 }; continue }
        $ids = @(@(Get-JsonField $f 'unpushed') | Where-Object { "$_" -cmatch $OffboardIdRe } | Select-Object -First 32)
        $out += @{ folder = $name; remote = $(if ($remote.Length -le 255 -and $remote -cmatch $OffboardRemoteRe) { $remote } else { '' })
                   branch = $(if ($branch -cmatch '^[A-Za-z0-9._/-]{1,200}$') { $branch } else { '' })
                   head = $(if ($head -cmatch $OffboardIdRe) { $head } else { '' }); unpushed = $ids
                   unpushed_count = [Math]::Max($ids.Count, (ConvertTo-OffboardCount (Get-JsonField $f 'unpushed_count')))
                   uncommitted = (ConvertTo-OffboardCount (Get-JsonField $f 'uncommitted')) }
    }
    return , $out
}

function ConvertTo-OffboardCount($value) {
    # Pure: a count from the host's report, 0 to 1,000,000; anything else is 0.
    $digits = "$value" -replace '\D', ''
    if (-not $digits -or $digits.Length -gt 7) { return 0 }
    return [Math]::Min(1000000, [int]$digits)
}

function Remove-JsonHostEntry([string]$text, [string]$account) {
    # Pure: an engine-update record (apply-record.json, app-check.json) without this host's entry under "hosts";
    # $null if there is nothing to remove.
    $j = $text | ConvertFrom-Json
    if (-not $j -or -not (Get-JsonField $j 'hosts') -or -not ($j.hosts.PSObject.Properties.Name -ccontains $account)) { return $null }
    $j.hosts.PSObject.Properties.Remove($account)
    return ($j | ConvertTo-Json -Depth 20)
}

function Remove-JsonHostHome([string]$text, [string]$homeDir) {
    # Pure: settings.json without this home in host_homes; $null if it isn't there.
    $j = $text | ConvertFrom-Json
    if (-not $j -or $null -eq (Get-JsonField $j 'host_homes') -or -not (@($j.host_homes) -contains $homeDir)) { return $null }
    $j.host_homes = @(@($j.host_homes) | Where-Object { $_ -ne $homeDir })
    return ($j | ConvertTo-Json -Depth 20)
}

function Get-RightsNamingSid([string]$sid) {
    # The user rights that name $sid (read-only: secedit's export). Each is output on its own: callers count with @().
    $cfg = Join-Path ([IO.Path]::GetTempPath()) ('sb-rights-' + [guid]::NewGuid().ToString('n') + '.inf')
    try {
        & (Join-Path ([Environment]::GetFolderPath('System')) 'secedit.exe') /export /areas USER_RIGHTS /cfg $cfg /quiet | Out-Null
        return @(Get-Content -LiteralPath $cfg | Where-Object { $_ -match "^(Se\w+)\s*=.*\*$([regex]::Escape($sid))(,|$)" } | ForEach-Object { ($_ -split '\s*=')[0] })
    } finally { Remove-Item -LiteralPath $cfg -Force -ErrorAction SilentlyContinue }
}

$UserListKey = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\SpecialAccounts\UserList'
$OffboardPathRe = '^[A-Za-z]:\\[^\\/:*?"<>|]+(?:\\[^\\/:*?"<>|]+)*\\?$'

function Get-SafeNote([string]$text) {
    # Pure: printable ASCII, at most 200 characters, for a report note or a message that repeats something read.
    $t = ($text -replace '[^\x20-\x7E]', ' ').Trim()
    if ($t.Length -gt 200) { $t = $t.Substring(0, 200) }
    return $t
}

function Get-WorkersRootProblem([string]$root, [string]$fromConfig) {
    # Where this host's worker folders are, checked (u64-security 35631.2): a full path; the same as config.toml says if
    # it says (on a home that isn't admin-owned the account can write that file, so it's only a cross-check, never the
    # source); not a link; a folder if it exists. '' if it's fine.
    if ($root -cnotmatch $OffboardPathRe) { return 'workers-root-not-a-full-path' }
    if ($fromConfig -and $fromConfig.TrimEnd('\') -ne $root.TrimEnd('\')) {
        return "workers-root-differs: config.toml says $(Get-SafeNote $fromConfig); give -WorkersRoot to confirm the folder"
    }
    $item = Get-Item -LiteralPath $root -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return 'workers-root-is-a-link' }
    if ($item -and -not $item.PSIsContainer) { return 'workers-root-not-a-folder' }
    return ''
}

function Get-OffboardWorkerFolders([string]$root, [string]$sid) {
    # The folders directly under the workers root that this account owns (the root is shared by the PC's hosts; each
    # host's own are told apart by owner). @{ owned; unreadable }: one whose owner can't be read could be anyone's.
    $r = @{ owned = @(); unreadable = @() }
    if (-not $root -or -not (Test-Path -LiteralPath $root -PathType Container)) { return $r }
    foreach ($d in @(Get-ChildItem -LiteralPath $root -Directory -Force)) {
        $owner = try { (Get-DaclSecurity $d.FullName).GetOwner([Security.Principal.SecurityIdentifier]).Value } catch { $null }
        if ($null -eq $owner) { $r.unreadable += $d.Name }
        elseif ($owner -ceq $sid) { $r.owned += $d.Name }
    }
    return $r
}

function Get-TaskPrincipalSid([string]$userId, [hashtable]$cache) {
    # A task's principal as a SID, or '' if it can't be resolved (then it's no match). Never compared by name: on a
    # domain-joined PC, DOMAIN\sbworker is another account with the same short name (u64-security 35665.1).
    if (-not $userId) { return '' }
    if (-not $cache.ContainsKey($userId)) {
        $cache[$userId] = if ($userId -cmatch '^S-1-[0-9]+(?:-[0-9]+)+$') { $userId } else {
            try { (New-Object Security.Principal.NTAccount $userId).Translate([Security.Principal.SecurityIdentifier]).Value } catch { '' } }
    }
    return $cache[$userId]
}

function Get-AccountTasks([string]$sid) {
    # Every scheduled task, in any folder, that runs as this SID: the host's own and any other (callers use @()).
    $cache = @{}
    return @(Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object { (Get-TaskPrincipalSid "$($_.Principal.UserId)" $cache) -ceq $sid })
}

function Get-AccountProcessIds([string]$sid) {
    # The ids of every process, of any image, running as this account.
    $ids = @()
    foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
        $o = Invoke-CimMethod -InputObject $p -MethodName GetOwnerSid -ErrorAction SilentlyContinue
        if ($o -and $o.Sid -eq $sid) { $ids += $p.ProcessId }
    }
    return $ids
}

function Get-OffboardMachineRecordNames([string]$account, [string]$homeDir) {
    # The SYSTEM updater's records that still name this host (read-only).
    $eu = Join-Path $SbRoot 'engine-update'
    $names = @()
    foreach ($n in 'apply-record.json', 'app-check.json', 'settings.json') {
        $p = Join-Path $eu $n
        if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { continue }
        $text = [IO.File]::ReadAllText($p)
        $new = if ($n -eq 'settings.json') { Remove-JsonHostHome $text $homeDir } else { Remove-JsonHostEntry $text $account }
        if ($null -ne $new) { $names += $n }
    }
    $re = '^acl-before-flip-' + [regex]::Escape($account) + '-[0-9]{8}-[0-9]{6}\.json$'
    $names += @(Get-ChildItem -LiteralPath $eu -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -cmatch $re } | ForEach-Object Name)
    return $names
}

function New-OffboardPlan($facts, [bool]$discardUnsaved, [bool]$lastHost) {
    # Pure: the ordered plan from the facts gathered on the PC (Get-OffboardFacts). @{ problems; steps; left; unsaved }.
    # A problem stops everything; steps are in the order the VM taught (host-offboarding.md, section 3 step 6).
    $F = { param($n) Get-JsonField $facts $n }
    $rec = & $F 'record'
    $sid = "$(Get-JsonField $rec 'sid')"
    $problems = New-Object Collections.Generic.List[string]
    if (-not $rec) { $problems.Add('no-account-record') }
    elseif (-not (Get-JsonField $rec 'created_by_bootstrap')) { $problems.Add('not-created-by-the-bootstrap') }
    elseif ("$(& $F 'sid_now')" -cne $sid) { $problems.Add('sid-mismatch') }
    if (-not (& $F 'home_exists')) { $problems.Add('no-home') }
    $others = @(& $F 'other_homes' | Where-Object { $_ })
    if ($lastHost -and $others.Count) { $problems.Add("not-the-last-host: $($others -join ',')") }
    $rootProblem = "$(& $F 'workers_root_problem')"
    if ($rootProblem) { $problems.Add($rootProblem) }
    $unreadable = @(& $F 'unreadable_folders' | Where-Object { $_ })
    if ($unreadable.Count) { $problems.Add("worker-folders-unreadable: $($unreadable -join ',') (whose they are can't be told; see to them by hand)") }
    $checked = @(& $F 'admin_checked' | Where-Object { $_ })
    $reportedAll = & $F 'host_reported'
    $atRisk = @($checked | Where-Object { "$(Get-JsonField $_ 'finding')" -cne 'in-sync' })
    $reported = @(@($reportedAll) | Where-Object { $_ -and ((Get-JsonField $_ 'unchecked') -eq $true -or @(Get-JsonField $_ 'unpushed').Count -or [int](Get-JsonField $_ 'unpushed_count') -gt 0 -or [int](Get-JsonField $_ 'uncommitted') -gt 0) })
    $unsaved = if ($null -eq $reportedAll) { $checked } else { @($atRisk) + @($reported) }
    if (@($unsaved).Count -and -not $discardUnsaved) { $problems.Add("unsaved-work: $(@($unsaved).Count) folder(s); rerun with -DiscardUnsaved to discard it") }
    $tasks = @(& $F 'tasks' | Where-Object { $_ })
    $steps = @(
        @{ code = 'stopped'; what = "disable every task that runs as $sid, stop it and every process of it" }
        @{ code = 'task'; what = "unregister: $(if ($tasks.Count) { $tasks -join ', ' } else { '(none found)' })" }
        @{ code = 'workers'; what = "delete $(@(& $F 'worker_folders' | Where-Object { $_ }).Count) worker folder(s) under $(& $F 'workers_root') ($(& $F 'workers_root_source')), not following links" }
        @{ code = 'home'; what = "delete $(& $F 'home'), logs included, not following links (creds taken over first)" }
        @{ code = 'machine-records'; what = "remove this host from: $(@(& $F 'machine_records') -join ', ')" }
        @{ code = 'profile'; what = "remove the profile $(& $F 'profile')" }
        @{ code = 'user-rights'; what = "remove $sid from: $(@(& $F 'rights') -join ', '); its sign-in-screen entry" }
        @{ code = 'account'; what = "Remove-LocalUser $(Get-JsonField $rec 'account'), then its record" }
    )
    $left = @('tools', 'setup-policy')
    if (-not $lastHost) { $left += 'updater', 'signers' }
    return @{ problems = $problems.ToArray(); steps = $steps; left = $left; unsaved = @($unsaved)
              host_reported = $(if ($null -eq $reportedAll) { 'missing' } else { 'present' }) }
}

function Get-OffboardFacts([string]$account, [string]$workersRootGiven = '') {
    # Read-only: everything the plan needs, from this PC.
    if ($account -cnotmatch $OffboardNameRe) { throw "-Offboard ${account}: not an account name" }
    $f = @{ record = $null; sid_now = ''; other_homes = @(); worker_folders = @(); unreadable_folders = @(); admin_checked = @()
            rights = @(); tasks = @(); profile = '(none)'; workers_root_problem = '' }
    $rec = Get-AccountRecordPath $account
    if (Test-Path -LiteralPath $rec) { $f.record = Get-Content -LiteralPath $rec -Raw | ConvertFrom-Json }
    try { $f.sid_now = (New-Object Security.Principal.NTAccount($account)).Translate([Security.Principal.SecurityIdentifier]).Value } catch { }
    $f.home = Join-Path $SbRoot "host\$account"
    $f.home_exists = Test-Path -LiteralPath $f.home -PathType Container
    $f.other_homes = @(Get-ChildItem -LiteralPath (Join-Path $SbRoot 'host') -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -cne $account } | ForEach-Object Name)
    # Where the worker folders are: from an admin-owned source (u64-security 35631.2): the account record, or for a
    # host installed before the record held it, the folder the bootstrap gives every host; -WorkersRoot when an admin
    # says otherwise. config.toml is only a cross-check.
    $f.config_workers_root = ''
    $cfg = Join-Path $f.home 'config.toml'
    if (Test-Path -LiteralPath $cfg) {
        $m = [regex]::Match((Read-OffboardSmallFile $cfg), "(?m)^workers_root\s*=\s*['""]([^'""]+)['""]")
        if ($m.Success) { $f.config_workers_root = $m.Groups[1].Value }
    }
    $recorded = "$(Get-JsonField $f.record 'workers_root')"
    if ($workersRootGiven) { $f.workers_root = $workersRootGiven; $f.workers_root_source = 'given' }
    elseif ($recorded) { $f.workers_root = $recorded; $f.workers_root_source = 'the account record' }
    else { $f.workers_root = $BootstrapWorkersRoot; $f.workers_root_source = 'the bootstrap''s own' }
    $f.workers_root_problem = Get-WorkersRootProblem $f.workers_root $f.config_workers_root
    if ($f.record) {
        $sid = "$($f.record.sid)"
        $f.tasks = @(Get-AccountTasks $sid | ForEach-Object { "$($_.TaskPath)$($_.TaskName)" })
        if (-not $f.workers_root_problem) {
            $w = Get-OffboardWorkerFolders $f.workers_root $sid
            $f.worker_folders = $w.owned
            $f.unreadable_folders = $w.unreadable
            foreach ($name in $w.owned) {
                $g = Get-OffboardGitRefs (Join-Path $f.workers_root $name)
                $f.admin_checked += @{ folder = $name; finding = $g.finding; branch = $g.branch; local = $g.local; remotes = $g.remotes }
            }
        }
        $p = @(Get-CimInstance Win32_UserProfile -ErrorAction SilentlyContinue | Where-Object { $_.SID -ceq $sid })
        if ($p.Count) { $f.profile = "$($p[0].LocalPath)$(if ($p[0].Loaded) { ' (loaded now)' })" }
        $f.rights = Get-RightsNamingSid $sid
    }
    $f.host_reported = if ($f.home_exists) { Read-HostReportedWork $f.home } else { $null }
    $f.machine_records = Get-OffboardMachineRecordNames $account $f.home
    return $f
}

# --- part 2: the removal itself (B-30 part 2a). Nothing here runs git, and nothing follows a link.

$AdminOnlySddl = 'O:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)'
$OffboardNativeSource = @'
using System;
using System.Runtime.InteropServices;
public static class SbOffboardNative {
    [StructLayout(LayoutKind.Sequential, Pack = 4)] struct LuidAttr { public long Luid; public uint Attributes; }
    [StructLayout(LayoutKind.Sequential, Pack = 4)] struct TokenPrivileges { public uint Count; public LuidAttr Privilege; }
    [StructLayout(LayoutKind.Sequential)] struct LsaObjectAttributes { public int Length; public IntPtr RootDirectory, ObjectName; public uint Attributes; public IntPtr SecurityDescriptor, SecurityQualityOfService; }
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool LookupPrivilegeValue(string system, string name, out long luid);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool AdjustTokenPrivileges(IntPtr token, bool disableAll, ref TokenPrivileges state, uint length, IntPtr previous, IntPtr returned);
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool SetFileSecurity(string name, uint information, byte[] descriptor);
    [DllImport("advapi32.dll")] static extern uint LsaOpenPolicy(IntPtr system, ref LsaObjectAttributes attributes, uint access, out IntPtr policy);
    [DllImport("advapi32.dll")] static extern uint LsaRemoveAccountRights(IntPtr policy, byte[] sid, bool all, IntPtr rights, uint count);
    [DllImport("advapi32.dll")] static extern uint LsaClose(IntPtr policy);
    [DllImport("advapi32.dll")] static extern int LsaNtStatusToWinError(uint status);
    // 0 when the privilege is enabled; 1300 (not all assigned) when this token doesn't hold it.
    public static int EnablePrivilege(string name) {
        IntPtr token;
        if (!OpenProcessToken(GetCurrentProcess(), 0x28, out token)) return Marshal.GetLastWin32Error();
        try {
            TokenPrivileges state = new TokenPrivileges();
            state.Count = 1;
            state.Privilege.Attributes = 2;
            if (!LookupPrivilegeValue(null, name, out state.Privilege.Luid)) return Marshal.GetLastWin32Error();
            if (!AdjustTokenPrivileges(token, false, ref state, 0, IntPtr.Zero, IntPtr.Zero)) return Marshal.GetLastWin32Error();
            return Marshal.GetLastWin32Error();
        } finally { CloseHandle(token); }
    }
    // The owner and DACL of ONE entry, by name: unlike SetNamedSecurityInfo (what .NET's ACL setters call), nothing
    // below it is walked to propagate inheritance.
    public static int SetOwnerAndDacl(string path, byte[] descriptor) {
        return SetFileSecurity(path, 0x1 | 0x4 | 0x80000000, descriptor) ? 0 : Marshal.GetLastWin32Error();
    }
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool MoveFileEx(string from, string to, uint flags);
    // A rename, never a copy: no MOVEFILE_COPY_ALLOWED, so another volume fails; no REPLACE_EXISTING (B-127).
    public static int MoveNoCopy(string from, string to) {
        return MoveFileEx(from, to, 0) ? 0 : Marshal.GetLastWin32Error();
    }
    // Every user right of the SID removed (LsaRemoveAccountRights, all); 2 when it held none.
    public static int RemoveAllRights(byte[] sid) {
        LsaObjectAttributes attributes = new LsaObjectAttributes();
        attributes.Length = Marshal.SizeOf(attributes);
        IntPtr policy;
        uint status = LsaOpenPolicy(IntPtr.Zero, ref attributes, 0x000F0FFF, out policy);
        if (status != 0) return LsaNtStatusToWinError(status);
        try { return LsaNtStatusToWinError(LsaRemoveAccountRights(policy, sid, true, IntPtr.Zero, 0)); } finally { LsaClose(policy); }
    }
}
'@

function Initialize-OffboardNative {
    if (-not ('SbOffboardNative' -as [type])) { Add-Type -TypeDefinition $OffboardNativeSource }
}

function Set-AdminOnlyItem([string]$path) {
    # ONE entry, never a link, given to Administrators: owner Administrators, DACL Administrators and SYSTEM full, cut
    # from inheritance (the account's creds, or a worker's own ACLs, may keep administrators out). The owner can be set
    # with SeRestorePrivilege, which an elevated administrator holds; it's enabled here.
    $item = Get-Item -LiteralPath $path -Force -ErrorAction Stop
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "$path is a link: never taken over" }
    Initialize-OffboardNative
    foreach ($p in 'SeRestorePrivilege', 'SeTakeOwnershipPrivilege') {
        $e = [SbOffboardNative]::EnablePrivilege($p)
        if ($e) { throw "could not enable $p (win32 $e)" }
    }
    $sd = New-Object Security.AccessControl.RawSecurityDescriptor $AdminOnlySddl
    $bytes = New-Object byte[] $sd.BinaryLength
    $sd.GetBinaryForm($bytes, 0)
    $e = [SbOffboardNative]::SetOwnerAndDacl($item.FullName, $bytes)
    if ($e) { throw "could not take over $path (win32 $e)" }
}

function Remove-TreeTakenOver([string]$path) {
    # The bootstrap's no-follow walk, for a tree administrators may be kept out of: an entry that can't be listed or deleted
    # is taken over first (Set-AdminOnlyItem). A link is never taken over or entered: it's removed AS a link (its
    # parent taken over if that's what it needs), its target untouched.
    try { $item = Get-Item -LiteralPath $path -Force -ErrorAction Stop } catch [Management.Automation.ItemNotFoundException] { return }
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        $unlink = { if ($item.PSIsContainer) { [IO.Directory]::Delete($item.FullName, $false) } else { [IO.File]::Delete($item.FullName) } }
        try { & $unlink } catch { Set-AdminOnlyItem (Split-Path -Parent $item.FullName); & $unlink }
        return
    }
    if ($item.PSIsContainer) {
        $children = try { @(Get-ChildItem -LiteralPath $item.FullName -Force -ErrorAction Stop) } catch {
            Set-AdminOnlyItem $item.FullName
            @(Get-ChildItem -LiteralPath $item.FullName -Force -ErrorAction Stop)
        }
        foreach ($c in $children) { Remove-TreeTakenOver $c.FullName }
        $remove = { $item.Attributes = [IO.FileAttributes]::Directory; [IO.Directory]::Delete($item.FullName, $false) }
    } else {
        $remove = { $item.Attributes = [IO.FileAttributes]::Normal; [IO.File]::Delete($item.FullName) }
    }
    try { & $remove } catch { Set-AdminOnlyItem $item.FullName; & $remove }
}

function Stop-OffboardAccount([string]$sid) {
    # Step stopped: every task that runs as the account disabled (so nothing starts it again) and stopped, then its
    # processes, until none is left, within $AccountStopSeconds.
    $tasks = @(Get-AccountTasks $sid)
    foreach ($t in $tasks) {
        Disable-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -ErrorAction Stop | Out-Null
        Stop-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -ErrorAction SilentlyContinue
    }
    $end = (Get-Date).AddSeconds($AccountStopSeconds)
    while ($true) {
        $ids = @(Get-AccountProcessIds $sid)
        if (-not $ids.Count) { return "$($tasks.Count) task(s) disabled and stopped; nothing runs as the account" }
        if ((Get-Date) -gt $end) { throw "$($ids.Count) process(es) still run as the account after $AccountStopSeconds s" }
        foreach ($id in $ids) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Seconds 3
    }
}

function Remove-OffboardTasks([string]$sid) {
    # Step task: every task that runs as the account, unregistered.
    $names = @()
    foreach ($t in @(Get-AccountTasks $sid)) {
        Unregister-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -Confirm:$false -ErrorAction Stop
        $names += "$($t.TaskPath)$($t.TaskName)"
    }
    return "unregistered: $(if ($names.Count) { $names -join ', ' } else { 'none left' })"
}

function Remove-OffboardWorkers([string]$root, [string]$sid, [string]$account) {
    # Step workers: the host's own workers folder whole (B-127, <root>\<account>); before B-127, this account's folders
    # under the shared root, found again now by owner, and its grant on the root.
    if ($root -and (Split-Path -Leaf $root.TrimEnd('\')) -ieq $account) {
        if (-not (Test-Path -LiteralPath $root)) { return "no workers folder at $root" }
        if ((Get-Item -LiteralPath $root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "$root became a link: stopped" }
        Remove-TreeTakenOver $root
        return "removed its workers folder $root"
    }
    if ($root -and (Test-Path -LiteralPath $root)) {
        if ((Get-Item -LiteralPath $root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "$root became a link: stopped" }
    }
    $w = Get-OffboardWorkerFolders $root $sid
    foreach ($n in @($w.owned)) { Remove-TreeTakenOver (Join-Path $root $n) }
    return "removed $(@($w.owned).Count) worker folder(s) under $root; $(Remove-SidFromWorkersRoot $root $sid)"
}

function Remove-SidFromWorkersRoot([string]$root, [string]$sid) {
    # install.ps1 granted the account full control on the shared workers root, inherited by every folder below it:
    # that grant is removed from the root, and the change propagates to the inherited copies. Two layers keep the walk
    # from leaving the root (u64-security 35686, sbworkerhost-project 35687): propagation goes through real folders
    # only, never a junction (a standard account can make junctions, not symbolic links; a test holds it), and this
    # runs only AFTER the account's own top-level entries have left the root: deleted (Remove-OffboardWorkers, a host
    # from before B-127) or moved into its own folder (Move-HostWorkers, B-127; a link it made at the top is left there
    # and reported, so propagation passes it by). It can still have made a junction inside another host's folder (the
    # shared root's grant gave it write there), which is why the first layer is the one that matters. Keep both calls
    # after their deletion or move.
    if (-not $root -or -not (Test-Path -LiteralPath $root -PathType Container)) { return 'no workers root' }
    if ((Get-Item -LiteralPath $root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "$root became a link: stopped" }
    $raw = New-Object Security.AccessControl.RawSecurityDescriptor (Get-DaclSddl $root)
    $removed = 0
    for ($i = $raw.DiscretionaryAcl.Count - 1; $i -ge 0; $i--) {
        $ace = $raw.DiscretionaryAcl[$i]
        if ($ace -is [Security.AccessControl.KnownAce] -and $ace.SecurityIdentifier.Value -ceq $sid -and
            -not $ace.IsInherited) { $raw.DiscretionaryAcl.RemoveAce($i); $removed++ }
    }
    if (-not $removed) { return 'the workers root grants it nothing' }
    Set-DaclSddl $root $raw.GetSddlForm([Security.AccessControl.AccessControlSections]::Access)
    return "its grant on $root removed"
}

$OffboardScanMax = 200000   # entries the leftovers check reads under each tree; reaching it is reported

function Find-SidInTree([string]$root, [string]$sid) {
    # Leftovers (host-offboarding.md section 7): every entry under $root whose owner or ACL names $sid, by a no-follow
    # walk (a link isn't entered and isn't read). @{ count; paths (the first 20); unreadable; capped }.
    $r = @{ count = 0; paths = @(); unreadable = 0; capped = $false }
    if (-not $root -or -not (Test-Path -LiteralPath $root -PathType Container)) { return $r }
    $todo = New-Object Collections.Generic.Stack[IO.DirectoryInfo]
    $top = New-Object IO.DirectoryInfo $root
    if ($top.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $r }
    $todo.Push($top)
    $seen = 0
    $check = {
        param($e)
        try {
            $sec = Get-DaclSecurity $e.FullName
            $named = $sec.GetOwner([Security.Principal.SecurityIdentifier]).Value -ceq $sid -or
                @($sec.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]) | Where-Object { $_.IdentityReference.Value -ceq $sid }).Count
            if ($named) { $r.count++; if ($r.paths.Count -lt 20) { $r.paths += $e.FullName } }
        } catch { $r.unreadable++ }
    }
    & $check $top
    while ($todo.Count) {
        $d = $todo.Pop()
        $entries = try { @($d.EnumerateFileSystemInfos()) } catch { $r.unreadable++; @() }
        foreach ($e in $entries) {
            if (++$seen -gt $OffboardScanMax) { $r.capped = $true; return $r }
            if ($e.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
            & $check $e
            if ($e -is [IO.DirectoryInfo]) { $todo.Push($e) }
        }
    }
    return $r
}

function Invoke-OffboardIsolationCheck([string]$account) {
    # u64-security's isolation check once more for the account (section 7), while it still exists (the check finds it
    # by name), from the updater's admin-only folder, never the host's. @{ exec; info }, -1 when it couldn't run. Paths
    # are shown here only, as at install.
    $dir = Join-Path $SbRoot 'engine-update'
    $check = Join-Path $dir 'Get-WorkerIsolationHits.ps1'
    if (-not (Test-Path -LiteralPath $check -PathType Leaf) -or (Test-UserWritable $dir)) {
        Say 'the isolation check isn''t on this PC yet (it comes with bootstrap -EngineUpdater from this release): not run'
        return @{ exec = -1; info = -1 }
    }
    try {
        . $check
        $hits = @(Get-WorkerIsolationHits -Account $account)
        $exec = @($hits | Where-Object { $_.Severity -eq 'exec' })
        foreach ($h in $exec) { Say "  ISOLATION: $($h.Kind) $($h.Path): $($h.Why)" }
        return @{ exec = $exec.Count; info = @($hits | Where-Object { $_.Severity -ne 'exec' }).Count }
    } catch {
        Say "ISOLATION CHECK FAILED: $(Get-SafeNote $_.Exception.Message)"
        return @{ exec = -1; info = -1 }
    }
}

function Get-OffboardAclLeftovers([string]$sid, [string]$root) {
    # Pure on its scans: the leftover codes for the two trees section 7 names, the paths shown here.
    $l = @()
    foreach ($tree in @(@{ name = 'strugglebus'; path = $SbRoot }, @{ name = 'workers'; path = $root })) {
        $s = Find-SidInTree $tree.path $sid
        foreach ($p in $s.paths) { Say "  still names it: $p" }
        if ($s.count) { $l += "acl-or-owner:$($tree.name):$($s.count)" }
        if ($s.unreadable) { $l += "acl-unreadable:$($tree.name):$($s.unreadable)" }
        if ($s.capped) { $l += "acl-scan-capped:$($tree.name)" }
    }
    return $l
}

function Write-FileReplacing([string]$path, [string]$text) {
    # The file's new text written beside it and swapped in, so a reader never sees half of it.
    $tmp = "$path.offboard-tmp"
    [IO.File]::WriteAllText($tmp, $text, (New-Object Text.UTF8Encoding($false)))
    [IO.File]::Replace($tmp, $path, [NullString]::Value)   # no backup ($null would be passed as '')
}

function Update-OffboardMachineRecords([string]$account, [string]$homeDir) {
    # Step machine-records: this host taken out of the SYSTEM updater's records; its saved pre-flip ACLs deleted.
    $eu = Join-Path $SbRoot 'engine-update'
    $done = @()
    foreach ($n in @(Get-OffboardMachineRecordNames $account $homeDir)) {
        $p = Join-Path $eu $n
        if ($n -like 'acl-before-flip-*') { Remove-Item -LiteralPath $p -Force -ErrorAction Stop; $done += $n; continue }
        $text = [IO.File]::ReadAllText($p)
        $new = if ($n -eq 'settings.json') { Remove-JsonHostHome $text $homeDir } else { Remove-JsonHostEntry $text $account }
        Write-FileReplacing $p ($new + "`n")
        $done += $n
    }
    return "updated: $(if ($done.Count) { $done -join ', ' } else { 'none named this host' })"
}

function Remove-OffboardProfile([string]$sid) {
    # Step profile: the account's profile, folder and registry, by SID. A loaded one is left for a reboot, which this
    # never does by itself (left: profile-loaded).
    $p = @(Get-CimInstance Win32_UserProfile -ErrorAction Stop | Where-Object { $_.SID -ceq $sid })
    if (-not $p.Count) { return 'no profile' }
    if ($p[0].Loaded) { return @{ outcome = 'skipped'; note = "$($p[0].LocalPath) is loaded: it goes after a reboot"; left = 'profile-loaded' } }
    Remove-CimInstance -InputObject $p[0] -ErrorAction Stop
    return "removed $($p[0].LocalPath)"
}

function Remove-OffboardRights([string]$sid, [string]$account) {
    # Step user-rights: the SID out of every user right (LsaRemoveAccountRights, as the VM's orphan clean-up did), read
    # back; and the account's entry hiding it from the sign-in screen.
    Initialize-OffboardNative
    $s = New-Object Security.Principal.SecurityIdentifier $sid
    $b = New-Object byte[] $s.BinaryLength
    $s.GetBinaryForm($b, 0)
    $e = [SbOffboardNative]::RemoveAllRights($b)
    if ($e -and $e -ne 2) { throw "could not remove its user rights (win32 $e)" }
    $still = @(Get-RightsNamingSid $sid)
    if ($still.Count) { throw "user rights still name it: $($still -join ', ')" }
    if (Get-ItemProperty -LiteralPath $UserListKey -Name $account -ErrorAction SilentlyContinue) {
        Remove-ItemProperty -LiteralPath $UserListKey -Name $account -ErrorAction Stop
    }
    return 'in no user right; off the sign-in screen''s list'
}

function Remove-OffboardAccount([string]$account, [string]$sid) {
    # Step account: the local user, by SID, only if it still has this name; then the record the bootstrap wrote.
    $u = Get-LocalUser -SID $sid -ErrorAction SilentlyContinue
    if ($u) {
        if ($u.Name -cne $account) { throw "that SID is now $($u.Name), not ${account}: stopped" }
        Remove-LocalUser -SID $sid -ErrorAction Stop
    }
    Remove-Item -LiteralPath (Get-AccountRecordPath $account) -Force -ErrorAction Stop
    return "removed $account and its record"
}

function Get-OffboardLeftovers([string]$account, [string]$sid, [string]$homeDir, [string]$root, [bool]$profileLoaded, $isolation) {
    # Step 7, the leftovers check: what of this host is still on the PC (read-only). Empty is clean. Credential
    # Manager entries live in the profile and go with it: the report says so rather than claim them.
    $l = @()
    if (Get-LocalUser -SID $sid -ErrorAction SilentlyContinue) { $l += 'account' }
    if (Test-Path -LiteralPath (Get-AccountRecordPath $account)) { $l += 'account-record' }
    if (Test-Path -LiteralPath $homeDir) { $l += 'home' }
    $own = $root -and (Split-Path -Leaf $root.TrimEnd('\')) -ieq $account
    if (($own -and (Test-Path -LiteralPath $root)) -or @((Get-OffboardWorkerFolders $root $sid).owned).Count) { $l += 'workers' }
    if (@(Get-AccountTasks $sid).Count) { $l += 'tasks' }
    if (@(Get-AccountProcessIds $sid).Count) { $l += 'processes' }
    if (-not $profileLoaded -and @(Get-CimInstance Win32_UserProfile -ErrorAction SilentlyContinue | Where-Object { $_.SID -ceq $sid }).Count) { $l += 'profile' }
    if (@(Get-RightsNamingSid $sid).Count) { $l += 'user-rights' }
    if (Get-ItemProperty -LiteralPath $UserListKey -Name $account -ErrorAction SilentlyContinue) { $l += 'sign-in-list' }
    if (@(Get-OffboardMachineRecordNames $account $homeDir).Count) { $l += 'machine-records' }
    $l += @(Get-OffboardAclLeftovers $sid $(if ($own) { Split-Path -Parent $root.TrimEnd('\') } else { $root }))
    $exec = [int](Get-JsonField $isolation 'exec')
    if ($null -eq $isolation -or $exec -lt 0) { $l += 'isolation-unchecked' } elseif ($exec) { $l += "isolation-exec:$exec" }
    return $l
}

$OffboardFindingCodes = @('in-sync', 'differs', 'no-remote-ref', 'detached', 'possibly-unsaved:no-git',
    'possibly-unsaved:git-file', 'possibly-unsaved:head-unreadable', 'possibly-unsaved:no-local-tip',
    'refused:folder-is-a-link', 'refused:git-is-a-link', 'refused:refs-is-a-link', 'refused:a-link', 'refused:too-big',
    'refused:too-many-refs')

function ConvertTo-OffboardFindingCode([string]$finding) {
    # Pure: a finding as one of a fixed set of codes, for the report and the bus. Get-OffboardGitRefs's own refusals
    # carry a detail after them (a-link:refs/heads, too-big:HEAD), and an unexpected exception's message can name a
    # path, so only the first two words are kept, and anything not in the set is refused:other (sbworkerhost-project
    # 35811). The full text is shown on the admin's console only.
    $parts = $finding.Split(':')
    $code = if ($parts.Count -ge 2) { "$($parts[0]):$($parts[1])" } else { $finding }
    if ($OffboardFindingCodes -ccontains $code) { return $code }
    return 'refused:other'   # the one catch-all, as the bus takes it (bus PR 300's FINDINGS)
}

function Get-OffboardUnsavedSummaries($unsaved) {
    # Pure: each folder whose work is discarded, for the report and the bus's unsaved-work steps: B-30a's fields and
    # their source, never file names, diffs or content (u64-security 35408). The admin's file-only read can't know the
    # remote's address or count uncommitted files, so its summaries don't claim them.
    $out = @()
    foreach ($u in @($unsaved | Where-Object { $_ })) {
        $s = [ordered]@{ folder = "$(Get-JsonField $u 'folder')" }
        $finding = Get-JsonField $u 'finding'
        if ($null -ne $finding) {
            $s['source'] = 'admin-checked'
            $s['finding'] = ConvertTo-OffboardFindingCode "$finding"   # a fixed code, never the reader's text
            if ("$(Get-JsonField $u 'branch')") { $s['branch'] = "$(Get-JsonField $u 'branch')" }
            if ("$(Get-JsonField $u 'local')") { $s['head'] = "$(Get-JsonField $u 'local')" }
        } elseif ((Get-JsonField $u 'unchecked') -eq $true) {
            $s['source'] = 'host-reported'
            $s['unchecked'] = $true   # the host couldn't check it: nothing more is claimed
        } else {
            $s['source'] = 'host-reported'
            foreach ($k in 'remote', 'branch', 'head') { if ("$(Get-JsonField $u $k)") { $s[$k] = "$(Get-JsonField $u $k)" } }
            $ids = @(@(Get-JsonField $u 'unpushed') | Where-Object { $_ })
            $s['unpushed_count'] = [Math]::Max($ids.Count, [int](Get-JsonField $u 'unpushed_count'))
            $s['unpushed'] = $ids
            $s['uncommitted_count'] = [int](Get-JsonField $u 'uncommitted')
        }
        $out += $s
    }
    return $out
}

function ConvertTo-OffboardReportBytes($report) {
    # Pure: the report file's exact bytes (UTF-8, LF). No secrets are ever put in it.
    $text = ((ConvertTo-Json $report -Depth 8) -replace "`r`n", "`n") + "`n"
    return (New-Object Text.UTF8Encoding($false)).GetBytes($text)
}

function Get-OffboardReportCode([byte[]]$bytes) {
    # Pure: the confirmation code: the first 8 hex digits, in capitals (the bus's form), of the SHA-256 of the report's
    # bytes. The App recomputes it from the file it imports, and the human compares it with what this printed.
    $hash = [Security.Cryptography.SHA256]::Create().ComputeHash($bytes)
    return (-join ($hash[0..3] | ForEach-Object { $_.ToString('X2') }))
}

function Invoke-OffboardRemoval($facts, $plan) {
    # The eight local-removal steps in order, each with its outcome; after a failure the rest are skipped. Then the
    # leftovers check, and the report (written whatever happened) with its confirmation code.
    $account = "$($facts.record.account)"
    $sid = "$($facts.record.sid)"
    $report = [ordered]@{ v = 1; account = $account; sid = $sid; home = $facts.home; workers_root = $facts.workers_root
                          mode = 'normal'; host_reported = $plan.host_reported; unsaved = @(Get-OffboardUnsavedSummaries $plan.unsaved)
                          local_removal = @(); leftovers = @(); left = @($plan.left); isolation = $null
                          credential_manager = 'in the profile: removed with it (or after a reboot, if the profile was loaded)'
                          written_at = '' }
    $steps = [ordered]@{
        'stopped' = { Stop-OffboardAccount $sid }
        'task' = { Remove-OffboardTasks $sid }
        'workers' = { Remove-OffboardWorkers $facts.workers_root $sid $account }
        'home' = { Remove-TreeTakenOver $facts.home; "removed $($facts.home)" }
        'machine-records' = { Update-OffboardMachineRecords $account $facts.home }
        'profile' = { Remove-OffboardProfile $sid }
        'user-rights' = { Remove-OffboardRights $sid $account }
        'account' = { Remove-OffboardAccount $account $sid }
    }
    $failed = $false
    $profileLoaded = $false
    $isolation = $null
    try {
        $i = 0
        foreach ($code in @($steps.Keys)) {
            $i++
            $entry = [ordered]@{ detail = $code; outcome = 'skipped'; note = 'not run: an earlier step failed' }
            if ($code -eq 'account' -and -not $failed) {
                $isolation = Invoke-OffboardIsolationCheck $account   # while the account still exists (by name)
                $report['isolation'] = [ordered]@{ exec = $isolation.exec; info = $isolation.info }
            }
            if (-not $failed) {
                try {
                    $res = & $steps[$code]
                    if ($res -is [hashtable]) {
                        $entry.outcome = $res.outcome
                        $entry.note = Get-SafeNote $res.note
                        if ($res.ContainsKey('left')) { $report['left'] = @($report['left']) + $res.left; $profileLoaded = $true }
                    } else { $entry.outcome = 'done'; $entry.note = Get-SafeNote "$res" }
                } catch { $entry.outcome = 'failed'; $entry.note = Get-SafeNote $_.Exception.Message; $failed = $true }
            }
            Say "  6.$i ${code}: $($entry.outcome): $($entry.note)"
            $report['local_removal'] = @($report['local_removal']) + @($entry)
        }
        $report['leftovers'] = @(Get-OffboardLeftovers $account $sid $facts.home $facts.workers_root $profileLoaded $isolation)
    } finally {
        $report['written_at'] = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        $dir = Join-Path $SbRoot 'offboard-reports'
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        $file = Join-Path $dir ("offboard-report-$account-" + (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ') + '.json')
        $bytes = ConvertTo-OffboardReportBytes $report
        [IO.File]::WriteAllBytes($file, $bytes)
        Say "report: $file (no secrets in it)"
        Say "leftovers: $(if (@($report['leftovers']).Count) { @($report['leftovers']) -join ', ' } else { 'none' })"
        Say "CONFIRMATION CODE: $(Get-OffboardReportCode $bytes)  (the App shows the same when it imports the report)"
    }
    if ($failed) { throw 'a removal step failed: see the report; nothing after it ran' }
}

function Invoke-OffboardMode([string]$account, [bool]$discardUnsaved, [bool]$lastHost, [bool]$planOnly, [string]$workersRoot = '', [string]$confirmAccount = '') {
    # B-30: the plan printed first; nothing changes unless it has no problem and the operator confirms with the
    # account's name: typed, or -ConfirmAccount for a script. -Yes never confirms a removal (u64-security 35665.3).
    $facts = Get-OffboardFacts $account $workersRoot
    $plan = New-OffboardPlan $facts $discardUnsaved $lastHost
    Say "removing host account $account (home $($facts.home)); host-reported work: $($plan.host_reported)"
    foreach ($c in @($facts.admin_checked | Where-Object { $_ })) { Say "  admin-checked: $($c.folder): $($c.finding) $($c.branch) $($c.local)" }
    foreach ($w in @($facts.host_reported | Where-Object { $_ })) { Say "  host-reported: $($w.folder): $($w.branch) $($w.head) unpushed $($w.unpushed_count), uncommitted $($w.uncommitted)" }
    $i = 0
    foreach ($s in $plan.steps) { $i++; Say "  step 6.$i $($s.code): $($s.what)" }
    Say "  left as they are: $($plan.left -join ', ')"
    foreach ($p in $plan.problems) { Say "  PROBLEM: $p" }
    if ($plan.problems.Count) { throw "nothing changed: $($plan.problems.Count) problem(s) above" }
    if ($planOnly) { Say 'plan only: nothing changed'; return }
    if ($lastHost) { throw 'not built yet: -LastHost (the machine''s updater and pins) comes later; nothing changed' }
    $typed = if ($confirmAccount) { $confirmAccount } else { Read-Host "[bootstrap] to remove this host, type its account name ($account); anything else stops" }
    if ($typed -cne $account) { throw 'not confirmed: nothing changed' }
    Invoke-OffboardRemoval $facts $plan
}

if ($MyInvocation.InvocationName -eq '.') { return }

if ($Offboard -and ($DataFile -or $EngineUpdater)) { throw '-Offboard goes alone: no data file, no -EngineUpdater' }
if (($DiscardUnsaved -or $LastHost -or $PlanOnly -or $WorkersRoot -or $ConfirmAccount) -and -not $Offboard) { throw '-DiscardUnsaved, -LastHost, -PlanOnly, -WorkersRoot and -ConfirmAccount go with -Offboard' }
if ($Offboard -and $Yes) { throw '-Yes never confirms a removal: type the account''s name when asked, or give -ConfirmAccount <name>' }
if ($EngineUpdater -and $DataFile) { throw '-EngineUpdater takes no data file: it changes only the machine''s updater and its tools key' }
if ($HostHome -and -not $EngineUpdater) { throw '-HostHome goes with -EngineUpdater' }
if ($AdminOwnedHome -and -not $EngineUpdater) { throw '-AdminOwnedHome goes with -EngineUpdater' }
if ($PerAccountWorkers -and -not $EngineUpdater) { throw '-PerAccountWorkers goes with -EngineUpdater' }
if (-not $EngineUpdater -and -not $Offboard -and -not $DataFile) { throw 'give the App''s data file: bootstrap.ps1 -DataFile .\sbhost-enrol.json' }
if (-not (Test-Windows11)) { throw 'this needs Windows 11' }
if (-not (Test-Elevated)) { throw 'run this as administrator (right-click PowerShell, Run as administrator)' }
if (-not (Test-Path -LiteralPath $Keygen -PathType Leaf)) { throw "Windows' own ssh-keygen is missing ($Keygen): add the optional feature OpenSSH Client" }
if ($EngineUpdater) { Invoke-EngineUpdaterMode $HostHome ([bool]$Yes) ([bool]$AdminOwnedHome) ([bool]$PerAccountWorkers); return }
if ($Offboard) { Invoke-OffboardMode $Offboard ([bool]$DiscardUnsaved) ([bool]$LastHost) ([bool]$PlanOnly) $WorkersRoot $ConfirmAccount; return }
$bytes = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $DataFile).Path)
$SB = Read-SbData $bytes -SingleSigner:$SingleSigner
Say "data file from device $($SB.device), $($SB.written_at), for host $($SB.host_prefix) on $($SB.bus_url)"
Say "data file digest: $(Get-FileDigest $bytes)"
foreach ($line in $SB.signers) { Say "signer: $(Get-SignerFingerprint $line)" }
Say 'compare these with what the App shows for this host.'
if (-not $Yes) { Read-Host '[bootstrap] press Enter to continue, or close this window to stop' | Out-Null }
$mode = Read-SignInMode $SignIn $Yes                    # asked now, so the rest runs unattended up to the sign-ins
Test-StrayGitConfig

$work = New-AdminOnlyFolder (Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) ('strugglebus\bootstrap-' + [guid]::NewGuid().ToString('n')))
# The work folder (a git mirror and staged copies of the release) is removed at the end, whether the run succeeds or
# fails (u64-security, #humans 29403: tonight's DevBox runs left three). The host runs from its own home, never this.
try {
    $tools = Install-Prereqs $SB.engines $work              # step 2
    $verified = Get-VerifiedRelease $tools.git $work        # step 3
    Say "verified host code staged at $($verified.stage)"
    Protect-SbRoot
    $password = New-RandomPassword
    $account = New-HostAccount $SB.host_prefix $password    # step 4
    Grant-BatchLogon $account.SID.Value
    Write-PinnedFiles $SB                                    # step 5
    Invoke-Install $tools.pwsh $verified.stage $work $SB $account.Name $password $tools   # step 6
    $hostHome = Join-Path $SbRoot "host\$($account.Name)"
    Write-ReleaseRecord $hostHome $verified.release
    Install-EngineUpdateTask $verified.stage                                         # before the isolation check sees it
    Invoke-IsolationCheck $verified.stage $account.Name $hostHome (Join-Path $BootstrapWorkersRoot $account.Name)   # step 11, straight after the install
    # Steps 8 and 7 run AS the account, which is an interactive logon (CreateProcessWithLogonW), so they come before
    # the denials; the finally applies the denials even when the enrolment or a sign-in fails. Enrolment first: the
    # App's code lasts 15 minutes, and the sign-ins take as long as the operator needs (on the test VM they outlasted it).
    try {
        $enrolled = Invoke-Enrol $tools.python $hostHome $account.Name $password $bytes $DataFile   # step 8
        Show-SignInKey $tools.python $hostHome $account.Name $password               # spec 4a
        Invoke-SignIn $account.Name $password $SB.engines $tools $mode               # step 7
        Show-SignInResult $tools.python $hostHome $account.Name $password
        Test-StrayGitConfig -Remove
    } finally {
        $password = $null
        Set-HostLogonRights $account.SID.Value                                       # step 7's denials
    }
    Start-Host $tools.python $hostHome                                                  # step 9
    Say "enrolled as $($enrolled.identity). CONFIRMATION CODE: $($enrolled.code)"
    Say 'In the App, compare this code with the one it shows for this host, then approve the host into the fleet.'
    Say 'Until then the host waits in "needs-fleet" and takes no work (step 10).'
    Say 'Note: this account''s password exists nowhere. A reinstall sets a new one, which makes the saved sign-ins and'
    Say 'secrets unreadable (DPAPI): a reinstall means signing in to the engines and enrolling again.'
    Remove-DataFileOffer $DataFile $Yes                                              # step 12
} finally {
    Remove-WorkFolder $work
}
