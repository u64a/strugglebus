"""setup\\Update-Engines.ps1: the SYSTEM task that updates the machine-wide agent programs for dedicated hosts
(#humans 29443; u64-security's conditions 29444; prox-manager's admission rule 29445). Its pure parts run in both
PowerShells; its structure is read as text, so the conditions can't quietly go."""
from __future__ import annotations

import base64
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
def test_the_window_is_weekly_and_fixed_in_the_script(shell):
    """B-119 (Chris, #humans 40410): weekly, not nightly. Sunday 04:00 for 120 minutes, after the hosts' 03:00
    release apply (strugglebus-work 40414/40420), fixed in the signed script: a new window is a new serial."""
    times = ["2026-12-13 03:59", "2026-12-13 04:00", "2026-12-13 05:59", "2026-12-13 06:00",  # Sunday
             "2026-12-12 04:30", "2026-12-14 04:30", "2026-12-13 23:59"]                       # Sat, Mon, late Sunday
    got = run("ConvertTo-Json @(" + ", ".join(f"(Test-EngineWindow ([datetime]'{t}'))" for t in times) + ")", shell)
    assert got == [False, True, True, False, False, False, False]
    assert "$EngineDay, $EngineStart, $EngineMinutes = 'Sunday', '04:00', 120" in TEXT
    assert "config.toml" not in TEXT  # never a host's config
    # never across midnight, whatever the minutes
    assert run("ConvertTo-Json @((Test-EngineWindow ([datetime]'2026-12-13 23:30') 'Sunday' '23:00' 120), "
               "(Test-EngineWindow ([datetime]'2026-12-14 00:30') 'Sunday' '23:00' 120))", shell) == [True, False]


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
             ("1.0.118", "1.0.118-2"), ("2.1.332", "2.1.40"), ("1.1", "1.0.9"), ("x", "1.0.0"), ("1.0.1", ""),
             ("99.0.0", "10.0.26100.1"), ("10.0.26100.2", "10.0.26100.1")]   # four parts: allowed, never an error
    got = run("ConvertTo-Json @(" + ", ".join(f"(Test-Newer '{a}' '{b}')" for a, b in pairs) + ")", shell)
    assert got == [True, False, False, True, False, True, True, False, False, True, True]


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
    m = re.search(rf"^function {re.escape(name)}(?=[\s(\{{])", text, re.M)  # the whole name: not Restore-EngineLink
    if not m:
        raise ValueError(f"no function {name}")
    start = m.start()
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
    assert main.index("if (Test-Path -LiteralPath $Marker)") < main.index("Test-EngineWindow")
    recovery = main[main.index("if (Test-Path -LiteralPath $Marker)"):main.index("Test-EngineWindow")]
    assert "Repair-AfterInterruption" in recovery and "if ($rec.safe) { Remove-Item -LiteralPath $Marker" in recovery
    assert "Remove-Item -LiteralPath $ExitRequest" in recovery  # a dead run's exit request is withdrawn (40414)
    # 2. the update: the marker before the idle check, and removed only when nothing was touched or all is safe
    update = main[main.index("Test-EngineWindow"):]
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
               .replace("$EngineDay, $EngineStart, $EngineMinutes = 'Sunday', '04:00', 120",
                        "$EngineDay, $EngineStart, $EngineMinutes = 'NoDay', '04:00', 120") \
               .replace("'Global\\StrugglebusEngineUpdate'", "'Global\\StrugglebusEngineUpdateTest'")
    script.write_text(text, encoding="ascii")
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", str(script)], capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr
    # No update, no marker, no result: only the about-hourly check of each host's code (B-104 part 2, P1), which
    # changes nothing and closes no admission.
    assert [f.name for f in here.iterdir()] == ["app-check.json"]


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
              "function Test-BackupOwned([string]$backup) { $true }; "         # its own test: B-119 below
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


# --- B-106 stage 2: the tool list (docs/host-tools.md; u64-security 31891, 33207) ------------------------------------

TOOLS_BLOCK = TEXT[TEXT.index("# --- B-106: the site's signed tool list"):TEXT.index("# --- B-104 part 2, P1:")]
APP_TEXT = ("serial = 3\n\n"
            "[[tool]]\nkind = \"psgallery\"\nname = \"Pester\"\nversion = \"5.7.1\"\nsha256 = \"" + "a" * 64 + "\"\n"
            "publisher = \"Pester Team\"\nhosts = [\"surface\", \"desktop-5nevpi5\"]\n\n"
            "[[tool]]\nkind = \"wheel\"\npython = \"3.12\"\nname = \"PyYAML\"\nversion = \"6.0.2\"\n"
            "file = \"PyYAML-6.0.2-cp312-cp312-win_amd64.whl\"\nsha256 = \"" + "b" * 64 + "\"\n")


def _ps_str(s: str) -> str:
    """A PowerShell single-quoted string holding s exactly (newlines included)."""
    return "'" + s.replace("'", "''") + "'"


def test_the_signature_reading_is_the_bootstraps_own():
    boot = BOOTSTRAP.read_text(encoding="ascii")
    for name in ("Read-SshField", "Get-SkFlags"):
        assert _function(TEXT, name) == _function(boot, name), name


@pytest.mark.parametrize("shell", SHELLS)
def test_the_updater_reads_what_the_app_composes(shell):
    got = run(f"$l = Read-ToolsText {_ps_str(APP_TEXT)}; ConvertTo-Json -Depth 4 @($l.serial, "
              "@($l.tools | ForEach-Object { $_['key'] }), $l.tools[0]['publisher'], @($l.tools[0]['hosts']), "
              "$l.tools[1]['file'], (Test-ToolForHost $l.tools[0] 'surface'), (Test-ToolForHost $l.tools[0] 'u64-5213'), "
              "(Test-ToolForHost $l.tools[1] 'u64-5213'))", shell)
    assert got == [3, ["psgallery:pester", "wheel:pyyaml"], "Pester Team", ["surface", "desktop-5nevpi5"],
                   "PyYAML-6.0.2-cp312-cp312-win_amd64.whl", True, False, True]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_updater_refuses_anything_outside_the_forms(shell):
    cases = {
        "crlf": APP_TEXT.replace("\n", "\r\n"),
        "python": APP_TEXT.replace('python = "3.12"', 'python = "3.13"'),
        "file": APP_TEXT.replace('name = "PyYAML"', 'name = "other"'),
        "url": APP_TEXT.replace('publisher = "Pester Team"', 'url = "https://evil.example/x"'),
        "version": APP_TEXT.replace('version = "5.7.1"', 'version = "https://x"'),
        "twice": APP_TEXT + "\n[[tool]]\nkind = \"psgallery\"\nname = \"PESTER\"\nversion = \"1.0.0\"\nsha256 = \"" + "c" * 64 + "\"\n",
        "hosts": APP_TEXT.replace('hosts = ["surface", "desktop-5nevpi5"]', 'hosts = ["Surface"]'),
        "serial": APP_TEXT.replace("serial = 3", "serial = 0"),
        "kind": APP_TEXT.replace('kind = "wheel"', 'kind = "msi"'),
    }
    body = "; ".join(f"$r.{k} = $(try {{ [void](Read-ToolsText {_ps_str(v)}); 'read' }} catch {{ 'refused' }})" for k, v in cases.items())
    got = run(f"$r = [ordered]@{{}}; {body}; ConvertTo-Json $r", shell)
    assert set(got.values()) == {"refused"}, got


@pytest.mark.parametrize("shell", SHELLS)
def test_only_the_one_gallery_redirect_is_followed(shell):
    got = run("ConvertTo-Json @((Get-GalleryUrl 'Pester' '5.7.1'), "
              "(Test-GalleryRedirect 'https://cdn.powershellgallery.com/packages/pester.5.7.1.nupkg' 'Pester' '5.7.1'), "
              "(Test-GalleryRedirect 'HTTPS://CDN.POWERSHELLGALLERY.COM/packages/PESTER.5.7.1.NUPKG' 'Pester' '5.7.1'), "
              "(Test-GalleryRedirect 'https://evil.example/packages/pester.5.7.1.nupkg' 'Pester' '5.7.1'), "
              "(Test-GalleryRedirect 'https://cdn.powershellgallery.com/packages/pester.5.7.2.nupkg' 'Pester' '5.7.1'), "
              "(Test-GalleryRedirect 'http://cdn.powershellgallery.com/packages/pester.5.7.1.nupkg' 'Pester' '5.7.1'))", shell)
    assert got == ["https://www.powershellgallery.com/api/v2/package/Pester/5.7.1", True, True, False, False, False]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_wheel_comes_only_from_pypis_file_host_with_pypis_own_digest(shell):
    good = "b" * 64
    pypi = ('{"urls": [{"filename": "PyYAML-6.0.2.tar.gz", "packagetype": "sdist", "url": "https://files.pythonhosted.org/s", '
            '"digests": {"sha256": "' + good + '"}}, {"filename": "PyYAML-6.0.2-cp312-cp312-win_amd64.whl", '
            '"packagetype": "bdist_wheel", "url": "https://files.pythonhosted.org/w.whl", "digests": {"sha256": "' + good + '"}}]}')
    elsewhere = pypi.replace("https://files.pythonhosted.org/w.whl", "https://evil.example/w.whl")
    f = "PyYAML-6.0.2-cp312-cp312-win_amd64.whl"
    got = run(f"$p = {_ps_str(pypi)} | ConvertFrom-Json; $e = {_ps_str(elsewhere)} | ConvertFrom-Json; ConvertTo-Json @("
              f"(Select-WheelUrl $p '{f}' '{good}'), "
              f"$(try {{ Select-WheelUrl $p '{f}' '{'c' * 64}' }} catch {{ $_.Exception.Message }}), "
              f"$(try {{ Select-WheelUrl $e '{f}' '{good}' }} catch {{ $_.Exception.Message }}), "
              f"$(try {{ Select-WheelUrl $p 'PyYAML-6.0.2.tar.gz' '{good}' }} catch {{ $_.Exception.Message }}), "
              "(Get-PyPiJsonUrl 'Py_YAML' '6.0.2'))", shell)
    assert got == ["https://files.pythonhosted.org/w.whl", "hash-mismatch", "source-refused", "source-refused",
                   "https://pypi.org/pypi/py-yaml/6.0.2/json"]


@pytest.mark.parametrize("shell", SHELLS)
def test_only_a_wheel_for_this_pythons_312_and_platform(shell):
    files = ["PyYAML-6.0.2-cp312-cp312-win_amd64.whl", "x-1.0-py3-none-any.whl", "x-1.0-cp312-abi3-win_amd64.whl",
             "x-1.0-cp313-cp313-win_amd64.whl", "x-1.0-cp312-cp312-manylinux_2_17_x86_64.whl", "x-1.0-py2-none-any.whl"]
    got = run("ConvertTo-Json @(" + ", ".join(f"[string](Test-WheelTags '{f}')" for f in files) + ")", shell)
    assert got == ["", "", "", "source-refused", "source-refused", "source-refused"]


@pytest.mark.parametrize("shell", SHELLS)
def test_an_archive_entry_outside_its_folder_or_too_big_is_refused(shell):
    entries = {
        "ok": "@(@{ name = 'Pester/Pester.psd1'; length = 100; compressed = 50 })",
        "dotdot": "@(@{ name = 'Pester/../../x.ps1'; length = 1; compressed = 1 })",
        "absolute": "@(@{ name = '/Windows/x.dll'; length = 1; compressed = 1 })",
        "drive": "@(@{ name = 'C:/x.dll'; length = 1; compressed = 1 })",
        "bomb": "@(@{ name = 'a.bin'; length = 10000000; compressed = 1000 })",
        "huge": "@(@{ name = 'a.bin'; length = 300MB; compressed = 299MB })",
    }
    got = run("ConvertTo-Json ([ordered]@{" + "; ".join(f"{k} = [string](Test-ZipEntries {v})" for k, v in entries.items())
              + "})", shell)
    assert got == {"ok": "", "dotdot": "unsafe-content", "absolute": "unsafe-content", "drive": "unsafe-content",
                   "bomb": "unsafe-content", "huge": "unsafe-content"}


@pytest.mark.parametrize("shell", SHELLS)
def test_a_wheel_is_read_before_pip_and_refused_for_anything_that_runs_by_itself(shell):
    di = "PyYAML-6.0.2.dist-info"
    base = ["yaml/__init__.py", "_yaml/__init__.py", f"{di}/RECORD", f"{di}/top_level.txt", f"{di}/METADATA"]
    cases = {
        "ok": (base, "yaml\n_yaml\n", ""),
        "pth": (base + ["evil.pth"], "yaml\n_yaml\n", ""),
        "sitecustomize": (base + ["yaml/sitecustomize.py"], "yaml\n_yaml\n", ""),
        "scripts": (base + ["PyYAML-6.0.2.data/scripts/run.exe"], "yaml\n_yaml\n", ""),
        "console": (base, "yaml\n_yaml\n", "[console_scripts]\nyamlx = yaml:main\n"),
        "outside": (base + ["requests/__init__.py"], "yaml\n_yaml\n", ""),
        "empty_section": (base, "yaml\n_yaml\n", "[console_scripts]\n\n[other]\nx = y\n"),
        "no_top_level": (["pyyaml/__init__.py", f"{di}/RECORD"], "", ""),
        # the .data folders (u64-security 33284.2): data/ and headers/ install outside the package; purelib/ and
        # platlib/ only under its own names
        "data_scripts": (base + ["PyYAML-6.0.2.data/data/Scripts/x.exe"], "yaml\n_yaml\n", ""),
        "headers": (base + ["PyYAML-6.0.2.data/headers/x.h"], "yaml\n_yaml\n", ""),
        "purelib_shadow": (base + ["PyYAML-6.0.2.data/purelib/requests/__init__.py"], "yaml\n_yaml\n", ""),
        "platlib_own": (base + ["PyYAML-6.0.2.data/platlib/_yaml/x.pyd"], "yaml\n_yaml\n", ""),
    }
    lines = []
    for k, (names, top, ep) in cases.items():
        arr = "@(" + ", ".join(_ps_str(n) for n in names) + ")"
        lines.append(f"{k} = [string](Test-WheelContent {arr} {_ps_str(top)} {_ps_str(ep)} 'PyYAML')")
    got = run("ConvertTo-Json ([ordered]@{" + "; ".join(lines) + "})", shell)
    assert got == {"ok": "", "pth": "unsafe-content", "sitecustomize": "unsafe-content", "scripts": "unsafe-content",
                   "console": "unsafe-content", "outside": "unsafe-content", "empty_section": "", "no_top_level": "",
                   "data_scripts": "unsafe-content", "headers": "unsafe-content", "purelib_shadow": "unsafe-content",
                   "platlib_own": ""}


@pytest.mark.parametrize("shell", SHELLS)
def test_the_signers_for_tools_are_read_as_the_host_reads_them(shell):
    text = ("# pinned\n"
            'alice namespaces="strugglebus-fleet,strugglebus-tools" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== a\n'
            'bob namespaces="strugglebus-release" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== b\n'
            "carol,alice ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== c\n")
    got = run(f"$p = Get-SignersFor {_ps_str(text)} 'strugglebus-tools'; ConvertTo-Json @($p)", shell)
    assert got == ["alice", "carol"]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_missing_settings_file_means_a_dry_run(shell, tmp_path):
    s = tmp_path / "settings.json"
    probe = (f"$ToolsSettingsFile = '{s}'; $a = (Read-ToolsSettings).dry_run; "
             f"[IO.File]::WriteAllText('{s}', '{{\"tools_dry_run\": false, \"host_homes\": [\"C:\\\\x\"]}}'); "
             "$b = Read-ToolsSettings; "
             f"[IO.File]::WriteAllText('{s}', '{{\"tools_dry_run\": \"no\"}}'); $c = (Read-ToolsSettings).dry_run; "
             "ConvertTo-Json @($a, $b.dry_run, @($b.homes), $c)")
    assert run(probe, shell) == [True, False, ["C:\\x"], True]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_newer_serial_on_a_served_host_makes_the_tools_due(shell, tmp_path):
    root = tmp_path / "host"
    (root / "sbworker" / "state" / "tools").mkdir(parents=True)
    (root / "sbworker" / "state" / "tools" / "tools.toml").write_bytes(b"serial = 5\n")
    probe = (f"$ToolsStateFile = '{tmp_path / 'tools-installed.json'}'; $ToolsSettingsFile = '{tmp_path / 'none.json'}'; "
             f"$a = Test-ToolsDue '{root}'; "
             f"[IO.File]::WriteAllText($ToolsStateFile, '{{\"serial\": 5, \"installed\": []}}'); $b = Test-ToolsDue '{root}'; "
             "ConvertTo-Json @($a, $b)")
    assert run(probe, shell) == [True, False]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_section_is_in_the_status_forms(shell):
    got = run("$i = @{ 'psgallery:pester' = [pscustomobject]@{ kind = 'psgallery'; name = 'Pester'; version = '5.7.1'; "
              "sha256 = ('a' * 64) } }; ConvertTo-Json -Depth 4 (Get-ToolsSection 3 $i @(@{ name = 'PyYAML'; "
              "reason = 'hash-mismatch' }))", shell)
    assert got == {"serial": 3, "installed": [{"kind": "psgallery", "name": "Pester", "version": "5.7.1",
                                                "sha256": "a" * 16}],
                   "failed": [{"name": "PyYAML", "reason": "hash-mismatch"}]}


@pytest.mark.parametrize("shell", SHELLS)
def test_the_tools_signature_is_checked_here_against_the_pinned_signers(shell, tmp_path):
    keygen = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "OpenSSH", "ssh-keygen.exe")
    if not os.path.isfile(keygen):
        pytest.skip("no Windows OpenSSH")
    key = tmp_path / "site"
    subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-C", "site", "-f", str(key)], check=True, capture_output=True)
    pub = " ".join((tmp_path / "site.pub").read_text().split()[:2])
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'chris namespaces="strugglebus-tools" {pub}\n', encoding="ascii")
    data = tmp_path / "t.toml"
    data.write_bytes(APP_TEXT.encode())
    for ns, name in (("strugglebus-tools", "t.toml.sig"), ("strugglebus-fleet", "f.sig")):
        subprocess.run([keygen, "-Y", "sign", "-f", str(key), "-n", ns, str(data)], check=True, capture_output=True)
        (tmp_path / "t.toml.sig").rename(tmp_path / ("good.sig" if ns == "strugglebus-tools" else "fleet.sig"))
    work = tmp_path / "work"
    work.mkdir()
    probe = (f"$d = [IO.File]::ReadAllBytes('{data}'); "
             f"$g = Test-ToolsSignature $d ([IO.File]::ReadAllText('{tmp_path / 'good.sig'}')) '{work}' '{signers}'; "
             f"$f = Test-ToolsSignature $d ([IO.File]::ReadAllText('{tmp_path / 'fleet.sig'}')) '{work}' '{signers}'; "
             f"$x = Test-ToolsSignature ([Text.Encoding]::UTF8.GetBytes('serial = 9')) ([IO.File]::ReadAllText('{tmp_path / 'good.sig'}')) '{work}' '{signers}'; "
             "ConvertTo-Json @(@($g), @($f), @($x))")
    # The tools namespace verifies, but a plain ed25519 key carries no touch or PIN: refused (u64-security 33284.1).
    # A fleet-namespace signature and changed bytes don't verify at all.
    assert run(probe, shell) == [[False, "no-pin"], [False, "bad-signature"], [False, "bad-signature"]]


def test_the_tools_never_touch_an_accounts_profile_or_environment():
    """u64-security 33185 (the Surface, an owner-account host): machine-wide only. Nothing in the tool list's code reads
    or writes a profile, HKCU or a per-user Python, module path or npm; the host name comes from Windows."""
    code = "\n".join(ln.split(" # ")[0] for ln in TOOLS_BLOCK.splitlines() if not ln.strip().startswith("#"))
    for word in ("$env:", "HKCU", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "npm", "AppData", "COMPUTERNAME", "TEMP"):
        assert word not in code, word  # comments may name what the code avoids; the code may not use it
    assert "[Environment]::MachineName" in TOOLS_BLOCK
    assert "GetFolderPath('ProgramFiles')) 'Python312\\python.exe'" in TOOLS_BLOCK
    assert "GetFolderPath('ProgramFiles')) 'PowerShell\\Modules'" in TOOLS_BLOCK


def test_downloads_never_follow_a_redirect_and_are_capped():
    fn = _function(TEXT, "Invoke-ToolsDownload")
    assert "$req.AllowAutoRedirect = $false" in fn and "$DownloadTimeoutSeconds" in fn and "$MaxDownloadBytes" in fn
    assert "ServerCertificateValidationCallback" not in TEXT  # Windows' own certificate store, never bypassed


def test_pip_installs_only_the_checked_wheel_isolated_into_the_machines_312():
    fn = _function(TEXT, "Install-WheelTool")
    for flag in ("-I -s -m pip --isolated", "--no-deps", "--no-index", "--only-binary=:all:", "--require-hashes",
                 "--find-links $staging"):
        assert flag in fn, flag
    assert fn.index("Test-WheelContent") < fn.index("install --no-deps")       # read BEFORE pip runs
    assert fn.index("Get-FileSha256 $whl") < fn.index("Test-WheelContent")
    assert "if ($dryRun)" in fn and fn.index("if ($dryRun)") < fn.index("install --no-deps")


def test_a_module_folder_this_task_didnt_make_is_never_overwritten_or_removed():
    fn = _function(TEXT, "Install-GalleryTool")
    assert fn.index("exists-not-ours") < fn.index("Invoke-ToolsDownload")
    assert fn.index("hash-mismatch") < fn.index("Expand-SafeZip") < fn.index("publisher-mismatch") < fn.index("Move-Item")
    upd = _function(TEXT, "Update-Tools")
    assert "Remove-Tool $have" in upd and "$installed" in upd  # only from this task's own record
    rm = _function(TEXT, "Remove-Tool")
    assert "-cne $record.version" in rm and "not-ours" in rm


def test_staging_is_this_runs_own_admin_only_folder():
    fn = _function(TEXT, "New-Staging")
    assert "SetAccessRuleProtection($true, $false)" in fn and "'S-1-5-18', 'S-1-5-32-544'" in fn
    assert "$StagingRoot = Join-Path $Here 'staging'" in TEXT


def test_a_package_this_task_didnt_install_is_never_replaced():
    """u64-security 33284.3: the machine's Python 3.12 is shared (on the DevBox, the agents' own interpreter)."""
    fn = _function(TEXT, "Install-WheelTool")
    assert "[bool]$ours = $false" in fn and "exists-not-ours" in fn
    assert fn.index("Get-InstalledWheelVersion") < fn.index("Invoke-ToolsDownload")   # refused before any download
    assert "Install-WheelTool $t $staging $settings.dry_run ([bool]$have)" in _function(TEXT, "Update-Tools")


def test_every_file_that_can_run_code_is_publisher_checked():
    fn = _function(TEXT, "Install-GalleryTool")
    assert "-Include ($CodeFileTypes | ForEach-Object { '*.' + $_ })" in fn
    assert "$CodeFileTypes = @('psd1', 'psm1', 'ps1', 'dll', 'ps1xml', 'cdxml', 'exe')" in TEXT


@pytest.mark.parametrize("shell", SHELLS)
def test_the_publisher_is_compared_exactly_after_nfc(shell):
    """u64-security 33599: ordinal on NFC. Pester's signer has a non-ASCII letter. A decomposed pin still matches (NFC
    joins the accent); a pin with an ignorable character, which a culture-aware compare would let through, doesn't."""
    subject = "CN=Jakub Jare$([char]0x0161), O=Jakub Jare$([char]0x0161), L=Praha, C=CZ"
    body = (f"$s = \"{subject}\"; $nfc = \"Jakub Jare$([char]0x0161)\"; $nfd = \"Jakub Jares$([char]0x030C)\"; "
            "$soft = \"Jakub$([char]0x00AD) Jare$([char]0x0161)\"; $zw = \"Jakub Jare$([char]0x0161)$([char]0x200B)\"; "
            "ConvertTo-Json @((Get-PublisherProblem 'Valid' $s $nfc), (Get-PublisherProblem 'Valid' $s $nfd), "
            "(Get-PublisherProblem 'Valid' $s $soft), (Get-PublisherProblem 'Valid' $s $zw), "
            "(Get-PublisherProblem 'Valid' $s 'Jakub Jares'), (Get-PublisherProblem 'Valid' $s ''))")
    assert run(body, shell) == [None, None, "publisher-mismatch", "publisher-mismatch", "publisher-mismatch",
                                "publisher-mismatch"]



def _junction(link: Path, target: Path) -> bool:
    """A directory junction (no administrator needed), or False where it can't be made."""
    r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True)
    return r.returncode == 0


@pytest.mark.parametrize("shell", SHELLS)
def test_a_file_in_a_hosts_home_is_read_only_when_plain_and_small(shell, tmp_path):
    """u64-security 33617: SYSTEM reads files the host's account can write. A junction anywhere from the home down, a
    file over the cap, or more bytes than the cap: refused ($null). Otherwise exactly its bytes."""
    home = tmp_path / "home"
    (home / "state" / "tools").mkdir(parents=True)
    (home / "state" / "tools" / "tools.toml").write_bytes(b"serial = 3\n")
    (home / "state" / "big").write_bytes(b"x" * 101)
    (home / "state" / "edge").write_bytes(b"y" * 100)
    (home / "state" / "empty").write_bytes(b"")
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "tools").mkdir(parents=True)
    (elsewhere / "tools" / "tools.toml").write_bytes(b"serial = 9\n")
    home2 = tmp_path / "home2"
    home2.mkdir()
    if not _junction(home2 / "state", elsewhere):
        pytest.skip("can't make a junction here")
    linked_home = tmp_path / "linked-home"
    assert _junction(linked_home, home)

    def read(h, rel, cap):
        return (f"$(if ($null -eq ($b = Read-HomeFile '{h}' '{rel}' {cap})) {{ 'refused' }} "
                f"else {{ [Text.Encoding]::ASCII.GetString($b) + '|' + $b.GetType().Name }})")

    body = "ConvertTo-Json @(" + ", ".join([
        read(home, r"state\tools\tools.toml", 100),
        read(home, r"state\edge", 100),
        read(home, r"state\big", 100),
        read(home, r"state\empty", 100),
        read(home, r"state\missing", 100),
        read(home2, r"state\tools\tools.toml", 100),         # the state folder is a junction elsewhere
        read(linked_home, r"state\tools\tools.toml", 100),   # the home itself is a junction
    ]) + ")"
    assert run(body, shell) == ["serial = 3\n|Byte[]", "y" * 100 + "|Byte[]", "refused", "|Byte[]", "refused",
                                "refused", "refused"]


def test_every_read_from_a_hosts_home_goes_through_the_checked_reader():
    for name in ("Get-BusyHosts", "Get-VerifiedToolsList", "Test-ToolsDue"):
        fn = _function(TEXT, name)
        assert "Read-HomeFile" in fn, name
        for raw in ("ReadAllBytes", "ReadAllText", "Get-Content"):
            assert raw not in fn, (name, raw)



# --- B-104 part 2, P1: the SYSTEM check of each dedicated host's code (report only) -------------------------------

def test_the_app_check_mirrors_the_hosts_own_rules():
    """The same files, the same allowed extras, the same tree hash as the host's start check and the bootstrap."""
    from workerhost import selfcheck, update
    assert f"$AppRootFiles = @({', '.join(repr(n) for n in update.ROOT_FILES)})" in TEXT
    other = re.search(r"\$AppRootOther = @\(([^)]*)\)", TEXT).group(1)
    assert {x.strip().strip("'") for x in other.split(",")} == set(selfcheck.ROOT_OTHER)
    boot = (ROOT / "tools" / "bootstrap.ps1").read_text(encoding="ascii")
    body = lambda text: _function(text, "Get-TreeSha256").split("\n", 3)[3]   # noqa: E731 - past the comment lines
    assert body(TEXT) == body(boot)


def _release_home(tmp_path, files=None, serial=5, key=None, flags=0x05):
    """A dedicated host's home as a release leaves it, signed by a security key made in software."""
    from sksigner import SkKey
    from workerhost import update
    files = files or {"wh.py": b"print('wh')\n", "README.md": b"# r\n", "config.template.toml": b"x = 1\n",
                      "workerhost/__init__.py": b"", "workerhost/host.py": b"HOST = 1\n"}
    home = tmp_path / "host" / "sbworker"
    update.write_files(files, home / "app")
    (home / "app" / "wh.cmd").write_text("@echo off\n", encoding="ascii")
    (home / "app" / "workerhost" / "__pycache__").mkdir()
    rel = (f'serial = {serial}\nversion = "2026.12.04"\ncommit = "{"a" * 40}"\n'
           f'tree_sha256 = "{update.tree_sha256(files)}"\n').encode()
    k = key or SkKey(b"release-a")
    (home / "app" / "RELEASE.toml").write_bytes(rel)
    (home / "app" / "RELEASE.toml.sig").write_bytes(k.sign(rel, "strugglebus-release", flags))
    signers = tmp_path / "allowed_signers"
    signers.write_text(SkKey(b"release-a").signer_line("release", "strugglebus-release") + "\n", encoding="ascii")
    return home, signers


def _check(shell, tmp_path, signers, home, highest=0):
    keygen = next((k for k in (r"C:\Windows\System32\OpenSSH\ssh-keygen.exe",) if Path(k).is_file()), None)
    if keygen is None:
        pytest.skip("no Windows OpenSSH ssh-keygen")
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    body = (f"$Keygen = '{keygen}'; $PinnedSigners = '{signers}'; "
            f"$r = Test-HostApp '{home}' {highest} '{work}'; ConvertTo-Json -Compress @($r.state, $r.reason, $r.serial)")
    return run(body, shell)


@pytest.mark.parametrize("shell", SHELLS)
def test_the_app_check_passes_a_host_exactly_as_released(shell, tmp_path):
    home, signers = _release_home(tmp_path)
    assert _check(shell, tmp_path, signers, home) == ["ok", None, 5]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_app_check_fails_every_change_a_worker_could_make(shell, tmp_path):
    def fresh(name):
        d = tmp_path / name
        d.mkdir()
        return _release_home(d)

    out = {}
    home, signers = fresh("byte")
    (home / "app" / "workerhost" / "host.py").write_bytes(b"HOST = 2\n")
    out["byte"] = _check(shell, tmp_path, signers, home)
    home, signers = fresh("planted")
    (home / "app" / "json.py").write_bytes(b"import os\n")
    out["planted"] = _check(shell, tmp_path, signers, home)
    home, signers = fresh("pyd")
    (home / "app" / "workerhost" / "busclient.pyd").write_bytes(b"MZ")
    out["pyd"] = _check(shell, tmp_path, signers, home)
    home, signers = fresh("rollback")
    out["rollback"] = _check(shell, tmp_path, signers, home, highest=6)
    home, signers = fresh("gone")
    (home / "app" / "RELEASE.toml").unlink()
    out["gone"] = _check(shell, tmp_path, signers, home)
    assert out == {"byte": ["failed", "tree-mismatch", 5], "planted": ["failed", "tree-mismatch", 5],
                   "pyd": ["failed", "tree-mismatch", 5], "rollback": ["failed", "rolled-back", 5],
                   "gone": ["failed", "release-missing", 0]}


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("flags", [0x01, 0x04, 0x00])
def test_the_app_check_takes_only_a_release_signed_with_touch_and_pin(shell, tmp_path, flags):
    home, signers = _release_home(tmp_path, flags=flags)
    assert _check(shell, tmp_path, signers, home) == ["failed", "signature-invalid", 0]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_app_check_refuses_a_key_it_does_not_pin_and_follows_no_junction(shell, tmp_path):
    from sksigner import SkKey
    a = tmp_path / "a"
    a.mkdir()
    home, signers = _release_home(a, key=SkKey(b"stranger"))
    assert _check(shell, tmp_path, signers, home) == ["failed", "signature-invalid", 0]
    b = tmp_path / "b"
    b.mkdir()
    home, signers = _release_home(b)
    elsewhere = tmp_path / "elsewhere"
    (home / "app" / "workerhost").rename(elsewhere)
    r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(home / "app" / "workerhost"), str(elsewhere)],
                       capture_output=True, text=True)
    if r.returncode:
        pytest.skip("can't make a junction here")
    assert _check(shell, tmp_path, signers, home) == ["failed", "reparse-point", 5]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_dev_install_is_none_until_a_signed_release_was_seen(shell, tmp_path):
    home, signers = _release_home(tmp_path)
    for f in ("RELEASE.toml", "RELEASE.toml.sig"):
        (home / "app" / f).unlink()
    assert _check(shell, tmp_path, signers, home) == ["none", None, 0]
    assert _check(shell, tmp_path, signers, home, highest=5) == ["failed", "release-missing", 0]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_app_check_records_the_highest_serial_and_runs_about_hourly(shell, tmp_path):
    """A host verified at serial 5, then put back to an older SIGNED release (4): rolled-back, and the highest stays 5."""
    keygen = r"C:\Windows\System32\OpenSSH\ssh-keygen.exe"
    if not Path(keygen).is_file():
        pytest.skip("no Windows OpenSSH ssh-keygen")
    home, signers = _release_home(tmp_path, serial=5)
    here = tmp_path / "engine-update"
    here.mkdir()
    older = tmp_path / "older"
    older.mkdir()
    old_home, _ = _release_home(older, serial=4)
    swap = (f"Copy-Item -LiteralPath '{old_home / 'app' / 'RELEASE.toml'}' -Destination '{home / 'app' / 'RELEASE.toml'}' -Force; "
            f"Copy-Item -LiteralPath '{old_home / 'app' / 'RELEASE.toml.sig'}' -Destination '{home / 'app' / 'RELEASE.toml.sig'}' -Force; ")
    body = (f"$Keygen = '{keygen}'; $PinnedSigners = '{signers}'; $Here = '{here}'; "
            f"$AppCheckFile = Join-Path $Here 'app-check.json'; $root = '{home.parent}'; "
            "$a = Invoke-AppCheck $root 1000000; $b = Invoke-AppCheck $root 1001000; " + swap +
            "$c = Invoke-AppCheck $root 1004000; $f = Get-Content -LiteralPath $AppCheckFile -Raw | ConvertFrom-Json; "
            "ConvertTo-Json -Compress @($a.sbworker.state, ($null -eq $b), $c.sbworker.state, $c.sbworker.reason, "
            "$f.hosts.sbworker.highest, $f.written_at, @(Get-ChildItem -LiteralPath $Here -Directory).Count)")
    assert run(body, shell) == ["ok", True, "failed", "rolled-back", 5, 1004000, 0]   # its work folder is gone


def test_the_app_check_runs_every_time_reads_only_through_the_checked_reader_and_never_closes_admission():
    for name in ("Get-AppTree", "Test-HostApp"):
        fn = _function(TEXT, name)
        for raw in ("ReadAllBytes", "ReadAllText", "Get-Content"):
            assert raw not in fn, (name, raw)
    assert "Read-HomeFile" in _function(TEXT, "Get-AppTree") and "Read-HomeFile" in _function(TEXT, "Test-HostApp")
    main = TEXT[TEXT.index("if ($MyInvocation.InvocationName -eq '.') { return }"):]
    step = main[main.index("# --- 1b."):main.index("# --- 2.")]
    assert "Invoke-AppCheck" in step and "Set-Marker" not in step and "exit" not in step and "try {" in step
    assert main.index("# --- 1.") < main.index("# --- 1b.") < main.index("if (-not $inWindow -and -not $toolsDue) { exit 0 }")



@pytest.mark.parametrize("shell", SHELLS)
def test_a_change_to_failed_or_back_is_one_fixed_event_log_line(shell):
    """u64-security 34167.2: a path the host can't suppress. Unchanged states write nothing."""
    body = ("$last = @{ a = 'ok/'; b = 'failed/tree-mismatch'; c = 'failed/tree-mismatch'; d = 'ok/' }; "
            "$hosts = [ordered]@{ a = @{ state = 'failed'; reason = 'tree-mismatch'; serial = 29 }; "
            "b = @{ state = 'ok'; reason = $null; serial = 29 }; c = @{ state = 'failed'; reason = 'rolled-back'; serial = 27 }; "
            "d = @{ state = 'ok'; reason = $null; serial = 29 }; e = @{ state = 'failed'; reason = 'check-error'; serial = 0 } }; "
            "ConvertTo-Json -Compress @(foreach ($e in (Get-AppCheckEvents $last $hosts)) { \"$($e.id) $($e.type) $($e.message)\" })")
    assert run(body, shell) == [
        "4610 Error APP-CHECK-FAILED host=a reason=tree-mismatch serial=29",
        "4611 Information APP-CHECK-OK host=b serial=29",
        "4610 Error APP-CHECK-FAILED host=c reason=rolled-back serial=27",
        "4610 Error APP-CHECK-FAILED host=e reason=check-error serial=0"]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_host_whose_check_throws_is_failed_and_the_run_still_records(shell, tmp_path):
    """u64-security 34167.1: no silent gap. A check that throws is check-error for that host; the others are checked,
    written_at advances, and each change is handed to the event log."""
    root = tmp_path / "host"
    (root / "broken").mkdir(parents=True)
    (root / "fine").mkdir()
    here = tmp_path / "engine-update"
    here.mkdir()
    body = (f"$Here = '{here}'; $AppCheckFile = Join-Path $Here 'app-check.json'; $script:logged = @(); "
            "function Write-AppCheckEvent($entry) { $script:logged += $entry.message }; "
            "function Test-HostApp($homeDir, $hi, $work) { if ($homeDir -like '*broken') { throw 'odd' }; "
            "@{ state = 'ok'; reason = $null; serial = 29 } }; "
            f"$h = Invoke-AppCheck '{root}' 5000; $f = Get-Content -LiteralPath $AppCheckFile -Raw | ConvertFrom-Json; "
            "ConvertTo-Json -Compress @($h.broken.state, $h.broken.reason, $h.fine.state, $f.written_at, @($script:logged))")
    assert run(body, shell) == ["failed", "check-error", "ok", 5000,
                                ["APP-CHECK-FAILED host=broken reason=check-error serial=0"]]


def test_the_check_is_never_silenced():
    """u64-security 34167: a failure of the whole check still writes a fixed event-log line; a host's own failure is
    recorded as check-error and logged."""
    main = TEXT[TEXT.index("if ($MyInvocation.InvocationName -eq '.') { return }"):]
    step = main[main.index("# --- 1b."):main.index("# --- 2.")]
    handler = step[step.index("} catch {"):]
    assert "Write-AppCheckEvent" in handler and "APP-CHECK-FAILED host=* reason=check-error" in handler
    fn = _function(TEXT, "Invoke-AppCheck")
    assert "reason = 'check-error'" in fn and "Write-AppCheckEvent" in fn


# --- B-104 part 2, P3a: SYSTEM applies a host's release (u64-security 34242) ------------------------------------------

def test_the_apply_uses_the_bootstraps_own_safe_git_and_installed_path_rule():
    boot = (ROOT / "tools" / "bootstrap.ps1").read_text(encoding="ascii")
    for name in ("Invoke-GitBytes", "Test-InstalledPath"):
        assert _function(TEXT, name) == _function(boot, name), name
    start = boot.index("$GitSafeConfig = @(")
    assert boot[start:boot.index("function Invoke-GitBytes(", start)] in TEXT


def _home(tmp_path, name="sbworker"):
    home = tmp_path / "host" / name
    (home / "state" / "requests").mkdir(parents=True)
    (home / "app" / "workerhost").mkdir(parents=True)
    (home / "app" / "wh.py").write_bytes(b"old\n")
    return home


@pytest.mark.parametrize("shell", SHELLS)
def test_a_request_is_read_strictly_and_capped(shell, tmp_path):
    home = _home(tmp_path)
    req = home / "state" / "requests" / "update.json"
    cases = [json.dumps({"serial": 30, "commit": "a" * 40}), json.dumps({"serial": "30; x", "commit": "a" * 40}),
             json.dumps({"serial": 30, "commit": "A" * 40}), json.dumps({"serial": 30}), "not json",
             json.dumps({"serial": 30, "commit": "a" * 40, "pad": "x" * 1100})]
    out = []
    for c in cases:
        req.write_text(c, encoding="utf-8")
        out.append(run(f"$r = Read-UpdateRequest '{home}'; ConvertTo-Json -Compress @($(if ($r) {{ \"$($r.serial) $($r.commit.Substring(0, 3))\" }} else {{ 'none' }}))", shell)[0])
    req.unlink()
    out.append(run(f"ConvertTo-Json -Compress @($(if (Read-UpdateRequest '{home}') {{ 'some' }} else {{ 'none' }}))", shell)[0])
    assert out == ["30 aaa", "none", "none", "none", "none", "none", "none"]


@pytest.mark.parametrize("shell", SHELLS)
def test_an_early_request_into_an_account_owned_home_changes_nothing(shell, tmp_path):
    """u64-security 34242.1: before P3b's flip the home is the account's (here, the tester's own temp folder): refused
    as not-admin-owned, before anything is fetched, staged, marked or stopped."""
    home = _home(tmp_path)
    here = tmp_path / "engine-update"
    here.mkdir()
    body = (f"$Here = '{here}'; $Marker = Join-Path $Here 'updating.json'; $script:calls = @(); "
            "function Get-SystemRelease { $script:calls += 'fetch' }; function Set-Marker { $script:calls += 'marker' }; "
            "function Stop-ScheduledTask { $script:calls += 'stop' }; "
            f"$r = Invoke-HostApply '{home}' @{{ serial = 30; commit = '{'a' * 40}' }} '{home.parent}'; "
            f"ConvertTo-Json -Compress @($r.outcome, $r.reason, @($script:calls).Count, (Test-Path '{home / 'app.next'}'), "
            "@(Get-ChildItem -LiteralPath $Here).Count)")
    assert run(body, shell) == ["apply-refused", "not-admin-owned", 0, False, 0]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_boundary_is_the_home_app_and_package_admin_owned(shell, tmp_path):
    home = _home(tmp_path)
    admins, system, user = "S-1-5-32-544", "S-1-5-18", "S-1-5-21-1-2-3-1001"
    def aces(*rows):
        return "@(" + ", ".join(f"@{{ sid = '{sid}'; rights = {r}; allow = $true; inheritOnly = ${str(io).lower()} }}"
                                for sid, r, io in rows) + ")"
    read, full = 0x1200A9, 0x1F01FF
    cases = {
        "admin-owned": (admins, aces((admins, full, False), (system, full, False), (user, read, False))),
        "user-owner": (user, aces((admins, full, False))),
        "user-writes": (admins, aces((admins, full, False), (user, full, False))),
        "user-inherit-only-write": (admins, aces((admins, full, False), (user, full, True))),
    }
    out = []
    for owner, acl in cases.values():
        body = (f"function Get-FolderAces($p) {{ @{{ owner = '{owner}'; aces = {acl} }} }}; "
                f"ConvertTo-Json -Compress @(\"$(Get-HomeBoundaryProblem '{home}')\")")
        out.append(run(body, shell)[0])
    assert out == ["", "not-admin-owned", "not-admin-owned", "not-admin-owned"]


@pytest.mark.parametrize("shell", SHELLS)
def test_wh_cmd_gets_minus_i_exactly_as_the_host_does(shell, tmp_path):
    from workerhost import update
    raw = b'@echo off\r\n"C:\\Program Files\\Python313\\python.exe" "C:\\h\\app\\wh.py" --home "C:\\h" %*\r\n'
    app = tmp_path / "app"
    app.mkdir()
    (app / "wh.cmd").write_bytes(raw)
    update.isolate_wh_cmd(app)
    want = (app / "wh.cmd").read_bytes()
    src = tmp_path / "in.cmd"
    src.write_bytes(raw)
    got = run(f"ConvertTo-Json -Compress @([Convert]::ToBase64String((ConvertTo-IsolatedWhCmd ([IO.File]::ReadAllBytes('{src}')))))", shell)[0]
    assert base64.b64decode(got) == want and b" -I " in want


def _apply_body(here, home, healthy="$true", running="$false", busy="@()", rel_serial=30, kept_serial=29):
    """Invoke-HostApply with only Windows itself stubbed (the task, processes, git): the files, renames, marker and
    state are real."""
    files = "@{ 'wh.py' = [Text.Encoding]::ASCII.GetBytes(\"new`n\") }"
    return (f"$Here = '{here}'; $Marker = Join-Path $Here 'updating.json'; $SettleSeconds = 0; $StopWaitSeconds = 0; "
            "$HealthWaitSeconds = 1; $HealthPollSeconds = 0; $script:calls = @(); "
            "function Get-HomeBoundaryProblem($h) { $null }; function Wait-Beating($s, $p) { }; "
            f"function Get-SystemRelease($w) {{ @{{ fields = @{{ serial = {rel_serial}; version = '2026.12.05'; commit = '{'a' * 40}'; tree = '{'0' * 64}' }}; "
            f"data = [Text.Encoding]::ASCII.GetBytes(\"serial = {rel_serial}`n\"); sig = [byte[]](1,2); files = {files} }} }}; "
            f"function Read-HomeFile($h, $r, $m) {{ if ($r -like '*RELEASE.toml') {{ [Text.Encoding]::ASCII.GetBytes(\"serial = {kept_serial}`ntree_sha256 = `\"$('0' * 64)`\"`n\") }} }}; "
            "function Get-HostTask($h) { 'task' }; "
            "function Stop-ScheduledTask($InputObject) { $script:calls += 'stop' }; "
            "function Start-ScheduledTask($InputObject) { $script:calls += 'start' }; "
            f"function Test-HostRunning($h) {{ {running} }}; function Test-HostHealthy {{ {healthy} }}; "
            f"function Get-BusyHosts {{ , @({busy}) }}; "
            f"$r = Invoke-HostApply '{home}' @{{ serial = 30; commit = '{'a' * 40}' }} '{home.parent}'; ")


def _tree(home):
    return {p.name: sorted(x.name for x in p.iterdir()) for p in home.iterdir() if p.is_dir() and p.name.startswith("app")}


@pytest.mark.parametrize("shell", SHELLS)
def test_a_healthy_apply_stops_swaps_starts_and_keeps_the_old_code(shell, tmp_path):
    home = _home(tmp_path)
    (home / "app" / "wh.cmd").write_bytes(b'"C:\\P\\python.exe" "x" %*\r\n')
    here = tmp_path / "engine-update"
    here.mkdir()
    body = _apply_body(here, home) + "ConvertTo-Json -Compress @($r.outcome, $script:calls, (Test-Path $Marker))"
    assert run(body, shell) == ["applied", ["stop", "start"], False]
    assert (home / "app" / "wh.py").read_bytes() == b"new\n" and (home / "app.prev" / "wh.py").read_bytes() == b"old\n"
    assert json.loads((home / "app" / "RELEASE.json").read_text(encoding="utf-8"))["serial"] == 30
    assert (home / "app" / "RELEASE.toml").read_bytes() == b"serial = 30\n"
    assert b" -I " in (home / "app" / "wh.cmd").read_bytes()
    assert not (home / "app.next").exists()


@pytest.mark.parametrize("shell", SHELLS)
def test_an_unhealthy_apply_swaps_back_and_restarts_on_the_old_code(shell, tmp_path):
    home = _home(tmp_path)
    here = tmp_path / "engine-update"
    here.mkdir()
    body = _apply_body(here, home, healthy="$false") + "ConvertTo-Json -Compress @($r.outcome, $r.reason, $script:calls)"
    assert run(body, shell) == ["update-rolled-back", "unhealthy", ["stop", "start", "stop", "start"]]
    assert (home / "app" / "wh.py").read_bytes() == b"old\n" and (home / "app.failed" / "wh.py").read_bytes() == b"new\n"


@pytest.mark.parametrize("shell", SHELLS)
def test_an_apply_refuses_without_touching_the_app_when_it_should(shell, tmp_path):
    out = {}
    for case, kw in {"busy": {"busy": "'sbworker'"}, "wont-stop": {"running": "$true"},
                     "not-current": {"rel_serial": 31}, "not-newer": {"kept_serial": 30}}.items():
        d = tmp_path / case
        d.mkdir()
        home = _home(d)
        here = d / "engine-update"
        here.mkdir()
        body = _apply_body(here, home, **kw) + "ConvertTo-Json -Compress @($r.outcome, $r.reason, $script:calls, (Test-Path $Marker))"
        out[case] = run(body, shell) + [(home / "app" / "wh.py").read_bytes() == b"old\n", (home / "app.prev").exists()]
    assert out == {"busy": ["waiting", "busy", [], False, True, False],
                   "wont-stop": ["apply-refused", "host-wont-stop", ["stop", "start"], False, True, False],
                   "not-current": ["apply-refused", "not-current", [], False, True, False],
                   "not-newer": ["apply-refused", "not-newer", [], False, True, False]}


@pytest.mark.parametrize("shell", SHELLS)
def test_a_second_refusal_of_the_same_serial_is_held_by_self(shell):
    body = ("$req = @{ serial = 30; commit = 'c' }; "
            "$a = Get-ApplyRecord $null 'h' $req @{ outcome = 'update-rolled-back'; reason = 'unhealthy' }; "
            "$b = Get-ApplyRecord ([pscustomobject]$a) 'h' $req @{ outcome = 'update-rolled-back'; reason = 'unhealthy' }; "
            "$c = Get-ApplyRecord ([pscustomobject]$b) 'h' @{ serial = 31; commit = 'd' } @{ outcome = 'apply-refused'; reason = 'busy' }; "
            "$d = Get-ApplyRecord ([pscustomobject]$c) 'h' @{ serial = 31; commit = 'd' } @{ outcome = 'applied'; reason = $null }; "
            "ConvertTo-Json -Compress @(\"$($a.outcome)/$($a.failures)\", \"$($b.outcome)/$($b.failures)\", \"$($c.outcome)/$($c.failures)\", \"$($d.outcome)/$($d.failures)\", "
            "(Get-ApplyEvent 'h' $b).message, (Get-ApplyEvent 'h' $d).message)")
    assert run(body, shell) == ["update-rolled-back/1", "held-by-self/2", "apply-refused/1", "applied/0",
                                "APPLY-FAILED host=h serial=30 outcome=held-by-self reason=unhealthy",
                                "APPLY-OK host=h serial=31"]


@pytest.mark.parametrize("shell", SHELLS)
def test_requests_are_applied_once_recorded_and_a_held_serial_is_not_retried(shell, tmp_path):
    home = _home(tmp_path)
    (home / "state" / "requests" / "update.json").write_text(json.dumps({"serial": 30, "commit": "a" * 40}), encoding="utf-8")
    quiet = _home(tmp_path, "other")   # no request: nothing happens for it
    here = tmp_path / "engine-update"
    here.mkdir()
    body = (f"$Here = '{here}'; $ApplyStateFile = Join-Path $Here 'apply-record.json'; $script:n = 0; $script:logged = @(); "
            "function Write-AppCheckEvent($e) { $script:logged += $e.message }; "
            "function Invoke-HostApply($h, $req, $root) { $script:n++; @{ outcome = 'update-rolled-back'; reason = 'unhealthy' } }; "
            f"Invoke-ApplyRequests '{home.parent}'; Invoke-ApplyRequests '{home.parent}'; Invoke-ApplyRequests '{home.parent}'; "
            "$s = Get-Content -LiteralPath $ApplyStateFile -Raw | ConvertFrom-Json; "
            "ConvertTo-Json -Compress @($script:n, $s.hosts.sbworker.outcome, [bool]$s.hosts.other, @($script:logged).Count)")
    assert run(body, shell) == [2, "held-by-self", False, 2]   # the third pass doesn't try a held serial again
    assert quiet.exists()


def test_the_apply_step_is_never_silent_and_checks_before_it_writes():
    main = TEXT[TEXT.index("if ($MyInvocation.InvocationName -eq '.') { return }"):]
    step = main[main.index("# --- 1c."):main.index("# --- 2.")]
    assert "Invoke-ApplyRequests" in step and "APPLY-FAILED host=* serial=0" in step[step.index("} catch {"):]
    assert main.index("# --- 1b.") < main.index("# --- 1c.") < main.index("if (-not $inWindow -and -not $toolsDue) { exit 0 }")
    fn = _function(TEXT, "Invoke-HostApply")
    first_write = min(fn.index(s) for s in ("New-AppNext", "Set-Marker", "Stop-ScheduledTask", "Switch-App"))
    for before in ("Get-HomeBoundaryProblem", "Get-SystemRelease", "not-current", "not-newer", "Get-HostTask"):
        assert fn.index(before) < first_write, before
    assert fn.index("Stop-ScheduledTask") < fn.index("Wait-HostStopped") < fn.index("Switch-App") < fn.index("} finally {")
    assert "Restore-App" in fn
    for name in ("Read-UpdateRequest", "Test-HostHealthy"):
        f = _function(TEXT, name)
        assert "Read-HomeFile" in f and "ReadAllBytes" not in f and "Get-Content" not in f, name



def test_the_b104_code_sits_after_the_tools_code_and_reads_no_account_environment():
    """The tools guard ends where B-104 part 2's code begins; that code gets the same rule. GIT_TEMPLATE_DIR is named
    only to REMOVE it from git's environment (the bootstrap's safe git), so it's the one allowed mention."""
    start = TEXT.index("# --- B-104 part 2, P1:")
    assert TEXT.index("# --- B-106: the site's signed tool list") < start
    code = "\n".join(ln.split(" # ")[0] for ln in TEXT[start:TEXT.index("if ($MyInvocation.InvocationName -eq '.') { return }")].splitlines()
                     if not ln.strip().startswith("#")).replace("'GIT_TEMPLATE_DIR'", "")
    for word in ("$env:", "HKCU", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "AppData", "COMPUTERNAME", "TEMP"):
        assert word not in code, word



def _make_junction(link, target):
    r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True)
    if r.returncode:
        pytest.skip("can't make a junction here")


@pytest.mark.parametrize("shell", SHELLS)
def test_a_junction_left_in_the_old_app_never_takes_system_into_its_target(shell, tmp_path):
    """u64-security 34256.1: the swap deletes the previous app.prev as SYSTEM. A junction the account left inside it,
    pointing at a sentinel, is removed as a link; the sentinel survives. The same delete handles read-only files."""
    sentinel = tmp_path / "sentinel"
    sentinel.mkdir()
    (sentinel / "keep.txt").write_text("system file\n", encoding="ascii")
    home = _home(tmp_path)
    (home / "app.next").mkdir()
    (home / "app.next" / "wh.py").write_bytes(b"new\n")
    (home / "app.prev" / "workerhost").mkdir(parents=True)
    _make_junction(home / "app.prev" / "workerhost" / "x", sentinel)
    ro = home / "app.prev" / "ro.txt"
    ro.write_text("x", encoding="ascii")
    os.chmod(ro, 0o444)
    assert run(f"Switch-App '{home}'; ConvertTo-Json -Compress @('done')", shell) == ["done"]
    assert (sentinel / "keep.txt").read_text(encoding="ascii") == "system file\n"
    assert (home / "app" / "wh.py").read_bytes() == b"new\n" and (home / "app.prev" / "wh.py").read_bytes() == b"old\n"


@pytest.mark.parametrize("shell", SHELLS)
def test_an_apply_refuses_a_reparse_point_anywhere_under_app(shell, tmp_path):
    home = _home(tmp_path)
    (home / "app" / "workerhost" / "deep").mkdir()
    _make_junction(home / "app" / "workerhost" / "deep" / "x", tmp_path)
    here = tmp_path / "engine-update"
    here.mkdir()
    body = _apply_body(here, home) + "ConvertTo-Json -Compress @($r.outcome, $r.reason, $script:calls, (Test-Path $Marker))"
    assert run(body, shell) == ["apply-refused", "reparse-point", [], False]
    assert not (home / "app.next").exists()


@pytest.mark.parametrize("shell", SHELLS)
def test_the_hosts_task_is_found_exactly_or_not_at_all(shell):
    """u64-security 34256.2: name, account, the admin-only python and the exact --home; a decoy that only mentions the
    home, or two that fit, is refused."""
    py = r"C:\Program Files\Python313\python.exe"
    home = r"C:\ProgramData\strugglebus\host\sbworker"
    def task(name, user, exe, args):
        return (f"[pscustomobject]@{{ TaskName = '{name}'; Principal = [pscustomobject]@{{ UserId = '{user}' }}; "
                f"Actions = @([pscustomobject]@{{ Execute = '{exe}'; Arguments = '{args}' }}) }}")
    real_args = f'-I "{home}\\app\\wh.py" --home "{home}" supervise'
    real = task("StrugglebusWorkerHost", "PC\\sbworker", py, real_args)
    cases = {
        "real": [real],
        "decoy-name": [task("Mine", "PC\\sbworker", py, real_args)],
        "decoy-user": [task("StrugglebusWorkerHost", "PC\\someone", py, real_args)],
        "decoy-exe": [task("StrugglebusWorkerHost", "PC\\sbworker", r"C:\Users\x\python.exe", real_args)],
        "two": [real, task("StrugglebusWorkerHost-sbworker", "sbworker", py, real_args)],
        "named-for-account": [task("StrugglebusWorkerHost-sbworker", "sbworker", f'"{py}"', real_args)],
    }
    out = {}
    for case, tasks in cases.items():
        body = (f"function Get-ScheduledTask {{ @({', '.join(tasks)}) }}; $t = Get-HostTask '{home}'; "
                "ConvertTo-Json -Compress @($(if ($t) { $t.TaskName } else { 'none' }))")
        out[case] = run(body, shell)[0]
    assert out == {"real": "StrugglebusWorkerHost", "decoy-name": "none", "decoy-user": "none", "decoy-exe": "none",
                   "two": "none", "named-for-account": "StrugglebusWorkerHost-sbworker"}


@pytest.mark.parametrize("shell", SHELLS)
def test_a_failed_restore_is_its_own_outcome_and_the_host_is_started_anyway(shell, tmp_path):
    home = _home(tmp_path)
    here = tmp_path / "engine-update"
    here.mkdir()
    body = (_apply_body(here, home, healthy="$false").replace("$r = Invoke-HostApply",
            "function Restore-App($h) { throw 'locked' }; $r = Invoke-HostApply")
            + "ConvertTo-Json -Compress @($r.outcome, $r.reason, $script:calls)")
    assert run(body, shell) == ["restore-failed", "restore-error", ["stop", "start", "stop", "start"]]
    rec = run("$x = Get-ApplyRecord $null 'h' @{ serial = 30; commit = 'c' } @{ outcome = 'restore-failed'; reason = 'restore-error' }; "
              "ConvertTo-Json -Compress @($x.failures)", shell)
    assert rec == [1]


def test_every_stop_is_followed_by_a_start_whatever_happens():
    fn = _function(TEXT, "Invoke-HostApply")
    parts = fn.split("Stop-ScheduledTask -InputObject $task")[1:]
    assert len(parts) == 2
    for part in parts:
        after = part[part.index("} finally {"):]
        assert after.split("\n", 2)[1].strip() == "Start-ScheduledTask -InputObject $task"
    for name in ("Switch-App", "Restore-App", "New-AppNext"):
        assert "Remove-Item" not in _function(TEXT, name) and "Remove-TreeNoFollow" in _function(TEXT, name), name


# --- B-119: the weekly window's safety core (Chris, #humans 40410; u64-security 40403, 40413, 40422) ------------------
# The DevBox, 11 Dec: winget couldn't replace a copilot.exe that agent sessions were running, removed its link, and
# this script called the missing link "not installed", so nothing put it back and the host lost Copilot.

WHOAMI = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "whoami.exe")


def _link_points_at(link: Path, target: Path) -> bool:
    """os.readlink on Windows can return the target with the \\\\?\\ prefix (CI, 11 Dec): compare the plain paths."""
    def plain(p) -> str:
        return os.path.normcase(os.path.normpath(str(p).removeprefix("\\\\?\\")))
    return plain(os.readlink(link)) == plain(target)


def _can_symlink(where: Path) -> bool:
    """A file symlink needs an administrator (or Developer Mode): CI has one, a standard account doesn't."""
    probe = where / "symlink-probe"
    try:
        os.symlink(WHOAMI, probe)
    except OSError:
        return False
    probe.unlink()
    return True


@pytest.mark.parametrize("shell", SHELLS)
def test_a_holder_is_found_by_the_link_path_as_well_as_the_package_folder(shell):
    """u64-security 40403.1: Windows reported ds-fable's and prox-manager's copilot.exe by its LINK path, so a check of
    the package folder alone would have found nobody and gone ahead."""
    pkg = "C:\\Program Files\\WinGet\\Packages\\GitHub.Copilot_x"
    link = "C:\\Program Files\\WinGet\\Links\\copilot.exe"
    procs = ("@(@{ path = 'c:\\program files\\winget\\links\\COPILOT.EXE'; pid = 1 }, "
             f"@{{ path = '{pkg}\\copilot.exe'; pid = 2 }}, "
             f"@{{ path = '{pkg}\\node\\node.exe'; pid = 3 }}, "
             f"@{{ path = '{pkg}-other\\copilot.exe'; pid = 4 }}, "
             "@{ path = 'C:\\Program Files\\WinGet\\Links\\claude.exe'; pid = 5 }, @{ path = $null; pid = 6 })")
    got = run(f"$h = Select-EngineHolders {procs} '{pkg}' @('{link}'); "
              "ConvertTo-Json -InputObject @($h | ForEach-Object { $_.pid })", shell)
    assert got == [1, 2, 3]


@pytest.mark.parametrize("shell", SHELLS)
def test_holders_are_named_without_command_lines_and_sanitized(shell):
    """u64-security 40403.2: names reach a log line and the bus, so only image, pid, session and account, sanitized;
    never a command line, which can carry a prompt or a token."""
    got = run("ConvertTo-Json @((Format-Holders @()), "
              "(Format-Holders @(@{ path = 'C:\\x\\copilot.exe'; pid = 42; session = 1; account = 'U64-5213\\devhost01' })), "
              "(Format-Holders @(@{ path = 'C:\\x\\a b;rm.exe'; pid = 7; session = 2; account = 'evil`nname' })), "
              "(Format-Holders @(1..10 | ForEach-Object { @{ path = 'C:\\x\\c.exe'; pid = $_; session = 1; account = 'a' } })))",
              shell)
    assert got[0] == "-"
    assert got[1] == "copilot.exe/42/1/U64-5213\\devhost01"
    assert got[2] == "a_b_rm.exe/7/2/evil_nname"
    assert got[3].count("c.exe/") == 8 and got[3].endswith(",+2")
    for name in ("Get-EngineHolders", "Select-EngineHolders", "Format-Holders", "Get-MaintEngineEntry"):
        assert "CommandLine" not in _function(TEXT, name), name


@pytest.mark.parametrize("shell", SHELLS)
def test_a_program_open_elsewhere_counts_as_held(shell, tmp_path):
    """The exclusive-write test (u64-security 40403.1): it catches a holder the process list can't show."""
    f = tmp_path / "tool.exe"
    f.write_bytes(b"MZ")
    got = run(f"$free = Test-FileLocked '{f}'; $h = [IO.File]::Open('{f}', 'Open', 'Read', 'Read'); "
              f"$held = Test-FileLocked '{f}'; $h.Dispose(); "
              f"ConvertTo-Json @($free, $held, (Test-FileLocked '{tmp_path / 'missing.exe'}'))", shell)
    assert got == [False, True, False]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_missing_link_is_a_problem_not_a_missing_tool(shell, tmp_path):
    got = run(f"$WingetLinks = '{tmp_path}'; ConvertTo-Json @(Get-EngineProblem @{{ exe = 'gone.exe'; org = 'GitHub, Inc.' }})",
              shell)
    assert got == ["link-missing"]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_package_left_without_its_link_is_checked_before_it_is_linked_again(shell, tmp_path):
    """The DevBox's state after 11 Dec 04:31: the package folder there, its link gone. Linked again only once the
    program in it is checked as the pinned publisher's; no package folder at all is simply not installed."""
    pkgs, links = tmp_path / "Packages", tmp_path / "Links"
    pkg = pkgs / "Test.Tool_Microsoft.Winget.Source_8wekyb3d8bbwe"
    pkg.mkdir(parents=True)
    links.mkdir()
    shutil.copy2(WHOAMI, pkg / "tool.exe")
    base = (f"$WingetPackages = '{pkgs}'; $WingetLinks = '{links}'; "
            "function Reset-PackageAcl($engine, [string]$dir) { $null }; ")
    got = run(base + "ConvertTo-Json -Depth 3 @("
              "(Repair-MissingLink @{ id = 'Other.Tool'; exe = 'tool.exe'; org = 'Microsoft Corporation' }), "
              "(Repair-MissingLink @{ id = 'Test.Tool'; exe = 'tool.exe'; org = 'GitHub, Inc.' }).reason)", shell)
    assert got == [None, "link-missing-publisher-mismatch"]
    assert not (links / "tool.exe").exists()  # never linked: not the pinned publisher's
    fixed = run(base + "ConvertTo-Json @((Repair-MissingLink @{ id = 'Test.Tool'; exe = 'tool.exe'; "
                       "org = 'Microsoft Corporation' }).reason)", shell)
    if _can_symlink(tmp_path):
        assert fixed == ["link-restored"]
        assert _link_points_at(links / "tool.exe", pkg / "tool.exe")
    else:
        assert fixed == ["link-restore-failed"]  # no right to make a link here: reported, nothing else touched


def _race_driver(pkg: Path, here: Path, pkgs: Path, links: Path, restore: str) -> str:
    """Update-OneEngine with nobody holding the engine at the check, then winget failing on a lock that appeared in
    between (a session started by hand) and taking the link with it, as on the DevBox."""
    return (f"$WingetPackages = '{pkgs}'; $WingetLinks = '{links}'; $Here = '{here}'; $Marker = '{here / 'updating.json'}'; "
            "function Get-EngineHolders($engine, [string]$dir) { @{ held = $false; holders = @() } }; "
            "function Invoke-Winget($w, $a, $t = 0) { if ($a[0] -eq 'show') { return @{ out = 'Version: 99.0.0'; code = 0; timedOut = $false } }; "
            f"Remove-Item -LiteralPath '{links / 'tool.exe'}' -Force; "
            "return @{ out = 'remove: Access is denied'; code = 1; timedOut = $false } }; "
            "function Get-InstalledVersion([string]$id) { '1.0.0' }; function Reset-PackageAcl($engine, [string]$dir) { $null }; "
            "function Get-ToolVersion($engine) { if (Get-LinkTarget (Join-Path $WingetLinks $engine.exe)) { '1.0.0' } }; "
            + restore +
            "$e = @{ tool = 'ghcp'; id = 'Test.Tool'; exe = 'tool.exe'; org = 'Microsoft Corporation' }; "
            "$r = Update-OneEngine $e 'winget.exe'; "
            "ConvertTo-Json @($r.outcome, $r.reason, $r.safe, $r.link_before, $r.link_after)")


@pytest.mark.parametrize("shell", SHELLS)
def test_winget_failing_on_a_lock_after_the_check_takes_the_restore_path(shell, tmp_path):
    """u64-security 40422: the in-use check and winget aren't atomic. A lock that appears in between makes winget fail,
    and the missing link it leaves goes through the same restore of the folder and the link, with the link's target
    from BEFORE the run. (Here the "link" is the package's own file, so no symlink right is needed.)"""
    pkgs, here = tmp_path / "Packages", tmp_path / "engine-update"
    pkg = pkgs / "Test.Tool_x"
    pkg.mkdir(parents=True)
    here.mkdir()
    shutil.copy2(WHOAMI, pkg / "tool.exe")
    restore = ("function Restore-Engine($engine, [string]$dir, [string]$linkTarget) { "
               f"Copy-Item -LiteralPath '{WHOAMI}' -Destination $linkTarget; $null }}; ")
    got = run(_race_driver(pkg, here, pkgs, pkg, restore), shell)
    target = str(pkg / "tool.exe")
    assert got == ["failed", "link-missing", True, target, target]
    assert (pkg / "tool.exe").exists()


@pytest.mark.parametrize("shell", SHELLS)
def test_a_real_restore_puts_back_the_folder_and_the_link(shell, tmp_path):
    """The same failure end to end, with real links: the backup copied back, the link made again to its old target,
    then checked. Needs the right to make a symlink and an admin-owned backup: an administrator (CI)."""
    if not _can_symlink(tmp_path):
        pytest.skip("no symlink right here (a standard account): runs in CI")
    pkgs, links, here = tmp_path / "Packages", tmp_path / "Links", tmp_path / "engine-update"
    pkg = pkgs / "Test.Tool_x"
    pkg.mkdir(parents=True)
    links.mkdir()
    here.mkdir()
    shutil.copy2(WHOAMI, pkg / "tool.exe")
    os.symlink(pkg / "tool.exe", links / "tool.exe")
    got = run(_race_driver(pkg, here, pkgs, links, ""), shell)
    if got[1] == "backup-not-admin-owned":
        pytest.skip("files here aren't owned by Administrators")
    target = str(pkg / "tool.exe")
    assert got == ["failed", "link-missing", True, target, target]
    assert _link_points_at(links / "tool.exe", pkg / "tool.exe")


@pytest.mark.parametrize("shell", SHELLS)
def test_sessions_are_asked_to_exit_by_systems_own_file_which_is_always_withdrawn(shell, tmp_path):
    """40414: exit-request.json in the admin-only folder names the engines and the deadline; it is removed when the
    engines are free, or at the deadline, whatever happens. Nothing is stopped or signalled."""
    here = tmp_path / "engine-update"
    here.mkdir()
    body = (f"$Here = '{here}'; $ExitRequest = '{here / 'exit-request.json'}'; $WingetLinks = '{tmp_path}'; "
            "$script:n = 0; $script:seen = $null; "
            "function Wait-Beating($s, $p) { }; "
            "function Get-EngineHolders($engine, [string]$dir) { $script:n++; "
            "if ($script:n -eq 2) { $script:seen = [IO.File]::ReadAllText($ExitRequest) }; @{ held = ($script:n -lt 3); holders = @() } }; "
            "Wait-EnginesFree @(@{ tool = 'ghcp'; exe = 'copilot.exe' }) 60; "
            "ConvertTo-Json @($script:seen, (Test-Path -LiteralPath $ExitRequest), $script:n)")
    got = run(body, shell)
    seen = json.loads(got[0])
    assert seen["v"] == 1 and seen["engines"] == ["ghcp"] and seen["deadline_at"] > time.time()
    assert got[1] is False and got[2] == 3  # withdrawn once free
    assert "$ExitRequest = Join-Path $Here 'exit-request.json'" in TEXT  # the admin-only folder
    for word in ("Stop-Process", "Kill(", ".Kill"):
        assert word not in TEXT, word  # nothing is ever stopped: only winget's own child, by taskkill, on its timeout
    assert TEXT.count("taskkill.exe") == 1 and "taskkill.exe" in _function(TEXT, "Invoke-Winget")


@pytest.mark.parametrize("shell", SHELLS)
def test_only_an_admin_owned_backup_without_links_is_restored(shell, tmp_path):
    """u64-security 40403.4: a restore copies back only files owned by Administrators, SYSTEM or TrustedInstaller, and
    never through a junction. (Who owns a new file depends on who runs the test, so the expectation is read here.)"""
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "tool.exe").write_bytes(b"MZ")
    linked = tmp_path / "linked"
    linked.mkdir()
    if not _junction(linked / "j", plain):
        pytest.skip("can't make a junction here")
    got = run(f"$i = Get-Item -LiteralPath '{plain / 'tool.exe'}'; "
              "$a = if ($PSVersionTable.PSVersion.Major -ge 6) { [IO.FileSystemAclExtensions]::GetAccessControl($i, 'Owner') } "
              "else { $i.GetAccessControl('Owner') }; "
              "$mine = $TrustedSids -contains $a.GetOwner([Security.Principal.SecurityIdentifier]).Value; "
              f"ConvertTo-Json @($mine, (Test-BackupOwned '{plain}'), (Test-BackupOwned '{linked}'))", shell)
    assert got[1] == got[0]   # restored only when admin-owned
    assert got[2] is False    # a junction inside: never


def test_a_held_engine_is_skipped_before_anything_is_touched():
    upgrade = _function(TEXT, "Update-OneEngine")
    assert (upgrade.index("Get-EngineHolders $engine $dir") < upgrade.index("Invoke-Robocopy $dir $backup")
            < upgrade.index("Invoke-Winget $winget $upArgs"))
    held = upgrade[upgrade.index("if ($holding.held)"):upgrade.index("Invoke-Robocopy $dir $backup")]
    assert "'in-use'" in held and "return $r" in held and "$r.safe = $false" not in held
    restore = _function(TEXT, "Restore-Engine")
    assert (restore.index("Test-BackupOwned $backup") < restore.index("Invoke-Robocopy $backup $dir")
            < restore.index("Restore-EngineLink $engine $linkTarget") < restore.index("Get-EngineProblem $engine"))
    assert "Restore-Engine $engine $dir $linkBefore" in upgrade  # the link's target from before the run
    # the verified file itself, by path and hash, is what reopens the hosts (u64-security 40403.5)
    after = upgrade[upgrade.index("$verifiedHash = Get-FileSha256 $verified"):]
    assert after.index("Reset-PackageAcl $engine $dir") < after.index("(Get-FileSha256 $verified) -ne $verifiedHash") < after.index("$r.safe = $true")


def test_the_window_logs_start_each_engine_and_finish():
    """u64-security 40403.6 / 40413: start, a line per engine, finish, under the task's own source."""
    assert "$MaintStartedId, $MaintEngineId, $MaintFinishedId = 4616, 4617, 4618" in TEXT
    main = TEXT[TEXT.index("if ($MyInvocation.InvocationName -eq '.') { return }"):]
    update = main[main.index("if ($runEngines) {"):]
    assert (update.index("Get-MaintStartedLine") < update.index("Wait-EnginesFree")
            < update.index("Update-OneEngine $e $winget") < update.index("Get-MaintEngineEntry $r")
            < update.index("MAINTENANCE-FINISHED"))
    entry = _function(TEXT, "Get-MaintEngineEntry")
    for field in ("sha256=", "signer=", "link_before=", "link_after=", "holders=", "before=", "after="):
        assert field in entry, field


# --- The first Sunday window (the DevBox, 13 Dec 04:00): both engines `error` in 5 s, nothing touched. Two functions
# returned `return , @(...)` to callers that wrapped or piped them again, so an array arrived as ONE item. The tests
# above mocked exactly those functions; these run them for real.

def _two_engines(tmp_path: Path) -> tuple[Path, str]:
    """A package folder holding stand-ins for both engines, with the "links" folder pointed at it (no symlink right
    needed: Get-LinkTarget falls back to the file itself, which is inside the package root)."""
    pkgs = tmp_path / "Packages"
    pkg = pkgs / "Test.Engines_x"
    pkg.mkdir(parents=True)
    for exe in ("copilot.exe", "claude.exe"):
        shutil.copy2(WHOAMI, pkg / exe)
    head = (f"$WingetPackages = '{pkgs}'; $WingetLinks = '{pkg}'; $Here = '{tmp_path}'; "
            f"$ExitRequest = '{tmp_path / 'exit-request.json'}'; $Marker = '{tmp_path / 'updating.json'}'; ")
    return pkg, head


@pytest.mark.parametrize("shell", SHELLS)
def test_the_engines_with_an_update_arrive_as_engines_not_as_one_array(shell, tmp_path):
    """The caller does Wait-EnginesFree @(Get-EnginesWithUpdate ...): each engine must arrive on its own."""
    _, head = _two_engines(tmp_path)
    got = run(head + "function Get-ToolVersion($engine) { '1.0.0' }; "
              "function Invoke-Winget($w, $a, $t = 0) { @{ out = 'Version: 9.9.9'; code = 0; timedOut = $false } }; "
              "$w = @(Get-EnginesWithUpdate 'winget.exe'); "
              "ConvertTo-Json @($w.Count, @($w | ForEach-Object { $_.tool }))", shell)
    assert got == [2, ["ghcp", "claude"]]
    none = run(head + "function Get-ToolVersion($engine) { '9.9.9' }; "
               "function Invoke-Winget($w, $a, $t = 0) { @{ out = 'Version: 9.9.9'; code = 0; timedOut = $false } }; "
               "ConvertTo-Json @(@(Get-EnginesWithUpdate 'winget.exe').Count)", shell)
    assert none == [0]   # nothing newer: nothing at all, not one empty array


@pytest.mark.parametrize("shell", SHELLS)
def test_an_engine_nobody_runs_is_free_and_one_running_is_held_by_that_process(shell, tmp_path):
    """The real Get-EngineHolders: the process list (Win32_Process) and the exclusive-write open. Nobody running it is
    free with no holders (13 Dec: an empty result became one phantom holder, held=True); a process started from the
    package folder is a holder, named by its own pid."""
    pkg, head = _two_engines(tmp_path)
    ping = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "PING.EXE")
    shutil.copy2(ping, pkg / "copilot.exe")   # a program that stays running when asked to
    engine = "@{ tool = 'ghcp'; id = 'Test.Engines'; exe = 'copilot.exe'; org = 'x' }"
    free = run(head + f"$h = Get-EngineHolders {engine} '{pkg}'; ConvertTo-Json @($h.held, @($h.holders).Count)", shell)
    assert free == [False, 0]
    proc = subprocess.Popen([str(pkg / "copilot.exe"), "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        time.sleep(1)
        held = run(head + f"$h = Get-EngineHolders {engine} '{pkg}'; "
                   "ConvertTo-Json -Depth 3 @($h.held, @($h.holders).Count, @($h.holders | ForEach-Object { [int]$_.pid }))",
                   shell)
    finally:
        proc.kill()
        proc.wait()
    assert held[0] is True and held[1] == 1 and held[2] == [proc.pid]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_window_asks_nobody_to_exit_when_nobody_holds_an_engine(shell, tmp_path):
    """Wait-EnginesFree with the real Get-EnginesWithUpdate and Get-EngineHolders: two engines with an update, nobody
    running them. It returns at once, writes no exit request, and doesn't throw (13 Dec: it threw on the wrapped array)."""
    _, head = _two_engines(tmp_path)
    got = run(head + "function Get-ToolVersion($engine) { '1.0.0' }; "
              "function Invoke-Winget($w, $a, $t = 0) { @{ out = 'Version: 9.9.9'; code = 0; timedOut = $false } }; "
              "function Write-ExitRequest($tools, [long]$deadline) { throw 'asked-to-exit' }; "
              "$t0 = Get-Date; Wait-EnginesFree @(Get-EnginesWithUpdate 'winget.exe') 60; "
              "ConvertTo-Json @([int]((Get-Date) - $t0).TotalSeconds, (Test-Path -LiteralPath $ExitRequest))", shell)
    assert got[0] < 30 and got[1] is False


@pytest.mark.parametrize("shell", SHELLS)
def test_two_engines_due_and_both_held_are_both_skipped_in_use(shell, tmp_path):
    """bus-dev 41524: both engines due at once (the DevBox's shape on 13 Dec), through Wait-EnginesFree and the
    per-engine loop, with a real process running each. Each is asked to exit, then skipped `in-use` with its own
    holder named; nothing is touched, nothing is stopped, the request is withdrawn."""
    pkg, head = _two_engines(tmp_path)
    ping = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "PING.EXE")
    for exe in ("copilot.exe", "claude.exe"):
        shutil.copy2(ping, pkg / exe)
    procs = [subprocess.Popen([str(pkg / exe), "-n", "120", "127.0.0.1"], stdout=subprocess.DEVNULL)
             for exe in ("copilot.exe", "claude.exe")]
    try:
        time.sleep(1)
        got = run(head + "function Get-ToolVersion($engine) { '1.0.0' }; "
                  "function Invoke-Winget($w, $a, $t = 0) { if ($a[0] -ne 'show') { throw 'winget-must-not-install' }; "
                  "@{ out = 'Version: 9.9.9'; code = 0; timedOut = $false } }; "
                  "$script:asked = $null; function Wait-Beating($s, $p) { if (-not $script:asked) { "
                  "$script:asked = [IO.File]::ReadAllText($ExitRequest) }; Start-Sleep -Milliseconds 300 }; "
                  "Wait-EnginesFree @(Get-EnginesWithUpdate 'winget.exe') 2; "
                  "$r = @(foreach ($e in $Engines) { Update-OneEngine $e 'winget.exe' }); "
                  "ConvertTo-Json -Depth 4 @($script:asked, (Test-Path -LiteralPath $ExitRequest), "
                  "@($r | ForEach-Object { $_.tool + ':' + $_.outcome + ':' + $_.reason + ':' + $_.safe + ':' + $_.holders }))",
                  shell)
    finally:
        for p in procs:
            p.kill()
            p.wait()
    asked = json.loads(got[0])
    assert sorted(asked["engines"]) == ["claude", "ghcp"]
    assert got[1] is False   # withdrawn
    for line, proc in zip(got[2], procs):
        tool, outcome, reason, safe, holders = line.split(":", 4)
        assert (outcome, reason, safe) == ("failed", "in-use", "True"), line
        assert f"/{proc.pid}/" in holders, line   # its own process, by pid
    assert [ln.split(":")[0] for ln in got[2]] == ["ghcp", "claude"]
    assert not (tmp_path / "backup").exists()   # nothing was even backed up


@pytest.mark.parametrize("shell", SHELLS)
def test_the_optional_settings_and_record_are_read_without_an_error(shell, tmp_path):
    """u64-security 41523: settings.json and tools-installed.json are optional; their absence isn't an error in the
    PowerShell log the SIEM reads."""
    got = run(f"$ToolsSettingsFile = '{tmp_path / 'none.json'}'; $ToolsStateFile = '{tmp_path / 'none2.json'}'; "
              "$Error.Clear(); $a = Read-ToolsSettings; $b = Read-ToolsState; "
              "ConvertTo-Json @($a.dry_run, $b.serial, $Error.Count)", shell)
    assert got == [True, 0, 0]


def test_no_function_the_window_pipes_or_wraps_returns_a_wrapped_array():
    for name in ("Select-EngineHolders", "Get-EnginesWithUpdate"):
        code = "\n".join(ln for ln in _function(TEXT, name).splitlines() if not ln.strip().startswith("#"))
        assert "return ," not in code, name
    assert "Wait-EnginesFree @(Get-EnginesWithUpdate $winget)" in TEXT
