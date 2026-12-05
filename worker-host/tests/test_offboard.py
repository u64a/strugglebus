"""B-30 part 1: bootstrap.ps1 -Offboard <account> -PlanOnly (docs/host-offboarding.md). Read-only: the plan, and the
worker folders' git state read as FILES, never by running git as an administrator in a worker's repository
(u64-security 35610)."""
from __future__ import annotations

import json
import re
import subprocess

import pytest

from test_bootstrap_verify import SCRIPT, SHELLS, run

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
    (home / "state" / "offboard-unsaved.json").write_text(json.dumps({"v": 1, "folders": [
        {"folder": "core14", "remote": "https://github.com/u64a/x", "branch": "main", "head": A, "unpushed": [A, "bad"],
         "uncommitted": 3},
        {"folder": "../escape", "remote": "x", "unpushed": []},
        {"folder": "core15", "remote": "file:///C:/Windows", "branch": "a b", "head": "zz", "uncommitted": "7"},
    ]}), encoding="utf-8")
    got = run(f"ConvertTo-Json -Compress -Depth 4 -InputObject (Read-HostReportedWork '{home}')", shell)
    assert [g["folder"] for g in got] == ["core14", "core15"]
    assert got[0]["unpushed"] == [A] and got[0]["uncommitted"] == 3 and got[0]["remote"] == "https://github.com/u64a/x"
    assert (got[1]["remote"], got[1]["branch"], got[1]["head"], got[1]["uncommitted"]) == ("", "", "", 7)
    (home / "state" / "offboard-unsaved.json").write_text("{not json", encoding="utf-8")
    assert run(f"ConvertTo-Json -Compress @($null -eq (Read-HostReportedWork '{home}'))", shell) == [True]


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
    assert "Remove-Item" not in section.split("function Invoke-OffboardMode")[1]   # part 1 changes nothing


def test_the_offboard_switches_go_together():
    text = SCRIPT.read_text(encoding="ascii")
    assert "if ($Offboard -and ($DataFile -or $EngineUpdater)) { throw" in text
    assert "if (($DiscardUnsaved -or $LastHost -or $PlanOnly) -and -not $Offboard) { throw" in text
    assert re.search(r"if \(\$Offboard\) \{ Invoke-OffboardMode \$Offboard", text)
    mode = text[text.index("function Invoke-OffboardMode"):]
    assert mode.index("if ($plan.problems.Count) { throw") < mode.index("if (-not $planOnly) { throw 'not built yet")
