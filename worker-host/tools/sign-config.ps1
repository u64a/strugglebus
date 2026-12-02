<#
.SYNOPSIS
  Signs a fleet.toml / baseline.toml / release.toml change with your YubiKey and pushes the signature; with -Merge it
  also merges it (docs/signing-keys.md section 6; releases: docs/design.md section 10a).

.DESCRIPTION
  Run on a signing PC (signing-keys.md section 5), from a clone of this repository, in PowerShell 7.

  -Pr <n>, step by step:
    1. Refuses a PR that changes anything but fleet.toml, baseline.toml, release.toml and their .sig files.
    2. Shows each changed file's diff against main and checks its serial is exactly main's + 1.
    3. Asks "sign?": read the change, this is the moment that counts.
    4. Signs the file's exact bytes as git stores them in the PR (never a working copy) with
       ssh-keygen -Y sign. The YubiKey asks for its PIN and blinks: touch it.
    5. Verifies the signature against keys/allowed_signers from main, as a host would.
    6. Commits the .sig to the PR branch and pushes it (a push fails if the branch moved meanwhile).
    7. Stops there by default: the PR is signed and NOT merged, so a release can wait for its gate (bus first, a test
       host, a window) and whoever holds that gate merges it. With -Merge: waits for the checks, then squash-merges.
    8. (-Merge only) Fetches main and verifies the merged file and signature once more, then prints the commit.
       Hosts pick up fleet.toml within fleet_refresh_minutes (15); `wh fleet status --refresh` on a
       host does it at once.
    9. For a release.toml: creates the GitHub Release v<version> at the released commit (for people to
       read; hosts read the signed release.toml, never the release page). Hosts announce it at their next
       check_at (01:00) and apply it in their window (03:00); `wh update now` on a host applies it sooner.

  In a shared repository (u64a/strugglebus) the host's signed files sit in its folder: give -Path worker-host.
  Then the files are <folder>/release.toml and so on, no GitHub Release page is made (that repository's releases
  belong to other products, and the App's updater reads them), and the check is against -Signers, since that
  repository carries no signer list. The first release at a new place starts at -FirstSerial: the old place's
  serial + 1, as make-release.py --continue-from prints.

  -Test: signs a throwaway text and verifies it, to check this PC can sign (after a rebuild).

  -File <path> -Signers <file>: signs one loose file (the fleet.toml the Windows App composes and saves for a new host,
  spec 2.2 step 10), in the namespace its name gives (fleet.toml, baseline.toml or release.toml), and writes
  <path>.sig beside it. It shows the serial and SHA-256, asks "sign?", verifies the new signature against -Signers as
  a host would, and checks it carries the YubiKey's touch AND PIN (flags 0x05), which the hosts require. No git, no PR.

  Nothing secret passes through this script: the private key never leaves the YubiKey, and the PIN
  goes from you to ssh-keygen directly.

.PARAMETER Pr
  The pull request number.
.PARAMETER Test
  Only check that this PC can sign.
.PARAMETER KeyFile
  The key handle file read back off the YubiKey (signing-keys.md 5.2). Default: ~\.ssh\id_ed25519_sk_strugglebus,
  else the one id_ed25519_sk_rk_strugglebus-signing_* file in ~\.ssh.
.PARAMETER Merge
  After signing, wait for the checks and squash-merge (the old default). Without it the PR is signed and left open:
  serials 23 to 25 merged themselves before their gate on 1 Dec 2026 (strugglebus-work 31567, Chris 31583).
.PARAMETER NoMerge
  Accepted so earlier commands still work; it changes nothing now that not merging is the default.
.PARAMETER Path
  The host's folder in a shared repository (e.g. worker-host). Default: the repository's top level.
.PARAMETER FirstSerial
  Only when the PR adds a signed file that main does not have yet: the serial it must start at (default 1).
.PARAMETER Signers
  The allowed_signers file to check the new signature against. Default: keys/allowed_signers on main (under -Path).

.EXAMPLE
  pwsh -File tools\sign-config.ps1 -Pr 31
.EXAMPLE
  pwsh -File worker-host\tools\sign-config.ps1 -Pr 21 -Path worker-host -FirstSerial 8 -Signers <file> -KeyFile <file>
.PARAMETER File
  A loose file to sign (no PR): fleet.toml, baseline.toml or release.toml by name. Needs -Signers.
.EXAMPLE
  pwsh -File tools\sign-config.ps1 -Test
.EXAMPLE
  pwsh -File worker-host\tools\sign-config.ps1 -File C:\Users\me\Desktop\fleet.toml -Signers <file> -KeyFile <file>
#>
[CmdletBinding()]
param(
    [int]$Pr = 0,
    [switch]$Test,
    [string]$KeyFile = '',
    [switch]$Merge,
    [switch]$NoMerge,
    [string]$Path = '',
    [int]$FirstSerial = 0,
    [string]$Signers = '',
    [string]$File = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($Merge -and $NoMerge) { throw '-Merge and -NoMerge contradict each other: give one (not merging is the default)' }

$Signed = [ordered]@{ 'fleet.toml' = 'strugglebus-fleet'; 'baseline.toml' = 'strugglebus-baseline'; 'release.toml' = 'strugglebus-release' }

function Say([string]$text) { Write-Host "[sign] $text" }

function Get-Prefix([string]$folder) {
    # Pure: "worker-host/" for -Path worker-host (either slash, no leading or trailing one), "" for the top level.
    $f = $folder.Replace('\', '/').Trim('/')
    if (-not $f) { return '' }
    if ($f -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$' -or $f -match '(^|/)\.\.?(/|$)') {
        throw "-Path $folder is not a plain folder name"
    }
    return "$f/"
}

function Test-PrFiles([string[]]$files, [string]$prefix = '') {
    # Only the signed files and their signatures may change in a signing PR: code never rides in on a config signature.
    $allowed = @('fleet.toml', 'fleet.toml.sig', 'baseline.toml', 'baseline.toml.sig', 'release.toml', 'release.toml.sig') |
        ForEach-Object { "$prefix$_" }
    return @($files | Where-Object { $allowed -notcontains $_ })
}

function Get-Serial([string]$text) {
    # The top-level `serial = <n>` (before the first [table]); $null if there is none.
    $head = ($text -split '(?m)^\s*\[', 2)[0]
    $m = [regex]::Match($head, '(?m)^\s*serial\s*=\s*(\d+)\s*(#.*)?$')
    if ($m.Success) { return [int]$m.Groups[1].Value }
    return $null
}

function Test-SerialStep($mainSerial, $prSerial, [int]$first = 0) {
    # A new file starts at 1, or at -FirstSerial when it continues another place's numbering; every change after that
    # is exactly one more than main (signing-keys.md 8). -FirstSerial never applies to a file main already has.
    if ($null -eq $prSerial) { return $false }
    if ($null -eq $mainSerial) { return $prSerial -eq $(if ($first -gt 0) { $first } else { 1 }) }
    return $prSerial -eq ($mainSerial + 1)
}

function Get-MaxSerial([object[]]$serials) {
    # Pure: the highest of the serials that parsed, or $null when none did.
    $nums = @($serials | Where-Object { $null -ne $_ } | ForEach-Object { [int]$_ })
    if ($nums.Count -eq 0) { return $null }
    return ($nums | Measure-Object -Maximum).Maximum
}

function Get-HighestSerial([string]$ref, [string]$name) {
    # The highest serial the file has EVER had on $ref, from every commit that touched it (u64-security 32917.2).
    # After a step-back (main restored to an older signed pair), main's current serial is lower than one already
    # signed and installed somewhere; "exactly one more" than the current one would sign that number a second time,
    # and a host already on it refuses it as not newer. $null when the file has never been on $ref. Run in the
    # repository (the -Pr flow's working folder).
    # --full-history: history simplification must never drop a commit that set the file (u64-security 32929).
    $commits = @(& git log --full-history --format=%H $ref -- ":(top)$name" 2>$null)
    if ($LASTEXITCODE -ne 0) { throw "git log of $name on $ref failed" }
    $serials = foreach ($c in @($commits | Where-Object { $_ -match '^[0-9a-f]{40}$' }) + @($ref)) {
        $text = (& git cat-file blob "${c}:$name" 2>$null) -join "`n"
        if ($LASTEXITCODE -eq 0) { Get-Serial $text }
    }
    return Get-MaxSerial @($serials)
}

function Find-SshKeygen {
    $candidates = @('C:\Program Files\OpenSSH\ssh-keygen.exe', (Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\OpenSSH\ssh-keygen.exe'))
    foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
    throw 'ssh-keygen not found: install Win32-OpenSSH (signing-keys.md 4.1). Git''s ssh-keygen cannot use the YubiKey.'
}

# Dot-sourced (the tests do this): define the functions above and stop here.
function Get-SignerPrincipals([string]$signersText) {
    # Pure: the principals named in an allowed_signers file (first field, comma-separated), in order, each once.
    # Wildcard patterns are skipped: the hosts (workerhost/signing.py) try only plain names.
    $out = [System.Collections.Generic.List[string]]::new()
    foreach ($line in ($signersText -split "`r?`n")) {
        $t = $line.Trim()
        if (-not $t -or $t.StartsWith('#')) { continue }
        foreach ($p in (($t -split '\s+')[0] -split ',')) {
            if ($p -cmatch '^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$' -and -not $out.Contains($p)) { $out.Add($p) }
        }
    }
    return , $out.ToArray()
}

function Get-FileNamespace([string]$path) {
    # Pure: the namespace a loose file is signed in, from its name alone; anything else is refused.
    $leaf = Split-Path $path -Leaf
    if (-not $Signed.Contains($leaf)) { throw "-File signs only $($Signed.Keys -join ', ') (by name): not $leaf" }
    return $Signed[$leaf]
}

function Get-SigFlags([string]$armored) {
    # Pure: the flags byte of an SSHSIG made by a security key (sk-*), or $null for any other key type. 0x01 is the
    # touch, 0x04 the PIN; the hosts require both (0x05). Layout: "SSHSIG", version, then strings publickey,
    # namespace, reserved, hash algorithm, signature; inside the signature: string type, string sig, byte flags.
    $b64 = (($armored -split "`r?`n") | Where-Object { $_ -and -not $_.StartsWith('-----') }) -join ''
    $b = [Convert]::FromBase64String($b64)
    if ($b.Length -lt 10 -or [Text.Encoding]::ASCII.GetString($b, 0, 6) -ne 'SSHSIG') { throw 'not an SSHSIG signature' }
    $script:sigPos = 10
    function Read-SshString {
        if ($script:sigPos + 4 -gt $b.Length) { throw 'the signature is cut short' }
        $n = ([int]$b[$script:sigPos] -shl 24) -bor ([int]$b[$script:sigPos + 1] -shl 16) -bor ([int]$b[$script:sigPos + 2] -shl 8) -bor [int]$b[$script:sigPos + 3]
        if ($n -lt 0 -or $script:sigPos + 4 + $n -gt $b.Length) { throw 'the signature is cut short' }
        $s = [byte[]]$b[($script:sigPos + 4)..($script:sigPos + 3 + $n)]
        if ($n -eq 0) { $s = [byte[]]@() }
        $script:sigPos += 4 + $n
        return , $s
    }
    foreach ($skip in 1..4) { Read-SshString | Out-Null }   # publickey, namespace, reserved, hash algorithm
    $sig = Read-SshString
    $b = $sig; $script:sigPos = 0
    $type = [Text.Encoding]::ASCII.GetString((Read-SshString))
    if (-not $type.StartsWith('sk-')) { return $null }
    Read-SshString | Out-Null
    if ($script:sigPos -ge $b.Length) { throw 'the signature is cut short' }
    return [int]$b[$script:sigPos]
}

if ($MyInvocation.InvocationName -eq '.') { return }
if (@(@($Test.IsPresent, ($Pr -gt 0), [bool]$File) | Where-Object { $_ }).Count -ne 1) { throw 'give one of -Pr <number>, -Test or -File <path>' }
$prefix = Get-Prefix $Path
if ($Signers -and -not (Test-Path -LiteralPath $Signers -PathType Leaf)) { throw "no signers file $Signers" }

function Invoke-Native([string]$exe, [string[]]$arguments, [byte[]]$stdin = $null, [string]$cwd = (Get-Location).Path) {
    # Runs a program with exact bytes in and out. PowerShell's own pipes and > re-encode text, which
    # would change the signed bytes (signing-keys.md 6.1).
    $psi = [Diagnostics.ProcessStartInfo]::new($exe)
    foreach ($a in $arguments) { $psi.ArgumentList.Add($a) }
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.RedirectStandardInput = $null -ne $stdin
    $psi.WorkingDirectory = $cwd
    $p = [Diagnostics.Process]::Start($psi)
    $err = $p.StandardError.ReadToEndAsync()
    $out = [IO.MemoryStream]::new()
    $copy = $p.StandardOutput.BaseStream.CopyToAsync($out)
    if ($null -ne $stdin) {
        $p.StandardInput.BaseStream.Write($stdin, 0, $stdin.Length)
        $p.StandardInput.Close()
    }
    $copy.Wait()
    $p.WaitForExit()
    return [pscustomobject]@{ Code = $p.ExitCode; Out = $out.ToArray(); Err = $err.Result }
}

function Invoke-Git([string[]]$arguments, [switch]$Bytes) {
    $r = Invoke-Native 'git' $arguments
    if ($r.Code -ne 0) { throw "git $($arguments -join ' ') failed: $($r.Err.Trim())" }
    if ($Bytes) { return , $r.Out }
    return [Text.Encoding]::UTF8.GetString($r.Out).Trim()
}

function Get-Blob([string]$ref, [string]$name) {
    $r = Invoke-Native 'git' @('cat-file', 'blob', "${ref}:$name")
    if ($r.Code -ne 0) { return $null }
    return , $r.Out
}


function Resolve-KeyFile {
    if ($KeyFile) { if (Test-Path $KeyFile) { return (Resolve-Path $KeyFile).Path }; throw "no key file $KeyFile" }
    $ssh = Join-Path $HOME '.ssh'
    $short = Join-Path $ssh 'id_ed25519_sk_strugglebus'
    if (Test-Path $short) { return $short }
    $found = @(Get-ChildItem $ssh -Filter 'id_ed25519_sk_rk_strugglebus-signing_*' -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -ne '.pub' })
    if ($found.Count -eq 1) { return $found[0].FullName }
    throw "no key handle in $ssh (read it back off the YubiKey: signing-keys.md 5.2), or pass -KeyFile"
}

function Invoke-Sign([string]$keygen, [string]$key, [string]$namespace, [byte[]]$data, [string]$work) {
    # $unsigned, never $file: names are case-insensitive, so that would be the -File parameter.
    $unsigned = Join-Path $work ([guid]::NewGuid().ToString('n'))
    [IO.File]::WriteAllBytes($unsigned, $data)
    Say "signing ($namespace): enter the YubiKey PIN when asked, then touch the key when it blinks"
    # Interactive on purpose: ssh-keygen talks to you for the PIN, not to this script.
    & $keygen -Y sign -f $key -n $namespace $unsigned
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path "$unsigned.sig")) { throw 'ssh-keygen -Y sign failed (wrong PIN, no touch, or the wrong key handle)' }
    return , [IO.File]::ReadAllBytes("$unsigned.sig")
}

function Test-Signature([string]$keygen, [string]$signers, [string]$namespace, [byte[]]$data, [byte[]]$sig, [string]$work) {
    # As the hosts check it: good for one of the principals in the pinned list.
    $sigFile = Join-Path $work ([guid]::NewGuid().ToString('n') + '.sig')
    [IO.File]::WriteAllBytes($sigFile, $sig)
    $text = ''
    foreach ($principal in (Get-SignerPrincipals (Get-Content $signers -Raw))) {
        $r = Invoke-Native $keygen @('-Y', 'verify', '-f', $signers, '-I', $principal, '-n', $namespace, '-s', $sigFile) $data
        $text = [Text.Encoding]::UTF8.GetString($r.Out).Trim()
        if ($r.Code -eq 0 -and $text.StartsWith("Good `"$namespace`" signature for $principal ")) { return $text }
    }
    throw "the signature does not verify against $signers ($namespace): $text"
}

$keygen = Find-SshKeygen
$key = Resolve-KeyFile
$work = Join-Path ([IO.Path]::GetTempPath()) ("sign-config-" + [guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Path $work | Out-Null

if ($File) {
    try {
        if (-not $Signers) { throw '-File needs -Signers <the allowed_signers file the hosts pin>' }
        $target = (Resolve-Path -LiteralPath $File).Path
        $namespace = Get-FileNamespace $target
        if (Test-Path -LiteralPath "$target.sig") { throw "$target.sig already exists: remove it first, so an old signature is never mistaken for this one" }
        $data = [IO.File]::ReadAllBytes($target)
        $text = [Text.Encoding]::UTF8.GetString($data)
        $sha = -join ([Security.Cryptography.SHA256]::Create().ComputeHash($data) | ForEach-Object { $_.ToString('x2') })
        Write-Host ''
        Write-Host "=== $target ($namespace): serial $(Get-Serial $text), $($data.Length) bytes, SHA-256 $sha ==="
        Write-Host $text
        if ((Read-Host "Sign exactly this? Type yes") -cne 'yes') { Say 'not signed: nothing changed'; return }
        $sig = Invoke-Sign $keygen $key $namespace $data $work
        Say (Test-Signature $keygen (Resolve-Path -LiteralPath $Signers).Path $namespace $data $sig $work)
        $flags = Get-SigFlags ([Text.Encoding]::ASCII.GetString($sig))
        if ($flags -ne 5) { throw "the signature's flags are $flags, not 0x05 (touch and PIN): the hosts would refuse it. Not written." }
        [IO.File]::WriteAllBytes("$target.sig", $sig)
        Say "wrote $target.sig (touch and PIN). Give the Windows App this file to publish."
    } finally {
        Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
    }
    return
}

$root = Invoke-Git @('rev-parse', '--show-toplevel')
Set-Location $root

try {
    if ($Test) {
        # $signersFile, never $signers: PowerShell names are case-insensitive, so that would BE the -Signers parameter.
        $signersFile = if ($Signers) { (Resolve-Path -LiteralPath $Signers).Path } else { Join-Path $root "${prefix}keys\allowed_signers" }
        $data = [Text.Encoding]::UTF8.GetBytes("strugglebus sign-config test $(Get-Date -Format o) on $env:COMPUTERNAME`n")
        $sig = Invoke-Sign $keygen $key 'strugglebus-fleet' $data $work
        Say (Test-Signature $keygen $signersFile 'strugglebus-fleet' $data $sig $work)
        Say 'this PC can sign. Compare the SHA256 above with signing-keys.md 2.1 to see which YubiKey it was.'
        return
    }

    $info = gh pr view $Pr --json files,headRefName,headRepositoryOwner,state,isCrossRepository,title | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw "gh pr view $Pr failed" }
    if ($info.state -ne 'OPEN') { throw "PR #$Pr is $($info.state)" }
    if ($info.isCrossRepository) { throw "PR #$Pr comes from a fork: refused" }
    $files = @($info.files | ForEach-Object { $_.path })
    $extra = @(Test-PrFiles $files $prefix)  # @(): an empty result must stay an empty list under StrictMode
    if ($extra.Count) { throw "PR #$Pr changes more than the signed files: $($extra -join ', '). Refused: code never rides in on a config signature." }
    $toSign = @($Signed.Keys | ForEach-Object { "$prefix$_" } | Where-Object { $files -contains $_ })
    if (-not $toSign.Count) { throw "PR #$Pr changes none of ${prefix}fleet.toml, ${prefix}baseline.toml, ${prefix}release.toml" }

    $branch = $info.headRefName
    Invoke-Git @('fetch', '-q', 'origin', "+refs/heads/main:refs/remotes/origin/main", "+refs/pull/$Pr/head:refs/remotes/origin/pr/$Pr") | Out-Null
    # The serial check reads main's whole history; a shallow clone would under-count it (u64-security 32929).
    if ((Invoke-Git @('rev-parse', '--is-shallow-repository')) -eq 'true') { throw 'this clone is shallow: run git fetch --unshallow' }
    $head = Invoke-Git @('rev-parse', "refs/remotes/origin/pr/$Pr")
    $signersFile = Join-Path $work 'allowed_signers'
    if ($Signers) {
        Copy-Item -LiteralPath $Signers -Destination $signersFile
    } else {
        $listed = Get-Blob 'refs/remotes/origin/main' "${prefix}keys/allowed_signers"
        if ($null -eq $listed) { throw "main has no ${prefix}keys/allowed_signers: give -Signers <your allowed_signers file>" }
        [IO.File]::WriteAllBytes($signersFile, $listed)
    }
    Say "PR #$Pr '$($info.title)' at $($head.Substring(0, 12)) (branch $branch)"

    $plan = @()
    foreach ($name in $toSign) {
        $data = Get-Blob $head $name
        if ($null -eq $data) { throw "$name is deleted in PR #${Pr}: deleting a signed file is not done through this script" }
        # The HIGHEST serial the file has ever had on main, not its current one: after a step-back main shows an older
        # signed serial, and one more than that would sign an already-signed number again (u64-security 32917.2).
        $mainSerial = Get-HighestSerial 'refs/remotes/origin/main' $name
        $prSerial = Get-Serial ([Text.Encoding]::UTF8.GetString($data))
        if (-not (Test-SerialStep $mainSerial $prSerial $FirstSerial)) {
            $start = if ($FirstSerial -gt 0) { $FirstSerial } else { 1 }
            throw "$name serial is $prSerial; main has $(if ($null -eq $mainSerial) { "no file (so it must be $start)" } else { "had $mainSerial at most (its highest ever, step-backs included). It must be exactly one more" })."
        }
        Write-Host ''
        Write-Host "=== ${name}: serial $(if ($null -eq $mainSerial) { "(new here, starting at $prSerial)" } else { $mainSerial }) -> $prSerial ==="
        git --no-pager diff --no-color refs/remotes/origin/main $head -- ":(top)$name" | Out-Host
        $plan += [pscustomobject]@{ Name = $name; Namespace = $Signed[$name.Substring($prefix.Length)]; Data = $data; Serial = $prSerial }
    }
    Write-Host ''
    if ((Read-Host "Sign $($plan.Name -join ' and ')? Type yes") -cne 'yes') { Say 'not signed: nothing changed'; return }

    $tree = Join-Path $work 'tree'
    Invoke-Git @('worktree', 'add', '-q', '--detach', $tree, $head) | Out-Null
    try {
        foreach ($item in $plan) {
            $sig = Invoke-Sign $keygen $key $item.Namespace $item.Data $work
            Say (Test-Signature $keygen $signersFile $item.Namespace $item.Data $sig $work)
            [IO.File]::WriteAllBytes((Join-Path $tree "$($item.Name).sig"), $sig)
        }
        $names = @($plan | ForEach-Object { "$($_.Name).sig" })
        Invoke-Git (@('-C', $tree, 'add', '--') + $names) | Out-Null
        $msg = "sign " + (($plan | ForEach-Object { "$($_.Name) (serial $($_.Serial))" }) -join ', ')
        Invoke-Git @('-C', $tree, 'commit', '-q', '-m', $msg) | Out-Null
        Invoke-Git @('-C', $tree, 'push', '-q', 'origin', "HEAD:refs/heads/$branch") | Out-Null
        Say "pushed the signature to $branch"
    } finally {
        Invoke-Native 'git' @('worktree', 'remove', '--force', $tree) | Out-Null
    }

    if (-not $Merge) {
        # The default (Chris, 31583): signed, pushed, and left open for whoever holds its gate to merge.
        Say "signed and pushed; NOT merged. Merge PR #$Pr when its gate allows (or run this again with -Merge)."
        return
    }
    Say 'waiting for the checks'
    Start-Sleep -Seconds 10
    gh pr checks $Pr --watch --fail-fast | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "checks did not pass on PR #${Pr}: not merged" }
    gh pr merge $Pr --squash --delete-branch | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "merge of PR #$Pr failed" }

    Invoke-Git @('fetch', '-q', 'origin', '+refs/heads/main:refs/remotes/origin/main') | Out-Null
    $merged = Invoke-Git @('rev-parse', 'refs/remotes/origin/main')
    foreach ($item in $plan) {
        $data = Get-Blob $merged $item.Name
        $sig = Get-Blob $merged "$($item.Name).sig"
        if ($null -eq $data -or $null -eq $sig) { throw "$($item.Name) or its signature is missing on main after the merge" }
        Test-Signature $keygen $signersFile $item.Namespace $data $sig $work | Out-Null
    }
    Say "merged as $($merged.Substring(0, 12)); main verifies."
    if ($plan.Name -contains "${prefix}fleet.toml") {
        Say 'Hosts apply fleet.toml within 15 minutes (or at once: wh fleet status --refresh on a host).'
    }
    $rel = $plan | Where-Object Name -eq "${prefix}release.toml" | Select-Object -First 1
    if ($rel) {
        $text = [Text.Encoding]::UTF8.GetString($rel.Data)
        $version = [regex]::Match($text, '(?m)^version\s*=\s*"([^"]+)"').Groups[1].Value
        $commit = [regex]::Match($text, '(?m)^commit\s*=\s*"([0-9a-f]{40})"').Groups[1].Value
        $notes = [regex]::Match($text, '(?m)^notes\s*=\s*"([^"]*)"').Groups[1].Value
        if ($prefix) {
            # A shared repository: its releases page belongs to the other products (the App's updater reads it).
            Say 'no GitHub Release page in a shared repository (hosts never read one)'
        } elseif ($version -and $commit) {
            gh release create "v$version" --target $commit --title "Worker host $version" --notes "$notes`n`nSigned release.toml serial $($rel.Serial). Hosts announce it at check_at and apply it in their maintenance window." | Out-Host
            if ($LASTEXITCODE -ne 0) { Say "the GitHub Release page was not created (hosts do not need it): gh release create v$version --target $commit" }
        }
        Say "Release $version is signed: hosts announce it at their next check (01:00) and apply it in the window (03:00)."
    }
} finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
