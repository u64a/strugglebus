"""setup\\Update-Engines.ps1: the SYSTEM task that updates the machine-wide agent programs for dedicated hosts
(#humans 29443; u64-security's conditions 29444; prox-manager's admission rule 29445). Its pure parts run in both
PowerShells; its structure is read as text, so the conditions can't quietly go."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "setup" / "Update-Engines.ps1"
BOOTSTRAP = ROOT / "tools" / "bootstrap.ps1"
PWSH, WINPS = shutil.which("pwsh"), shutil.which("powershell")
SHELLS = [s for s in (PWSH, WINPS) if s]
pytestmark = pytest.mark.skipif(not SHELLS, reason="no PowerShell")
TEXT = SCRIPT.read_text(encoding="ascii")


def run(body: str, shell: str):
    env = dict(os.environ)
    head = ""
    if shell == WINPS:
        env.pop("PSModulePath", None)  # as test_bootstrap_verify.clean_env: 5.1 started from 7
        # ...and its own security module by path: started from a PowerShell 7 process it can't autoload it (the SYSTEM
        # task starts 5.1 directly, where it loads as usual: proved on the test VM, 29 Nov).
        head = "Import-Module (Join-Path $PSHOME 'Modules\\Microsoft.PowerShell.Security\\Microsoft.PowerShell.Security.psd1')\n"
    driver = f"$ErrorActionPreference = 'Stop'\n{head}. '{SCRIPT}'\n{body}"
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", driver], capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL, env=env)
    assert r.returncode == 0, r.stderr + r.stdout
    return json.loads(r.stdout)


@pytest.mark.parametrize("shell", SHELLS)
def test_the_window_is_the_hosts_and_fixed_in_the_script(shell):
    got = run("ConvertTo-Json @((Test-InWindow ([datetime]'2026-11-29 03:59')), (Test-InWindow ([datetime]'2026-11-29 04:00')),"
              " (Test-InWindow ([datetime]'2026-11-29 05:59')), (Test-InWindow ([datetime]'2026-11-29 06:00')))", shell)
    assert got == [False, True, True, False]
    assert "$WindowStart, $WindowEnd = '04:00', '06:00'" in TEXT and "config.toml" not in TEXT  # never a host's config


@pytest.mark.parametrize("shell", SHELLS)
def test_only_the_pinned_publisher_passes(shell):
    github = 'CN="GitHub, Inc.", O="GitHub, Inc.", L=San Francisco, S=California, C=US'
    anthropic = ('CN="Anthropic, PBC", O="Anthropic, PBC", L=San Francisco, S=California, C=US, SERIALNUMBER=4860621, '
                 'OID.2.5.4.15=Private Organization')
    got = run(f"ConvertTo-Json @((Get-PublisherProblem 'Valid' '{github}' 'GitHub, Inc.'), "
              f"(Get-PublisherProblem 'Valid' '{anthropic}' 'Anthropic, PBC'), "
              f"(Get-PublisherProblem 'Valid' '{github}' 'Anthropic, PBC'), "
              f"(Get-PublisherProblem 'Valid' 'CN=\"GitHub, Inc.\", O=\"github, inc.\"' 'GitHub, Inc.'), "
              f"(Get-PublisherProblem 'NotSigned' '{github}' 'GitHub, Inc.'), "
              f"(Get-PublisherProblem 'HashMismatch' '{github}' 'GitHub, Inc.'), "
              f"(Get-PublisherProblem 'Valid' 'CN=GitHub, Inc.' 'GitHub, Inc.'))", shell)
    assert got == [None, None, "publisher-mismatch", "publisher-mismatch", "signature-invalid", "signature-invalid",
                   "publisher-mismatch"]  # case counts; a CN without an O is no publisher
    # the pins themselves, read from the installed copies on the DevBox (28 Nov)
    assert "id = 'GitHub.Copilot'; exe = 'copilot.exe'; org = 'GitHub, Inc.'" in TEXT
    assert "id = 'Anthropic.ClaudeCode'; exe = 'claude.exe'; org = 'Anthropic, PBC'" in TEXT


# What `winget show --id GitHub.Copilot --exact --source winget` printed as SYSTEM on the test VM (29 Nov).
SHOW = """Found GitHub Copilot CLI [GitHub.Copilot]
Version: 1.0.117
Publisher: GitHub, Inc.
Publisher Url: https://github.com/home/
Moniker: copilot
"""


@pytest.mark.parametrize("shell", SHELLS)
def test_the_newest_version_comes_from_winget_show(shell, tmp_path):
    (tmp_path / "show.txt").write_text(SHOW, encoding="utf-8")
    got = run(f"ConvertTo-Json @((Get-ShowVersion (Get-Content -Raw '{tmp_path / 'show.txt'}')), "
              "(Get-ShowVersion 'No package found matching input criteria.'), (Get-ShowVersion 'Version: 1.0.117; x'))", shell)
    assert got == ["1.0.117", None, None]


@pytest.mark.parametrize("shell", SHELLS)
def test_only_a_higher_version_is_newer(shell):
    pairs = [("1.0.117", "1.0.116"), ("1.0.116", "1.0.117"), ("1.0.117", "1.0.117"), ("1.0.118-2", "1.0.118"),
             ("1.0.118", "1.0.118-2"), ("2.1.332", "2.1.40"), ("1.1", "1.0.9"), ("x", "1.0.0"), ("1.0.1", "")]
    got = run("ConvertTo-Json @(" + ", ".join(f"(Test-Newer '{a}' '{b}')" for a, b in pairs) + ")", shell)
    assert got == [True, False, False, True, False, True, True, False, False]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_host_is_busy_with_a_worker_or_a_claim_and_unreadable_means_busy(shell, tmp_path):
    now = time.time()

    def host(name, status=None, raw=None, age=0):
        d = tmp_path / name / "state"
        d.mkdir(parents=True)
        f = d / "status.json"
        f.write_text(raw if raw is not None else json.dumps({"updated": now - age, **status}), encoding="utf-8")
        os.utime(f, (now - age, now - age))

    host("idle", {"workers": [], "claims": []})
    host("working", {"workers": [{"slot": "a"}], "claims": []})
    host("claimed", {"workers": [], "claims": ["t1"]})
    host("stale", {"workers": [{"slot": "a"}], "claims": []}, age=3600)  # a stopped host's last word
    host("garbled", raw="{not json")                                    # written just now, unreadable
    host("garbled-old", raw="{not json", age=3600)
    got = run(f"$b = Get-BusyHosts '{tmp_path}' {now}; ConvertTo-Json -InputObject @($b)", shell)
    assert sorted(got) == ["claimed", "garbled", "working"]


@pytest.mark.parametrize("shell", SHELLS)
def test_only_a_folder_under_the_winget_packages_root_is_touched(shell):
    got = run("ConvertTo-Json @((Get-PackageDir 'C:\\Program Files\\WinGet\\Packages\\GitHub.Copilot_x\\copilot.exe' "
              "'C:\\Program Files\\WinGet\\Packages'), (Get-PackageDir 'C:\\Users\\bob\\copilot.exe' 'C:\\Program Files\\WinGet\\Packages'), "
              "(Get-PackageDir 'C:\\Program Files\\WinGet\\Packages\\..\\x.exe' 'C:\\Program Files\\WinGet\\Packages'))", shell)
    assert got == ["C:\\Program Files\\WinGet\\Packages\\GitHub.Copilot_x", None, None]


def _function(text: str, name: str) -> str:
    start = text.index(f"function {name}")
    return text[start:text.index("\n}\n", start) + 3]


def test_the_winget_root_check_is_the_bootstraps_own():
    """Condition: the same safety check before the permission reset. Two copies, so a test keeps them identical."""
    boot = BOOTSTRAP.read_text(encoding="ascii")
    for name in ("Get-AclProblem", "Assert-WingetRootSafe"):
        assert _function(TEXT, name) == _function(boot, name), name
    for line in ("$TrustedSids = ", "$CreatorOwner = ", "$WriteRights = "):
        pick = lambda t: next(ln for ln in t.splitlines() if ln.startswith(line))  # noqa: E731
        assert pick(TEXT) == pick(boot)


def test_winget_is_called_by_full_path_with_fixed_ids_at_machine_scope():
    upgrade = _function(TEXT, "Update-OneEngine")
    assert "Invoke-Winget $winget $upArgs" in upgrade and "'--scope', 'machine'" in upgrade and "'--exact'" in upgrade
    assert "'--source', 'winget'" in upgrade  # never the msstore source
    assert "'--skip-dependencies'" in upgrade  # never a stray PowerShell MSIX beside the pinned one (the VM, 29 Nov)
    assert "'--id', $engine.id" in upgrade  # the id comes from the script's own $Engines, nothing else
    system = _function(TEXT, "Get-SystemWinget")
    assert "-AllUsers" in system and "'WindowsApps'" in system and "'Microsoft Corporation'" in system
    assert "Microsoft.VCLibs.140.00.UWPDesktop" in system  # its runtime, from WindowsApps too
    assert "$env:PATH = Get-SystemPath $vc.InstallLocation" in system and "SetEnvironmentVariable" not in TEXT
    assert "$env:PATH;" not in TEXT and "+ $env:PATH" not in TEXT  # never the machine PATH kept (#humans 29540)
    installed = _function(TEXT, "Get-InstalledVersion")
    assert "HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\" in installed  # admin-written, not the host's


def test_the_publisher_is_checked_before_the_permission_reset_and_a_failure_restores():
    upgrade = _function(TEXT, "Update-OneEngine")
    assert upgrade.index("Invoke-Robocopy $dir $backup") < upgrade.index("Invoke-Winget $winget $upArgs")
    installed = upgrade[upgrade.index("Invoke-Winget $winget $upArgs"):]   # after the install
    assert installed.index("Get-EngineProblem $engine") < installed.index("Reset-PackageAcl $engine $dir")
    reset = _function(TEXT, "Reset-PackageAcl")
    assert reset.index("Assert-WingetRootSafe") < reset.index("/reset") < reset.index("Test-UsersCanRun")
    check = installed[installed.index("if ($problem)"):installed.index("Reset-PackageAcl $engine $dir")]
    assert "Restore-Engine $engine $dir" in check and "return $r" in check
    restore = _function(TEXT, "Restore-Engine")
    # checked again, then made runnable by the hosts (the test VM, 29 Nov: a restore kept SYSTEM-only permissions)
    assert (restore.index("Invoke-Robocopy $backup $dir") < restore.index("Get-EngineProblem $engine")
            < restore.index("Reset-PackageAcl $engine $dir"))
    repair = _function(TEXT, "Repair-AfterInterruption")
    assert "Reset-PackageAcl $e $dir" in repair  # recovery checks the permissions too, not only the signature
    # and a CURRENT tool the hosts can't run is fixed, but only once it is checked as the pinned publisher's
    current = upgrade[upgrade.index("if (-not (Test-Newer $latest $r.before))"):upgrade.index("$backup = Join-Path $Here")]
    assert current.index("Test-UsersCanRun") < current.index("Get-EngineProblem $engine") < current.index("Reset-PackageAcl")
    # unsafe from the first touch until checked, so an error in between leaves the marker
    assert upgrade.index("$r.safe = $false") < upgrade.index("Invoke-Winget $winget $upArgs") < upgrade.index("$r.safe = $true")


@pytest.mark.parametrize("shell", SHELLS)
def test_the_version_is_the_verified_programs_own_not_the_registrys(shell, tmp_path):
    """u64-security 29620: the test VM (29 Nov) had HKLM at 1.0.117 after a restore put 1.0.116 back, so the next run
    would have called it current. The version now comes from the file the signature check reads."""
    whoami = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "whoami.exe")
    links = tmp_path / "Links"
    links.mkdir()
    shutil.copy2(whoami, links / "tool.exe")
    got = run("ConvertTo-Json @((Get-FileToolVersion '2.1.332.0'), (Get-FileToolVersion '1.0.116'), "
              "(Get-FileToolVersion '10.0.26100.1'), (Get-FileToolVersion 'not a version'), "
              f"(& {{ $WingetLinks = '{links}'; Get-ToolVersion @{{ exe = 'tool.exe' }} }}), "
              f"(& {{ $WingetLinks = '{links}'; Get-ToolVersion @{{ exe = 'missing.exe' }} }}))", shell)
    # the copy's own (System32's is read through its language resources, which the copy doesn't have)
    file_version = subprocess.run([shell, "-NoProfile", "-Command",
                                   f"(Get-Item '{links / 'tool.exe'}').VersionInfo.ProductVersion"],
                                  capture_output=True, text=True).stdout.strip()
    assert got[:4] == ["2.1.332", "1.0.116", "10.0.26100.1", None]
    assert got[4] == re.sub(r"^(\d+\.\d+\.\d+)\.0$", r"\1", file_version) and got[5] is None
    upgrade = _function(TEXT, "Update-OneEngine")
    assert "$r.before = Get-ToolVersion $engine" in upgrade and "$r.after = Get-ToolVersion $engine" in upgrade
    assert "Get-InstalledVersion $engine.id" in upgrade  # kept, as the cross-check reported beside it


@pytest.mark.parametrize("shell", SHELLS)
def test_a_program_counts_as_runnable_only_if_standard_users_may_read_and_run_it(shell, tmp_path):
    """SYSTEM can always read a file, so a signature check run as SYSTEM can't tell; this does."""
    exe = tmp_path / "tool.exe"
    exe.write_bytes(b"MZ")
    users = "New-Object Security.Principal.SecurityIdentifier('S-1-5-32-545')"
    acl = ("$i = Get-Item -LiteralPath '{p}'; $a = if ($PSVersionTable.PSVersion.Major -ge 6) "
           "{{ [IO.FileSystemAclExtensions]::GetAccessControl($i) }} else {{ $i.GetAccessControl() }}; ").format(p=exe)
    save = ("if ($PSVersionTable.PSVersion.Major -ge 6) { [IO.FileSystemAclExtensions]::SetAccessControl($i, $a) } "
            "else { $i.SetAccessControl($a) }; ")
    got = run(acl + "$a.SetAccessRuleProtection($true, $false); "
              "foreach ($r in @($a.GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier]))) "
              "{ if (@('S-1-5-32-545', 'S-1-5-11', 'S-1-1-0') -contains $r.IdentityReference.Value) { [void]$a.RemoveAccessRuleAll($r) } }; "
              "$a.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule("
              "[Security.Principal.WindowsIdentity]::GetCurrent().User, 'FullControl', 'Allow'))); " + save +
              f"$none = Test-UsersCanRun '{exe}'; " +
              acl + f"$a.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(({users}), 'ReadAndExecute', 'Allow'))); " + save +
              f"$allowed = Test-UsersCanRun '{exe}'; " +
              acl + f"$a.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(({users}), 'ExecuteFile', 'Deny'))); " + save +
              f"$denied = Test-UsersCanRun '{exe}'; "
              f"ConvertTo-Json @($none, $allowed, $denied, (Test-UsersCanRun '{tmp_path / 'missing.exe'}'))", shell)
    assert got == [False, True, False, False]


@pytest.mark.parametrize("shell", SHELLS)
def test_recovery_reports_a_verified_tool_the_hosts_cant_run(shell, tmp_path):
    """The test VM, 29 Nov: a tool signed by the pinned publisher, but with permissions only SYSTEM can use, passed a
    check that read only the signature. Recovery now resets the permissions and checks a standard user can run it."""
    whoami = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "whoami.exe")
    pkgs, here = tmp_path / "Packages", tmp_path / "engine-update"
    pkg = pkgs / "Test.Tool_x"
    pkg.mkdir(parents=True)
    here.mkdir()
    shutil.copy2(whoami, pkg / "tool.exe")
    # the folder inherits from the user's own temp folder, which grants Users nothing: a reset leaves it unrunnable
    got = run(f"$WingetPackages = '{pkgs}'; $WingetLinks = '{pkg}'; $Here = '{here}'; $Marker = '{here / 'updating.json'}'; "
              "$InstallerProcesses = @('no-such-process-xyz'); "
              "$Engines = @(@{ tool = 'ghcp'; id = 'Test.Tool'; exe = 'tool.exe'; org = 'Microsoft Corporation' }); "
              "function Get-InstalledVersion([string]$id) { '1.0.0' }; function Assert-WingetRootSafe { }; "
              "$rec = Repair-AfterInterruption; ConvertTo-Json -Depth 4 @($rec.safe, $rec.results[0].outcome, $rec.results[0].reason)", shell)
    assert got == [True, "failed", "not-runnable-by-users"]  # verified (safe), but reported: the hosts can't use it


def test_admission_closes_first_and_only_a_safely_finished_run_reopens_it():
    """Fail closed (prox-manager #humans 29445/29449/29453, u64-security 29455)."""
    main = TEXT[TEXT.index("if ($MyInvocation.InvocationName -eq '.') { return }"):]
    # 1. a marker left by a dead run is recovered before anything else, at any hour
    assert main.index("if (Test-Path -LiteralPath $Marker)") < main.index("Test-InWindow")
    recovery = main[main.index("if (Test-Path -LiteralPath $Marker)"):main.index("Test-InWindow")]
    assert "Repair-AfterInterruption" in recovery and "if ($rec.safe) { Remove-Item -LiteralPath $Marker" in recovery
    # 2. the update: the marker before the idle check, and removed only when nothing was touched or all is safe
    update = main[main.index("Test-InWindow"):]
    assert update.index("Set-Marker 'waiting'") < update.index("Get-BusyHosts")
    removals = [m.start() for m in re.finditer(r"Remove-Item -LiteralPath \$Marker", update)]
    first_touch = update.index("Update-OneEngine")
    assert len(removals) == 2
    assert removals[0] < first_touch  # busy: nothing was touched
    assert update[removals[1] - 20:removals[1]].endswith("if ($safe) { ")  # every tool checked or restored
    assert "finally" not in update  # nothing reopens admission just because the run ends


def test_one_run_at_a_time_and_nothing_the_account_writes_decides():
    main = TEXT[TEXT.index("if ($MyInvocation.InvocationName -eq '.') { return }"):]
    assert main.index("'Global\\StrugglebusEngineUpdate'") < main.index("if (Test-Path -LiteralPath $Marker)")
    assert "if (-not $mutex.WaitOne(0)) { exit 0 }" in main
    # the only host file read is the busy check; never a host's config, state or control
    assert "config.toml" not in TEXT and "state\\control" not in TEXT and "state.json" not in TEXT
    boot = BOOTSTRAP.read_text(encoding="ascii")
    install = _function(boot, "Install-EngineUpdateTask")
    assert "GRGX" not in install  # the account gets no start right: owners only (Set-EngineTaskOwnersOnly)


@pytest.mark.parametrize("shell", SHELLS)
def test_a_start_outside_the_window_with_no_interrupted_marker_does_nothing(shell, tmp_path):
    here = tmp_path / "engine-update"
    here.mkdir()
    script = tmp_path / "copy.ps1"
    # the real script, pointed at a scratch folder and a window that has already closed
    text = TEXT.replace("$Here = Join-Path $SbRoot 'engine-update'", f"$Here = '{here}'") \
               .replace("$WindowStart, $WindowEnd = '04:00', '06:00'", "$WindowStart, $WindowEnd = '00:00', '00:00'") \
               .replace("'Global\\StrugglebusEngineUpdate'", "'Global\\StrugglebusEngineUpdateTest'")
    script.write_text(text, encoding="ascii")
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", str(script)], capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr
    assert list(here.iterdir()) == []  # wrote nothing


@pytest.mark.parametrize("shell", SHELLS)
def test_the_publisher_is_read_from_the_decoded_fields_so_a_planted_o_never_passes(shell):
    """u64-security #humans 29540: an "O=" inside a CN or OU stays inside it; two O fields, or none, is no publisher."""
    cases = ['CN="x, O=GitHub, Inc.", O=Evil', 'OU="a, O=Anthropic, PBC", CN=y', 'O="GitHub, Inc.", O=Other',
             'CN="GitHub, Inc.", O="GitHub, Inc.", L=San Francisco, S=California, C=US', 'CN=Microsoft Corporation, O=Microsoft Corporation']
    got = run("ConvertTo-Json @(" + ", ".join(f"(Get-OrgFromSubject '{c}')" for c in cases) + ")", shell)
    assert got == ["Evil", None, None, "GitHub, Inc.", "Microsoft Corporation"]
    got = run("ConvertTo-Json @((Get-PublisherProblem 'Valid' 'CN=\"x, O=GitHub, Inc.\", O=Evil' 'GitHub, Inc.'), "
              "(Get-PublisherProblem 'Valid' 'OU=\"a, O=Anthropic, PBC\", CN=y' 'Anthropic, PBC'))", shell)
    assert got == ["publisher-mismatch", "publisher-mismatch"]
    assert "-cne 'Microsoft Corporation'" in _function(TEXT, "Get-SystemWinget")  # case counts, as for the engines


@pytest.mark.parametrize("shell", SHELLS)
def test_a_system_run_searches_only_admin_protected_folders(shell):
    got = run("ConvertTo-Json @(Get-SystemPath 'C:\\Program Files\\WindowsApps\\Microsoft.VCLibs_x')", shell)
    root = os.environ.get("SystemRoot", r"C:\Windows")
    assert got[0].split(";") == ["C:\\Program Files\\WindowsApps\\Microsoft.VCLibs_x", f"{root}\\System32", root,
                                 f"{root}\\System32\\Wbem", f"{root}\\System32\\WindowsPowerShell\\v1.0"]


@pytest.mark.parametrize("shell", SHELLS)
def test_only_administrators_and_system_may_touch_the_task(shell):
    ok = "O:BAG:SYD:P(A;;FA;;;BA)(A;;FA;;;SY)"
    cases = [ok, "O:BAG:SYD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;GRGX;;;S-1-5-21-1-2-3-1001)", "O:BAG:SYD:(A;;FR;;;AU)(A;;FA;;;SY)",
             "O:BAG:SYD:P(A;;FA;;;S-1-5-32-544)(A;;FA;;;S-1-5-18)(D;;FA;;;WD)", "O:BAG:SY"]
    boot = (ROOT / "tools" / "bootstrap.ps1").read_text(encoding="ascii")
    driver = (f"$ErrorActionPreference = 'Stop'\n{_function(boot, 'Get-TaskSddlProblem')}\n"
              "ConvertTo-Json @(" + ", ".join(f"(Get-TaskSddlProblem '{c}')" for c in cases) + ")")
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", driver], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [None, "S-1-5-21-1-2-3-1001 has GRGX", "AU has FR", None, "no-dacl"]
    assert "$EngineTaskSddl = 'O:BAG:SYD:P(A;;FA;;;BA)(A;;FA;;;SY)'" in boot  # protected: no inherited entries
    install = _function(boot, "Install-EngineUpdateTask")
    assert install.index("Register-ScheduledTask") < install.index("Set-EngineTaskOwnersOnly")
    owners = _function(boot, "Set-EngineTaskOwnersOnly")
    assert owners.index("SetSecurityDescriptor($EngineTaskSddl") < owners.index("Get-TaskSddlProblem") and "throw" in owners


@pytest.mark.parametrize("shell", SHELLS)
def test_systems_winget_extracts_with_tar_keeping_its_other_settings(shell, tmp_path):
    cases = {"empty": "", "other": '{"visual": {"progressBar": "rainbow"}}',
             "already": '{"installBehavior": {"archiveExtractionMethod": "shellApi", "preferences": {"scope": "machine"}}}',
             "broken": "{not json"}
    for name, text in cases.items():
        (tmp_path / f"{name}.json").write_text(text, encoding="utf-8")
    got = run("ConvertTo-Json @(" + ", ".join(
        f"(Get-ArchiveSettingsText ([IO.File]::ReadAllText('{tmp_path / (n + '.json')}')))" for n in cases) + ")", shell)
    parsed = [json.loads(t) for t in got]
    assert all(p["installBehavior"]["archiveExtractionMethod"] == "tar" for p in parsed)
    assert parsed[1]["visual"] == {"progressBar": "rainbow"}  # kept
    assert parsed[2]["installBehavior"]["preferences"] == {"scope": "machine"}  # kept


def test_the_settings_file_is_systems_own_and_set_before_any_install():
    tar = _function(TEXT, "Set-WingetArchiveTar")
    assert "System32\\config\\systemprofile" in tar and "'winget-settings-outside-system'" in tar
    assert "settings export" in tar  # where winget itself says it reads them, not a guess
    main = TEXT[TEXT.index("if ($MyInvocation.InvocationName -eq '.') { return }"):]
    assert main.index("Set-WingetArchiveTar $winget") < main.index("Update-OneEngine $e $winget")


def test_recovery_waits_for_installers_and_checks_every_tool():
    rec = _function(TEXT, "Repair-AfterInterruption")
    assert "Get-Process -Name $InstallerProcesses" in rec and "safe = $false" in rec  # still installing: later
    assert "foreach ($e in $Engines)" in rec and "Get-EngineProblem $e" in rec and "Restore-Engine $e $dir" in rec
    assert "$InstallerProcesses = @('winget', 'WindowsPackageManagerServer')" in TEXT


@pytest.mark.parametrize("shell", SHELLS)
def test_a_winget_call_that_overruns_is_killed_and_the_heartbeat_beats_meanwhile(shell, tmp_path):
    marker = tmp_path / "updating.json"
    ping = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "PING.EXE")
    got = run(f"$Marker = '{marker}'; $BeatSeconds = 1; $t0 = Get-Date; "
              f"$r = Invoke-Winget '{ping}' @('-n', '60', '127.0.0.1') 3; "
              "ConvertTo-Json @($r.timedOut, [int]((Get-Date) - $t0).TotalSeconds)", shell)
    assert got[0] is True and got[1] < 30  # killed after ~3 s, not left running for 60
    beat = json.loads(marker.read_text(encoding="utf-8"))
    assert beat["phase"] == "updating" and abs(time.time() - beat["beat_at"]) < 60


@pytest.mark.parametrize("shell", SHELLS)
def test_recovery_restores_a_broken_tool_from_its_backup_and_checks_it(shell, tmp_path):
    """A real Microsoft-signed file (Windows' whoami.exe, catalog-signed) stands in for a tool: the "installed" copy
    is broken, as a run killed mid-replacement could leave it; recovery puts the backup back and verifies it."""
    whoami = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "whoami.exe")
    pkgs, links, here = tmp_path / "Packages", tmp_path / "Links", tmp_path / "engine-update"
    pkg = pkgs / "Test.Tool_x"
    pkg.mkdir(parents=True)
    links.mkdir()
    (here / "backup" / "Test.Tool").mkdir(parents=True)
    shutil.copy2(whoami, here / "backup" / "Test.Tool" / "tool.exe")
    (pkg / "tool.exe").write_bytes(b"MZ half-written")  # broken
    (links / "tool.exe").write_bytes(b"")  # not a symlink here: Get-LinkTarget falls back to the file itself
    # the link must point INTO the package folder, so test with the package's own file as the "link"
    got = run(f"$WingetPackages = '{pkgs}'; $WingetLinks = '{pkg}'; $Here = '{here}'; $Marker = '{here / 'updating.json'}'; "
              "$InstallerProcesses = @('no-such-process-xyz'); "
              "$Engines = @(@{ tool = 'ghcp'; id = 'Test.Tool'; exe = 'tool.exe'; org = 'Microsoft Corporation' }); "
              "function Get-InstalledVersion([string]$id) { '1.0.0' }; "
              "function Reset-PackageAcl($engine, [string]$dir) { $null }; "   # its own tests: above and below
              "$rec = Repair-AfterInterruption; ConvertTo-Json -Depth 4 @($rec.safe, $rec.results[0].outcome, $rec.results[0].reason)", shell)
    assert got == [True, "failed", "restored-after-signature-invalid"]
    assert (pkg / "tool.exe").read_bytes() == (here / "backup" / "Test.Tool" / "tool.exe").read_bytes()


def test_the_bootstrap_registers_one_fixed_action_from_the_admin_only_copy():
    boot = BOOTSTRAP.read_text(encoding="ascii")
    action = _function(boot, "Get-EngineUpdateAction")
    assert "System32\\WindowsPowerShell\\v1.0\\powershell.exe" in action
    assert '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script`"' in action
    install = _function(boot, "Install-EngineUpdateTask")
    assert "Join-Path $stage 'setup\\Update-Engines.ps1'" in install  # from the verified stage
    assert "Test-UserWritable $dir" in install and "'S-1-5-18'" in install
    main = boot[boot.index("if ($MyInvocation.InvocationName -eq '.') { return }"):]
    assert main.index("Install-EngineUpdateTask") < main.index("Invoke-IsolationCheck")
