# Updates the machine-wide agent programs (GitHub Copilot CLI, Claude Code) that worker hosts on dedicated accounts
# run. Run as SYSTEM by the scheduled task StrugglebusEngineUpdate, which the bootstrap registers (elevated), from an
# admin-only copy in C:\ProgramData\strugglebus\engine-update. Windows PowerShell 5.1.
#
# Why the machine and not the host (#humans 29443): a dedicated host's account is a standard user and the tools are in
# Program Files, so it can't update them, and it mustn't be able to change its own tools. u64-security's conditions
# (#humans 29444), each kept here:
#   1. winget by full path, Microsoft-signed, fixed ids, machine scope; NOTHING read from files the account can write,
#      apart from whether each host is busy (a host that lies only swaps a tool under its own worker).
#   2. After the upgrade, before the permission reset and before anything runs it: the new exe must carry a valid
#      Authenticode signature from the pinned organisation. If not, the package folder is restored from the copy taken
#      before, and the failure is reported as publisher-mismatch (or signature-invalid).
#   3. The result goes to engine-update\result.json, which only administrators and SYSTEM can write; hosts read it.
#   4. Only inside the window, and only when no host on this PC is running or holding a task. Admission stays CLOSED
#      from before the idle check until every tool is checked or restored (prox-manager, #humans 29445-29453;
#      u64-security 29455): the marker engine-update\updating.json is written first and kept fresh as a heartbeat,
#      and hosts take no new task while it EXISTS. Only a run that finishes safely removes it. A run that dies
#      leaves it, the hosts report engine-update-interrupted, and the next run (the window, or the hourly trigger)
#      recovers first: no installer left running, every tool checked, any failure restored from its backup.
#      One run at a time (a global mutex), and the host account can't start the task (#humans 29458/29459).
#   5. Each outcome becomes a host event (the host logs it from the result): tool-updated or tool-update-failed.
#   6. The task: SYSTEM, one fixed action, no arguments.
$ErrorActionPreference = 'Stop'

$SbRoot = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'strugglebus'
$Here = Join-Path $SbRoot 'engine-update'
$ResultFile = Join-Path $Here 'result.json'
$WingetPackages = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'WinGet\Packages'
$WingetLinks = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'WinGet\Links'
# The engines' WEEKLY window (B-119; Chris, #humans 40410: "not nightly, weekly"): fixed here, inside the signed
# release, never read from a host's config or any file an account can write. Changing it is a new signed serial.
# 04:00, after the hosts' 03:00 release apply; the task's existing daily 04:00 trigger (repeating every 15 minutes)
# starts it, so the bootstrap and the task stay as they are.
$EngineDay, $EngineStart, $EngineMinutes = 'Sunday', '04:00', 120
$Marker = Join-Path $Here 'updating.json'
# Asked of the PC's long-lived agent sessions when an engine they run is about to be updated (strugglebus-work 40414):
# SYSTEM's own file in this admin-only folder, which everyone may read and no account may write. A launcher that
# sees it exits its session; it relaunches only once this file AND the marker are gone. Nothing is ever read back
# from an agent: SYSTEM finds who holds an engine itself (Get-EngineHolders), and never stops or signals anything.
$ExitRequest = Join-Path $Here 'exit-request.json'
$ExitWaitSeconds = 900                        # how long the window waits for sessions to let go of an engine
$MaintStartedId, $MaintEngineId, $MaintFinishedId = 4616, 4617, 4618   # Application log, this task's own source
$BusyFreshSeconds = 900                       # a host's status.json older than this has no live workers
# The most this task reads of a file in a host's home (Read-HomeFile): the tool list, its signature (the host's own
# cap, signing.MAX_SIG_BYTES) and status.json (1.6 KB on the VM, 3 Dec).
$ToolsListMax, $ToolsSigMax, $StatusMax = 64KB, 16KB, 1MB
$SettleSeconds = 30                           # longer than a host's loop (poll_seconds 10) plus a claim in flight
$WaitIdleSeconds = 600                        # how long the marker is held waiting for hosts to empty
$BeatSeconds = 30                             # the marker's heartbeat while a run is alive
$WingetTimeoutSeconds = 900                   # one winget call; then it is killed with its children
$WaitInstallersSeconds = 900                  # recovery waits this long for a dead run's installers to stop
$InstallerProcesses = @('winget', 'WindowsPackageManagerServer')
$Engines = @(
    @{ tool = 'ghcp'; id = 'GitHub.Copilot'; exe = 'copilot.exe'; org = 'GitHub, Inc.' },
    @{ tool = 'claude'; id = 'Anthropic.ClaudeCode'; exe = 'claude.exe'; org = 'Anthropic, PBC' }
)

function Test-EngineWindow([datetime]$now, [string]$day = $EngineDay, [string]$start = $EngineStart, [int]$minutes = $EngineMinutes) {
    # Pure: is the local time inside the weekly window, [start, start + minutes) on $day? Never across midnight.
    if ($now.DayOfWeek.ToString() -cne $day) { return $false }
    $s = [TimeSpan]::ParseExact($start, 'hh\:mm', [Globalization.CultureInfo]::InvariantCulture).TotalMinutes
    $t = $now.TimeOfDay.TotalMinutes
    return ($t -ge $s) -and ($t -lt [Math]::Min($s + $minutes, 1440))
}

function Get-OrgFromSubject($subject) {
    # Pure: the subject's one O= field, read from the decoded name (one field per line), not a search of the string:
    # an "O=" inside a CN or OU stays inside it (u64-security, #humans 29540). $null when there is none, more than
    # one, or the name doesn't parse. Takes the certificate's SubjectName, or its Subject string.
    try {
        $dn = if ($subject -is [Security.Cryptography.X509Certificates.X500DistinguishedName]) { $subject }
              else { New-Object Security.Cryptography.X509Certificates.X500DistinguishedName("$subject") }
    } catch { return $null }
    $orgs = @(($dn.Decode([Security.Cryptography.X509Certificates.X500DistinguishedNameFlags]::UseNewLines) -split '\r?\n') |
            Where-Object { $_ -clike 'O=*' })
    if ($orgs.Count -ne 1) { return $null }
    $v = $orgs[0].Substring(2)
    if ($v.Length -ge 2 -and $v.StartsWith('"') -and $v.EndsWith('"')) { $v = $v.Substring(1, $v.Length - 2).Replace('""', '"') }
    return $v
}

function Get-PublisherProblem($status, $subject, [string]$org) {
    # Pure: why a signature isn't the pinned publisher's, as a host event reason, or $null. The O= value and the pin
    # are compared ORDINALLY, both normalized to NFC (u64-security 33599): PowerShell's -ceq is culture-aware, which
    # also equates strings that differ by an ignorable character. NFC only joins a letter and its accent (a decomposed
    # name, as some tools write it), never two different names.
    if ("$status" -ne 'Valid') { return 'signature-invalid' }
    $got = Get-OrgFromSubject $subject
    if (-not $got -or -not $org -or -not [string]::Equals($got.Normalize([Text.NormalizationForm]::FormC),
            $org.Normalize([Text.NormalizationForm]::FormC), [StringComparison]::Ordinal)) { return 'publisher-mismatch' }
    return $null
}

$ToolVersionRe = '^[0-9]+(\.[0-9]+){1,3}(-[0-9A-Za-z.]+)?$'

function Get-ShowVersion([string]$showOutput) {
    # Pure: the "Version:" line of `winget show --id <id> --exact --source winget`, the newest the source offers.
    # (As SYSTEM, `winget list` can't see a portable install made by an administrator; `show` works, 29 Nov.)
    foreach ($ln in [regex]::Split("$showOutput", '[\r\n]+')) {
        if ($ln -notmatch '^\s*Version:\s*v?(\S+)\s*$') { continue }
        $v = $Matches[1]   # kept before the next -match, which replaces $Matches
        if ($v -match $ToolVersionRe) { return $v }
    }
    return $null
}

function Test-Newer([string]$candidate, [string]$installed) {
    # Pure: is $candidate a higher version than $installed? By the numeric parts; a suffix (-2) breaks a tie upward.
    function Split-V([string]$v) { $n, $s = $v -split '-', 2; return @(([version]($n + ('.0' * [Math]::Max(0, 3 - ($n -split '\.').Count)))), "$s") }
    if ($candidate -notmatch $ToolVersionRe -or $installed -notmatch $ToolVersionRe) { return $false }
    $c, $i = (Split-V $candidate), (Split-V $installed)
    if ($c[0] -ne $i[0]) { return $c[0] -gt $i[0] }
    return [string]::CompareOrdinal($c[1], $i[1]) -gt 0
}

function Get-InstalledVersion([string]$id) {
    # The version winget recorded at install, in HKLM's uninstall entry: only administrators and SYSTEM can write it.
    # A CROSS-CHECK only: a restore puts the old files back but not this entry (the test VM, 29 Nov: HKLM 1.0.117, the
    # restored program 1.0.116), so it can say a tool is current when it isn't.
    $key = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$($id)_Microsoft.Winget.Source_8wekyb3d8bbwe"
    $v = (Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue).DisplayVersion
    if ("$v" -match $ToolVersionRe) { return "$v" }
    return $null
}

function Get-FileToolVersion([string]$productVersion) {
    # Pure: a program's own product version as a tool version (2.1.332.0 -> 2.1.332: a fourth part of 0 is Windows'
    # padding), or $null.
    $v = "$productVersion".Trim() -replace '^(\d+\.\d+\.\d+)\.0$', '$1'
    if ($v -match $ToolVersionRe) { return $v }
    return $null
}

function Get-ToolVersion($engine) {
    # The version of the program as it is now: the product version of the file the link points to, the same file the
    # signature check reads (u64-security, #humans 29620). HKLM's entry is only compared with it (Get-InstalledVersion).
    $target = Get-LinkTarget (Join-Path $WingetLinks $engine.exe)
    if (-not $target -or -not (Test-Path -LiteralPath $target -PathType Leaf)) { return $null }
    return Get-FileToolVersion (Get-Item -LiteralPath $target).VersionInfo.ProductVersion
}

function Test-ReparseFree([string]$root, [string]$path) {
    # Is every component from $root down to $path, both included, an ordinary folder or file: none a junction, a
    # symbolic link or any other reparse point? $false too when one is missing or $path isn't under $root.
    $p, $top = $path.TrimEnd('\'), $root.TrimEnd('\')
    while ($true) {
        try { $item = Get-Item -LiteralPath $p -Force -ErrorAction Stop } catch { return $false }
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
        if ($p -ieq $top) { return $true }
        $parent = Split-Path -Path $p -Parent
        if (-not $parent -or $parent -eq $p -or $parent.Length -lt $top.Length) { return $false }
        $p = $parent
    }
}

function Read-HomeFile([string]$homeDir, [string]$rel, [int]$max) {
    # A file in a host's home, read by SYSTEM. The home is its account's to write (and an owner-account host's is in
    # that person's profile), so the account could point the path at any file on the machine, or make it huge
    # (u64-security 33617). Its bytes, or $null: refused when any component from the home down is a reparse point,
    # when the file is over $max, or when more than $max bytes come out of it. Opened to read, sharing reads only.
    $path = Join-Path $homeDir $rel
    if (-not (Test-ReparseFree $homeDir $path)) { return $null }
    try {
        $info = New-Object IO.FileInfo($path)
        if (-not $info.Exists -or $info.Length -gt $max) { return $null }
        $fs = New-Object IO.FileStream($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
        try {
            $buf = New-Object byte[] ($max + 1)
            $n = 0
            while ($n -le $max) {
                $got = $fs.Read($buf, $n, $max + 1 - $n)
                if ($got -le 0) { break }
                $n += $got
            }
        } finally { $fs.Dispose() }
        if ($n -gt $max) { return $null }
        $out = New-Object byte[] $n
        [Array]::Copy($buf, $out, $n)
        return , $out
    } catch { return $null }
}

function Get-BusyHosts([string]$hostRoot, [double]$nowEpoch, [int]$freshSeconds = $BusyFreshSeconds, [string[]]$extraHomes = @()) {
    # The hosts on this PC with a running worker, by folder name. Each host's status.json is READ only: it is the
    # account's file, so a host can lie, but only about itself. Unreadable and fresh means busy: never guess idle.
    # $extraHomes: owner-account hosts' homes from the admin-only settings (B-106), checked the same way.
    $busy = @()
    $dirs = @(Get-ChildItem -LiteralPath $hostRoot -Directory -ErrorAction SilentlyContinue) +
            @($extraHomes | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Container) } | ForEach-Object { Get-Item -LiteralPath $_ })
    foreach ($dir in $dirs) {
        $file = Join-Path $dir.FullName 'state\status.json'
        if (-not (Test-Path -LiteralPath $file)) { continue }
        try {
            # A refused read (a reparse point, too large) is an unreadable one: busy while fresh.
            $bytes = Read-HomeFile $dir.FullName 'state\status.json' $StatusMax
            if ($null -eq $bytes) { throw 'refused' }
            $s = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
        } catch {
            $age = $nowEpoch - ([DateTimeOffset](Get-Item -LiteralPath $file).LastWriteTimeUtc).ToUnixTimeSeconds()
            if ($age -lt $freshSeconds) { $busy += $dir.Name }
            continue
        }
        $updated = 0.0
        [void][double]::TryParse("$($s.updated)", [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$updated)
        # A worker running, or a task claimed and about to start one.
        $holding = @($s.workers).Count + @($s.claims | Where-Object { $_ }).Count
        if (($nowEpoch - $updated) -lt $freshSeconds -and $holding -gt 0) { $busy += $dir.Name }
    }
    return , $busy
}

# --- the winget root's safety: the SAME functions as tools\bootstrap.ps1 (a test keeps them identical) ---------------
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
# --- end of the shared functions --------------------------------------------------------------------------------------

function Get-SystemWinget {
    # The real winget.exe by full path from App Installer's admin-protected folder, Microsoft-signed; as the
    # bootstrap's Get-Winget, but -AllUsers, since SYSTEM has no package registration of its own.
    $pkg = Get-AppxPackage -AllUsers -Name 'Microsoft.DesktopAppInstaller' -ErrorAction SilentlyContinue |
        Sort-Object { [version]$_.Version } -Descending | Select-Object -First 1
    if (-not $pkg) { throw 'winget-missing' }
    $exe = Join-Path $pkg.InstallLocation 'winget.exe'
    $apps = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'WindowsApps'
    if (-not $exe.StartsWith($apps + '\', [StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $exe)) { throw 'winget-missing' }
    $s = Get-AuthenticodeSignature -LiteralPath $exe
    if ($s.Status -ne 'Valid' -or (Get-OrgFromSubject $s.SignerCertificate.SubjectName) -cne 'Microsoft Corporation') { throw 'winget-untrusted' }
    # SYSTEM has no registration of App Installer's runtime dependency, so winget fails with 0xC0000135 (a DLL not
    # found; seen on the test VM, 29 Nov). Its folder goes first on this process's PATH: also in the admin-protected
    # WindowsApps, and Microsoft's.
    $vc = Get-AppxPackage -AllUsers -Name 'Microsoft.VCLibs.140.00.UWPDesktop' -ErrorAction SilentlyContinue |
        Where-Object { "$($_.Architecture)" -eq "$($pkg.Architecture)" } | Sort-Object { [version]$_.Version } -Descending |
        Select-Object -First 1
    if (-not $vc -or -not "$($vc.InstallLocation)".StartsWith($apps + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'winget-runtime-missing' }
    # The PATH is set OUTRIGHT, never kept from the machine: winget and its installers run as SYSTEM, and a
    # user-writable folder anywhere on the machine PATH would let a standard user plant a DLL that SYSTEM loads
    # (u64-security, #humans 29540). This process only; the machine PATH is never touched.
    $env:PATH = Get-SystemPath $vc.InstallLocation
    return $exe
}

function Get-SystemPath([string]$vcLibs) {
    # Pure: the only folders a SYSTEM run searches. All admin-protected.
    $w = ([Environment]::GetFolderPath('Windows'))
    return (@($vcLibs, "$w\System32", $w, "$w\System32\Wbem", "$w\System32\WindowsPowerShell\v1.0") -join ';')
}

function Get-ArchiveSettingsText([string]$current) {
    # Pure: SYSTEM's winget settings with installBehavior.archiveExtractionMethod = "tar", keeping anything else.
    # As SYSTEM, winget's default extractor fails on a zip portable (0x8A15005C, Copilot; the test VM, 29 Nov); tar
    # works (proved there the same night: 1.0.116 -> 1.0.117, the pinned publisher's signature).
    $s = $null
    if ("$current".Trim()) { try { $s = $current | ConvertFrom-Json } catch { $s = $null } }
    if (-not $s) { $s = New-Object PSObject }
    if (-not $s.PSObject.Properties['installBehavior']) { $s | Add-Member -NotePropertyName installBehavior -NotePropertyValue (New-Object PSObject) }
    if ($s.installBehavior.PSObject.Properties['archiveExtractionMethod']) { $s.installBehavior.archiveExtractionMethod = 'tar' }
    else { $s.installBehavior | Add-Member -NotePropertyName archiveExtractionMethod -NotePropertyValue 'tar' }
    return ($s | ConvertTo-Json -Depth 8)
}

function Set-WingetArchiveTar([string]$winget) {
    # The file is SYSTEM's own (its profile, SYSTEM-only), never anything the host account can reach (u64-security,
    # #humans 29447): where `winget settings export` says it reads it, and refused anywhere outside that profile.
    $profileDir = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\config\systemprofile'
    $export = (& $winget settings export 2>&1) -join ''
    $file = $null
    try { $file = [IO.Path]::GetFullPath(($export | ConvertFrom-Json).userSettingsFile) } catch { throw 'winget-settings-unreadable' }
    if (-not $file.StartsWith($profileDir + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'winget-settings-outside-system' }
    $current = if (Test-Path -LiteralPath $file) { [IO.File]::ReadAllText($file) } else { '' }
    $wanted = Get-ArchiveSettingsText $current
    if ($current -ne $wanted) {
        New-Item -ItemType Directory -Force -Path (Split-Path $file) | Out-Null
        [IO.File]::WriteAllText($file, $wanted, [Text.UTF8Encoding]::new($false))
    }
}

function Get-LinkTarget([string]$link) {
    $item = Get-Item -LiteralPath $link -ErrorAction SilentlyContinue
    if (-not $item) { return $null }
    if ($item.LinkType -eq 'SymbolicLink') { return [string](@($item.Target)[0]) }
    return $item.FullName
}

function Get-PackageDir([string]$target, [string]$root = $WingetPackages) {
    # Pure: the winget package folder (root\<package>) holding this file, or $null if it isn't under the root.
    $r = $root.TrimEnd('\') + '\'
    if (-not $target -or -not $target.StartsWith($r, [StringComparison]::OrdinalIgnoreCase)) { return $null }
    $package = $target.Substring($r.Length).Split('\')[0]
    if (-not $package -or $package -eq '..' -or $package -eq '.') { return $null }
    return $r + $package
}

function Get-PackageDirById($engine, [string]$root = $WingetPackages) {
    # Pure: where winget keeps this engine's machine-scope portable package, whether or not its link exists. Built
    # from the script's own fixed id; used to find an engine whose link a failed run removed (the DevBox, 11 Dec).
    return (Join-Path $root ($engine.id + '_Microsoft.Winget.Source_8wekyb3d8bbwe'))
}

function Test-UnderFolder([string]$path, [string]$dir) {
    # Pure: is $path inside $dir (case-insensitive, by whole folder names)?
    if (-not $path -or -not $dir) { return $false }
    return $path.StartsWith($dir.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)
}

function Get-EngineLinkPaths($engine, [string]$dir) {
    # The engine's own link and every other link in the Links folder that points into its package folder: Windows
    # reports a running program by the path it was started from, which is the LINK, not the package (u64-security
    # 40403: ds-fable's and prox-manager's copilot.exe showed as WinGet\Links\copilot.exe).
    $out = @(Join-Path $WingetLinks $engine.exe)
    foreach ($i in @(Get-ChildItem -LiteralPath $WingetLinks -Force -ErrorAction SilentlyContinue)) {
        if ($i.LinkType -ne 'SymbolicLink') { continue }
        if ((Test-UnderFolder ([string](@($i.Target)[0])) $dir) -and ($out -notcontains $i.FullName)) { $out += $i.FullName }
    }
    return , $out
}

function Select-EngineHolders($processes, [string]$dir, [string[]]$links) {
    # Pure: the processes whose image is one of the engine's links or anything inside its package folder.
    # $processes: @{ path; pid; session; account }. Emitted one by one, never as `return , @(...)`: callers pipe it,
    # and a wrapped array arrives as ONE item (the DevBox, 13 Dec: an empty result became a phantom holder).
    $processes | Where-Object {
        $p = [string]$_.path
        $p -and ((Test-UnderFolder $p $dir) -or @($links | Where-Object { [string]::Equals($_, $p, [StringComparison]::OrdinalIgnoreCase) }).Count)
    }
}

function ConvertTo-SafeName([string]$s) {
    # Pure: a name fit for a log line or the bus: letters, digits, . _ - and \ only, at most 64 characters.
    $v = ([regex]::Replace("$s", '[^A-Za-z0-9._\\-]', '_'))
    if ($v.Length -gt 64) { $v = $v.Substring(0, 64) }
    if (-not $v) { return '-' }
    return $v
}

function Format-Holders($holders) {
    # Pure: "image/pid/session/account" for each holder (at most 8), sanitized; '-' for none. Never a command line,
    # which can carry anything (an agent's prompt, a token).
    $h = @($holders)
    if (-not $h.Count) { return '-' }
    $parts = @($h | Select-Object -First 8 | ForEach-Object {
            '{0}/{1}/{2}/{3}' -f (ConvertTo-SafeName (Split-Path -Leaf ([string]$_.path))), [int]$_.pid, [int]$_.session, (ConvertTo-SafeName ([string]$_.account))
        })
    if ($h.Count -gt 8) { $parts += "+$($h.Count - 8)" }
    return ($parts -join ',')
}

function Test-FileLocked([string]$path) {
    # Can this file be opened for exclusive write right now? $true when not: Windows refuses that for a program that
    # is running. A file that doesn't exist isn't locked.
    if (-not $path -or -not (Test-Path -LiteralPath $path -PathType Leaf)) { return $false }
    try {
        $fs = [IO.File]::Open($path, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        $fs.Dispose()
        return $false
    } catch { return $true }
}

function Get-EngineHolders($engine, [string]$dir) {
    # Who holds this engine now: every process started from its package folder or any link into it, plus an
    # exclusive-write test of the program itself (it catches what the process list can't: another reader, a process
    # whose path isn't visible). @{ held; holders }. Found by SYSTEM itself; nothing an agent writes is read.
    $links = Get-EngineLinkPaths $engine $dir
    $procs = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | ForEach-Object {
            @{ path = $_.ExecutablePath; pid = $_.ProcessId; session = $_.SessionId; cim = $_ } })
    $holders = @(Select-EngineHolders $procs $dir $links | ForEach-Object {
            $o = $null
            try { $o = Invoke-CimMethod -InputObject $_.cim -MethodName GetOwner -ErrorAction Stop } catch { $o = $null }
            @{ path = $_.path; pid = $_.pid; session = $_.session; account = $(if ($o -and $o.User) { "$($o.Domain)\$($o.User)" } else { '?' }) }
        })
    $target = Get-LinkTarget (Join-Path $WingetLinks $engine.exe)
    if (-not $target) { $target = Join-Path $dir $engine.exe }
    return @{ held = ($holders.Count -gt 0) -or (Test-FileLocked $target); holders = $holders }
}

function Write-ExitRequest($tools, [long]$deadline) {
    # SYSTEM's own request, in the admin-only folder (40414): which engines, and until when the window waits.
    $body = [ordered]@{ v = 1; window = (Get-Date).ToString('yyyy-MM-dd'); engines = @($tools); deadline_at = $deadline }
    $tmp = Join-Path $Here ('exit-request-' + [guid]::NewGuid().ToString('n') + '.tmp')
    [IO.File]::WriteAllText($tmp, ($body | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $tmp -Destination $ExitRequest -Force
}

function Wait-EnginesFree($engines, [int]$seconds = $ExitWaitSeconds) {
    # Ask the sessions holding any of these engines to exit, and wait up to $seconds for them to. The request is
    # removed again whatever happens; an engine still held then is skipped by Update-OneEngine, never forced.
    $held = @($engines | Where-Object { (Get-EngineHolders $_ (Get-PackageDir (Get-LinkTarget (Join-Path $WingetLinks $_.exe)))).held })
    if (-not $held.Count) { return }
    $deadline = (Get-Date).AddSeconds($seconds)
    Write-ExitRequest @($held | ForEach-Object { $_.tool }) ([DateTimeOffset]$deadline.ToUniversalTime()).ToUnixTimeSeconds()
    try {
        while ($held.Count -and (Get-Date) -lt $deadline) {
            Wait-Beating 20 'waiting'
            $held = @($held | Where-Object { (Get-EngineHolders $_ (Get-PackageDir (Get-LinkTarget (Join-Path $WingetLinks $_.exe)))).held })
        }
    } finally { Remove-Item -LiteralPath $ExitRequest -Force -ErrorAction SilentlyContinue }
}

function Restore-EngineLink($engine, [string]$target) {
    # Put the engine's link back to $target, a program inside its own package folder. $true when the link now
    # resolves there. The Links folder is admin-only (winget's own), so whatever stands in the link's place is
    # winget's leftover and is replaced; a target outside the package root is refused.
    $link = Join-Path $WingetLinks $engine.exe
    if (-not (Get-PackageDir $target) -or -not (Test-Path -LiteralPath $target -PathType Leaf)) { return $false }
    if ((Get-LinkTarget $link) -eq $target) { return $true }
    try {
        if (Test-Path -LiteralPath $link) { Remove-Item -LiteralPath $link -Force -ErrorAction Stop }
        New-Item -ItemType SymbolicLink -Path $link -Target $target -ErrorAction Stop | Out-Null
    } catch { return $false }
    return ((Get-LinkTarget $link) -eq $target)
}

function Repair-MissingLink($engine) {
    # An engine whose package folder is there but whose link isn't (a failed winget run removed it: the DevBox,
    # 11 Dec 04:31). The program in the folder is checked as the pinned publisher's FIRST, then linked again and its
    # permissions reset. $null when there's nothing to repair (no package folder: not installed); otherwise the
    # outcome @{ ok; reason }.
    $dir = Get-PackageDirById $engine
    $exe = Join-Path $dir $engine.exe
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { return $null }
    $sig = Get-AuthenticodeSignature -LiteralPath $exe
    $problem = Get-PublisherProblem $sig.Status $sig.SignerCertificate.SubjectName $engine.org
    if ($problem) { return @{ ok = $false; reason = "link-missing-$problem" } }
    if (-not (Restore-EngineLink $engine $exe)) { return @{ ok = $false; reason = 'link-restore-failed' } }
    $acl = Reset-PackageAcl $engine $dir
    if ($acl) { return @{ ok = $false; reason = $acl } }
    return @{ ok = $true; reason = 'link-restored' }
}

function Invoke-Robocopy([string]$from, [string]$to) {
    $rc = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\robocopy.exe'
    & $rc $from $to /MIR /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    return ($LASTEXITCODE -lt 8)
}

function Test-UsersCanRun([string]$file) {
    # Can a standard user read and run this program? An allow entry for Users, Authenticated Users or Everyone with
    # read-and-execute, and no deny for them. Checked because SYSTEM can always read a file: a signature check alone,
    # run as SYSTEM, passed a program the hosts couldn't start (the test VM, 29 Nov: a restore kept winget's
    # SYSTEM-only permissions, and the host lost Copilot). .NET directly, as Assert-WingetRootSafe, in 5.1 and 7.
    if (-not $file -or -not (Test-Path -LiteralPath $file -PathType Leaf)) { return $false }
    $info = Get-Item -LiteralPath $file
    $acl = if ($PSVersionTable.PSVersion.Major -ge 6) { [IO.FileSystemAclExtensions]::GetAccessControl($info) } else { $info.GetAccessControl() }
    $need = [int][Security.AccessControl.FileSystemRights]'ReadAndExecute'
    $users, $ok = @('S-1-5-32-545', 'S-1-5-11', 'S-1-1-0'), $false
    foreach ($r in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($users -notcontains $r.IdentityReference.Value) { continue }
        if ($r.AccessControlType -eq 'Deny' -and ([int]$r.FileSystemRights -band $need)) { return $false }
        if ($r.AccessControlType -eq 'Allow' -and (([int]$r.FileSystemRights -band $need) -eq $need)) { $ok = $true }
    }
    return $ok
}

function Reset-PackageAcl($engine, [string]$dir) {
    # A package folder winget (as SYSTEM) or a restore just wrote: back to what it inherits from the winget root (Users
    # read and run), the root checked first (u64-security, #humans 29070); then the program checked runnable by a
    # standard user. $null, or why not, as a host event reason.
    Assert-WingetRootSafe
    & (Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe') $dir /reset /T /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { return 'acl-reset-failed' }
    if (-not (Test-UsersCanRun (Get-LinkTarget (Join-Path $WingetLinks $engine.exe)))) { return 'not-runnable-by-users' }
    return $null
}

function Set-Marker([string]$phase) {
    # The marker is also the heartbeat: rewritten at least every $BeatSeconds while a run is alive. Hosts stay closed
    # while it exists, and call it interrupted when it is older than their limit (engineupdate.STALE_SECONDS).
    $m = @{ v = 1; phase = $phase; beat_at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
    [IO.File]::WriteAllText($Marker, ($m | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
}

function Wait-Beating([int]$seconds, [string]$phase) {
    # Sleep, keeping the heartbeat fresh.
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) { Set-Marker $phase; Start-Sleep -Seconds ([Math]::Min($BeatSeconds, [Math]::Max(1, ($end - (Get-Date)).TotalSeconds))) }
}

function Invoke-Winget([string]$winget, [string[]]$wingetArgs, [int]$timeoutSeconds = $WingetTimeoutSeconds) {
    # winget as a child process, the heartbeat kept fresh while it runs; killed with its children after the timeout.
    # The arguments are the script's own fixed words (no spaces, no quotes), so joining them is safe in 5.1.
    $psi = New-Object Diagnostics.ProcessStartInfo $winget, ($wingetArgs -join ' ')
    $psi.UseShellExecute = $false; $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $p = [Diagnostics.Process]::Start($psi)
    $out, $err = $p.StandardOutput.ReadToEndAsync(), $p.StandardError.ReadToEndAsync()
    $end = (Get-Date).AddSeconds($timeoutSeconds)
    while (-not $p.WaitForExit($BeatSeconds * 1000)) {
        Set-Marker 'updating'
        if ((Get-Date) -gt $end) {
            & (Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\taskkill.exe') /PID $p.Id /T /F 2>&1 | Out-Null
            [void]$p.WaitForExit(30000)
            return @{ code = $null; timedOut = $true; out = '' }
        }
    }
    return @{ code = $p.ExitCode; timedOut = $false; out = $out.Result + "`n" + $err.Result }
}

function Get-EngineProblem($engine) {
    # Is this tool, as installed now, the pinned publisher's, reached by its link? $null when it is. A missing link
    # is a problem, never "not installed": the DevBox (11 Dec 04:31) lost its link to a failed winget run, and this
    # said "no problem", so nothing was restored and the hosts lost the engine.
    $target = Get-LinkTarget (Join-Path $WingetLinks $engine.exe)
    if (-not $target) { return 'link-missing' }
    if (-not (Test-Path -LiteralPath $target)) { return 'signature-invalid' }
    $sig = Get-AuthenticodeSignature -LiteralPath $target
    return Get-PublisherProblem $sig.Status $sig.SignerCertificate.SubjectName $engine.org
}

function Test-BackupOwned([string]$backup) {
    # Is every file and folder in the backup owned by Administrators, SYSTEM or TrustedInstaller (u64-security 40403.4)?
    # Only then is it copied back over a program the hosts run.
    foreach ($i in @(Get-Item -LiteralPath $backup -Force) + @(Get-ChildItem -LiteralPath $backup -Recurse -Force -ErrorAction Stop)) {
        if ($i.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
        $acl = if ($PSVersionTable.PSVersion.Major -ge 6) { [IO.FileSystemAclExtensions]::GetAccessControl($i, 'Owner') } else { $i.GetAccessControl('Owner') }
        if ($TrustedSids -notcontains $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value) { return $false }
    }
    return $true
}

function Restore-Engine($engine, [string]$dir, [string]$linkTarget = $null) {
    # The package folder back from the copy taken before this run touched it, and the link back to the program it
    # pointed at before ($linkTarget; winget can remove it and fail: the DevBox, 11 Dec), then checked again: the
    # pinned publisher's, reached by its link, and runnable by the hosts' standard accounts (robocopy keeps the
    # permissions winget left, which can be SYSTEM-only). $null when the restored tool passes; otherwise why not.
    $backup = Join-Path $Here ('backup\' + $engine.id)
    if (-not (Test-Path -LiteralPath $backup)) { return 'no-backup' }
    try { if (-not (Test-BackupOwned $backup)) { return 'backup-not-admin-owned' } } catch { return 'backup-not-admin-owned' }
    if (-not (Invoke-Robocopy $backup $dir)) { return 'restore-failed' }
    if (-not $linkTarget) { $linkTarget = Join-Path $dir $engine.exe }
    if (-not (Restore-EngineLink $engine $linkTarget)) { return 'link-restore-failed' }
    $problem = Get-EngineProblem $engine
    if ($problem) { return $problem }
    return Reset-PackageAcl $engine $dir
}

function Update-OneEngine($engine, [string]$winget) {
    # One tool: @{tool; outcome = updated | current | failed | not-installed; before; after; reason; safe}. `safe` is
    # false only when the tool may be left half-replaced or unverified: then the marker stays (fail closed).
    # holders, link_before and link_after are for the Application log (Write-MaintEngineEvent).
    $r = @{ tool = $engine.tool; outcome = 'failed'; before = $null; after = $null; reason = $null; safe = $true
            holders = '-'; link_before = $null; link_after = $null }
    $link = Join-Path $WingetLinks $engine.exe
    $linkBefore = Get-LinkTarget $link
    $r.link_before = $linkBefore
    $dir = Get-PackageDir $linkBefore
    if (-not $dir) {
        # No link. A package folder without one is a failed run's leftover (the DevBox, 11 Dec): checked as the pinned
        # publisher's, linked again, and reported (tool-update-failed reason=link-restored); never updated in that run.
        $fix = Repair-MissingLink $engine
        if (-not $fix) { $r.outcome = 'not-installed'; return $r }
        $r.reason = $fix.reason
        $r.before = $r.after = Get-ToolVersion $engine
        $r.link_after = Get-LinkTarget $link
        return $r
    }
    if (-not (Test-Path -LiteralPath $dir)) { $r.outcome = 'not-installed'; return $r }
    $r.before = Get-ToolVersion $engine
    if (-not $r.before) { $r.reason = 'version-unreadable'; return $r }
    $showArgs = @('show', '--id', $engine.id, '--exact', '--source', 'winget', '--disable-interactivity', '--accept-source-agreements')
    $show = Invoke-Winget $winget $showArgs 120
    $latest = Get-ShowVersion $show.out
    if (-not $latest) { $r.reason = 'source-unreadable'; return $r }
    if (-not (Test-Newer $latest $r.before)) {
        $r.outcome, $r.after = 'current', $r.before
        # Current, but can the hosts run it? An install winget left SYSTEM-only (by an administrator, the bootstrap, or a
        # run that died before its reset: the test VM, 29 Nov) would otherwise stay unusable night after night. Only
        # the pinned publisher's program gets its permissions reset; any other is reported and left alone.
        if (-not (Test-UsersCanRun (Get-LinkTarget $link))) {
            $problem = Get-EngineProblem $engine
            $r.reason = if ($problem) { $problem } else { Reset-PackageAcl $engine $dir }
            if ($r.reason) { $r.outcome = 'failed' }
        }
        return $r
    }
    $backup = Join-Path $Here ('backup\' + $engine.id)
    # Never under a running program (u64-security 40403.1). Windows won't let winget replace a program that runs,
    # and a failed replacement can take the link with it (the DevBox, 11 Dec). A held engine is skipped, its holders
    # named, nothing touched: the old, verified program stays (tool-update-failed reason=in-use).
    $holding = Get-EngineHolders $engine $dir
    if ($holding.held) {
        $r.reason, $r.after, $r.holders, $r.link_after = 'in-use', $r.before, (Format-Holders $holding.holders), $linkBefore
        return $r
    }
    if (-not (Invoke-Robocopy $dir $backup)) { $r.reason = 'backup-failed'; return $r }
    # From here the tool may change: it is safe again only once checked, or restored and checked.
    $r.safe = $false
    $script:Touching = $engine.tool
    # `install --force`, not `upgrade`: as SYSTEM, winget can't see the portable install to upgrade it (29 Nov); the
    # same command the bootstrap uses (--scope machine --force), from the winget source only.
    # --skip-dependencies: Copilot's manifest declares Microsoft.PowerShell, which winget otherwise installs (as an
    # MSIX, for SYSTEM: seen on the test VM, 29 Nov). The hosts use the pinned PowerShell 7, as the bootstrap does.
    $upArgs = @('install', '--id', $engine.id, '--exact', '--scope', 'machine', '--force', '--source', 'winget', '--silent',
                '--skip-dependencies', '--disable-interactivity', '--accept-source-agreements', '--accept-package-agreements')
    $run = Invoke-Winget $winget $upArgs
    $problem = Get-EngineProblem $engine
    if ($problem) {
        # Condition 2: never leave an unverified program in place. Put the old package AND its link back, exactly,
        # and check it (a missing link is a problem too: link-missing).
        $after = Restore-Engine $engine $dir $linkBefore
        $r.reason, $r.safe = $(if ($after) { 'restore-failed' } else { $problem }), (-not $after)
        # What is in place now, and what winget recorded (which a restore leaves at the refused version).
        $r.after, $r.registry, $r.link_after = (Get-ToolVersion $engine), (Get-InstalledVersion $engine.id), (Get-LinkTarget $link)
        if ($r.safe) { $script:Touching = $null }
        return $r
    }
    # Verified: this exact file, by path and hash. The link must still resolve to it, unchanged, once the permissions
    # are reset (u64-security 40403.5): "some signed file is there" isn't enough.
    $verified = Get-LinkTarget $link
    $verifiedHash = Get-FileSha256 $verified
    $aclProblem = Reset-PackageAcl $engine $dir
    if ((Get-LinkTarget $link) -ne $verified -or (Get-FileSha256 $verified) -ne $verifiedHash) {
        $after = Restore-Engine $engine $dir $linkBefore
        $r.reason, $r.safe = $(if ($after) { 'restore-failed' } else { 'changed-after-verify' }), (-not $after)
        $r.after, $r.link_after = (Get-ToolVersion $engine), (Get-LinkTarget $link)
        if ($r.safe) { $script:Touching = $null }
        return $r
    }
    $r.link_after = $verified
    $r.safe = $true   # checked: the pinned publisher's program, whatever its version
    $script:Touching = $null
    if ($aclProblem) { $r.reason = $aclProblem; return $r }
    $r.after = Get-ToolVersion $engine
    $r.registry = Get-InstalledVersion $engine.id   # a cross-check, reported beside it
    if ($run.timedOut) { $r.reason = 'winget-timeout'; return $r }
    if ($run.code -ne 0 -or -not $r.after -or $r.after -eq $r.before) { $r.reason = 'winget-failed'; return $r }
    $r.outcome = 'updated'
    return $r
}

function Repair-AfterInterruption {
    # A marker left by a run that died: wait for anything it started to stop, then check every tool, restoring any
    # that fails from its backup. Returns @{ safe; results }.
    $deadline = (Get-Date).AddSeconds($WaitInstallersSeconds)
    while (@(Get-Process -Name $InstallerProcesses -ErrorAction SilentlyContinue).Count) {
        if ((Get-Date) -gt $deadline) { return @{ safe = $false; results = @() } }   # still running: later
        Wait-Beating 15 'recovering'
    }
    $results = @(foreach ($e in $Engines) {
            $r = @{ tool = $e.tool; outcome = 'current'; before = $null; after = $null; reason = $null; safe = $true }
            $dir = Get-PackageDir (Get-LinkTarget (Join-Path $WingetLinks $e.exe))
            if (-not $dir) {
                # No link: not installed, or a dead run's leftover package folder, checked and linked again.
                $fix = Repair-MissingLink $e
                if (-not $fix) { $r.outcome = 'not-installed' } else { $r.outcome, $r.reason = 'failed', $fix.reason }
            }
            elseif ($problem = Get-EngineProblem $e) {
                $after = Restore-Engine $e $dir
                $r.outcome, $r.reason, $r.safe = 'failed', $(if ($after) { 'restore-failed' } else { "restored-after-$problem" }), (-not $after)
            }
            elseif ($aclProblem = Reset-PackageAcl $e $dir) {
                # The pinned publisher's, but a run that died may have left winget's SYSTEM-only permissions on it.
                $r.outcome, $r.reason = 'failed', $aclProblem
            }
            $r.before = $r.after = Get-ToolVersion $e
            $r.registry = Get-InstalledVersion $e.id
            $r
        })
    return @{ safe = -not ($results | Where-Object { -not $_.safe }); results = $results }
}

function Write-Result([hashtable]$result) {
    # Atomic: a temp file in the same admin-only folder, then a move over the old one.
    $tmp = Join-Path $Here ('result-' + [guid]::NewGuid().ToString('n') + '.tmp')
    [IO.File]::WriteAllText($tmp, ($result | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $tmp -Destination $ResultFile -Force
}

function Read-LastResult {
    try { return Get-Content -LiteralPath $ResultFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return $null }
}

function New-Result([string]$state, $results, $busy = @(), [string]$mode = 'update', $tools = $null) {
    $r = @{ v = 1; day = (Get-Date).ToString('yyyy-MM-dd'); state = $state; mode = $mode; busy = @($busy)
            written_at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
            results = @($results | ForEach-Object { @{ tool = $_.tool; outcome = $_.outcome; before = $_.before; after = $_.after; reason = $_.reason; registry = $_.registry } }) }
    # B-106: what the tool list's run did (the host reports `tools` and logs each outcome once).
    if ($tools -and $tools.section) { $r.tools = $tools.section }
    if ($tools) { $r.tool_events = @($tools.events); $r.tools_dry_run = [bool]$tools.dry_run }
    return $r
}

# --- B-106: the site's signed tool list (docs/host-tools.md; u64-security 31891 and 33207) ---------------------------
# The owner signs tools.toml in the App; each host only carries it (<home>\state\tools\). This task verifies it ITSELF
# against the admin-only allowed_signers, keeps its own record of what it installed (admin-only), and installs only:
# PowerShell Gallery modules into <Program Files>\PowerShell\Modules, and Python 3.12 wheels into that machine Python.
# Every download address is built here from a fixed list of sources; the list itself names no address, path or command.
# Machine-wide only: nothing here reads or writes any account's profile, HKCU, its Python, modules or npm.
$ToolsNs = 'strugglebus-tools'
$PinnedSigners = Join-Path $SbRoot 'allowed_signers'
$ToolsStateFile = Join-Path $Here 'tools-installed.json'      # what THIS task installed, and the last serial it applied
$ToolsSettingsFile = Join-Path $Here 'settings.json'      # admin-only: tools_dry_run, host_homes (owner-account hosts)
$StagingRoot = Join-Path $Here 'staging'
$ToolsPython = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Python312\python.exe'
$ToolsModules = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'PowerShell\Modules'
$Keygen = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\OpenSSH\ssh-keygen.exe'
$DownloadTimeoutSeconds = 300
$MaxDownloadBytes = 200MB
$ZipMaxEntries, $ZipMaxTotal, $ZipMaxFile, $ZipMaxRatio = 20000, 1GB, 200MB, 100
# The file types in an installed module that can run code, each Authenticode-checked when the list names a publisher
# (u64-security 33284.4). Written without the dot: this script loads no module, and the bootstrap's guard on what an
# elevated script loads reads a dotted module extension as a load (test_bootstrap_verify).
$CodeFileTypes = @('psd1', 'psm1', 'ps1', 'dll', 'ps1xml', 'cdxml', 'exe')
$ToolsForms = @{
    name      = '^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?$'
    version   = '^[A-Za-z0-9](?:[A-Za-z0-9.+!_-]{0,62}[A-Za-z0-9])?$'
    sha256    = '^[0-9a-f]{64}$'
    file      = '^[A-Za-z0-9][A-Za-z0-9._+!-]{0,194}\.whl$'
    publisher = "^[\p{L}\p{N}](?:[\p{L}\p{N} .,&()'_-]{0,198}[\p{L}\p{N}.)])?$"
    host      = '^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$'
}
$ToolsKeys = @{ psgallery = @('kind', 'name', 'version', 'sha256', 'publisher', 'hosts')
                wheel = @('kind', 'python', 'name', 'version', 'file', 'sha256', 'hosts') }
$ToolsRequired = @{ psgallery = @('kind', 'name', 'version', 'sha256')
                    wheel = @('kind', 'python', 'name', 'version', 'file', 'sha256') }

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

function Get-ToolsMachineName {
    # The machine's name from Windows itself ([Environment]::MachineName: GetComputerNameW), never %COMPUTERNAME%,
    # which an account can set (u64-security 33207.1). Lower case, as the list's `hosts` are.
    return [Environment]::MachineName.ToLowerInvariant()
}

function Get-SignersFor([string]$text, [string]$namespace) {
    # Pure: the principals the pinned allowed_signers lets sign in $namespace (a line without namespaces= may sign
    # in any), in file order, each once (workerhost/signing.principals_for).
    $out = New-Object System.Collections.Generic.List[string]
    foreach ($line in ($text -split "`r?`n")) {
        $tokens = @($line.Trim() -split '\s+' | Where-Object { $_ })
        if ($tokens.Count -lt 3 -or $tokens[0].StartsWith('#')) { continue }
        $m = [regex]::Match(($tokens[1..($tokens.Count - 1)] -join ' '), '(?:^|,)namespaces="([^"]*)"')
        if ($m.Success -and (@($m.Groups[1].Value -split ',') -notcontains $namespace)) { continue }
        foreach ($p in ($tokens[0] -split ',')) {
            if ($p -cmatch '^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$' -and -not $out.Contains($p)) { $out.Add($p) }
        }
    }
    return , $out.ToArray()
}

function Test-ToolsSignature([byte[]]$data, [string]$sig, [string]$work, [string]$signers = $PinnedSigners) {
    # The list's signature by a security key the machine's pinned allowed_signers lets sign tools, with the touch and
    # the PIN (0x05): @(ok, why).
    return Test-PinnedSignature $data $sig $work $signers $ToolsNs
}

function Test-PinnedSignature([byte[]]$data, [string]$sig, [string]$work, [string]$signers, [string]$namespace, [long]$verifyAt = 0) {
    # A signature in $namespace by a security key the machine's pinned allowed_signers lets sign there, with the touch
    # and the PIN (0x05): @(ok, why). Any other key is refused. Windows' own ssh-keygen, the signed bytes as a FILE on
    # stdin (a pipe changes them). $verifyAt (UTC epoch) checks a key's valid-after at that time instead of now: the
    # signers document passes its own cycle's clock, so cooling and the 24 hours read the same time (B-121).
    if (-not (Test-Path -LiteralPath $signers)) { return $false, 'no-signers' }
    if (-not (Test-Path -LiteralPath $Keygen)) { return $false, 'no-ssh-keygen' }
    $principals = Get-SignersFor ([IO.File]::ReadAllText($signers)) $namespace
    if ($principals.Count -eq 0) { return $false, 'no-signers' }
    $dataFile, $sigFile = (Join-Path $work "$namespace.data"), (Join-Path $work "$namespace.sig")
    [IO.File]::WriteAllBytes($dataFile, $data)
    [IO.File]::WriteAllText($sigFile, $sig, [Text.Encoding]::ASCII)
    $at = if ($verifyAt -gt 0) { ' -Overify-time=' + [DateTimeOffset]::FromUnixTimeSeconds($verifyAt).UtcDateTime.ToString('yyyyMMddHHmmss') + 'Z' } else { '' }
    foreach ($p in $principals) {
        $out = & cmd.exe /d /c "`"$Keygen`" -Y verify$at -f `"$signers`" -I $p -n $namespace -s `"$sigFile`" < `"$dataFile`" 2>&1"
        if ($LASTEXITCODE -eq 0 -and "$($out | Select-Object -First 1)" -like "Good `"$namespace`" signature for $p with *") {
            try { $flags = Get-SkFlags $sig } catch { return $false, 'sig-shape' }
            # Touch AND PIN, whatever allowed_signers holds (u64-security 33284.1): a key that isn't a security key
            # (Get-SkFlags -1) carries no flags and is refused too.
            if ($flags -eq -1 -or ($flags -band 5) -ne 5) { return $false, 'no-pin' }
            return $true, 'good'
        }
    }
    return $false, 'bad-signature'
}

function ConvertTo-PepName([string]$name) {
    # Pure: a package's name as PyPI compares names (PEP 503).
    return ([regex]::Replace($name, '[-_.]+', '-')).ToLowerInvariant()
}

function Read-ToolsText([string]$text) {
    # Pure: the list, read as strictly as the App writes it (app/windows ToolsDocument): `serial = N`, then [[tool]]
    # blocks of `key = "value"` lines and an optional `hosts = ["a", "b"]`; LF line endings; every value in its form.
    # @{serial; tools}, or a throw naming the problem (the reason is tools-invalid).
    if ($text.Contains("`r")) { throw 'line endings' }
    $serial, $tools, $cur = $null, (New-Object System.Collections.Generic.List[object]), $null
    foreach ($line in ($text -split "`n")) {
        if ($line -eq '') { continue }
        if ($line -ceq '[[tool]]') { $cur = @{}; $tools.Add($cur); continue }
        $m = [regex]::Match($line, '^([a-z0-9_]+) = (?:"([^"\\\x00-\x1f\x7f]*)"|\[((?:"[^"\\\x00-\x1f\x7f]*"(?:, "[^"\\\x00-\x1f\x7f]*")*)?)\]|([0-9]{1,15}))$')
        if (-not $m.Success) { throw "a line" }
        $key = $m.Groups[1].Value
        if ($null -eq $cur) {
            if ($key -cne 'serial' -or -not $m.Groups[4].Success -or $null -ne $serial) { throw 'serial' }
            $serial = [long]$m.Groups[4].Value
            continue
        }
        if ($cur.ContainsKey($key)) { throw "$key twice" }
        if ($m.Groups[2].Success) { $cur[$key] = $m.Groups[2].Value }
        elseif ($m.Groups[3].Success -and $key -ceq 'hosts') {
            $cur[$key] = @([regex]::Matches($m.Groups[3].Value, '"([^"]*)"') | ForEach-Object { $_.Groups[1].Value })
        }
        else { throw $key }
    }
    if ($null -eq $serial -or $serial -lt 1) { throw 'serial' }
    $seen = @{}
    foreach ($t in $tools) {
        $kind = $t['kind']
        if (-not $ToolsKeys.ContainsKey("$kind")) { throw 'kind' }
        foreach ($k in $t.Keys) { if ($ToolsKeys[$kind] -notcontains $k) { throw "unknown $k" } }
        foreach ($k in $ToolsRequired[$kind]) { if (-not $t.ContainsKey($k)) { throw "missing $k" } }
        foreach ($k in 'name', 'version', 'sha256', 'publisher', 'file') {
            if ($t.ContainsKey($k) -and $t[$k] -cnotmatch $ToolsForms[$k]) { throw $k }
        }
        if ($kind -eq 'wheel') {
            if ($t['python'] -cne '3.12') { throw 'python' }
            $stem = ((ConvertTo-PepName $t['name']) -replace '-', '_') + '-' + $t['version'] + '-'
            if (-not $t['file'].ToLowerInvariant().StartsWith($stem.ToLowerInvariant())) { throw 'file' }
        }
        if ($t.ContainsKey('hosts')) {
            $h = @($t['hosts'])
            if ($h.Count -eq 0 -or $h.Count -gt 64 -or @($h | Where-Object { $_ -cnotmatch $ToolsForms.host }).Count -or
                @($h | Select-Object -Unique).Count -ne $h.Count) { throw 'hosts' }
        }
        $key = "$kind`:" + (ConvertTo-PepName $t['name'])
        if ($seen.ContainsKey($key)) { throw 'a tool twice' }
        $seen[$key] = $true
        $t['key'] = $key
    }
    return @{ serial = $serial; tools = $tools.ToArray() }
}

function Test-ToolForHost($tool, [string]$machine) {
    # Pure: does this tool apply to this machine? No `hosts`: every host.
    return (-not $tool.ContainsKey('hosts')) -or (@($tool['hosts']) -ccontains $machine)
}

function Get-GalleryUrl([string]$name, [string]$version) {
    # Pure: the only address a module is asked for.
    return "https://www.powershellgallery.com/api/v2/package/$name/$version"
}

function Test-GalleryRedirect([string]$location, [string]$name, [string]$version) {
    # Pure: the ONE redirect followed (u64-security 32432): to the Gallery's CDN, for exactly this name and version.
    return $location -ieq "https://cdn.powershellgallery.com/packages/$($name.ToLowerInvariant()).$($version.ToLowerInvariant()).nupkg"
}

function Get-PyPiJsonUrl([string]$name, [string]$version) {
    # Pure: the only address a wheel's details are asked for.
    return "https://pypi.org/pypi/$(ConvertTo-PepName $name)/$version/json"
}

function Select-WheelUrl($pypi, [string]$file, [string]$sha) {
    # Pure: the download address PyPI gives for exactly this file, a wheel, on its file host, whose own digest is the
    # list's. Throws source-refused otherwise.
    foreach ($u in @($pypi.urls)) {
        if ($u.filename -ceq $file -and $u.packagetype -ceq 'bdist_wheel' -and "$($u.url)".StartsWith('https://files.pythonhosted.org/')) {
            if ($u.digests.sha256 -cne $sha) { throw 'hash-mismatch' }
            return [string]$u.url
        }
    }
    throw 'source-refused'
}

function Test-WheelTags([string]$file) {
    # Pure: a wheel this machine's Python 3.12 can use: python tag cp312 or py3, ABI cp312, abi3 or none, platform
    # win_amd64 or any (u64-security 33207.5). $null, or the reason.
    $parts = $file.Substring(0, $file.Length - 4).Split('-')
    if ($parts.Count -lt 5 -or $parts.Count -gt 6) { return 'source-refused' }
    $py, $abi, $plat = $parts[-3], $parts[-2], $parts[-1]
    if (-not (@($py.Split('.')) | Where-Object { $_ -in 'cp312', 'py3', 'py312' })) { return 'source-refused' }
    if (-not (@($abi.Split('.')) | Where-Object { $_ -in 'cp312', 'abi3', 'none' })) { return 'source-refused' }
    if (-not (@($plat.Split('.')) | Where-Object { $_ -in 'win_amd64', 'any' })) { return 'source-refused' }
    return $null
}

function Test-ZipEntries($entries) {
    # Pure: an archive is unpacked only if every entry stays inside its folder and the sizes are sane (u64-security
    # 33207.3): no absolute or drive path, no `..`, caps on entries, each file, the total and the compression ratio.
    # Entries are @{ name; length; compressed }. $null, or the reason.
    $list = @($entries)
    if ($list.Count -gt $ZipMaxEntries) { return 'unsafe-content' }
    $total = 0L
    foreach ($e in $list) {
        $n = [string]$e.name
        if ($n -match '^[\\/]' -or $n -match '^[A-Za-z]:' -or $n.Contains(':') -or (@($n -split '[\\/]') -contains '..')) { return 'unsafe-content' }
        if ($e.length -gt $ZipMaxFile) { return 'unsafe-content' }
        if ($e.compressed -gt 0 -and $e.length / $e.compressed -gt $ZipMaxRatio) { return 'unsafe-content' }
        $total += $e.length
    }
    if ($total -gt $ZipMaxTotal) { return 'unsafe-content' }
    return $null
}

function Test-WheelContent([string[]]$names, [string]$topLevel, [string]$entryPoints, [string]$dist) {
    # Pure: what a wheel may hold BEFORE pip runs (u64-security 31891, 33207.5): no .pth file, no sitecustomize.py or
    # usercustomize.py anywhere, no scripts (*.data/scripts/, console_scripts or gui_scripts entry points: nothing new
    # on PATH), and nothing outside the package's own top-level names and its .dist-info. $null, or unsafe-content.
    $distInfo = $null
    foreach ($n in $names) {
        $leaf = ($n -split '/')[-1].ToLowerInvariant()
        if ($leaf.EndsWith('.pth') -or $leaf -in 'sitecustomize.py', 'usercustomize.py') { return 'unsafe-content' }
        # A wheel's .data folders install outside its package (u64-security 33284.2): data/ into Python's prefix
        # (data/Scripts/x.exe would land on PATH), headers/ and scripts/ likewise. Only purelib/ and platlib/ pass,
        # held to its own top-level names below.
        if ($n -match '^[^/]+\.data/([^/]+)/' -and $Matches[1] -notin 'purelib', 'platlib') { return 'unsafe-content' }
        if ($n -match '^([^/]+\.dist-info)/') { $distInfo = $Matches[1] }
    }
    if ($entryPoints -match '(?m)^\s*\[(console_scripts|gui_scripts)\]\s*$') {
        $section = ($entryPoints -split '(?m)^\s*\[(?:console_scripts|gui_scripts)\]\s*$', 2)[1]
        if ((($section -split '(?m)^\s*\[', 2)[0]) -match '(?m)^\s*[^#\s]') { return 'unsafe-content' }
    }
    $own = @($topLevel -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($own.Count -eq 0) { $own = @(((ConvertTo-PepName $dist) -replace '-', '_')) }
    foreach ($n in $names) {
        $parts = @($n -split '/')
        $first = $parts[0]
        if ($first -ceq $distInfo) { continue }
        if ($first -match '\.data$') {
            if ($parts.Count -lt 3) { continue }   # the .data/<kind>/ folders themselves
            $first = $parts[2]                    # purelib/<name>... and platlib/<name>...: the name they install
        }
        $base = $first -replace '\.(py|pyd)$', '' -replace '\.cp312-win_amd64$', ''
        if ($own -notcontains $base) { return 'unsafe-content' }
    }
    return $null
}

function New-Staging {
    # This run's own folder, admin-only (SYSTEM and Administrators), never a temp folder (u64-security 33207.2).
    if (Test-Path -LiteralPath $StagingRoot) { Remove-Item -LiteralPath $StagingRoot -Recurse -Force }
    New-Item -ItemType Directory -Path $StagingRoot | Out-Null
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in 'S-1-5-18', 'S-1-5-32-544') {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
            (New-Object Security.Principal.SecurityIdentifier $sid), 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
    }
    Set-Acl -LiteralPath $StagingRoot -AclObject $acl
    return $StagingRoot
}

function Invoke-ToolsDownload([string]$url, [string]$dest) {
    # One HTTPS GET, never following a redirect, with a timeout and a size cap; TLS checked against Windows' own
    # certificate store (u64-security 33207.7). @{ status; location }; the body only for a 200.
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $req = [Net.HttpWebRequest]::Create($url)
    $req.AllowAutoRedirect = $false
    $req.Timeout = $req.ReadWriteTimeout = $DownloadTimeoutSeconds * 1000
    $req.UserAgent = 'strugglebus-engine-update'
    try { $resp = $req.GetResponse() } catch [Net.WebException] {
        if ($_.Exception.Response) { $resp = $_.Exception.Response } else { throw 'source-refused' }
    }
    try {
        $status = [int]$resp.StatusCode
        if ($status -ne 200) { return @{ status = $status; location = $resp.Headers['Location'] } }
        if ($resp.ContentLength -gt $MaxDownloadBytes) { throw 'source-refused' }
        $in, $out = $resp.GetResponseStream(), [IO.File]::Create($dest)
        try {
            $buf, $got = (New-Object byte[] 65536), 0L
            while (($n = $in.Read($buf, 0, $buf.Length)) -gt 0) {
                $got += $n
                if ($got -gt $MaxDownloadBytes) { throw 'source-refused' }
                $out.Write($buf, 0, $n)
            }
        } finally { $out.Dispose(); $in.Dispose() }
        return @{ status = 200; location = $null }
    } finally { $resp.Close() }
}

function Get-FileSha256([string]$path) {
    return (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Get-ZipListing([string]$zip) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $z = [IO.Compression.ZipFile]::OpenRead($zip)
    try { return @($z.Entries | ForEach-Object { @{ name = $_.FullName; length = $_.Length; compressed = $_.CompressedLength } }) }
    finally { $z.Dispose() }
}

function Expand-SafeZip([string]$zip, [string]$dest) {
    # Every entry checked first (Test-ZipEntries), then written only where its resolved path is inside $dest; a
    # reparse point is never followed (the folder is this run's own, admin-only). Throws the reason.
    $reason = Test-ZipEntries (Get-ZipListing $zip)
    if ($reason) { throw $reason }
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    $root = [IO.Path]::GetFullPath($dest).TrimEnd('\') + '\'
    $z = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        foreach ($e in $z.Entries) {
            $target = [IO.Path]::GetFullPath((Join-Path $dest $e.FullName))
            if (-not $target.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { throw 'unsafe-content' }
            if ($e.FullName.EndsWith('/')) { New-Item -ItemType Directory -Force -Path $target | Out-Null; continue }
            New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
            if ((Get-Item -LiteralPath (Split-Path $target)).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'unsafe-content' }
            [IO.Compression.ZipFileExtensions]::ExtractToFile($e, $target, $false)
        }
    } finally { $z.Dispose() }
}

function Read-ToolsState {
    # Optional: none until this task first installs a tool. Looked for first, so a missing file isn't an error in the
    # PowerShell log the SIEM reads (u64-security 41523).
    $s = $null
    if (Test-Path -LiteralPath $ToolsStateFile -PathType Leaf) {
        try { $s = Get-Content -LiteralPath $ToolsStateFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $s = $null }
    }
    $installed = @{}
    if ($s -and $s.installed) { foreach ($r in @($s.installed)) { $installed[[string]$r.key] = $r } }
    return @{ serial = $(if ($s -and $s.serial) { [long]$s.serial } else { 0L }); installed = $installed }
}

function Write-ToolsState([long]$serial, $installed) {
    $tmp = Join-Path $Here ('tools-installed-' + [guid]::NewGuid().ToString('n') + '.tmp')
    $body = @{ v = 1; serial = $serial; installed = @($installed.Values) }
    [IO.File]::WriteAllText($tmp, ($body | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $tmp -Destination $ToolsStateFile -Force
}

function Read-ToolsSettings {
    # Admin-only: tools_dry_run (verify, download and check, install nothing: u64-security 33207.10) and host_homes,
    # an owner-account host's home whose list (and busy state) this task also serves. DRY RUN UNLESS the file says
    # tools_dry_run = false: a machine's first runs install nothing until an administrator has seen what they would do.
    # Optional (a missing file means a dry run): looked for first, so its absence isn't an error in the PowerShell log.
    $s = $null
    if (Test-Path -LiteralPath $ToolsSettingsFile -PathType Leaf) {
        try { $s = Get-Content -LiteralPath $ToolsSettingsFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $s = $null }
    }
    return @{ dry_run = -not ($s -and $s.tools_dry_run -eq $false); homes = @($(if ($s -and $s.host_homes) { $s.host_homes } else { @() })) }
}

function Get-ServedHomes([string]$hostRoot, $settings) {
    # The hosts this task serves: every dedicated host's home under ProgramData\strugglebus\host, and any owner-account
    # host's home listed in the admin-only settings.
    $homes = @(Get-ChildItem -LiteralPath $hostRoot -Directory -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    return @($homes + @($settings.homes | Where-Object { $_ -and (Test-Path -LiteralPath $_) }))
}

function Get-VerifiedToolsList($homes, [string]$work) {
    # The highest-serial list any served host carries THAT VERIFIES here. @{ list; reason }: list $null when none does.
    $best, $why = $null, 'tools-missing'
    foreach ($h in $homes) {
        $f, $s = (Join-Path $h 'state\tools\tools.toml'), (Join-Path $h 'state\tools\tools.toml.sig')
        if (-not (Test-Path -LiteralPath $f) -or -not (Test-Path -LiteralPath $s)) { continue }
        $data = Read-HomeFile $h 'state\tools\tools.toml' $ToolsListMax
        $sig = Read-HomeFile $h 'state\tools\tools.toml.sig' $ToolsSigMax
        if ($null -eq $data -or $null -eq $sig) { $why = 'tools-invalid'; continue }
        $ok, $r = Test-ToolsSignature $data ([Text.Encoding]::ASCII.GetString($sig)) $work
        if (-not $ok) { $why = 'signature-invalid'; continue }
        try { $list = Read-ToolsText ([Text.Encoding]::UTF8.GetString($data)) } catch { $why = 'tools-invalid'; continue }
        if (-not $best -or $list.serial -gt $best.serial) { $best = $list }
    }
    return @{ list = $best; reason = $why }
}

function Install-GalleryTool($tool, [string]$staging, [bool]$dryRun) {
    # @{ outcome = installed | would-install | failed; reason }.
    $name, $version = $tool['name'], $tool['version']
    $target = Join-Path $ToolsModules "$name\$version"
    if (Test-Path -LiteralPath $target) { return @{ outcome = 'failed'; reason = 'exists-not-ours' } }  # 33207.4
    $pkg = Join-Path $staging "$name.$version.nupkg"
    $first = Invoke-ToolsDownload (Get-GalleryUrl $name $version) $pkg
    if ($first.status -eq 302) {
        if (-not (Test-GalleryRedirect $first.location $name $version)) { return @{ outcome = 'failed'; reason = 'source-refused' } }
        $second = Invoke-ToolsDownload $first.location $pkg
        if ($second.status -ne 200) { return @{ outcome = 'failed'; reason = 'source-refused' } }
    } elseif ($first.status -ne 200) { return @{ outcome = 'failed'; reason = 'source-refused' } }
    if ((Get-FileSha256 $pkg) -cne $tool['sha256']) { return @{ outcome = 'failed'; reason = 'hash-mismatch' } }
    $unpacked = Join-Path $staging "$name.$version"
    try { Expand-SafeZip $pkg $unpacked } catch { return @{ outcome = 'failed'; reason = 'unsafe-content' } }
    foreach ($meta in '_rels', 'package', '[Content_Types].xml') {
        $p = Join-Path $unpacked $meta
        if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Recurse -Force }
    }
    Get-ChildItem -LiteralPath $unpacked -Filter '*.nuspec' | Remove-Item -Force
    if ($tool.ContainsKey('publisher')) {
        # Every file that can run code (u64-security 33284.4): type and format files carry script blocks run on load.
        foreach ($f in @(Get-ChildItem -LiteralPath $unpacked -Recurse -File -Include ($CodeFileTypes | ForEach-Object { '*.' + $_ }))) {
            $sig = Get-AuthenticodeSignature -LiteralPath $f.FullName
            if (Get-PublisherProblem $sig.Status $sig.SignerCertificate.SubjectName $tool['publisher']) {
                return @{ outcome = 'failed'; reason = 'publisher-mismatch' }
            }
        }
    }
    if ($dryRun) { return @{ outcome = 'would-install'; reason = $null } }
    New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
    Move-Item -LiteralPath $unpacked -Destination $target
    # Inherit from Program Files (Users read and run), as everything installed there.
    & (Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\icacls.exe') $target /reset /T /C /Q | Out-Null
    return @{ outcome = 'installed'; reason = $null; path = $target }
}

function Install-WheelTool($tool, [string]$staging, [bool]$dryRun, [bool]$ours = $false) {
    if (-not (Test-Path -LiteralPath $ToolsPython)) { return @{ outcome = 'failed'; reason = 'python-missing' } }
    # Never up- or downgrade a package someone else installed in this Python (u64-security 33284.3; on the DevBox it is
    # also the agents' own): only one this task's record says it installed may be replaced.
    if (-not $ours -and (Get-InstalledWheelVersion $tool['name'])) { return @{ outcome = 'failed'; reason = 'exists-not-ours' } }
    if ($why = Test-WheelTags $tool['file']) { return @{ outcome = 'failed'; reason = $why } }
    $json = Join-Path $staging "$($tool['file']).json"
    $r = Invoke-ToolsDownload (Get-PyPiJsonUrl $tool['name'] $tool['version']) $json
    if ($r.status -ne 200) { return @{ outcome = 'failed'; reason = 'source-refused' } }
    try { $url = Select-WheelUrl (Get-Content -LiteralPath $json -Raw -Encoding UTF8 | ConvertFrom-Json) $tool['file'] $tool['sha256'] }
    catch { return @{ outcome = 'failed'; reason = "$($_.Exception.Message)" } }
    $whl = Join-Path $staging $tool['file']
    if ((Invoke-ToolsDownload $url $whl).status -ne 200) { return @{ outcome = 'failed'; reason = 'source-refused' } }
    if ((Get-FileSha256 $whl) -cne $tool['sha256']) { return @{ outcome = 'failed'; reason = 'hash-mismatch' } }
    $listing = Get-ZipListing $whl
    if ($why = Test-ZipEntries $listing) { return @{ outcome = 'failed'; reason = $why } }
    $names = @($listing | ForEach-Object { $_.name })
    $z = [IO.Compression.ZipFile]::OpenRead($whl)
    try {
        $read = { param($suffix) $e = @($z.Entries | Where-Object { $_.FullName -match "^[^/]+\.dist-info/$suffix$" })[0]
                  if ($e) { $sr = New-Object IO.StreamReader($e.Open()); try { $sr.ReadToEnd() } finally { $sr.Dispose() } } else { '' } }
        $why = Test-WheelContent $names (& $read 'top_level\.txt') (& $read 'entry_points\.txt') $tool['name']
    } finally { $z.Dispose() }
    if ($why) { return @{ outcome = 'failed'; reason = $why } }
    if ($dryRun) { return @{ outcome = 'would-install'; reason = $null } }
    $req = Join-Path $staging "$($tool['file']).req"
    [IO.File]::WriteAllText($req, "$($tool['name'])==$($tool['version']) --hash=sha256:$($tool['sha256'])`n", [Text.Encoding]::ASCII)
    & $ToolsPython -I -s -m pip --isolated --disable-pip-version-check install --no-deps --no-index --only-binary=:all: `
        --require-hashes --no-warn-script-location --find-links $staging -r $req 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { return @{ outcome = 'failed'; reason = 'install-failed' } }
    return @{ outcome = 'installed'; reason = $null }
}

function Get-InstalledWheelVersion([string]$name) {
    # The version of $name in the machine's Python 3.12 (pip show, isolated), or $null when it isn't installed.
    $shown = & $ToolsPython -I -s -m pip --isolated --disable-pip-version-check show $name 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    $ver = (@($shown) | Where-Object { $_ -like 'Version: *' } | Select-Object -First 1) -replace '^Version: ', ''
    if ($ver) { return $ver }
    return $null
}

function Remove-Tool($record, [bool]$dryRun) {
    # Only what this task installed, exactly as it recorded it (u64-security 33207.9). $null, or the reason.
    if ($dryRun) { return $null }
    if ($record.kind -eq 'psgallery') {
        $dir = Join-Path $ToolsModules "$($record.name)\$($record.version)"
        if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force }
        return $null
    }
    if ((Get-InstalledWheelVersion $record.name) -cne $record.version) { return 'not-ours' }   # another version is there now: never removed by this task
    & $ToolsPython -I -s -m pip --isolated --disable-pip-version-check uninstall -y $record.name 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { return 'install-failed' }
    return $null
}

function Update-Tools([string]$hostRoot) {
    # The tool list's run: @{ section = result.json's `tools`; events = per-tool outcomes }. Called with the marker
    # held and every served host idle.
    $settings = Read-ToolsSettings
    $state = Read-ToolsState
    $machine = Get-ToolsMachineName
    $staging = New-Staging
    $events = New-Object System.Collections.Generic.List[object]
    $failed = New-Object System.Collections.Generic.List[object]
    $got = Get-VerifiedToolsList (Get-ServedHomes $hostRoot $settings) $staging
    $list = $got.list
    if (-not $list) { return @{ section = $null; events = @(); reason = $got.reason } }
    if ($list.serial -lt $state.serial) {
        return @{ section = (Get-ToolsSection $state.serial $state.installed @(@{ name = 'tools'; reason = 'serial-old' })); events = @() }
    }
    $wanted = @{}
    foreach ($t in @($list.tools | Where-Object { Test-ToolForHost $_ $machine })) { $wanted[$t['key']] = $t }
    $installed = @{}
    foreach ($k in $state.installed.Keys) { $installed[$k] = $state.installed[$k] }
    # Gone from the list: removed, and only if this task installed it (Remove-Tool reads what it recorded).
    foreach ($k in @($installed.Keys)) {
        if ($wanted.ContainsKey($k)) { continue }
        $have = $installed[$k]
        $why = Remove-Tool $have $settings.dry_run
        if ($why) { $failed.Add(@{ name = $have.name; reason = $why }) } elseif (-not $settings.dry_run) { $installed.Remove($k) }
    }
    # New or changed: installed first; a changed module's old version is removed only after the new one is in place
    # (a wheel's is replaced by pip itself), so a failure never leaves the tool missing.
    foreach ($k in $wanted.Keys) {
        $t = $wanted[$k]
        $have = $installed[$k]
        if ($have -and $have.version -ceq $t['version'] -and $have.sha256 -ceq $t['sha256']) { continue }
        Set-Marker 'updating'
        try {
            $r = if ($t['kind'] -eq 'psgallery') { Install-GalleryTool $t $staging $settings.dry_run } else { Install-WheelTool $t $staging $settings.dry_run ([bool]$have) }
        } catch { $r = @{ outcome = 'failed'; reason = $(if ("$($_.Exception.Message)" -match '^[a-z]+(-[a-z]+)*$') { $_.Exception.Message } else { 'install-failed' }) } }
        if ($r.outcome -eq 'installed') {
            if ($have -and $have.kind -eq 'psgallery' -and $have.version -cne $t['version']) { [void](Remove-Tool $have $false) }
            $installed[$k] = [pscustomobject]@{ key = $k; kind = $t['kind']; name = $t['name']; version = $t['version']; sha256 = $t['sha256'] }
            $events.Add(@{ tool = (ConvertTo-PepName $t['name']); outcome = 'installed'; version = $t['version'] })
        } elseif ($r.outcome -eq 'failed') {
            $failed.Add(@{ name = $t['name']; reason = $r.reason })
            $events.Add(@{ tool = (ConvertTo-PepName $t['name']); outcome = 'failed'; reason = $r.reason })
        } else {
            $events.Add(@{ tool = (ConvertTo-PepName $t['name']); outcome = 'would-install'; version = $t['version'] })
        }
    }
    if (-not $settings.dry_run) { Write-ToolsState $list.serial $installed }
    Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
    return @{ section = (Get-ToolsSection $list.serial $installed $failed.ToArray()); events = $events.ToArray(); dry_run = $settings.dry_run }
}

function Get-ToolsSection([long]$serial, $installed, $failed) {
    # Pure: result.json's `tools`, in the bus's status forms (the host trims anything outside them).
    return @{ serial = $serial
              installed = @($installed.Values | ForEach-Object { @{ kind = $_.kind; name = $_.name; version = $_.version; sha256 = ([string]$_.sha256).Substring(0, 16) } })
              failed = @($failed | ForEach-Object { @{ name = $_.name; reason = $_.reason } }) }
}

function Test-ToolsDue([string]$hostRoot) {
    # Outside the window, the hourly trigger runs the tools only when a served host carries a higher serial than this
    # task last applied (so a new list is in effect the same day). Cheap: reads serials, verifies nothing.
    $state = Read-ToolsState
    foreach ($h in (Get-ServedHomes $hostRoot (Read-ToolsSettings))) {
        $bytes = Read-HomeFile $h 'state\tools\tools.toml' $ToolsListMax
        if ($null -eq $bytes) { continue }
        $m = [regex]::Match([Text.Encoding]::UTF8.GetString($bytes), '^serial = ([0-9]{1,15})\n')
        if ($m.Success -and [long]$m.Groups[1].Value -gt $state.serial) { return $true }
    }
    return $false
}

# --- B-104 part 2, P1: the SYSTEM check of each dedicated host's code (host-code-integrity.md 4.4; report only) -----
# About hourly, from this admin-only script, each dedicated host's app\ is checked against the signed release it keeps
# (RELEASE.toml and .sig in app\): the signature by a pinned release key with touch and PIN; a serial never below the
# highest this task has verified for that host (no rollback, even to an older SIGNED release); and the installed files
# hashed exactly as the host's own start check hashes them (selfcheck.installed_files). Every read goes through
# Read-HomeFile, and any reparse point under app\ is a failure: nothing is followed. Nothing is changed (restoring is
# P2). The outcome goes to the admin-only app-check.json, which the host reports and the SIEM can read directly; none
# of this runs as the host's account, so a worker can't hide from it.
$ReleaseNs = 'strugglebus-release'
$AppCheckFile = Join-Path $Here 'app-check.json'
$AppCheckEverySeconds = 3000    # about hourly: the window's 15-minute runs don't repeat it
$AppRootFiles = @('wh.py', 'config.template.toml', 'README.md')     # update.ROOT_FILES (a test keeps them equal)
$AppRootOther = @('wh.cmd', 'RELEASE.json', 'RELEASE.toml', 'RELEASE.toml.sig', 'workerhost', '__pycache__')   # selfcheck.ROOT_OTHER
$AppFileMax, $ReleaseMax = 4MB, 16KB
# A second path that doesn't go through the host (u64-security 34167.2): each change of a host's state to failed, and
# each recovery, is a fixed line in the Windows Application log, written by SYSTEM, which the account can neither
# forge nor suppress. The SIEM collects this source on its own.
$AppCheckSource = 'StrugglebusEngineUpdate'
$AppCheckFailedId, $AppCheckOkId = 4610, 4611

function Get-TreeSha256($files) {
    # Pure: the host's tree_sha256 (workerhost/update.py), as tools\bootstrap.ps1 computes it (a test keeps them
    # identical): SHA-256 over "<sha256 of the file>  <path>`n" for each file, sorted by path ORDINALLY.
    $paths = [string[]]@($files.Keys)
    [Array]::Sort($paths, [StringComparer]::Ordinal)
    $sha = [Security.Cryptography.SHA256]::Create()
    $lines = ($paths | ForEach-Object {
            (-join ($sha.ComputeHash([byte[]]$files[$_]) | ForEach-Object { $_.ToString('x2') })) + '  ' + $_ + "`n"
        }) -join ''
    return -join ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($lines)) | ForEach-Object { $_.ToString('x2') })
}

function Read-ReleaseHead([string]$text) {
    # Pure: a release.toml's serial and tree_sha256, each exactly once before the first [table], or $null.
    $head = ($text -split '(?m)^\s*\[', 2)[0]
    $s = [regex]::Matches($head, '(?m)^serial = ([0-9]{1,9})\r?$')
    $t = [regex]::Matches($head, '(?m)^tree_sha256 = "([0-9a-f]{64})"\r?$')
    if ($s.Count -ne 1 -or $t.Count -ne 1) { return $null }
    return @{ serial = [int]$s[0].Groups[1].Value; tree = $t[0].Groups[1].Value }
}

function Get-AppTree([string]$homeDir) {
    # The files the host's start check hashes (selfcheck.installed_files), read through Read-HomeFile:
    # @{ files; extra; problem }. A reparse point anywhere under app\, or a file it can't read, is a problem.
    $app = Join-Path $homeDir 'app'
    if (-not (Test-ReparseFree $homeDir $app)) { return @{ problem = 'reparse-point' } }
    $files = @{}
    $extra = New-Object System.Collections.Generic.List[string]
    foreach ($e in @(Get-ChildItem -LiteralPath $app -Force)) {
        if ($e.Attributes -band [IO.FileAttributes]::ReparsePoint) { return @{ problem = 'reparse-point' } }
        if (($AppRootFiles -ccontains $e.Name) -and -not $e.PSIsContainer) {
            $b = Read-HomeFile $homeDir "app\$($e.Name)" $AppFileMax
            if ($null -eq $b) { return @{ problem = 'unreadable' } }
            $files[$e.Name] = $b
        } elseif ($AppRootOther -cnotcontains $e.Name) { $extra.Add($e.Name) }
    }
    $pkg = Join-Path $app 'workerhost'
    if (Test-Path -LiteralPath $pkg -PathType Container) {
        foreach ($e in @(Get-ChildItem -LiteralPath $pkg -Force)) {
            if ($e.Attributes -band [IO.FileAttributes]::ReparsePoint) { return @{ problem = 'reparse-point' } }
            if (-not $e.PSIsContainer -and $e.Name -cmatch '^[A-Za-z0-9_]+\.py$') {
                $b = Read-HomeFile $homeDir "app\workerhost\$($e.Name)" $AppFileMax
                if ($null -eq $b) { return @{ problem = 'unreadable' } }
                $files["workerhost/$($e.Name)"] = $b
            } elseif ($e.Name -cne '__pycache__') { $extra.Add("workerhost/$($e.Name)") }
        }
    }
    return @{ files = $files; extra = @($extra); problem = $null }
}

function Test-HostApp([string]$homeDir, [int]$highest, [string]$work) {
    # One host's code against its kept signed release: @{ state = ok|failed|none; reason; serial }.
    $app = Join-Path $homeDir 'app'
    $kept = (Test-Path -LiteralPath (Join-Path $app 'RELEASE.toml')) -or (Test-Path -LiteralPath (Join-Path $app 'RELEASE.toml.sig'))
    if (-not $kept) {
        # A dev install from source keeps no signed release (selfcheck: none), unless this task has verified one here.
        if ($highest -gt 0) { return @{ state = 'failed'; reason = 'release-missing'; serial = 0 } }
        return @{ state = 'none'; reason = $null; serial = 0 }
    }
    $data = Read-HomeFile $homeDir 'app\RELEASE.toml' $ReleaseMax
    $sig = Read-HomeFile $homeDir 'app\RELEASE.toml.sig' $ReleaseMax
    if ($null -eq $data -or $null -eq $sig) { return @{ state = 'failed'; reason = 'release-missing'; serial = 0 } }
    $ok, $why = Test-PinnedSignature $data ([Text.Encoding]::ASCII.GetString($sig)) $work $PinnedSigners $ReleaseNs
    if (-not $ok) { return @{ state = 'failed'; reason = 'signature-invalid'; serial = 0 } }
    $rel = Read-ReleaseHead ([Text.Encoding]::UTF8.GetString($data))
    if (-not $rel) { return @{ state = 'failed'; reason = 'signature-invalid'; serial = 0 } }
    if ($rel.serial -lt $highest) { return @{ state = 'failed'; reason = 'rolled-back'; serial = $rel.serial } }
    $tree = Get-AppTree $homeDir
    if ($tree.problem) { return @{ state = 'failed'; reason = $tree.problem; serial = $rel.serial } }
    if ($tree.extra.Count -or (Get-TreeSha256 $tree.files) -cne $rel.tree) {
        return @{ state = 'failed'; reason = 'tree-mismatch'; serial = $rel.serial }
    }
    return @{ state = 'ok'; reason = $null; serial = $rel.serial }
}

function Read-AppCheck {
    # The last check (admin-only): when it ran, and per host the highest serial verified and the last state and reason.
    try { $s = Get-Content -LiteralPath $AppCheckFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $s = $null }
    $highest, $last = @{}, @{}
    $at = 0
    if ($s) {
        $at = [long]$s.written_at
        foreach ($p in @($s.hosts.PSObject.Properties)) {
            $highest[$p.Name] = [int]$p.Value.highest
            $last[$p.Name] = "$($p.Value.state)/$($p.Value.reason)"
        }
    }
    return @{ written_at = $at; highest = $highest; last = $last }
}

function Get-AppCheckEvents($last, $hosts) {
    # Pure: the event-log entries for this run. A host whose state became failed (or failed for a new reason) is one
    # error entry; one that was failed and is ok again is one information entry; anything unchanged writes nothing.
    $out = @()
    foreach ($name in @($hosts.Keys)) {
        $h = $hosts[$name]
        $now = "$($h.state)/$($h.reason)"
        $was = if ($last.ContainsKey($name)) { $last[$name] } else { '' }
        if ($now -eq $was) { continue }
        if ($h.state -eq 'failed') {
            $out += @{ id = $AppCheckFailedId; type = 'Error'; message = "APP-CHECK-FAILED host=$name reason=$($h.reason) serial=$($h.serial)" }
        } elseif ($h.state -eq 'ok' -and $was -like 'failed/*') {
            $out += @{ id = $AppCheckOkId; type = 'Information'; message = "APP-CHECK-OK host=$name serial=$($h.serial)" }
        }
    }
    return , $out
}

function Write-AppCheckEvent($entry) {
    # One fixed line in the Application log under this task's own source (registered on first use; SYSTEM may).
    if (-not [Diagnostics.EventLog]::SourceExists($AppCheckSource)) { [Diagnostics.EventLog]::CreateEventSource($AppCheckSource, 'Application') }
    [Diagnostics.EventLog]::WriteEntry($AppCheckSource, $entry.message, [Diagnostics.EventLogEntryType]$entry.type, [int]$entry.id)
}

function Write-MaintEvent($entry) {
    # The weekly window's lines (u64-security 40403.6): never a reason for the run itself to fail.
    try { Write-AppCheckEvent $entry } catch { }
}

function Get-MaintStartedLine {
    # The window as this signed script fixes it, and the script's own hash (what the SIEM's file-integrity rule pins).
    $sha = '-'
    try { $sha = Get-FileSha256 $PSCommandPath } catch { }
    return ('MAINTENANCE-STARTED day={0} start={1} minutes={2} engines={3} reboot=never script_sha256={4}' -f
            $EngineDay, $EngineStart, $EngineMinutes, (($Engines | ForEach-Object { $_.tool }) -join ','), $sha)
}

function Get-MaintEngineEntry($r) {
    # One engine's line: versions, the program now behind its link (hash and signer), the link before and after, the
    # outcome, and who held it if it was skipped. Paths are winget's own, under Program Files; names are sanitized.
    $target = Get-LinkTarget (Join-Path $WingetLinks (@($Engines | Where-Object { $_.tool -eq $r.tool })[0].exe))
    $sha, $signer = '-', '-'
    if ($target -and (Test-Path -LiteralPath $target -PathType Leaf)) {
        try { $sha = Get-FileSha256 $target } catch { }
        try { $s = Get-AuthenticodeSignature -LiteralPath $target; $signer = ConvertTo-SafeName ("$(Get-OrgFromSubject $s.SignerCertificate.SubjectName)" -replace ' ', '_') } catch { }
    }
    $line = 'MAINTENANCE-ENGINE tool={0} outcome={1} reason={2} before={3} after={4} sha256={5} signer={6} link_before={7} link_after={8} holders={9}' -f
            $r.tool, $r.outcome, $(if ($r.reason) { $r.reason } else { '-' }), $(if ($r.before) { $r.before } else { '-' }),
            $(if ($r.after) { $r.after } else { '-' }), $sha, $signer, $(if ($r.link_before) { $r.link_before } else { '-' }),
            $(if ($r.link_after) { $r.link_after } else { '-' }), $(if ($r.holders) { $r.holders } else { '-' })
    $type = if ($r.outcome -eq 'failed' -and $r.reason -ne 'in-use') { 'Warning' } else { 'Information' }
    return @{ id = $MaintEngineId; type = $type; message = $line }
}

function Get-EnginesWithUpdate([string]$winget) {
    # The installed engines for which the winget source offers a newer version: only their holders are asked to exit.
    # Emitted one by one: the caller wraps it in @(...), and `return , @(...)` made that ONE item, an array, so
    # Wait-EnginesFree threw on it and the first window ended `error` for both engines (the DevBox, 13 Dec 04:00).
    $Engines | Where-Object {
        $e = $_
        if (-not (Get-PackageDir (Get-LinkTarget (Join-Path $WingetLinks $e.exe)))) { return $false }
        $have = Get-ToolVersion $e
        $show = Invoke-Winget $winget @('show', '--id', $e.id, '--exact', '--source', 'winget', '--disable-interactivity', '--accept-source-agreements') 120
        $latest = Get-ShowVersion $show.out
        $have -and $latest -and (Test-Newer $latest $have)
    }
}

function Invoke-AppCheck([string]$hostRoot, [long]$now) {
    # Every dedicated host under $hostRoot, at most about hourly. Returns the hosts' results, or $null if not due.
    $prev = Read-AppCheck
    if ($now - $prev.written_at -lt $AppCheckEverySeconds) { return $null }
    $work = Join-Path $Here ('appcheck-' + [guid]::NewGuid().ToString('n'))
    New-Item -ItemType Directory -Path $work | Out-Null   # inherits engine-update's ACL: Administrators and SYSTEM
    try {
        $hosts = [ordered]@{}
        foreach ($d in @(Get-ChildItem -LiteralPath $hostRoot -Directory -ErrorAction SilentlyContinue | Sort-Object Name)) {
            $hi = if ($prev.highest.ContainsKey($d.Name)) { $prev.highest[$d.Name] } else { 0 }
            # A check that throws is a failure of that host, never a silent gap (u64-security 34167.1).
            try {
                $r = if ($d.Attributes -band [IO.FileAttributes]::ReparsePoint) { @{ state = 'failed'; reason = 'reparse-point'; serial = 0 } }
                     else { Test-HostApp $d.FullName $hi $work }
            } catch { $r = @{ state = 'failed'; reason = 'check-error'; serial = 0 } }
            $hosts[$d.Name] = @{ state = $r.state; reason = $r.reason; serial = $r.serial
                                 highest = [Math]::Max($hi, $(if ($r.state -eq 'ok') { $r.serial } else { 0 })) }
        }
        $tmp = Join-Path $Here ('app-check-' + [guid]::NewGuid().ToString('n') + '.tmp')
        [IO.File]::WriteAllText($tmp, (@{ v = 1; written_at = $now; hosts = $hosts } | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
        Move-Item -LiteralPath $tmp -Destination $AppCheckFile -Force
        foreach ($entry in (Get-AppCheckEvents $prev.last $hosts)) {
            try { Write-AppCheckEvent $entry } catch { }   # the file above stands; the log is the second path
        }
        return $hosts
    } finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# --- B-104 part 2, P3a: SYSTEM applies a host's release (host-code-integrity.md 4.3; u64-security 34242) -----------
# The host only ASKS: it writes state\requests\update.json (serial and commit). Nothing else in it is trusted. This task
# then decides everything itself: it refuses unless the host's home is already admin-owned (P3b's flip), fetches the
# release into its own admin-only work folder (safe git, as the bootstrap), verifies the signature with touch and PIN
# against the pinned keys, the serial floor and the tree, and applies only while the host is idle. It stages
# app.next, STOPS the host's task and waits until no Python runs from that home, swaps by rename (app -> app.prev,
# app.next -> app), and STARTS the task again, so the new code first runs as the host's own account, never as SYSTEM.
# Health is its own P1 check of the new files plus the host's fresh heartbeat at the new release; failure or silence
# swaps back. The floor is never raised by a failure. Every outcome is written to the admin-only apply-record.json, for
# the host to report, and to the Application log, which the host can't suppress. A second refusal of the same serial
# is held-by-self: it's not retried until a different release is asked for.
$GitExe = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Git\cmd\git.exe'
$ReleaseRepo, $ReleaseFolder = 'https://github.com/u64a/strugglebus', 'worker-host'   # the bootstrap's built-in source
$ApplyStateFile = Join-Path $Here 'apply-record.json'
$RequestMax = 1KB
$StopWaitSeconds, $HealthWaitSeconds, $HealthPollSeconds = 120, 600, 20
$ApplyFailedId, $ApplyOkId = 4612, 4613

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

function Test-InstalledPath([string]$path) {
    # Pure: the host's own rule (workerhost/update.py wanted): the files a host runs, which tree_sha256 covers.
    if ($path -cin 'wh.py', 'config.template.toml', 'README.md') { return $true }
    return $path -cmatch '^workerhost/[A-Za-z0-9_]+\.py$'
}

function Read-UpdateRequest([string]$homeDir) {
    # The host's request, through Read-HomeFile and capped: @{ serial; commit }, or $null. A cycle with no request is
    # this one small read (u64-security 34242.4).
    $b = Read-HomeFile $homeDir 'state\requests\update.json' $RequestMax
    if ($null -eq $b) { return $null }
    try { $o = [Text.Encoding]::UTF8.GetString($b) | ConvertFrom-Json } catch { return $null }
    if (-not $o -or "$($o.serial)" -notmatch '^[0-9]{1,9}$' -or "$($o.commit)" -cnotmatch '^[0-9a-f]{40}$') { return $null }
    return @{ serial = [int]$o.serial; commit = [string]$o.commit }
}

function Get-FolderAces([string]$path) {
    # A folder's owner and access rules, as SIDs, in the shape Get-AclProblem reads.
    $acl = Get-Acl -LiteralPath $path
    $aces = foreach ($r in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        @{ sid = $r.IdentityReference.Value; rights = [int]$r.FileSystemRights; allow = ($r.AccessControlType -eq 'Allow')
           inheritOnly = [bool]($r.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) }
    }
    return @{ owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value; aces = @($aces) }
}

function Get-HomeBoundaryProblem([string]$homeDir) {
    # Why this task must not write in this home yet, or $null (u64-security 34242.1): the home itself, app\ and its
    # package must be owned by Administrators, SYSTEM or TrustedInstaller, with no write, delete-child, permission or
    # ownership right for anyone else (Get-AclProblem). Until P3b's flip they're the account's, so an early request
    # changes nothing.
    $app = Join-Path $homeDir 'app'
    if (-not (Test-ReparseFree $homeDir $app)) { return 'reparse-point' }
    foreach ($path in @($homeDir, $app, (Join-Path $app 'workerhost'))) {
        if (-not (Test-Path -LiteralPath $path)) { continue }
        $a = Get-FolderAces $path
        if (Get-AclProblem $a.owner $a.aces) { return 'not-admin-owned' }
    }
    return $null
}

function Read-ReleaseFields([string]$text) {
    # Pure: serial, version, commit and tree_sha256 of a release.toml, each exactly once before the first [table].
    $h = Read-ReleaseHead $text
    if (-not $h) { return $null }
    $head = ($text -split '(?m)^\s*\[', 2)[0]
    $v = [regex]::Matches($head, '(?m)^version = "([0-9][0-9A-Za-z.+-]{0,31})"\r?$')
    $c = [regex]::Matches($head, '(?m)^commit = "([0-9a-f]{40})"\r?$')
    if ($v.Count -ne 1 -or $c.Count -ne 1) { return $null }
    return @{ serial = $h.serial; tree = $h.tree; version = $v[0].Groups[1].Value; commit = $c[0].Groups[1].Value }
}

function Get-SystemRelease([string]$work) {
    # The newest release on main, from a fresh bare clone in this run's admin-only work folder, verified here: the
    # signature by a pinned release key with touch and PIN, then the host files against tree_sha256. @{ fields; data;
    # sig; files } or a reason string.
    $mirror = Join-Path $work 'release.git'
    Invoke-GitBytes $GitExe @('clone', '--quiet', '--bare', '--filter=blob:none', '--single-branch', '--branch', 'main', $ReleaseRepo, $mirror) $work | Out-Null
    $g = { param([string[]]$a) Invoke-GitBytes $GitExe (@('--git-dir', $mirror) + $a) $work }
    $data = [byte[]](& $g @('cat-file', 'blob', "main:$ReleaseFolder/release.toml"))
    $sig = [Text.Encoding]::ASCII.GetString([byte[]](& $g @('cat-file', 'blob', "main:$ReleaseFolder/release.toml.sig")))
    $ok, $why = Test-PinnedSignature $data $sig $work $PinnedSigners $ReleaseNs
    if (-not $ok) { return 'signature-invalid' }
    $rel = Read-ReleaseFields ([Text.Encoding]::UTF8.GetString($data))
    if (-not $rel) { return 'release-invalid' }
    $listing = [Text.Encoding]::UTF8.GetString([byte[]](& $g @('ls-tree', '-r', '-z', '--full-tree', $rel.commit, '--', $ReleaseFolder)))
    $files = @{}
    foreach ($entry in ($listing -split "`0")) {
        if (-not $entry) { continue }
        $meta, $full = $entry -split "`t", 2
        if (($meta -split ' ')[1] -ne 'blob' -or -not $full.StartsWith("$ReleaseFolder/")) { continue }
        $rp = $full.Substring($ReleaseFolder.Length + 1)
        if (Test-InstalledPath $rp) { $files[$rp] = [byte[]](& $g @('cat-file', 'blob', "$($rel.commit):$full")) }
    }
    if ((Get-TreeSha256 $files) -cne $rel.tree) { return 'tree-mismatch' }
    return @{ fields = $rel; data = $data; sig = [Text.Encoding]::ASCII.GetBytes($sig); files = $files }
}

function ConvertTo-IsolatedWhCmd([byte[]]$bytes) {
    # Pure: wh.cmd with -I after its python.exe, exactly as update.isolate_wh_cmd does (bytes kept, CRLF kept).
    $text = [Text.Encoding]::GetEncoding(28591).GetString($bytes)
    $fixed = [regex]::Replace($text, '(?im)^("[^"\r\n]*\\python[w]?\.exe")( -I)? (")', '$1 -I $3')
    return [Text.Encoding]::GetEncoding(28591).GetBytes($fixed)
}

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

function Test-NoReparseUnder([string]$dir) {
    # Is there no reparse point anywhere under $dir? It walks the tree itself and never enters one.
    foreach ($e in @(Get-ChildItem -LiteralPath $dir -Force -ErrorAction Stop)) {
        if ($e.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
        if ($e.PSIsContainer -and -not (Test-NoReparseUnder $e.FullName)) { return $false }
    }
    return $true
}

function New-AppNext([string]$homeDir, $rel) {
    # app.next, made by SYSTEM inside the admin-owned home: the release's files, the signed release it came from, the
    # installed record the host reads (update.INSTALLED), and wh.cmd carried over from app\ with -I.
    $next = Join-Path $homeDir 'app.next'
    Remove-TreeNoFollow $next
    New-Item -ItemType Directory -Path $next | Out-Null
    foreach ($rp in $rel.files.Keys) {
        $to = Join-Path $next ($rp -replace '/', '\')
        New-Item -ItemType Directory -Force -Path (Split-Path $to) | Out-Null
        [IO.File]::WriteAllBytes($to, [byte[]]$rel.files[$rp])
    }
    [IO.File]::WriteAllBytes((Join-Path $next 'RELEASE.toml'), [byte[]]$rel.data)
    [IO.File]::WriteAllBytes((Join-Path $next 'RELEASE.toml.sig'), [byte[]]$rel.sig)
    $record = [ordered]@{ version = $rel.fields.version; serial = $rel.fields.serial; commit = $rel.fields.commit; tree_sha256 = $rel.fields.tree }
    [IO.File]::WriteAllText((Join-Path $next 'RELEASE.json'), (($record | ConvertTo-Json) + "`n"), [Text.UTF8Encoding]::new($false))
    $cmd = Join-Path (Join-Path $homeDir 'app') 'wh.cmd'
    if (Test-Path -LiteralPath $cmd) { [IO.File]::WriteAllBytes((Join-Path $next 'wh.cmd'), (ConvertTo-IsolatedWhCmd ([IO.File]::ReadAllBytes($cmd)))) }
    return $next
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

function Test-HostRunning([string]$homeDir) {
    # Is any Python running from this home (the supervisor, its child, a worker's wh call)? Matched by command line, so
    # the account can hold an apply off by keeping such a process alive: denial of service only, never a wrong apply,
    # and it shows as host-wont-stop (accepted, u64-security 34256).
    $procs = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue)
    return [bool](@($procs | Where-Object { "$($_.CommandLine)".IndexOf($homeDir, [StringComparison]::OrdinalIgnoreCase) -ge 0 }).Count)
}

function Wait-HostStopped([string]$homeDir, [int]$seconds) {
    $end = (Get-Date).AddSeconds($seconds)
    while (Test-HostRunning $homeDir) {
        if ((Get-Date) -gt $end) { return $false }
        Start-Sleep -Seconds 3
    }
    return $true
}

function Switch-App([string]$homeDir) {
    # app -> app.prev, app.next -> app, as a pair: if the second rename fails, the first is undone (never half-swapped).
    $app, $prev, $next = (Join-Path $homeDir 'app'), (Join-Path $homeDir 'app.prev'), (Join-Path $homeDir 'app.next')
    Remove-TreeNoFollow $prev
    Move-Item -LiteralPath $app -Destination $prev
    try { Move-Item -LiteralPath $next -Destination $app } catch { Move-Item -LiteralPath $prev -Destination $app; throw }
}

function Restore-App([string]$homeDir) {
    # Undo a swap: app -> app.failed, app.prev -> app, as a pair.
    $app, $prev, $failed = (Join-Path $homeDir 'app'), (Join-Path $homeDir 'app.prev'), (Join-Path $homeDir 'app.failed')
    Remove-TreeNoFollow $failed
    Move-Item -LiteralPath $app -Destination $failed
    try { Move-Item -LiteralPath $prev -Destination $app } catch { Move-Item -LiteralPath $failed -Destination $app; throw }
}

function Test-HostHealthy([string]$homeDir, $fields, [double]$since, [int]$floor, [string]$work) {
    # The new code's health from what this task can trust: its own P1 check of the new files (admin-only), then the
    # host's heartbeat after the start, at the new release. The heartbeat is the account's to write, so it can only keep
    # or undo the swap, never choose what's installed.
    $c = Test-HostApp $homeDir $floor $work
    if ($c.state -ne 'ok' -or $c.serial -ne $fields.serial) { return $false }
    $b = Read-HomeFile $homeDir 'state\status.json' $StatusMax
    if ($null -eq $b) { return $false }
    try { $s = [Text.Encoding]::UTF8.GetString($b) | ConvertFrom-Json } catch { return $false }
    $updated = 0.0
    [void][double]::TryParse("$($s.updated)", [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$updated)
    return ($updated -gt $since -and "$($s.release.version)" -ceq $fields.version -and "$($s.release.serial)" -eq "$($fields.serial)")
}

function Read-ApplyState {
    try { $s = Get-Content -LiteralPath $ApplyStateFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $s = $null }
    $out = @{}
    if ($s) { foreach ($p in @($s.hosts.PSObject.Properties)) { $out[$p.Name] = $p.Value } }
    return $out
}

function Write-ApplyState($hosts) {
    $tmp = Join-Path $Here ('apply-record-' + [guid]::NewGuid().ToString('n') + '.tmp')
    [IO.File]::WriteAllText($tmp, (@{ v = 1; written_at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); hosts = $hosts } | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $tmp -Destination $ApplyStateFile -Force
}

function Get-ApplyRecord($prev, [string]$name, $req, $result) {
    # Pure: the host's new record. A refusal or rollback of the same serial a second time running is held-by-self, and
    # that serial isn't tried again until a different one is asked for (u64-security 34242.3).
    $same = $prev -and "$($prev.serial)" -eq "$($req.serial)" -and @('apply-refused', 'update-rolled-back', 'update-failed', 'restore-failed', 'held-by-self') -contains $prev.outcome
    $failed = @('apply-refused', 'update-rolled-back', 'update-failed', 'restore-failed') -contains $result.outcome
    $failures = if ($same -and $failed) { [int]$prev.failures + 1 } elseif ($failed) { 1 } else { 0 }
    $outcome = if ($failed -and $failures -ge 2) { 'held-by-self' } else { $result.outcome }
    return [ordered]@{ serial = $req.serial; commit = $req.commit; outcome = $outcome; reason = $result.reason
                       failures = $failures; at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
}

function Get-ApplyEvent([string]$name, $record) {
    # Pure: the Application log line for an outcome (the second path, which the host can't suppress).
    if ($record.outcome -eq 'applied') {
        return @{ id = $ApplyOkId; type = 'Information'; message = "APPLY-OK host=$name serial=$($record.serial)" }
    }
    return @{ id = $ApplyFailedId; type = 'Error'; message = "APPLY-FAILED host=$name serial=$($record.serial) outcome=$($record.outcome) reason=$($record.reason)" }
}

function Invoke-HostApply([string]$homeDir, $req, [string]$hostRoot) {
    # One request: @{ outcome = applied|apply-refused|update-rolled-back|waiting; reason }. Nothing is written in the
    # home until the boundary is checked, the release verified, and the host is idle and stopped.
    $why = Get-HomeBoundaryProblem $homeDir
    if ($why) { return @{ outcome = 'apply-refused'; reason = $why } }
    $work = Join-Path $Here ('apply-' + [guid]::NewGuid().ToString('n'))
    New-Item -ItemType Directory -Path $work | Out-Null
    $markerSet = $false
    try {
        try { $rel = Get-SystemRelease $work } catch { return @{ outcome = 'apply-refused'; reason = 'fetch-failed' } }
        if ($rel -is [string]) { return @{ outcome = 'apply-refused'; reason = $rel } }
        $f = $rel.fields
        if ($f.serial -ne $req.serial -or $f.commit -cne $req.commit) { return @{ outcome = 'apply-refused'; reason = 'not-current' } }
        $kb = Read-HomeFile $homeDir 'app\RELEASE.toml' $ReleaseMax
        $installed = if ($kb) { Read-ReleaseHead ([Text.Encoding]::UTF8.GetString($kb)) } else { $null }
        if ($installed -and $f.serial -le $installed.serial) { return @{ outcome = 'apply-refused'; reason = 'not-newer' } }
        $name = Split-Path $homeDir -Leaf
        $floor = [int]((Read-AppCheck).highest[$name])
        if ($f.serial -lt $floor) { return @{ outcome = 'apply-refused'; reason = 'rolled-back' } }
        $task = Get-HostTask $homeDir
        if (-not $task) { return @{ outcome = 'apply-refused'; reason = 'no-task' } }
        if (-not (Test-NoReparseUnder (Join-Path $homeDir 'app'))) { return @{ outcome = 'apply-refused'; reason = 'reparse-point' } }
        # Idle, with admission closed first, as for the engines.
        Set-Marker 'waiting'
        $markerSet = $true
        Wait-Beating $SettleSeconds 'waiting'
        $busy = Get-BusyHosts $hostRoot ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) $BusyFreshSeconds @()
        if ($busy -contains $name) { return @{ outcome = 'waiting'; reason = 'busy' } }
        New-AppNext $homeDir $rel | Out-Null
        # From every Stop, the task is started again whatever happens (u64-security 34256.3).
        $since = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        Stop-ScheduledTask -InputObject $task
        try {
            if (-not (Wait-HostStopped $homeDir $StopWaitSeconds)) { return @{ outcome = 'apply-refused'; reason = 'host-wont-stop' } }
            try { Switch-App $homeDir } catch { return @{ outcome = 'apply-refused'; reason = 'swap-failed' } }
            $since = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        } finally {
            Start-ScheduledTask -InputObject $task
        }
        Remove-Item -LiteralPath $Marker -Force -ErrorAction SilentlyContinue
        $markerSet = $false
        $end = (Get-Date).AddSeconds($HealthWaitSeconds)
        while ((Get-Date) -lt $end) {
            Start-Sleep -Seconds $HealthPollSeconds
            if (Test-HostHealthy $homeDir $f $since $floor $work) { return @{ outcome = 'applied'; reason = $null } }
        }
        # Failure or silence: the previous code back, as a pair, and the host started on it, whatever happens. A
        # restore that fails is its own outcome: the host's code is in an unknown state (L12 in the SIEM).
        Stop-ScheduledTask -InputObject $task
        try {
            [void](Wait-HostStopped $homeDir $StopWaitSeconds)
            try { Restore-App $homeDir } catch { return @{ outcome = 'restore-failed'; reason = 'restore-error' } }
            return @{ outcome = 'update-rolled-back'; reason = 'unhealthy' }
        } finally {
            Start-ScheduledTask -InputObject $task
        }
    } finally {
        if ($markerSet) { Remove-Item -LiteralPath $Marker -Force -ErrorAction SilentlyContinue }
        Remove-TreeNoFollow $work
    }
}

function Invoke-ApplyRequests([string]$hostRoot) {
    # Every dedicated host's request, if it has one. A host held on a serial, or already done with it, isn't retried.
    $state = Read-ApplyState
    $changed = $false
    foreach ($d in @(Get-ChildItem -LiteralPath $hostRoot -Directory -ErrorAction SilentlyContinue | Sort-Object Name)) {
        if ($d.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        $req = Read-UpdateRequest $d.FullName
        if (-not $req) { continue }
        $prev = $state[$d.Name]
        if ($prev -and "$($prev.serial)" -eq "$($req.serial)" -and @('applied', 'held-by-self') -contains $prev.outcome) { continue }
        try { $result = Invoke-HostApply $d.FullName $req $hostRoot } catch { $result = @{ outcome = 'apply-refused'; reason = 'apply-error' } }
        if ($result.outcome -eq 'waiting') { continue }
        $record = Get-ApplyRecord $prev $d.Name $req $result
        $state[$d.Name] = $record
        $changed = $true
        try { Write-AppCheckEvent (Get-ApplyEvent $d.Name $record) } catch { }
    }
    if ($changed) { Write-ApplyState $state }
}

# --- B-121 phase 3a: the site's signers document, verified and applied by SYSTEM (strugglebus-notes design/B-121-phase3,
#     sections 3 and 4; u64-security 36972 and 37895; formats bus-dev 37924 and 37932) ------------------------------------
# Each host only CARRIES the latest document the bus serves under the name `signers`, either kind, as a request in its
# state: state\requests\signers.toml and .sig (one file of 1 to 4 armoured blocks). Nothing in it is trusted: this task
# verifies every block itself against the machine's pinned allowed_signers, in strugglebus-signers, and decides
# everything from what THIS PC has applied, in its admin-only engine-update\signers\. With no request and nothing
# pending, a cycle writes nothing at all (bus-dev 37910). Until an administrator's `bootstrap -EngineUpdater` gives the
# site's keys strugglebus-signers, no key may sign here, so every document is refused: it is inert until then.
$SignersNs = 'strugglebus-signers'
$SignersDir = Join-Path $Here 'signers'
$SignersStateFile = Join-Path $SignersDir 'signers-now.json'       # admin-written: applied, pending, contested
$SignersAcceptedFile = Join-Path $SignersDir 'accepted-signers.json' # hosts read it: the applied serial (status)
$SignersRecordFile = Join-Path $SignersDir 'record.json'             # hosts read it: numbered outcomes (events)
$SignersDocMax, $SignersSigMax = 64KB, 4096
$SignersMaxSigners, $SignersMaxBlocks, $SignersRecordMax = 32, 4, 50
$SignersWaitSeconds = 24 * 3600   # rule 1: a one-human change waits this long from this PC's first verify
$SignersCoolSeconds = 24 * 3600   # rule 5: a newly pinned key signs nothing for this long (valid-after)
$SignersSiteNs = @('strugglebus-fleet', 'strugglebus-host-command', 'strugglebus-signers', 'strugglebus-tools')
$SignersFloorNs = @('strugglebus-fleet', 'strugglebus-host-command', 'strugglebus-signers')
$SignersHumanRe = '^(?=.{1,64}$)[a-z0-9]+(?:-[a-z0-9]+)*$'
$SignersKeyType = 'sk-ssh-ed25519@openssh.com'
$SignersFailedId, $SignersOkId = 4614, 4615
$SignersRefusedEvery = 3600   # at most one signers-refused event per host this often: a worker can't flood the SIEM

function Read-SignersToml([byte[]]$bytes) {
    # Pure: the strict TOML subset a signers document or a cancel may use (rule 4): ASCII only; top-level kind, serial,
    # cancels_serial and cancels_sha256, then [[signer]] tables of human, key and namespaces; whole-line comments and
    # blank lines; basic strings with no escapes; plain integers; an array of such strings. Anything else refuses the
    # whole document (toml-invalid), and so does a key given twice in one table (duplicate-key). @{ doc } or @{ reason }.
    foreach ($b in $bytes) { if ($b -gt 126 -or ($b -lt 32 -and $b -ne 9 -and $b -ne 10 -and $b -ne 13)) { return @{ reason = 'toml-invalid' } } }
    $top = @{}
    $signers = New-Object System.Collections.Generic.List[hashtable]
    $cur, $inSigner = $top, $false
    foreach ($raw in ([Text.Encoding]::ASCII.GetString($bytes) -split "`n")) {
        $line = $raw.TrimEnd("`r").Trim()
        if ($line -eq '' -or $line.StartsWith('#')) { continue }
        if ($line -ceq '[[signer]]') { $cur = @{}; $signers.Add($cur); $inSigner = $true; continue }
        $m = [regex]::Match($line, '^([a-z][a-z0-9_]*)[ \t]*=[ \t]*(.+)$')
        if (-not $m.Success) { return @{ reason = 'toml-invalid' } }
        $k, $v = $m.Groups[1].Value, $m.Groups[2].Value
        $allowed = if ($inSigner) { @('human', 'key', 'namespaces') } else { @('kind', 'serial', 'cancels_serial', 'cancels_sha256') }
        if ($allowed -cnotcontains $k) { return @{ reason = 'toml-invalid' } }
        if ($cur.ContainsKey($k)) { return @{ reason = 'duplicate-key' } }
        if ($v -cmatch '^(0|[1-9][0-9]{0,14})$') { $cur[$k] = [long]$v }
        elseif ($v -cmatch '^"([^"\\]*)"$') { $cur[$k] = $Matches[1] }
        elseif ($v -cmatch '^\[[ \t]*("[^"\\]*"([ \t]*,[ \t]*"[^"\\]*")*)?[ \t]*,?[ \t]*\]$') {
            $cur[$k] = [string[]]@([regex]::Matches($v, '"([^"\\]*)"') | ForEach-Object { $_.Groups[1].Value })
        } else { return @{ reason = 'toml-invalid' } }
    }
    $kind = $top['kind']
    if ($kind -isnot [string] -or @('signers', 'cancel') -cnotcontains $kind) { return @{ reason = 'toml-invalid' } }
    if ($top['serial'] -isnot [long] -or $top['serial'] -lt 1) { return @{ reason = 'toml-invalid' } }
    $doc = @{ kind = $kind; serial = $top['serial']; signers = @() }
    if ($kind -ceq 'cancel') {
        if ($signers.Count -or $top['cancels_serial'] -isnot [long] -or "$($top['cancels_sha256'])" -cnotmatch '^[0-9a-f]{64}$') { return @{ reason = 'toml-invalid' } }
        $doc.cancels_serial, $doc.cancels_sha256 = $top['cancels_serial'], $top['cancels_sha256']
        return @{ doc = $doc }
    }
    if ($top.ContainsKey('cancels_serial') -or $top.ContainsKey('cancels_sha256')) { return @{ reason = 'toml-invalid' } }
    $list = New-Object System.Collections.Generic.List[hashtable]
    foreach ($s in $signers) {
        if ($s.Count -ne 3 -or $s['human'] -isnot [string] -or $s['key'] -isnot [string] -or $s['namespaces'] -isnot [string[]]) { return @{ reason = 'toml-invalid' } }
        $parts = $s['key'] -split ' '
        $list.Add(@{ human = $s['human']; type = $parts[0]; blob = $(if ($parts.Count -eq 2) { $parts[1] } else { '' }); namespaces = $s['namespaces'] })
    }
    $doc.signers = $list.ToArray()
    return @{ doc = $doc }
}

function Test-SkBlob([string]$type, [string]$blob) {
    # Pure: is $blob a public key of $type (its own first wire field names the same type)?
    if ($blob -cnotmatch '^[A-Za-z0-9+/]+={0,2}$') { return $false }
    try { $bytes = [Convert]::FromBase64String($blob); $t, $at = Read-SshField $bytes 0 } catch { return $false }
    return [Text.Encoding]::ASCII.GetString($t[0]) -ceq $type
}

function Read-PinnedLines([string]$text) {
    # Pure: the pinned allowed_signers as lines: @{ raw; principal; namespaces; validAfter (UTC epoch, or 0); type;
    # blob; release }. A line that isn't a key line (a comment, a blank) has no type.
    foreach ($raw in ($text -split "`r?`n")) {
        $t = @($raw.Trim() -split '\s+' | Where-Object { $_ })
        $i = if ($t.Count -ge 3 -and -not $t[0].StartsWith('#')) { [array]::FindIndex([string[]]$t, [Predicate[string]] { param($x) $x -cmatch '^(sk-)?(ssh-|ecdsa-)' }) } else { -1 }
        if ($i -lt 1 -or $i + 1 -ge $t.Count) { @{ raw = $raw; type = $null }; continue }
        $opts = if ($i -gt 1) { ($t[1..($i - 1)] -join ' ') } else { '' }   # (1..0 would count DOWN in PowerShell)
        $ns = [regex]::Match($opts, '(?:^|,)namespaces="([^"]*)"')
        # valid-after as SYSTEM writes it (UTC, to the second); any other form counts as cooling for ever, never as
        # valid now: only the floor reads it, and it must never be met by a key OpenSSH may still refuse.
        $epoch = 0
        if ($opts -cmatch '(?:^|,)valid-after=') {
            $va = [regex]::Match($opts, '(?:^|,)valid-after="([0-9]{14})Z"(?:,|$)')
            $epoch = if ($va.Success) { [DateTimeOffset]::ParseExact($va.Groups[1].Value, 'yyyyMMddHHmmss', [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AssumeUniversal).ToUnixTimeSeconds() } else { 253402300799 }
        }
        $names = @($(if ($ns.Success) { $ns.Groups[1].Value -split ',' } else { @() }))
        @{ raw = $raw; principal = $t[0]; namespaces = $names; anyNs = -not $ns.Success; validAfter = $epoch; type = $t[$i]; blob = $t[$i + 1]
           release = ($t[0] -ceq 'release' -or $names -ccontains 'strugglebus-release') }
    }
}

function Get-SignersFloorProblem($doc, $pinned, [long]$now) {
    # Pure: rule 4's floor. After applying $doc, each of fleet, host-command and signers must still have a key that is
    # valid NOW: listed in $doc for that namespace, pinned now, and not cooling. A key the document adds is cooling by
    # definition (rule 5), so a document whose only keys for a namespace are new is refused. 'floor' or $null.
    $validNow = @{}
    foreach ($l in $pinned) { if ($l.type -and -not $l.release -and $l.validAfter -le $now) { $validNow[$l.blob] = $true } }
    foreach ($ns in $SignersFloorNs) {
        if (-not @($doc.signers | Where-Object { $_.namespaces -ccontains $ns -and $validNow.ContainsKey($_.blob) }).Count) { return 'floor' }
    }
    return $null
}

function Split-SignatureBlocks([string]$sig) {
    # Pure: the armoured SSHSIG blocks of a .sig, 1 to 4, each exactly as written; $null when there are none, more than
    # four, or anything but whitespace outside them (bus-dev 37924).
    $re = '-----BEGIN SSH SIGNATURE-----\r?\n[A-Za-z0-9+/=\r\n]+?-----END SSH SIGNATURE-----'
    $blocks = @([regex]::Matches($sig, $re) | ForEach-Object { $_.Value })
    if ($blocks.Count -lt 1 -or $blocks.Count -gt $SignersMaxBlocks) { return $null }
    if (([regex]::Replace($sig, $re, '')).Trim() -ne '') { return $null }
    return , ([string[]]$blocks)
}

function Get-KeyFingerprint([string]$blob) {
    # Pure: OpenSSH's SHA256 fingerprint of a public key's blob.
    $sha = [Security.Cryptography.SHA256]::Create()
    return 'SHA256:' + [Convert]::ToBase64String($sha.ComputeHash([Convert]::FromBase64String($blob))).TrimEnd('=')
}

function New-PinnedSignersText([string]$current, $doc, [long]$now) {
    # Pure: the pinned file after applying $doc. The site's lines become the document's signers, each
    # `<human> namespaces="..."[,valid-after="..."] sk-ssh-ed25519@openssh.com <key>`; a key not pinned now gets
    # valid-after = now + 24 h (rule 5), and a key still cooling keeps its own. The release lines are kept byte for
    # byte, in their order, after them. Line endings as the current file's.
    $nl = if ($current.Contains("`r`n")) { "`r`n" } else { "`n" }
    $pinned = @(Read-PinnedLines $current)
    $cooling = @{}
    $known = @{}
    foreach ($l in $pinned) { if ($l.type -and -not $l.release) { $known[$l.blob] = $true; if ($l.validAfter -gt $now) { $cooling[$l.blob] = $l.validAfter } } }
    $site = foreach ($s in $doc.signers) {
        $va = if (-not $known.ContainsKey($s.blob)) { $now + $SignersCoolSeconds } elseif ($cooling.ContainsKey($s.blob)) { $cooling[$s.blob] } else { 0 }
        $opt = 'namespaces="' + ($s.namespaces -join ',') + '"'
        if ($va) { $opt += ',valid-after="' + [DateTimeOffset]::FromUnixTimeSeconds($va).UtcDateTime.ToString('yyyyMMddHHmmss') + 'Z"' }
        '{0} {1} {2} {3}' -f $s.human, $opt, $s.type, $s.blob
    }
    $release = @($pinned | Where-Object { $_.type -and $_.release } | ForEach-Object { $_.raw })
    return ((@($site) + $release) -join $nl) + $nl
}

function Test-ReleaseLinesKept([string]$before, [string]$after) {
    # Pure: are the release lines exactly the same, in the same order?
    $a = @(Read-PinnedLines $before | Where-Object { $_.type -and $_.release } | ForEach-Object { $_.raw })
    $b = @(Read-PinnedLines $after | Where-Object { $_.type -and $_.release } | ForEach-Object { $_.raw })
    return ($a -join "`n") -ceq ($b -join "`n")
}

function Test-PinnedFolderSafe([string]$dir) {
    # Is the pinned file's folder (and SYSTEM's own signers folder) owned by Administrators, SYSTEM or TrustedInstaller,
    # with no write, delete-child, permission or ownership right for anyone else (Get-AclProblem)? If a standard user
    # could create files there, it could plant a file SYSTEM then writes through (u64-security 38015.1).
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $false }
    $item = Get-Item -LiteralPath $dir -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    $a = Get-FolderAces $dir
    return -not (Get-AclProblem $a.owner $a.aces)
}

function Write-NewFile([string]$dir, [string]$text) {
    # A new file of SYSTEM's own, with a random name in $dir, created only if it doesn't exist (FileMode.CreateNew), so
    # nobody can have planted it or hold a handle to it. Its path.
    $path = Join-Path $dir ('.signers-' + [guid]::NewGuid().ToString('N') + '.tmp')
    $bytes = [Text.Encoding]::ASCII.GetBytes($text)
    $fs = New-Object IO.FileStream($path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $fs.Write($bytes, 0, $bytes.Length); $fs.Flush($true) } finally { $fs.Dispose() }
    return $path
}

function Set-PinnedSigners([string]$text, [long]$serial, [long]$now, [string]$path = $PinnedSigners) {
    # Write the new pinned file atomically, keeping the old one as signers\allowed_signers.before-<serial>, then read
    # it back: the exact bytes, the release lines unchanged, the floor still met. Otherwise put the old file back.
    # $true when it holds; $false (write-failed) after a restore, or at once, changing nothing, when the pinned file's
    # folder or SYSTEM's own isn't admin-only. Each new copy is SYSTEM's own file (Write-NewFile) in its own folder,
    # then swapped in by File.Replace, which keeps the pinned file's own permissions (u64-security 38015.1).
    if (-not (Test-PinnedFolderSafe (Split-Path -Parent $path)) -or -not (Test-PinnedFolderSafe $SignersDir)) { return $false }
    $before = [IO.File]::ReadAllText($path)
    $copy = Join-Path $SignersDir "allowed_signers.before-$serial"
    [IO.File]::WriteAllText($copy, $before, [Text.Encoding]::ASCII)
    [IO.File]::Replace((Write-NewFile $SignersDir $text), $path, [NullString]::Value)
    $back = [IO.File]::ReadAllText($path)
    $floorOk = $true
    foreach ($ns in $SignersFloorNs) {
        if (-not @(Read-PinnedLines $back | Where-Object { $_.type -and -not $_.release -and $_.namespaces -ccontains $ns -and $_.validAfter -le $now }).Count) { $floorOk = $false }
    }
    if ($back -ceq $text -and (Test-ReleaseLinesKept $before $back) -and $floorOk) { return $true }
    [IO.File]::Replace((Write-NewFile $SignersDir $before), $path, [NullString]::Value)
    return $false
}

function Read-SignersState {
    # Admin-written (readable, nothing in it secret): what this PC has applied and has pending. A missing or
    # unreadable file is the empty state.
    try { $s = Get-Content -LiteralPath $SignersStateFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $s = $null }
    $state = @{ applied = $null; pending = $null; contested = $false; high = 0; seen = @(); n = 0; refused = @{} }
    if (-not $s) { return $state }
    if ($s.applied) { $state.applied = @{ serial = [long]$s.applied.serial; sha256 = [string]$s.applied.sha256
                                           signers = @($s.applied.signers | ForEach-Object { @{ human = [string]$_.human; blob = [string]$_.blob; namespaces = [string[]]@($_.namespaces) } }) } }
    if ($s.pending) { $state.pending = @{ serial = [long]$s.pending.serial; sha256 = [string]$s.pending.sha256; first = [long]$s.pending.first
                                           human = [string]$s.pending.human; data = [string]$s.pending.data; sig = [string]$s.pending.sig } }
    $state.contested = [bool]$s.contested
    $state.high = [long]$s.high
    $state.seen = @($s.seen | Where-Object { $_ })
    $state.n = [long]$s.n
    if ($s.refused) { foreach ($pp in $s.refused.PSObject.Properties) { $state.refused[$pp.Name] = [long]$pp.Value } }
    return $state
}

function Write-SignersState($state, $events) {
    # The state, then the numbered outcomes the hosts turn into events, then the applied serial they report. Each is
    # written whole (temp file, then rename) in the admin-only folder; hosts may read the last two.
    if (-not (Test-Path -LiteralPath $SignersDir)) { New-Item -ItemType Directory -Path $SignersDir | Out-Null }
    try { $rec = Get-Content -LiteralPath $SignersRecordFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $rec = $null }
    $list = @($(if ($rec -and $rec.events) { @($rec.events) } else { @() }))
    foreach ($e in $events) { $state.n++; $e.n = $state.n; $list += [pscustomobject]$e }
    $list = @($list | Select-Object -Last $SignersRecordMax)
    $state.seen = @($state.seen | Select-Object -Last 20)
    $files = [ordered]@{ $SignersStateFile = $state; $SignersRecordFile = @{ n = $state.n; events = $list } }
    if ($state.applied) {
        $files[$SignersAcceptedFile] = @{ serial = $state.applied.serial; sha256 = $state.applied.sha256
                                          signers = @($state.applied.signers | ForEach-Object { @{ human = $_.human; fingerprint = (Get-KeyFingerprint $_.blob); namespaces = $_.namespaces } }) }
    }
    foreach ($f in $files.Keys) {
        $tmp = "$f.new"
        [IO.File]::WriteAllText($tmp, (($files[$f] | ConvertTo-Json -Depth 6) + "`n"), [Text.UTF8Encoding]::new($false))
        Move-Item -LiteralPath $tmp -Destination $f -Force
    }
}

function Get-Sha256Hex([byte[]]$bytes) {
    $sha = [Security.Cryptography.SHA256]::Create()
    return (($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString('x2') }) -join '')
}

function Get-SignersShapeProblem($doc) {
    # Pure: rule 4's shape for a signers document, in the vectors' order (contracts/signers/README.md), each check over
    # every signer before the next: a release human or namespace; a human's name in the bus's form; namespaces drawn
    # from the four site namespaces, each once and at least one; every key a security key's (the type text AND the blob
    # inside it); no key listed twice (under one human, or two). The first problem's reason code, or $null.
    foreach ($s in $doc.signers) { if ($s.human -ceq 'release' -or $s.namespaces -ccontains 'strugglebus-release') { return 'release-key' } }
    foreach ($s in $doc.signers) { if ($s.human -cnotmatch $SignersHumanRe) { return 'human-name' } }
    foreach ($s in $doc.signers) {
        if ($s.namespaces.Count -eq 0 -or @($s.namespaces | Where-Object { $SignersSiteNs -cnotcontains $_ }).Count -or
            @($s.namespaces | Select-Object -Unique).Count -ne $s.namespaces.Count) { return 'namespace' }
    }
    foreach ($s in $doc.signers) { if ($s.type -cne $SignersKeyType -or -not (Test-SkBlob $s.type $s.blob)) { return 'key-type' } }
    if (@($doc.signers | ForEach-Object { $_.blob } | Select-Object -Unique).Count -ne $doc.signers.Count) { return 'key-twice' }
    return $null
}

function Get-SignersVerified([byte[]]$data, [string[]]$blocks, [string]$work, [string]$signers, [long]$now) {
    # Each block verified ON ITS OWN, as an ordinary signature in strugglebus-signers by a key the pinned file lets sign
    # there, at this cycle's time (a key still cooling doesn't verify, so never counts: rule 2): @{ keys (each @{ blob;
    # fingerprint; principal }); nopin }. nopin: a block verified without both touch and PIN, which refuses the whole
    # document (the vectors' sk-no-pin).
    $keys = @()
    $nopin = $false
    $pinned = @(Read-PinnedLines ([IO.File]::ReadAllText($signers)))
    foreach ($b in $blocks) {
        $ok, $why = Test-PinnedSignature $data ($b + "`n") $work $signers $SignersNs $now
        if ($why -eq 'no-pin') { $nopin = $true }
        if (-not $ok) { continue }
        # which key it was: the public key inside the signature, the only key it can have verified against
        $b64 = (($b -split "`n") | Where-Object { $_ -and $_ -notmatch '^-----' } | ForEach-Object { $_.Trim() }) -join ''
        $pk, $at = Read-SshField ([Convert]::FromBase64String($b64)) 10
        $blob = [Convert]::ToBase64String($pk[0])
        $line = @($pinned | Where-Object { $_.type -and -not $_.release -and $_.blob -ceq $blob }) | Select-Object -First 1
        if ($line) { $keys += @{ blob = $blob; fingerprint = (Get-KeyFingerprint $blob); principal = $line.principal } }
    }
    return @{ keys = $keys; nopin = $nopin }
}

function Get-SigningHumans($keys, $humans) {
    # Pure: rule 2. The distinct APPLIED humans among the keys that verified (fingerprint -> human, from what this PC
    # applied), never the document's own labels. Before any signers document has been applied ($humans empty), every
    # key pinned at install is the site owner's, so however their principals are named they count as ONE human, and the
    # first document always waits its 24 hours (design section 8).
    if (-not $humans -or -not $humans.Count) { return @($(if (@($keys).Count) { 'owner' } else { @() })) }
    return @($keys | ForEach-Object { $humans[$_.fingerprint] } | Where-Object { $_ } | Select-Object -Unique)
}

function Get-SignersDecision([byte[]]$data, [string]$sig, $ctx, [string]$work) {
    # One document, decided in the shared vectors' order (contracts/signers/README.md "The order of the checks"):
    # @{ outcome; reason; serial; human; doc; sha256; first }. outcome is apply, pending, cancelled, contested or
    # refused (with the host's reason code, 37920). $ctx: signers (the pinned file's path), now, humans (fingerprint ->
    # human, applied), serial (applied), pending (@{ serial; sha256; first; keep } or $null), contested, high (the
    # highest serial this PC has accepted, cancels included; 0 when unknown).
    $sha = Get-Sha256Hex $data
    $no = { param($why, $serial = 0) @{ outcome = 'refused'; reason = $why; serial = [long]$serial; sha256 = $sha } }
    # 1. size and count, before parsing
    if ($data.Length -gt $SignersDocMax) { return & $no 'too-large' }
    $tables = @(([Text.Encoding]::ASCII.GetString($data) -split "`n") | Where-Object { $_.Trim() -ceq '[[signer]]' }).Count
    if ($tables -gt $SignersMaxSigners) { return & $no 'too-many-signers' }
    # 2. signatures: 1 to 4 blocks and nothing else; each verified on its own; any without touch and PIN refuses all
    $blocks = Split-SignatureBlocks $sig
    if (-not $blocks -or [Text.Encoding]::ASCII.GetByteCount($sig) -gt $SignersSigMax) { return & $no 'signature-invalid' }
    $v = Get-SignersVerified $data $blocks $work $ctx.signers $ctx.now
    if ($v.nopin -or -not $v.keys.Count) { return & $no 'signature-invalid' }
    # 3. strict TOML
    $parsed = Read-SignersToml $data
    if ($parsed.reason) { return & $no $parsed.reason }
    $doc = $parsed.doc
    $humans = @(Get-SigningHumans $v.keys $ctx.humans)
    if (-not $humans.Count) { return & $no 'signature-invalid' $doc.serial }   # no APPLIED human signed it
    $base = @{ serial = $doc.serial; sha256 = $sha; doc = $doc; human = $humans[0] }
    # 4. a cancellation
    if ($doc.kind -ceq 'cancel') {
        $p = $ctx.pending
        if (-not $p -or $doc.cancels_serial -ne $p.serial -or $doc.cancels_sha256 -cne $p.sha256 -or $doc.serial -le $p.serial) {
            return & $no 'cancel-mismatch' $doc.serial
        }
        $base.serial = $p.serial
        # "removed" includes narrowed: a key the change keeps but no longer lets sign here (u64-security 38015.2)
        $base.outcome = if (@($v.keys | Where-Object { $p.keep -cnotcontains $_.blob }).Count) { 'contested' } else { 'cancelled' }
        return $base
    }
    # 5. a signers document: the shape, the serial, the floor
    $why = Get-SignersShapeProblem $doc
    if ($why) { return & $no $why $doc.serial }
    $isPending = $ctx.pending -and $ctx.pending.sha256 -ceq $sha
    if (-not $isPending -and ($doc.serial -le $ctx.serial -or ($ctx.pending -and $doc.serial -le $ctx.pending.serial) -or $doc.serial -le $ctx.high)) {
        return & $no 'serial-not-rising' $doc.serial
    }
    $why = Get-SignersFloorProblem $doc @(Read-PinnedLines ([IO.File]::ReadAllText($ctx.signers))) $ctx.now
    if ($why) { return & $no $why $doc.serial }
    # 6. who signed: two applied humans apply at once (and settle a contested PC); one waits 24 hours, unless contested
    if ($humans.Count -ge 2) { $base.outcome = 'apply'; return $base }
    if ($ctx.contested) { return & $no 'contested' $doc.serial }
    $base.first = if ($isPending) { $ctx.pending.first } else { $ctx.now }
    $base.outcome = if ($ctx.now -ge $base.first + $SignersWaitSeconds) { 'apply' } else { 'pending' }
    return $base
}

function Get-SignersContext($state, [long]$now, [string]$signers) {
    # The decision's view of this PC, from its own admin-only state.
    $humans = @{}
    if ($state.applied) { foreach ($s in $state.applied.signers) { $humans[(Get-KeyFingerprint $s.blob)] = $s.human } }
    $pending = $null
    if ($state.pending) {
        $pd = (Read-SignersToml ([Convert]::FromBase64String($state.pending.data))).doc
        # keep: the keys the pending change leaves able to sign a signers document; any other key it removes
        $pending = @{ serial = $state.pending.serial; sha256 = $state.pending.sha256; first = $state.pending.first
                      keep = @($(if ($pd) { $pd.signers | Where-Object { $_.namespaces -ccontains $SignersNs } | ForEach-Object { $_.blob } } else { @() })) }
    }
    return @{ signers = $signers; now = $now; humans = $humans; pending = $pending; contested = $state.contested
              serial = $(if ($state.applied) { $state.applied.serial } else { 0 }); high = $state.high }
}

function Step-Signers($state, [byte[]]$data, [string]$sig, [long]$now, [string]$work, [string]$signers = $PinnedSigners) {
    # One document against this PC's state: the events it causes, the state changed in place. Bytes once refused,
    # cancelled or applied are not decided again (state.seen); the pending document is, each cycle, for its 24 hours
    # and in case a second human has signed it since, but it causes an event only when its outcome changes.
    $sha = Get-Sha256Hex $data
    if ($state.seen -contains $sha) { return @() }
    $d = Get-SignersDecision $data $sig (Get-SignersContext $state $now $signers) $work
    $wasPending = $state.pending -and $state.pending.sha256 -ceq $sha
    switch ($d.outcome) {
        'refused' {
            $state.seen += $sha
            if ($wasPending) { $state.pending = $null }
            return @(@{ type = 'signers-refused'; serial = $d.serial; reason = $d.reason })
        }
        'pending' {
            if ($wasPending) { return @() }
            $state.pending = @{ serial = $d.serial; sha256 = $sha; first = $d.first; human = $d.human
                                data = [Convert]::ToBase64String($data); sig = $sig }
            $state.high = [Math]::Max($state.high, $d.serial)
            return @(@{ type = 'signers-pending'; serial = $d.serial; human = $d.human; wait_minutes = [int][Math]::Ceiling(($d.first + $SignersWaitSeconds - $now) / 60) })
        }
        'cancelled' { $state.seen += @($sha, $state.pending.sha256); $state.pending = $null; $state.high = [Math]::Max($state.high, $d.doc.serial); return @(@{ type = 'signers-cancelled'; serial = $d.serial; human = $d.human }) }
        'contested' { $state.seen += @($sha, $state.pending.sha256); $state.pending = $null; $state.contested = $true; $state.high = [Math]::Max($state.high, $d.doc.serial); return @(@{ type = 'signers-contested'; serial = $d.serial; human = $d.human }) }
        'apply' {
            $state.seen += $sha
            $state.pending = $null
            if (-not (Test-Path -LiteralPath $SignersDir)) { New-Item -ItemType Directory -Path $SignersDir | Out-Null }
            $text = New-PinnedSignersText ([IO.File]::ReadAllText($signers)) $d.doc $now
            if (-not (Set-PinnedSigners $text $d.serial $now $signers)) { return @(@{ type = 'signers-refused'; serial = $d.serial; reason = 'write-failed' }) }
            $state.applied = @{ serial = $d.serial; sha256 = $sha; signers = @($d.doc.signers | ForEach-Object { @{ human = $_.human; blob = $_.blob; namespaces = $_.namespaces } }) }
            $state.contested = $false
            $state.high = [Math]::Max($state.high, $d.serial)
            return @(@{ type = 'signers-applied'; serial = $d.serial })
        }
    }
    return @()
}

function Invoke-SignersRequests([string]$hostRoot, [long]$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) {
    # Every served host's request (they all carry the same bus document; a host that lies can only withhold it or
    # offer bytes that fail here), lowest serial first, then the pending document again for its 24 hours. Nothing is
    # written when nothing happened: no request, no change. A file over 64 KB is read only to the cap plus one byte,
    # so it is refused (too-large) without being taken in.
    $homes = Get-ServedHomes $hostRoot (Read-ToolsSettings)
    $requests = @{}
    $tooLarge = @()
    foreach ($h in $homes) {
        if ((Get-Item -LiteralPath $h -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        $rel = 'state\requests\signers.toml'
        $data = Read-HomeFile $h $rel ($SignersDocMax + 1)
        $sig = Read-HomeFile $h "$rel.sig" ($SignersSigMax + 1)
        if ($null -eq $data -and (Test-ReparseFree $h (Join-Path $h $rel))) {
            # over the cap: refused by its length alone, never read (once per length, so a host can't make noise)
            $len = (New-Object IO.FileInfo (Join-Path $h $rel)).Length
            if ($len -gt $SignersDocMax) { $tooLarge += @{ key = "too-large:$len"; home = (Split-Path $h -Leaf) } }
        }
        if ($null -eq $data -or $null -eq $sig) { continue }
        $sha = Get-Sha256Hex $data
        if (-not $requests.ContainsKey($sha)) { $requests[$sha] = @{ data = [byte[]]$data; sig = [Text.Encoding]::ASCII.GetString($sig); homes = @() } }
        $requests[$sha].homes += (Split-Path $h -Leaf)
    }
    $state = Read-SignersState
    $tooLarge = @($tooLarge | Where-Object { $state.seen -notcontains $_.key })
    if (-not $requests.Count -and -not $state.pending -and -not $tooLarge.Count) { return }
    if ($state.pending -and -not $requests.ContainsKey($state.pending.sha256)) {
        $requests[$state.pending.sha256] = @{ data = [Convert]::FromBase64String($state.pending.data); sig = $state.pending.sig; homes = @() }
    }
    $work = Join-Path $SignersDir ("work-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $work | Out-Null
    try {
        $events = @()
        # A refusal is an event at most once an hour per host that offered it; the rest are decided (and kept in
        # seen) the same, but not raised. Every other outcome is always raised.
        $raise = {
            param($e, [string[]]$homes)
            if ($e.type -ne 'signers-refused') { return $true }
            $fresh = @($homes | Where-Object { $now - [long]$state.refused[$_] -ge $SignersRefusedEvery })
            if ($homes.Count -and -not $fresh.Count) { return $false }
            foreach ($h in $homes) { $state.refused[$h] = $now }
            return $true
        }
        foreach ($t in $tooLarge) {
            if ($state.seen -contains $t.key) { continue }
            $state.seen += $t.key
            $e = @{ type = 'signers-refused'; serial = 0; reason = 'too-large' }
            if (& $raise $e @($t.home)) { $events += $e } else { $state.quiet = $true }
        }
        $ordered = @($requests.Values | Sort-Object { $r = Read-SignersToml $_.data; if ($r.doc) { $r.doc.serial } else { 0 } })
        foreach ($r in $ordered) {
            foreach ($e in @(Step-Signers $state $r.data $r.sig $now $work)) {
                if (& $raise $e @($r.homes)) { $events += $e } else { $state.quiet = $true }
            }
        }
        # every change of state comes with an event (or a refusal held back), so nothing is written otherwise
        if ($events.Count -or $state.quiet) { $state.Remove('quiet'); Write-SignersState $state $events }
        foreach ($e in $events) {
            $refused = $e.type -eq 'signers-refused'
            $msg = 'SIGNERS ' + (($e.Keys | Sort-Object | ForEach-Object { "$_=$($e[$_])" }) -join ' ')
            try { Write-AppCheckEvent @{ id = $(if ($refused) { $SignersFailedId } else { $SignersOkId }); type = $(if ($refused) { 'Warning' } else { 'Information' }); message = $msg } } catch { }
        }
        return $events
    } finally { Remove-TreeNoFollow $work }
}

if ($MyInvocation.InvocationName -eq '.') { return }

# --- 0. One run at a time on this PC (u64-security, #humans 29459): a second start exits at once. A holder that died
#        leaves the mutex abandoned, which is ours to take. Released when this process ends.
$mutex = New-Object Threading.Mutex($false, 'Global\StrugglebusEngineUpdate')
try { if (-not $mutex.WaitOne(0)) { exit 0 } } catch [Threading.AbandonedMutexException] { }
# Nothing the host account can write decides what happens from here: the window is the script's own, and the marker
# and result are admin-only. The account has no right to start this task at all (29459): it runs from its own triggers.

# --- 1. A marker left by a run that died: recover first, at any hour (the hourly trigger). Only a run that FINISHES
#        removes the marker; until then every host stays closed (fail closed; #humans 29453-29455).
if (Test-Path -LiteralPath $Marker) {
    $beat = (Get-Item -LiteralPath $Marker).LastWriteTimeUtc
    if (([DateTime]::UtcNow - $beat).TotalSeconds -lt 3 * $BeatSeconds) { exit 0 }   # a live run holds it
    Set-Marker 'recovering'
    # A dead run's exit request is withdrawn: sessions relaunch once the marker goes too (40414).
    Remove-Item -LiteralPath $ExitRequest -Force -ErrorAction SilentlyContinue
    $rec = Repair-AfterInterruption
    if ($rec.results.Count) { Write-Result (New-Result $(if ($rec.safe) { 'done' } else { 'interrupted' }) $rec.results @() 'recovery') }
    if ($rec.safe) { Remove-Item -LiteralPath $Marker -Force }
    exit 0
}

# --- 1b. B-104 part 2 (P1): check every dedicated host's code against its signed release, about hourly. Report only:
#        it changes nothing and never closes admission, and a failure of the check itself never stops the update.
# A failure of the whole check (before any host is reached) is still a line in the Application log, never silent.
try { [void](Invoke-AppCheck (Join-Path $SbRoot 'host') ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())) } catch {
    try { Write-AppCheckEvent @{ id = $AppCheckFailedId; type = 'Error'; message = 'APP-CHECK-FAILED host=* reason=check-error serial=0' } } catch { }
}

# --- 1c. B-104 part 2 (P3a): a dedicated host's request to update its own code, applied by this task. A cycle with no
#        request is one capped read per host. Never silent: an error is still a line in the Application log.
try { Invoke-ApplyRequests (Join-Path $SbRoot 'host') } catch {
    try { Write-AppCheckEvent @{ id = $ApplyFailedId; type = 'Error'; message = 'APPLY-FAILED host=* serial=0 outcome=apply-refused reason=apply-error' } } catch { }
}

# --- 1d. B-121 phase 3a: the site's signers document, if a host carries one (or a pending change is due). With no
#        request and nothing pending, nothing is read beyond one capped file per host and nothing is written.
try { [void](Invoke-SignersRequests (Join-Path $SbRoot 'host')) } catch {
    try { Write-AppCheckEvent @{ id = $SignersFailedId; type = 'Error'; message = 'SIGNERS-FAILED reason=signers-error' } } catch { }
}

# --- 2. The weekly update (B-119): the engines inside the weekly window, once that day; the tool list (B-106) with
#        them, or at the hourly trigger when a served host carries a newer signed list. Only when no host is busy.
$hostRoot = Join-Path $SbRoot 'host'
$inWindow = Test-EngineWindow (Get-Date)
$toolsDue = $false
try { $toolsDue = Test-ToolsDue $hostRoot } catch { $toolsDue = $false }
if (-not $inWindow -and -not $toolsDue) { exit 0 }
$last = Read-LastResult
$enginesDone = $last -and $last.day -eq (Get-Date).ToString('yyyy-MM-dd') -and $last.state -eq 'done' -and $last.mode -eq 'update'
$runEngines = $inWindow -and -not $enginesDone
if (-not $runEngines -and -not $toolsDue) { exit 0 }
$extraHomes = @((Read-ToolsSettings).homes)
Set-Marker 'waiting'   # admission closed FIRST (condition 4): from here, no host takes a new task
Wait-Beating $SettleSeconds 'waiting'   # every host's loop sees the marker; a claim already in flight lands
$deadline = (Get-Date).AddSeconds($WaitIdleSeconds)
$busy = Get-BusyHosts $hostRoot ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) $BusyFreshSeconds $extraHomes
while ($busy.Count -and (Get-Date) -lt $deadline) {
    Wait-Beating 20 'waiting'
    $busy = Get-BusyHosts $hostRoot ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) $BusyFreshSeconds $extraHomes
}
if ($busy.Count) {
    # Nothing was touched: open again, and try on the next run inside the window.
    Write-Result (New-Result 'waiting' @() $busy)
    Remove-Item -LiteralPath $Marker -Force
    exit 0
}
$results = @()
$script:Touching = $null
if ($runEngines) {
    Write-MaintEvent @{ id = $MaintStartedId; type = 'Information'; message = (Get-MaintStartedLine) }
    try {
        $winget = Get-SystemWinget
        Set-WingetArchiveTar $winget
        # The sessions holding an engine that has an update waiting are asked to exit, and given time to (40414);
        # what is still held after that is skipped, by Update-OneEngine's own check, never forced.
        Wait-EnginesFree @(Get-EnginesWithUpdate $winget)
        foreach ($e in $Engines) {
            Set-Marker 'updating'
            $results += Update-OneEngine $e $winget
        }
    } catch {
        # An unexpected error: what wasn't reached is reported as failed and untouched; anything mid-replacement is
        # unsafe, so the marker stays and the next run recovers.
        $reason = if ("$($_.Exception.Message)" -match '^[a-z]+(-[a-z]+)*$') { $_.Exception.Message } else { 'error' }
        $done = @($results | ForEach-Object { $_.tool })
        $results += @(foreach ($e in $Engines) { if ($done -notcontains $e.tool) { @{ tool = $e.tool; outcome = 'failed'; reason = $reason; safe = ($e.tool -ne $script:Touching) } } })
    }
    foreach ($r in $results) { Write-MaintEvent (Get-MaintEngineEntry $r) }
}
# The tool list: never the engines' programs, never a reason for the marker to stay (a tool is installed whole into a
# new folder, or by pip, or not at all), so its failures are reported, never fail closed.
$tools = $null
try { $tools = Update-Tools $hostRoot } catch {
    $tools = @{ section = $null; events = @(@{ tool = 'tools'; outcome = 'failed'; reason = 'install-failed' }); dry_run = $false }
}
$safe = -not ($results | Where-Object { -not $_.safe })
Write-Result (New-Result $(if ($safe) { 'done' } else { 'interrupted' }) $results @() $(if ($runEngines) { 'update' } else { 'tools' }) $tools)
if ($runEngines) { Write-MaintEvent @{ id = $MaintFinishedId; type = $(if ($safe) { 'Information' } else { 'Error' }); message = "MAINTENANCE-FINISHED state=$(if ($safe) { 'done' } else { 'interrupted' })" } }
if ($safe) { Remove-Item -LiteralPath $Marker -Force }   # admission open again only when every tool is checked
exit 0
