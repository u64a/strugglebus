"""B-127: one workers folder per host account (u64-security 35690/35695, sbworkerhost-project 35694).

Before it, every dedicated host's clones sat in the shared C:\\sb-workers, which granted each account full control,
inherited by everything: with two dedicated hosts on a PC, each could change the other's clones. Now the root is
Administrators and SYSTEM only and each host has <root>\\<account>; -EngineUpdater -PerAccountWorkers moves a host
from before; the isolation check reports either problem as an exec hit."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from test_bootstrap_verify import ROOT, SCRIPT, SHELLS, clean_env, run

pytestmark = pytest.mark.skipif(not SHELLS, reason="no PowerShell")
INSTALL = ROOT / "install.ps1"
ISOLATION = ROOT / "setup" / "Get-WorkerIsolationHits.ps1"
ME = "[Security.Principal.WindowsIdentity]::GetCurrent().User.Value"


def _junction(link, target):
    r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    if r.returncode:
        pytest.skip("can't make a junction here")


# --- install.ps1 ------------------------------------------------------------------------------------------------------

def test_a_new_host_gets_its_own_folder_and_the_root_is_administrators_only():
    text = INSTALL.read_text(encoding="utf-8").replace("\r\n", "\n")
    block = text[text.index("    # The workers' clones too, one folder per host account (B-127"):]
    block = block[:block.index("\n}\n")]
    order = ["GetAccessRules($true, $false,", "if ($others.Count) { throw",
             "& icacls $WorkersRoot /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' /Q",
             "$WorkersRoot = Join-Path $WorkersRoot $Account", "if (Test-Path -LiteralPath $WorkersRoot) { throw",
             "New-Item -ItemType Directory -Path $WorkersRoot", "& icacls $WorkersRoot /setowner '*S-1-5-32-544' /Q",
             "\"$($env:COMPUTERNAME)\\$($Account):(OI)(CI)F\""]
    at = 0
    for o in order:                                   # each after the one before it
        at = block.index(o, at) + 1
    root_grant = block[block.index("$others"):block.index("$WorkersRoot = Join-Path")]
    assert "$Account" not in root_grant            # the root grants the account nothing
    after = text[text.index(block) + len(block):]
    assert "'@WORKERS_ROOT@' = $WorkersRoot" in after   # the config gets <root>\<account>


# --- the bootstrap: what new hosts record --------------------------------------------------------------------------

def test_the_bootstrap_records_the_hosts_own_folder():
    text = SCRIPT.read_text(encoding="ascii")
    assert "workers_root = (Join-Path $BootstrapWorkersRoot $name)" in text
    assert "Invoke-IsolationCheck $verified.stage $account.Name $hostHome (Join-Path $BootstrapWorkersRoot $account.Name)" in text
    assert "if ($PerAccountWorkers -and -not $EngineUpdater) { throw" in text


def test_the_isolation_check_beside_the_updater_is_the_signed_releases():
    mode = SCRIPT.read_text(encoding="ascii")
    mode = mode[mode.index("function Invoke-EngineUpdaterMode"):]
    assert "[byte[]]$verified.installer['setup/Get-WorkerIsolationHits.ps1']" in mode
    assert mode.index("Install-EngineUpdateTask $verified.stage") < mode.index("Get-WorkerIsolationHits.ps1') $isolation")


# --- the move ------------------------------------------------------------------------------------------------------

def _host(tmp_path, record_root=None, config_root=None, extra_record=None):
    """A fake PC: $SbRoot with one dedicated host 'sbw', its record (this test's own SID, as the tests own every file),
    its config.toml, and a legacy workers root holding its entries."""
    sb, root = tmp_path / "sb", tmp_path / "workers"
    home = sb / "host" / "sbw"
    home.mkdir(parents=True)
    root.mkdir()
    for name in ("core14", "core15", "tmp", "bin"):
        (root / name).mkdir()
        (root / name / "f.txt").write_text("x", encoding="ascii")
    (root / "core14.log").write_text("log", encoding="ascii")
    (home / "config.toml").write_text(f"bus_url = 'x'\nworkers_root = '{config_root or root}'\nother = 1\n", encoding="utf-8")
    return sb, root, home


def _owner(path):
    """Who owns what this test makes: the test's user, or Administrators when the test runs elevated (CI's runner):
    an elevated administrator's new files are owned by the Administrators group, not by the user. The fake host account
    is whoever that is, since the move matches entries by owner."""
    return f"(Get-DaclSecurity '{path}').GetOwner([Security.Principal.SecurityIdentifier]).Value"


def _record(shell, sb, root, **extra):
    sid = run(f"ConvertTo-Json -Compress @({_owner(sb)})", shell)[0]
    rec = {"account": "sbw", "sid": sid, "created_by_bootstrap": True, **extra}
    if root is not None:
        rec["workers_root"] = str(root)
    (sb / "host-account-sbw.json").write_text(json.dumps(rec), encoding="utf-8")
    return sid


def _fake_pc(sb):
    return (f"$SbRoot = '{sb}'; function Say($m) {{ $global:said += @($m) }}; $global:said = @(); "
            f"function Get-AccountSid($a) {{ {_owner(sb)} }}; ")


@pytest.mark.parametrize("shell", SHELLS)
def test_the_plan_moves_only_this_hosts_entries_and_never_a_link(shell, tmp_path):
    sb, root, home = _host(tmp_path)
    _record(shell, sb, root)
    _junction(root / "jlink", tmp_path)
    got = run(_fake_pc(sb) + f"$p = Get-WorkersMovePlan '{home}'; "
              "ConvertTo-Json -Compress @($p.problem, $p.skip, $p.target, @($p.moves | Sort-Object), @($p.refused))", shell)
    problem, skip, target, moves, refused = got
    assert (problem, skip, target) == ("", "", str(root / "sbw"))
    assert moves == ["bin", "core14", "core14.log", "core15", "tmp"]
    assert refused == ["jlink: a link, left where it is"]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_plan_refuses_or_skips_when_it_should(shell, tmp_path):
    sb, root, home = _host(tmp_path)
    sid = _record(shell, sb, root)

    def plan():
        return run(_fake_pc(sb) + f"$p = Get-WorkersMovePlan '{home}'; ConvertTo-Json -Compress @($p.problem, $p.skip)", shell)

    (sb / "host-account-sbw.json").write_text(json.dumps({"account": "sbw", "sid": sid, "created_by_bootstrap": True,
                                                         "workers_root": str(root / "sbw")}), encoding="utf-8")
    assert plan()[1].startswith("already in its own folder")
    _record(shell, sb, root)
    (home / "config.toml").write_text("workers_root = 'D:\\\\elsewhere'\n", encoding="utf-8")
    assert "its config.toml doesn't say" in plan()[0]
    (home / "config.toml").write_text(f"workers_root = '{root}'\n", encoding="utf-8")
    (root / "sbw").mkdir()
    assert "exists already" in plan()[0]
    (root / "sbw").rmdir()
    (sb / "host-account-sbw.json").write_text(json.dumps({"account": "sbw", "sid": "S-1-5-21-9-9-9-1002",
                                                         "created_by_bootstrap": True}), encoding="utf-8")
    assert "SID isn't its record's" in plan()[0]


def _move_body(sb, home, fail_config=False):
    stub = (_fake_pc(sb) +
            "function Get-HostTask($h) { [pscustomobject]@{ TaskName = 't' } }; function Stop-ScheduledTask { $global:said += 'stopped' }; "
            "function Start-ScheduledTask { $global:said += 'started' }; function Test-AccountRunning($s) { $false }; "
            "function New-AccountWorkersFolder($t, $s) { New-Item -ItemType Directory -Path $t | Out-Null }; "
            "function Remove-SidFromWorkersRoot($r, $s) { 'grant removed (stub)' }; ")
    if fail_config:
        stub += "function Set-ConfigWorkersRoot($c, $t) { throw 'disk full' }; "
    return stub + (f"$err = try {{ $left = @(Move-HostWorkers '{home}'); '' }} catch {{ $_.Exception.Message }}; "
                   "ConvertTo-Json -Compress @($err, @($global:said))")


@pytest.mark.parametrize("shell", SHELLS)
def test_the_move_renames_everything_and_points_the_host_there(shell, tmp_path):
    sb, root, home = _host(tmp_path)
    _record(shell, sb, root)
    err, said = run(_move_body(sb, home), shell)
    assert err == "" and said[0] == "stopped" and said[-1] == "started"
    assert sorted(p.name for p in root.iterdir()) == ["sbw"]
    assert sorted(p.name for p in (root / "sbw").iterdir()) == ["bin", "core14", "core14.log", "core15", "tmp"]
    assert (root / "sbw" / "core14" / "f.txt").read_text() == "x"
    cfg = (home / "config.toml").read_text(encoding="utf-8")
    assert f"workers_root = '{root / 'sbw'}'" in cfg and "bus_url = 'x'" in cfg and "other = 1" in cfg
    assert json.loads((sb / "host-account-sbw.json").read_text(encoding="utf-8"))["workers_root"] == str(root / "sbw")


@pytest.mark.parametrize("shell", SHELLS)
def test_a_failed_move_puts_everything_back(shell, tmp_path):
    sb, root, home = _host(tmp_path)
    _record(shell, sb, root)
    before = (home / "config.toml").read_text(encoding="utf-8")
    err, said = run(_move_body(sb, home, fail_config=True), shell)
    assert err == "disk full" and said[-1] == "started"
    assert sorted(p.name for p in root.iterdir()) == ["bin", "core14", "core14.log", "core15", "tmp"]
    assert (home / "config.toml").read_text(encoding="utf-8") == before
    assert json.loads((sb / "host-account-sbw.json").read_text(encoding="utf-8"))["workers_root"] == str(root)


@pytest.mark.parametrize("shell", SHELLS)
def test_a_rename_never_copies(shell, tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    got = run(f"$x = try {{ Move-NoCopy '{tmp_path / 'a'}' 'D:\\\\elsewhere\\\\a'; 'moved' }} catch {{ $_.Exception.Message }}; "
              f"$y = try {{ Move-NoCopy '{tmp_path / 'a'}' '{tmp_path / 'b'}'; 'moved' }} catch {{ $_.Exception.Message }}; "
              "ConvertTo-Json -Compress @($x, $y)", shell)
    assert got[0].endswith("are on different volumes: refused")
    assert got[1].startswith("could not move") and (tmp_path / "a").is_dir()   # the destination exists: no overwrite


@pytest.mark.parametrize("shell", SHELLS)
def test_what_a_host_account_still_owns_at_the_root_is_reported(shell, tmp_path):
    sb, root, home = _host(tmp_path)
    _record(shell, sb, root)
    (root / "sbw").mkdir()
    _junction(root / "jlink", tmp_path)
    got = run(_fake_pc(sb) + f"ConvertTo-Json -Compress @(Get-WorkersRootLeftovers '{root}')", shell)
    assert "jlink: a link" in got and "core14: owned by host account sbw" in got
    assert not any(g.startswith("sbw:") for g in got)    # its own per-account folder is as it should be


# --- -Offboard with a host's own folder ------------------------------------------------------------------------------

@pytest.mark.parametrize("shell", SHELLS)
def test_offboarding_removes_the_hosts_own_folder_whole(shell, tmp_path):
    own = tmp_path / "workers" / "sbw"
    (own / "core14" / ".git").mkdir(parents=True)
    (own / "tmp").mkdir()
    (tmp_path / "workers" / "other").mkdir()
    got = run(f"$n = Remove-OffboardWorkers '{own}' 'S-1-5-21-9-9-9-1002' 'sbw'; ConvertTo-Json -Compress @($n)", shell)
    assert got == [f"removed its workers folder {own}"]
    assert not own.exists() and (tmp_path / "workers" / "other").is_dir()


# --- the isolation check (u64-security's file; its two new exec hits) -------------------------------------------------

def _guest(shell):
    name = run("ConvertTo-Json -Compress @((Get-LocalUser | Where-Object { $_.SID.Value -like '*-501' }).Name)", shell)
    if not name or not name[0]:
        pytest.skip("no built-in guest account here")
    return name[0]


@pytest.mark.parametrize("shell", SHELLS[:1])
def test_the_isolation_check_flags_the_shared_root_and_another_hosts_folder(shell, tmp_path):
    guest = _guest(shell)
    root = tmp_path / "root"
    (root / "other-host").mkdir(parents=True)
    (root / guest).mkdir()
    gsid = "(Get-LocalUser -Name '" + guest + "').SID.Value"

    def hits(root_sddl, other_sddl):
        body = (f"$me = {ME}; $g = {gsid}; . '{ISOLATION}'; $ErrorActionPreference = 'Continue'; "
                f"Set-DaclSddl '{root}' (\"{root_sddl}\" -replace 'ME', $me -replace 'GUEST', $g); "
                f"Set-DaclSddl '{root / 'other-host'}' (\"{other_sddl}\" -replace 'ME', $me -replace 'GUEST', $g); "
                f"$h = @(Get-WorkerIsolationHits -Account '{guest}' -WorkersRoot '{root}' 3>$null | "
                "Where-Object { $_.Kind -in 'workers-root', 'other-host-workers' }); "
                "ConvertTo-Json -Compress @(@($h | ForEach-Object { $_.Kind + ' ' + (Split-Path -Leaf $_.Path) }))")
        r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                            f"$ErrorActionPreference = 'Stop'\n. '{SCRIPT}'\n{body}"], capture_output=True, text=True,
                           timeout=600, stdin=subprocess.DEVNULL, env=clean_env(shell))
        assert r.returncode == 0, r.stderr + r.stdout
        return json.loads(r.stdout)

    clean = "D:P(A;OICI;FA;;;ME)(A;OICI;FA;;;SY)"
    assert hits(clean, clean) == []
    assert hits("D:P(A;OICI;FA;;;ME)(A;;0x100024;;;GUEST)", clean) == ["workers-root root"]       # create-folder on the root
    assert hits(clean, "D:P(A;OICI;FA;;;ME)(A;OICI;0x1301bf;;;GUEST)") == ["other-host-workers other-host"]
    assert hits(clean, "D:P(A;OICI;FA;;;ME)(A;OICI;0x1200a9;;;GUEST)") == []                     # read only: fine
