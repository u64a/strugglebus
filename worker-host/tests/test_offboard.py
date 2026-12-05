"""B-30 part 1: bootstrap.ps1 -Offboard <account> -PlanOnly (docs/host-offboarding.md). Read-only: the plan, and the
worker folders' git state read as FILES, never by running git as an administrator in a worker's repository
(u64-security 35610)."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess

import pytest

from test_bootstrap_verify import SCRIPT, SHELLS, clean_env, run

pytestmark = pytest.mark.skipif(not SHELLS, reason="no PowerShell")
A, B = "a" * 40, "b" * 40


def _repo(root, head="ref: refs/heads/main\n", heads=None, remotes=None, packed=None):
    git = root / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "refs" / "remotes").mkdir(parents=True)
    (git / "HEAD").write_text(head, encoding="ascii")
    for name, sha in (heads or {}).items():
        p = git / "refs" / "heads" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(sha + "\n", encoding="ascii")
    for name, sha in (remotes or {}).items():
        p = git / "refs" / "remotes" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(sha + "\n", encoding="ascii")
    if packed is not None:
        (git / "packed-refs").write_text(packed, encoding="ascii")
    return root


def refs(shell, folder):
    return run(f"ConvertTo-Json -Compress (Get-OffboardGitRefs '{folder}')", shell)


@pytest.mark.parametrize("shell", SHELLS)
def test_a_worker_folders_state_is_read_from_its_refs_as_files(shell, tmp_path):
    cases = {
        "in-sync": dict(heads={"main": A}, remotes={"origin/main": A}),
        "differs": dict(heads={"main": A}, remotes={"origin/main": B}),
        "no-remote-ref": dict(heads={"main": A}),
        "detached": dict(head=A + "\n"),
        "packed": dict(packed=f"# pack-refs with: peeled\n{A} refs/heads/main\n{A} refs/remotes/origin/main\n^{B}\n"),
        "no-local-tip": dict(remotes={"origin/main": A}),
    }
    got = {name: refs(shell, _repo(tmp_path / name, **kw))["finding"] for name, kw in cases.items()}
    assert got == {"in-sync": "in-sync", "differs": "differs", "no-remote-ref": "no-remote-ref", "detached": "detached",
                   "packed": "in-sync", "no-local-tip": "possibly-unsaved:no-local-tip"}
    r = refs(shell, tmp_path / "differs")
    assert (r["branch"], r["local"], r["remotes"]) == ("main", A, [f"refs/remotes/origin/main={B}"])


@pytest.mark.parametrize("shell", SHELLS)
def test_nothing_unusual_is_followed_and_no_content_is_echoed(shell, tmp_path):
    (tmp_path / "none").mkdir()
    (tmp_path / "gitfile").mkdir()
    (tmp_path / "gitfile" / ".git").write_text("gitdir: C:/Windows\n", encoding="ascii")   # a worktree pointer: not followed
    _repo(tmp_path / "evil-head", head="ref: refs/heads/../../SECRET-CONTENT\n", heads={"main": A})
    _repo(tmp_path / "big", heads={"main": A})
    (tmp_path / "big" / ".git" / "HEAD").write_bytes(b"ref: refs/heads/main\n" + b"x" * (1024 * 1024 + 1))
    _repo(tmp_path / "junk-ref", heads={"main": "not-an-id SECRET-CONTENT"})
    got = {n: refs(shell, tmp_path / n)["finding"] for n in ("none", "gitfile", "evil-head", "big", "junk-ref")}
    assert got == {"none": "possibly-unsaved:no-git", "gitfile": "possibly-unsaved:git-file",
                   "evil-head": "possibly-unsaved:head-unreadable", "big": "refused:too-big:HEAD",
                   "junk-ref": "possibly-unsaved:no-local-tip"}
    for n in ("evil-head", "junk-ref"):
        assert "SECRET" not in json.dumps(refs(shell, tmp_path / n))


@pytest.mark.parametrize("shell", SHELLS)
def test_a_link_anywhere_read_is_refused(shell, tmp_path):
    outside = tmp_path / "outside"
    _repo(outside, heads={"main": A})
    made = {}
    for name, link, target in (("git-link", ".git", outside / ".git"), ("refs-link", ".git/refs/heads/feature", outside)):
        root = tmp_path / name
        if name == "refs-link":
            _repo(root, heads={"main": A})
        else:
            root.mkdir()
        r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(root / link), str(target)], capture_output=True)
        if r.returncode:
            pytest.skip("can't make a junction here")
        made[name] = refs(shell, root)["finding"]
    assert made["git-link"] == "refused:git-is-a-link"
    assert made["refs-link"] == "refused:a-link:refs/heads"


@pytest.mark.parametrize("shell", SHELLS)
def test_a_junction_as_a_refs_folder_itself_is_refused(shell, tmp_path):
    """u64-security 35631: .git\\refs, refs\\heads or refs\\remotes as a junction would have the admin walk another folder."""
    outside = tmp_path / "outside"
    _repo(outside, heads={"main": A}, remotes={"origin/main": A})
    got = {}
    for name, sub in (("refs", ".git/refs"), ("heads", ".git/refs/heads"), ("remotes", ".git/refs/remotes")):
        root = tmp_path / name
        _repo(root, heads={"main": A})
        target = root / sub
        import shutil
        shutil.rmtree(target)
        r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(target), str(outside / ".git" / "refs")], capture_output=True)
        if r.returncode:
            pytest.skip("can't make a junction here")
        got[name] = refs(shell, root)["finding"]
    assert got == {"refs": "refused:refs-is-a-link", "heads": "refused:refs-is-a-link", "remotes": "refused:refs-is-a-link"}


@pytest.mark.parametrize("shell", SHELLS)
def test_a_huge_refs_tree_stops_at_the_cap(shell, tmp_path):
    root = _repo(tmp_path / "huge", heads={"main": A})
    heads = root / ".git" / "refs" / "heads"
    for i in range(12):
        (heads / f"b{i}").write_text(A + "\n", encoding="ascii")
    got = run(f"$OffboardEntryMax = 10; ConvertTo-Json -Compress (Get-OffboardGitRefs '{root}')", shell)
    assert got["finding"] == "refused:too-many-refs"


@pytest.mark.parametrize("ref, ok", [
    ("refs/heads/main", True), ("refs/remotes/origin/feature/x", True), ("refs/heads/../x", False),
    ("refs/heads/.hidden", False), ("refs/heads/x.lock", False), ("refs/tags/v1", False), ("refs/heads/a b", False),
    ("refs/heads/x/", False), ("refs/heads//x", False),
])
def test_ref_names_follow_gits_rules_narrowly(shell_any, ref, ok):
    assert run(f"ConvertTo-Json (Test-OffboardRefName '{ref}')", shell_any) is ok


@pytest.fixture
def shell_any():
    return SHELLS[0]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_hosts_own_report_is_read_strictly(shell, tmp_path):
    home = tmp_path / "home"
    (home / "state").mkdir(parents=True)
    (home / "state" / "offboard-unsaved.json").write_text(json.dumps({"v": 1, "truncated": False, "folders": [
        {"folder": "core14", "remote": "https://github.com/u64a/x", "branch": "main", "head": A, "unpushed": [A, "bad"],
         "uncommitted": 3},
        {"folder": "../escape", "remote": "x", "unpushed": []},
        {"folder": "core15", "remote": "file:///C:/Windows", "branch": "a b", "head": "zz", "uncommitted": "7"},
    ]}), encoding="utf-8")
    got = run(f"ConvertTo-Json -Compress -Depth 4 -InputObject (Read-HostReportedWork '{home}')", shell)
    assert [g["folder"] for g in got] == ["core14", "core15"]
    assert got[0]["unpushed"] == [A] and got[0]["uncommitted"] == 3 and got[0]["remote"] == "https://github.com/u64a/x"
    assert (got[1]["remote"], got[1]["branch"], got[1]["head"], got[1]["uncommitted"]) == ("", "", "", 7)
    for bad in ("{not json", json.dumps({"v": 1, "truncated": True, "folders": []}), json.dumps({"v": 1, "folders": []}),
                json.dumps({"v": 1, "truncated": False, "folders": [{"folder": f"c{i}"} for i in range(257)]})):
        (home / "state" / "offboard-unsaved.json").write_text(bad, encoding="utf-8")
        assert run(f"ConvertTo-Json -Compress @($null -eq (Read-HostReportedWork '{home}'))", shell) == [True], bad[:40]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_hosts_own_writer_and_the_admins_reader_agree(shell, remote_and_clone, tmp_path):
    """workerhost/offboard.py writes it as the host's account; bootstrap.ps1 -Offboard reads it as an administrator."""
    from conftest import git
    from workerhost import offboard
    _, clone = remote_and_clone
    (clone / "a.txt").write_text("a\n")
    git(clone, "add", "a.txt")
    git(clone, "commit", "-q", "-m", "local")
    (clone / "b.txt").write_text("b\n")
    bad = clone.parent / "core15"
    (bad / ".git").mkdir(parents=True)                      # no config: safegit refuses, so it's unchecked
    home = tmp_path / "home"
    offboard.write_report(clone.parent, home / "state")
    got = run(f"ConvertTo-Json -Compress -Depth 4 -InputObject (Read-HostReportedWork '{home}')", shell)
    by = {g["folder"]: g for g in got}
    assert (by["core14"]["unpushed_count"], by["core14"]["uncommitted"], by["core14"]["branch"]) == (1, 1, "work")
    assert by["core15"]["unchecked"] is True
    plan = run("$p = New-OffboardPlan @{ record = @{ account = 'sbworker'; sid = 'S-1-5-21-1-2-3-1002'; "
               "created_by_bootstrap = $true }; sid_now = 'S-1-5-21-1-2-3-1002'; home_exists = $true; admin_checked = @(); "
               f"host_reported = (Read-HostReportedWork '{home}') }} $false $false; "
               "ConvertTo-Json -Compress @(@($p.problems), @(Get-OffboardUnsavedSummaries $p.unsaved).Count)", shell)
    assert plan[0] == ["unsaved-work: 2 folder(s); rerun with -DiscardUnsaved to discard it"] and plan[1] == 2


@pytest.mark.parametrize("shell", SHELLS)
def test_only_this_hosts_machine_records_are_edited(shell):
    record = json.dumps({"v": 1, "hosts": {"sbworker": {"serial": 34}, "sbworker2": {"serial": 34}}})
    settings = json.dumps({"host_homes": ["C:\\x\\sbworker", "C:\\x\\sbworker2"], "other": 1})
    body = (f"$a = Remove-JsonHostEntry '{record}' 'sbworker' | ConvertFrom-Json; "
            f"$b = Remove-JsonHostEntry '{record}' 'nobody'; "
            f"$c = Remove-JsonHostHome '{settings}' 'C:\\x\\sbworker' | ConvertFrom-Json; "
            "ConvertTo-Json -Compress @(@($a.hosts.PSObject.Properties.Name), ($null -eq $b), @($c.host_homes), $c.other)")
    assert run(body, shell) == [["sbworker2"], True, ["C:\\x\\sbworker2"], 1]


def _facts(**over):
    f = {"record": "@{ account = 'sbworker'; sid = 'S-1-5-21-1-2-3-1002'; created_by_bootstrap = $true }",
         "sid_now": "'S-1-5-21-1-2-3-1002'", "home_exists": "$true", "other_homes": "@()",
         "admin_checked": "@(@{ folder = 'core14'; finding = 'in-sync' })",
         "host_reported": "@(@{ folder = 'core14'; unpushed = @(); uncommitted = 0 })"}
    f.update(over)
    return "@{ " + "; ".join(f"{k} = {v}" for k, v in f.items()) + " }"


@pytest.mark.parametrize("over, discard, last, problem", [
    ({}, False, False, None),
    ({"record": "$null"}, False, False, "no-account-record"),
    ({"record": "@{ account = 'x'; sid = 'S-1-5-21-1-2-3-1002'; created_by_bootstrap = $false }"}, False, False,
     "not-created-by-the-bootstrap"),
    ({"sid_now": "'S-1-5-21-9-9-9-1002'"}, False, False, "sid-mismatch"),
    ({"home_exists": "$false"}, False, False, "no-home"),
    ({"other_homes": "@('sbworker2')"}, False, True, "not-the-last-host: sbworker2"),
    ({"admin_checked": "@(@{ folder = 'core14'; finding = 'differs' })"}, False, False, "unsaved-work: 1"),
    ({"admin_checked": "@(@{ folder = 'core14'; finding = 'differs' })"}, True, False, None),
    ({"host_reported": "@(@{ folder = 'core14'; unpushed = @('" + A + "'); uncommitted = 0 })"}, False, False,
     "unsaved-work: 1"),
    ({"host_reported": "$null"}, False, False, "unsaved-work: 1"),   # no host report: every folder possibly unsaved
    ({"host_reported": "@(@{ folder = 'core14'; unpushed = @(); unpushed_count = 40; uncommitted = 0 })"}, False, False,
     "unsaved-work: 1"),
    ({"workers_root_problem": "'workers-root-is-a-link'"}, True, False, "workers-root-is-a-link"),
    ({"unreadable_folders": "@('core9')"}, True, False, "worker-folders-unreadable: core9"),
])
def test_the_plan_refuses_until_everything_is_settled(over, discard, last, problem):
    body = (f"$p = New-OffboardPlan {_facts(**over)} ${str(discard).lower()} ${str(last).lower()}; "
            "ConvertTo-Json -Compress @(@($p.problems), @($p.steps | ForEach-Object { $_.code }), @($p.left))")
    problems, codes, left = run(body, SHELLS[0])
    assert codes == ["stopped", "task", "workers", "home", "machine-records", "profile", "user-rights", "account"]
    assert left == (["tools", "setup-policy"] if last else ["tools", "setup-policy", "updater", "signers"])
    if problem is None:
        assert problems == []
    else:
        assert any(p.startswith(problem) for p in problems), problems


def _section(text):
    start = text.index("# --- -Offboard:")
    return text[start:text.index("if ($MyInvocation.InvocationName -eq '.') { return }")]


def test_the_offboard_mode_never_runs_git():
    """An administrator running git in a worker's repository runs what its .git/config names (u64-security 35610)."""
    section = _section(SCRIPT.read_text(encoding="ascii"))
    for forbidden in ("Invoke-GitBytes", "git.exe", "Find-Prereq 'git'", "& $git", "Start-Process"):
        assert forbidden not in section, forbidden


def test_every_list_the_removal_counts_is_output_plainly():
    """@(f) of a function that returns ", $array" is ONE item, the array: every count would be 1."""
    section = _section(SCRIPT.read_text(encoding="ascii"))
    for name in ("Get-AccountTasks", "Get-AccountProcessIds", "Get-OffboardMachineRecordNames", "Get-OffboardLeftovers",
                 "Get-OffboardUnsavedSummaries", "Get-RightsNamingSid"):
        body = section[section.index(f"function {name}("):]
        body = body[:body.index("\n}\n")]
        assert "return , " not in body, name


def test_the_removal_changes_no_acl_below_the_entry_it_names():
    """No icacls /T and no SetNamedSecurityInfo (.NET's SetAccessControl, Set-DaclSddl): either can walk a tree, and a
    walk can go through a worker's link. Each entry is taken over alone (SetFileSecurity), never a link."""
    section = _section(SCRIPT.read_text(encoding="ascii"))
    for forbidden in ("icacls", "SetAccessControl", "takeown", "Remove-TreeNoFollow"):
        assert forbidden not in section, forbidden
    # the one propagating write: the account's grant off the workers root (test_the_workers_roots_grant_...)
    assert section.count("Set-DaclSddl") == 1 and "    Set-DaclSddl $root $raw.GetSddlForm(" in section
    assert section.count("SetOwnerAndDacl(") == 2   # the C# definition and Set-AdminOnlyItem's one call


def test_nothing_changes_before_the_plan_is_clean_and_the_name_is_typed():
    mode = SCRIPT.read_text(encoding="ascii")
    mode = mode[mode.index("function Invoke-OffboardMode"):]
    order = ["if ($plan.problems.Count) { throw", "if ($planOnly) { Say 'plan only: nothing changed'; return }",
             "if ($lastHost) { throw 'not built yet", "$typed = if ($confirmAccount)", "if ($typed -cne $account) { throw",
             "Invoke-OffboardRemoval $facts $plan"]
    at = [mode.index(o) for o in order]
    assert at == sorted(at)


def test_the_account_record_says_where_its_worker_folders_are():
    text = SCRIPT.read_text(encoding="ascii")
    new_account = text[text.index("function New-HostAccount"):text.index("function Get-PinnedSignersText")]
    assert "workers_root = (Join-Path $BootstrapWorkersRoot $name)" in new_account   # its own folder (B-127)
    assert "Invoke-IsolationCheck $verified.stage $account.Name $hostHome (Join-Path $BootstrapWorkersRoot $account.Name)" in text
    assert "$BootstrapWorkersRoot = 'C:\\sb-workers'" in text


def _junction(link, target):
    r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    if r.returncode:
        pytest.skip("can't make a junction here")


@pytest.mark.parametrize("shell", SHELLS)
def test_a_tree_is_removed_without_entering_a_link(shell, tmp_path):
    keep = tmp_path / "outside" / "keep"
    keep.mkdir(parents=True)
    (keep / "keep.txt").write_text("keep", encoding="ascii")
    root = tmp_path / "root"
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "b" / "f.txt").write_text("x", encoding="ascii")
    (root / "ro.txt").write_text("x", encoding="ascii")
    _junction(root / "a" / "link", keep)
    body = (f"function Set-AdminOnlyItem($p) {{ throw 'not needed here' }}; Set-ItemProperty '{root / 'ro.txt'}' "
            f"IsReadOnly $true; Remove-TreeTakenOver '{root}'; ConvertTo-Json -Compress @((Test-Path '{root}'), "
            f"(Test-Path '{keep / 'keep.txt'}'))")
    assert run(body, shell) == [False, True]


@pytest.mark.parametrize("shell", SHELLS)
def test_an_entry_kept_from_administrators_is_taken_over_first(shell, tmp_path):
    """Set-AdminOnlyItem needs an elevated administrator's SeRestorePrivilege, so here it is replaced by the owner
    rewriting the DACL: what's tested is the walk calling it exactly where it must."""
    root = tmp_path / "root"
    (root / "locked").mkdir(parents=True)
    (root / "locked" / "inner.txt").write_text("x", encoding="ascii")
    (root / "open.txt").write_text("x", encoding="ascii")
    body = (
        "$me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value; $global:taken = @(); "
        "function Set-AdminOnlyItem([string]$p) { $global:taken += (Split-Path -Leaf $p); Set-DaclSddl $p \"D:P(A;;FA;;;$me)\" }; "
        f"Set-DaclSddl '{root / 'locked'}' 'D:P(A;;FA;;;SY)'; "
        f"$denied = try {{ Get-ChildItem '{root / 'locked'}' -ErrorAction Stop | Out-Null; $false }} catch {{ $true }}; "
        f"Remove-TreeTakenOver '{root}'; ConvertTo-Json -Compress @($denied, (Test-Path '{root}'), @($global:taken))")
    denied, exists, taken = run(body, shell)
    assert denied and not exists
    assert "locked" in taken and "open.txt" not in taken and "root" not in taken


@pytest.mark.parametrize("shell", SHELLS)
def test_a_link_is_never_taken_over(shell, tmp_path):
    keep = tmp_path / "keep"
    keep.mkdir()
    _junction(tmp_path / "link", keep)
    body = (f"$m = try {{ Set-AdminOnlyItem '{tmp_path / 'link'}'; 'changed' }} catch {{ $_.Exception.Message }}; "
            f"ConvertTo-Json -Compress @($m, (Get-DaclSddl '{keep}'))")
    before = run(f"ConvertTo-Json -Compress @(Get-DaclSddl '{keep}')", shell)[0]
    message, after = run(body, shell)
    assert message.endswith("is a link: never taken over") and after == before


@pytest.mark.parametrize("shell", SHELLS)
def test_where_the_worker_folders_are_is_checked(shell, tmp_path):
    (tmp_path / "w").mkdir()
    (tmp_path / "file").write_text("x", encoding="ascii")
    cases = [("C:\\sb-workers", ""), ("sb-workers", ""), ("C:\\", ""), ("C:\\sb-workers", "D:\\w"),
             ("C:\\sb-workers\\", "C:\\SB-Workers"), (str(tmp_path / "w"), ""), (str(tmp_path / "file"), "")]
    _junction(tmp_path / "jw", tmp_path / "w")
    cases.append((str(tmp_path / "jw"), ""))
    body = "ConvertTo-Json -Compress @(" + ", ".join(f"(Get-WorkersRootProblem '{a}' '{b}')" for a, b in cases) + ")"
    got = run(body, shell)
    assert got[0] == "" and got[4] == "" and got[5] == ""
    assert got[1] == got[2] == "workers-root-not-a-full-path"
    assert got[3].startswith("workers-root-differs: config.toml says D:\\w")
    assert (got[6], got[7]) == ("workers-root-not-a-folder", "workers-root-is-a-link")


@pytest.mark.parametrize("shell", SHELLS)
def test_the_summaries_claim_only_what_their_source_knows(shell):
    body = ("$u = @(@{ folder = 'core14'; finding = 'differs'; branch = 'main'; local = '" + A + "'; remotes = @() }, "
            "@{ folder = 'core15'; remote = 'https://github.com/u64a/x'; branch = ''; head = '" + B + "'; "
            "unpushed = @('" + A + "'); unpushed_count = 40; uncommitted = 2 }); "
            "ConvertTo-Json -Compress -Depth 4 -InputObject (Get-OffboardUnsavedSummaries $u)")
    admin, host = run(body, shell)
    assert admin == {"folder": "core14", "source": "admin-checked", "finding": "differs", "branch": "main", "head": A}
    assert host == {"folder": "core15", "source": "host-reported", "remote": "https://github.com/u64a/x", "head": B,
                    "unpushed_count": 40, "unpushed": [A], "uncommitted_count": 2}


@pytest.mark.parametrize("shell", SHELLS)
def test_the_confirmation_code_is_the_reports_own_hash(shell):
    body = ("$b = ConvertTo-OffboardReportBytes ([ordered]@{ v = 1; account = 'sbworker'; unsaved = @(); left = @('tools') }); "
            "ConvertTo-Json -Compress @([Convert]::ToBase64String($b), (Get-OffboardReportCode $b))")
    blob, code = run(body, shell)
    raw = base64.b64decode(blob)
    assert b"\r" not in raw and json.loads(raw) == {"v": 1, "account": "sbworker", "unsaved": [], "left": ["tools"]}
    assert code == hashlib.sha256(raw).hexdigest()[:8].upper()
    assert re.fullmatch(r"[0-9A-Z]{2,8}(?:-[0-9A-Z]{2,8}){0,3}", code)   # the bus's confirmation form


@pytest.mark.parametrize("shell", SHELLS)
def test_only_this_hosts_machine_records_change(shell, tmp_path):
    eu = tmp_path / "engine-update"
    eu.mkdir()
    (eu / "apply-record.json").write_text(json.dumps({"v": 1, "hosts": {"sbworker": {"s": 34}, "sbworker2": {"s": 34}}}))
    (eu / "app-check.json").write_text(json.dumps({"v": 1, "hosts": {"sbworker2": {"s": 34}}}))
    (eu / "settings.json").write_text(json.dumps({"host_homes": ["C:\\x\\sbworker", "C:\\x\\sbworker2"]}))
    for n in ("acl-before-flip-sbworker-20261205-010203.json", "acl-before-flip-sbworker2-20261205-010203.json",
              "acl-before-flip-sbworker-junk.json"):
        (eu / n).write_text("{}")
    body = (f"$SbRoot = '{tmp_path}'; $n = Update-OffboardMachineRecords 'sbworker' 'C:\\x\\sbworker'; "
            "ConvertTo-Json -Compress @($n, @(Get-OffboardMachineRecordNames 'sbworker' 'C:\\x\\sbworker').Count)")
    note, left = run(body, shell)
    assert left == 0
    assert note == "updated: apply-record.json, settings.json, acl-before-flip-sbworker-20261205-010203.json"
    assert json.loads((eu / "apply-record.json").read_text())["hosts"] == {"sbworker2": {"s": 34}}
    assert json.loads((eu / "app-check.json").read_text())["hosts"] == {"sbworker2": {"s": 34}}
    assert json.loads((eu / "settings.json").read_text())["host_homes"] == ["C:\\x\\sbworker2"]
    assert sorted(p.name for p in eu.glob("acl-*")) == ["acl-before-flip-sbworker-junk.json",
                                                        "acl-before-flip-sbworker2-20261205-010203.json"]


def _removal(shell, tmp_path, home_step, leftovers):
    body = (
        f"$SbRoot = '{tmp_path}'; function Say($m) {{ }}; "
        "function Stop-OffboardAccount { 'stopped' }; function Remove-OffboardTasks { 'tasks' }; "
        "function Remove-OffboardWorkers { 'workers' }; " + f"function Remove-TreeTakenOver {{ {home_step} }}; "
        "function Update-OffboardMachineRecords { 'records' }; "
        "function Remove-OffboardProfile { @{ outcome = 'skipped'; note = 'loaded'; left = 'profile-loaded' } }; "
        "function Remove-OffboardRights { 'rights' }; function Remove-OffboardAccount { 'account' }; "
        "function Invoke-OffboardIsolationCheck { @{ exec = 0; info = 2 } }; "
        f"function Get-OffboardLeftovers {{ @({leftovers}) }}; "
        "$facts = @{ record = @{ account = 'sbworker'; sid = 'S-1-5-21-1-2-3-1002' }; home = 'C:\\h'; workers_root = 'C:\\w' }; "
        "$plan = @{ host_reported = 'present'; unsaved = @(); left = @('tools', 'setup-policy', 'updater', 'signers') }; "
        "$err = try { Invoke-OffboardRemoval $facts $plan; '' } catch { $_.Exception.Message }; "
        "$f = @(Get-ChildItem (Join-Path $SbRoot 'offboard-reports'))[0]; "
        "ConvertTo-Json -Compress @($err, $f.Name, [Convert]::ToBase64String([IO.File]::ReadAllBytes($f.FullName)))")
    err, name, blob = run(body, shell)
    return err, name, json.loads(base64.b64decode(blob))


@pytest.mark.parametrize("shell", SHELLS)
def test_a_failed_step_stops_the_rest_and_the_report_is_still_written(shell, tmp_path):
    err, name, report = _removal(shell, tmp_path, "throw 'access denied'", "'home'")
    assert err.startswith("a removal step failed")
    assert re.fullmatch(r"offboard-report-sbworker-\d{8}T\d{6}Z\.json", name)
    assert [(s["detail"], s["outcome"]) for s in report["local_removal"]] == [
        ("stopped", "done"), ("task", "done"), ("workers", "done"), ("home", "failed"), ("machine-records", "skipped"),
        ("profile", "skipped"), ("user-rights", "skipped"), ("account", "skipped")]
    assert report["local_removal"][3]["note"] == "access denied"
    assert report["leftovers"] == ["home"] and report["left"] == ["tools", "setup-policy", "updater", "signers"]
    assert report["isolation"] is None   # the account step never came: the check runs just before it


@pytest.mark.parametrize("shell", SHELLS)
def test_a_clean_removal_reports_each_step_and_a_loaded_profile(shell, tmp_path):
    err, _, report = _removal(shell, tmp_path, "", "")
    assert err == ""
    assert [s["outcome"] for s in report["local_removal"]] == ["done"] * 5 + ["skipped", "done", "done"]
    assert report["leftovers"] == [] and report["left"][-1] == "profile-loaded"
    assert set(report) == {"v", "account", "sid", "home", "workers_root", "mode", "host_reported", "unsaved",
                           "local_removal", "leftovers", "left", "isolation", "credential_manager", "written_at"}
    assert report["isolation"] == {"exec": 0, "info": 2}


def test_the_offboard_switches_go_together():
    text = SCRIPT.read_text(encoding="ascii")
    assert "if ($Offboard -and ($DataFile -or $EngineUpdater)) { throw" in text
    assert ("if (($DiscardUnsaved -or $LastHost -or $PlanOnly -or $WorkersRoot -or $ConfirmAccount) -and -not $Offboard)"
            " { throw") in text
    assert re.search(r"if \(\$Offboard\) \{ Invoke-OffboardMode \$Offboard .* \$WorkersRoot \$ConfirmAccount; return \}", text)


@pytest.mark.parametrize("shell", SHELLS)
def test_yes_never_confirms_a_removal(shell):
    """u64-security 35665.3: -Yes is the bootstrap's general "don't ask"; a removal must never happen by habit."""
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
                        "-Offboard", "sbworker", "-Yes"], capture_output=True, text=True, timeout=120,
                       stdin=subprocess.DEVNULL, env=clean_env(shell))
    assert r.returncode != 0 and "-Yes never confirms a removal" in (r.stderr + r.stdout)


def _mode(shell, args, host_reported="$null"):
    body = (
        "$global:said = @(); $global:removed = $false; function Say($m) { $global:said += $m }; "
        "function Get-OffboardFacts { @{ record = @{ account = 'sbworker'; sid = 'S-1-5-21-1-2-3-1002'; "
        "created_by_bootstrap = $true }; sid_now = 'S-1-5-21-1-2-3-1002'; home = 'C:\h'; home_exists = $true; "
        "admin_checked = @(@{ folder = 'core14'; finding = 'in-sync'; branch = 'main'; local = '" + A + "' }); "
        f"host_reported = {host_reported}; workers_root = 'C:\w'; workers_root_source = 'the account record' }} }}; "
        "function Invoke-OffboardRemoval { $global:removed = $true }; "
        f"$err = try {{ Invoke-OffboardMode 'sbworker' {args}; '' }} catch {{ $_.Exception.Message }}; "
        "ConvertTo-Json -Compress @($err, $global:removed, @($global:said))")
    return run(body, shell)


@pytest.mark.parametrize("shell", SHELLS)
def test_the_mode_prints_the_plan_and_removes_only_when_told(shell):
    err, removed, said = _mode(shell, "$false $false $true")          # -PlanOnly, no host report
    assert (err, removed) == ("nothing changed: 1 problem(s) above", False)
    assert any(line.startswith("  PROBLEM: unsaved-work: 1") for line in said)
    err, removed, said = _mode(shell, "$true $false $true")           # -PlanOnly -DiscardUnsaved
    assert (err, removed, said[-1]) == ("", False, "plan only: nothing changed")
    assert "  step 6.8 account: Remove-LocalUser sbworker, then its record" in said
    err, removed, _ = _mode(shell, "$true $true $false")              # -LastHost: not built yet
    assert err.startswith("not built yet: -LastHost") and not removed
    reported = "@(@{ folder = 'core14'; branch = 'main'; head = ''; unpushed = @(); unpushed_count = 0; uncommitted = 0 })"
    err, removed, _ = _mode(shell, "$false $false $false '' 'sbworker2'", reported)   # the wrong name
    assert (err, removed) == ("not confirmed: nothing changed", False)
    err, removed, _ = _mode(shell, "$false $false $false '' 'sbworker'", reported)    # -ConfirmAccount, all saved
    assert (err, removed) == ("", True)


@pytest.mark.parametrize("shell", SHELLS)
def test_tasks_are_matched_by_sid_never_by_name(shell):
    """u64-security 35665.1: DOMAIN\\sbworker is another account with the same short name."""
    body = (
        "$me = [Security.Principal.WindowsIdentity]::GetCurrent(); $short = ($me.Name -split '\\\\')[-1]; "
        "function Get-ScheduledTask { foreach ($u in @($short, \"NO-SUCH-DOMAIN-X\\$short\", $me.User.Value, 'SYSTEM', '')) { "
        "[pscustomobject]@{ TaskName = \"t-$u\"; TaskPath = '\\'; Principal = [pscustomobject]@{ UserId = $u } } } }; "
        "ConvertTo-Json -Compress @(@(Get-AccountTasks $me.User.Value).Count, @(Get-AccountTasks 'S-1-5-21-9-9-9-1002').Count)")
    assert run(body, shell) == [2, 0]


FAKE = "S-1-5-21-9-9-9-1002"


@pytest.mark.parametrize("shell", SHELLS)
def test_the_workers_roots_grant_is_removed_and_never_through_a_junction(shell, tmp_path):
    """Propagation from the root updates real folders below it and doesn't go through a junction: pinned here, as
    Remove-SidFromWorkersRoot relies on it."""
    root, outside = tmp_path / "root", tmp_path / "outside"
    (root / "other-host" / "clone").mkdir(parents=True)
    (outside / "inner").mkdir(parents=True)
    _junction(root / "other-host" / "link", outside)
    me = "[Security.Principal.WindowsIdentity]::GetCurrent().User.Value"
    body = (f"$me = {me}; Set-DaclSddl '{root}' \"D:P(A;OICI;FA;;;$me)(A;OICI;FA;;;{FAKE})\"; "
            f"Set-DaclSddl '{outside}' \"D:P(A;OICI;FA;;;$me)(A;OICI;FR;;;{FAKE})\"; "
            f"$before = @((Get-DaclSddl '{root / 'other-host' / 'clone'}'), (Get-DaclSddl '{outside / 'inner'}')); "
            f"$note = Remove-SidFromWorkersRoot '{root}' '{FAKE}'; $again = Remove-SidFromWorkersRoot '{root}' '{FAKE}'; "
            f"ConvertTo-Json -Compress @($note, $again, $before, (Get-DaclSddl '{root}'), "
            f"(Get-DaclSddl '{root / 'other-host' / 'clone'}'), (Get-DaclSddl '{outside / 'inner'}'))")
    note, again, before, top, clone, inner = run(body, shell)
    assert note.startswith("its grant on") and again == "the workers root grants it nothing"
    assert FAKE in before[0] and FAKE not in top and FAKE not in clone
    assert inner == before[1] and FAKE in inner


@pytest.mark.parametrize("shell", SHELLS)
def test_the_leftovers_scan_finds_the_sid_and_stays_out_of_links(shell, tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    (root / "a").mkdir(parents=True)
    (root / "a" / "f.txt").write_text("x", encoding="ascii")
    (root / "clean.txt").write_text("x", encoding="ascii")
    outside.mkdir()
    (outside / "o.txt").write_text("x", encoding="ascii")
    _junction(root / "a" / "link", outside)
    me = "[Security.Principal.WindowsIdentity]::GetCurrent().User.Value"
    body = (f"$me = {me}; Set-DaclSddl '{root / 'a' / 'f.txt'}' \"D:(A;;FA;;;$me)(A;;FR;;;{FAKE})\"; "
            f"Set-DaclSddl '{outside / 'o.txt'}' \"D:(A;;FA;;;$me)(A;;FR;;;{FAKE})\"; "
            f"$r = Find-SidInTree '{root}' '{FAKE}'; $OffboardScanMax = 2; $c = Find-SidInTree '{root}' '{FAKE}'; "
            "ConvertTo-Json -Compress @($r.count, @($r.paths), $r.unreadable, $r.capped, $c.capped)")
    count, paths, unreadable, capped, capped_small = run(body, shell)
    assert (count, unreadable, capped, capped_small) == (1, 0, False, True)
    assert paths == [str(root / "a" / "f.txt")]


def test_the_updater_keeps_the_isolation_check_for_offboarding():
    text = SCRIPT.read_text(encoding="ascii")
    install = text[text.index("function Install-EngineUpdateTask"):]
    install = install[:install.index("\n}\n")]
    assert "Copy-Item -LiteralPath (Join-Path $stage 'setup\\Get-WorkerIsolationHits.ps1')" in install
    check = text[text.index("function Invoke-OffboardIsolationCheck"):]
    check = check[:check.index("\n}\n")]
    assert "Join-Path $SbRoot 'engine-update'" in check and "Test-UserWritable $dir" in check and "$homeDir" not in check


@pytest.mark.parametrize("shell", SHELLS)
def test_the_admins_reader_takes_a_remote_only_in_the_buss_form(shell, tmp_path):
    from test_offboard_report import REMOTES
    home = tmp_path / "home"
    (home / "state").mkdir(parents=True)
    folders = [{"folder": f"c{i}", "remote": url, "branch": "main", "head": A, "unpushed": [], "unpushed_count": 0,
                "uncommitted": 0} for i, (url, _) in enumerate(REMOTES)]
    (home / "state" / "offboard-unsaved.json").write_text(
        json.dumps({"v": 1, "truncated": False, "folders": folders}), encoding="utf-8")
    got = run(f"ConvertTo-Json -Compress -Depth 4 -InputObject (Read-HostReportedWork '{home}')", shell)
    assert [g["remote"] for g in got] == [url if ok else "" for url, ok in REMOTES]


@pytest.mark.parametrize("finding, code", [
    ("in-sync", "in-sync"), ("differs", "differs"), ("no-remote-ref", "no-remote-ref"), ("detached", "detached"),
    ("possibly-unsaved:no-git", "possibly-unsaved:no-git"), ("possibly-unsaved:no-local-tip", "possibly-unsaved:no-local-tip"),
    ("refused:a-link:refs/heads", "refused:a-link"), ("refused:too-big:HEAD", "refused:too-big"),
    ("refused:refs-is-a-link", "refused:refs-is-a-link"), ("refused:too-many-refs", "refused:too-many-refs"),
    # an unexpected exception's message, characters stripped but words kept: it can name a path (35811)
    ("refused:AccesstothepathC:/Users/someone/secret-project/.git/HEADisdenied.", "refused:other"),
    ("possibly-unsaved:something-new", "refused:other"), ("anything else", "refused:other"),
])
def test_a_finding_reaches_the_report_only_as_a_fixed_code(shell_any, finding, code):
    assert run(f"ConvertTo-Json -Compress @(ConvertTo-OffboardFindingCode '{finding}')", shell_any) == [code]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_summary_carries_the_code_not_the_readers_text(shell):
    body = ("$u = @(@{ folder = 'core14'; finding = 'refused:AccesstothepathC:/Users/x/secret/.git/HEAD'; branch = ''; "
            "local = '' }); ConvertTo-Json -Compress -Depth 4 -InputObject @(Get-OffboardUnsavedSummaries $u)")
    got = run(body, shell)
    assert got == [{"folder": "core14", "source": "admin-checked", "finding": "refused:other"}]
    assert "secret" not in json.dumps(got)



def test_the_finding_codes_are_exactly_the_buss():
    """bus PR 300's FINDINGS: the report never writes a code the bus would refuse."""
    import re as _re
    text = SCRIPT.read_text(encoding="ascii")
    block = text[text.index("$OffboardFindingCodes = @("):text.index("function ConvertTo-OffboardFindingCode")]
    ours = set(_re.findall(r"'([a-z:-]+)'", block)) | {"refused:other"}
    assert ours == {"in-sync", "differs", "no-remote-ref", "detached", "possibly-unsaved:no-git",
                    "possibly-unsaved:git-file", "possibly-unsaved:head-unreadable", "possibly-unsaved:no-local-tip",
                    "refused:folder-is-a-link", "refused:git-is-a-link", "refused:refs-is-a-link", "refused:a-link",
                    "refused:too-big", "refused:too-many-refs", "refused:other"}
