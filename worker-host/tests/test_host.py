"""Host loop: a task from anyone but the pinned coordinator produces no post; pause stops claims, not workers."""
from __future__ import annotations

import json
import subprocess
import time
from types import SimpleNamespace

import pytest

from conftest import COORD, HOST_A, HOST_B, STRANGER, FakeVault, git, task_body
from workerhost import hoststatus, resources
from workerhost.claim import reply_text
from workerhost.config import Config
from workerhost.host import Host
from workerhost.validate import digest_of


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@pytest.fixture
def host(tmp_path, shared_bus, monkeypatch):
    monkeypatch.setattr(resources, "sample", lambda root: resources.Sample(
        100 * resources.GB, 10 * resources.GB, 100 * resources.GB, 128 * resources.GB, 500 * resources.GB, set()))
    cfg = Config(host_name="alpha", agent_prefix="host-alpha", poll_seconds=0, settle_seconds=0, workers_root=tmp_path / "w",
                 repos={"app-core": "acme/app-core"}, allowed_models=["claude-opus-5.5"],
                 home=tmp_path / "home", hosts=[{"agent_name": HOST_A.agent_name, "agent_id": HOST_A.agent_id}])
    h = Host(cfg, bus=shared_bus.client(HOST_A), vault=FakeVault())
    h.pins = {"coordinator": COORD, "host": HOST_A}
    h.st.data["cursor"] = 0
    h.started = []
    h.start = lambda p, session_id=None: h.started.append(p.task["task_id"])
    return h


def post(shared_bus, sender, body, kind="question"):
    seq = shared_bus.append(sender, kind, body if isinstance(body, str) else json.dumps(body))
    shared_bus.messages[-1]["created_at"] = now_iso()
    return seq


def host_log(h) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in h.cfg.logs_dir.glob("host-*.log"))


def test_wrong_sender_task_is_ignored_silently(host, shared_bus):
    post(shared_bus, STRANGER, task_body())
    post(shared_bus, STRANGER, {"v": 1, "type": "status"})
    host.poll()
    host.advance_claims()
    assert host.bus.posts == [] and host.pending == {} and host.started == []
    assert "reason=sender" in host_log(host)


def test_unpinned_coordinator_ignores_everything(host, shared_bus):
    from workerhost.validate import Pin

    host.pins["coordinator"] = Pin("", COORD.agent_name)  # never enrolled: fail closed
    post(shared_bus, COORD, task_body())
    host.poll()
    assert host.bus.posts == [] and host.pending == {}


def test_coordinator_task_is_claimed_and_started(host, shared_bus):
    post(shared_bus, COORD, task_body())
    host.poll()
    host.advance_claims()
    host.advance_claims()
    assert [p["body"]["type"] for p in host.bus.posts] == ["claim"]
    assert host.started == [task_body()["task_id"]]


def test_pause_refuses_new_tasks_but_keeps_running_workers(host, shared_bus):
    host.runs["t-running"] = object()  # a worker already running
    host.handle_control({"cmd": "pause"})
    post(shared_bus, COORD, task_body())
    host.poll()
    assert [(p["body"]["type"], p["body"]["reason"]) for p in host.bus.posts] == [("refuse", "paused")]
    assert "t-running" in host.runs and host.pending == {}
    assert host.reported_state() == "paused(running)"
    host.handle_control({"cmd": "resume"})
    assert host.resource_verdict() is None


def test_game_process_pauses_the_host(host, shared_bus, monkeypatch):
    host.cfg.pause_while_running = ["eldenring"]
    monkeypatch.setattr(resources, "sample", lambda root: resources.Sample(
        100 * resources.GB, 10 * resources.GB, 100 * resources.GB, 128 * resources.GB, 500 * resources.GB,
        {"eldenring.exe"}))
    assert host.resource_verdict() == ("game", {})
    assert host.reported_state() == "paused(idle)"


def test_status_message_gets_a_heartbeat_at_once(host, shared_bus):
    seq = post(shared_bus, COORD, {"v": 1, "type": "status"})
    host.poll()
    assert len(host.bus.posts) == 1
    assert host.bus.posts[0]["kind"] == "status" and host.bus.posts[0]["reply_to"] == seq
    assert host.bus.posts[0]["body"].startswith("host=alpha state=idle")


def test_heartbeat_cadence_comes_from_config(host):
    host.cfg.heartbeat_idle_minutes = 60
    host.cfg.heartbeat_running_minutes = 10
    host.heartbeat()
    assert 3590 < host.next_heartbeat - time.time() <= 3600
    host.runs["t"] = object()
    host.heartbeat_if_due()
    assert 590 < host.next_heartbeat - time.time() <= 600


def test_failed_ghcp_update_marks_heartbeat_and_status(host, monkeypatch):
    import workerhost.host as host_mod
    from workerhost.ghcp import Result

    monkeypatch.setattr(host_mod.ghcp, "update", lambda *a, **k: Result(
        False, "1.0.95-3", "1.0.95-3", "ghcp update: failed (exit 2316632151), kept 1.0.95-3"))
    host.ghcp_version = "1.0.95-3"
    assert "ghcp_ok" not in host.heartbeat_line()
    host.update_ghcp()
    assert host.ghcp_ok is False and host.heartbeat_line().endswith("ghcp_ok=False")
    host.write_status()
    status = json.loads((host.cfg.state_dir / "status.json").read_text(encoding="utf-8"))
    assert status["ghcp_ok"] is False and "ghcp_ok=False" in status["heartbeat_line"]
    monkeypatch.setattr(host_mod.ghcp, "update", lambda *a, **k: Result(
        True, "1.0.95-3", "1.0.95-3", "ghcp update: 1.0.95-3 newer than winget 1.0.94, skipped"))
    host.update_ghcp()
    assert host.ghcp_ok is True and "ghcp_ok" not in host.heartbeat_line()


def test_changed_message_after_claim_is_not_started_when_mutable_is_opted_in(host, shared_bus):
    host.cfg.messages_mutable = True
    seq = post(shared_bus, COORD, task_body())
    host.poll()
    host.advance_claims()
    next(m for m in shared_bus.messages if m["seq"] == seq)["body"] = json.dumps(task_body(worker="core15"))
    host.advance_claims()
    assert host.started == []
    assert [p["body"]["type"] for p in host.bus.posts] == ["claim", "yield"]
    assert host.bus.posts[-1]["body"]["reason"] == "changed"


def test_messages_immutable_by_default_but_the_digest_is_still_compared(host, shared_bus):
    """The bus does not allow edits: no re-read before starting, yet every claim carries the digest of
    the validated body and a claim for a different body (from a pinned host) does not count."""
    assert Config(host_name="x").messages_mutable is False and host.cfg.messages_mutable is False
    host.cfg.hosts.append({"agent_name": HOST_B.agent_name, "agent_id": HOST_B.agent_id})
    seq = post(shared_bus, COORD, task_body())
    shared_bus.append(HOST_B, "answer", reply_text("claim", task_body()["task_id"], "f" * 64, "bravo"), reply_to=seq)
    host.still_same = lambda p: pytest.fail("no re-read when messages are immutable")
    host.poll()
    host.advance_claims()
    host.advance_claims()
    claim = host.bus.posts[0]["body"]
    assert (claim["type"], claim["task_id"], claim["digest"]) == ("claim", task_body()["task_id"], digest_of(task_body()))
    assert host.started == [task_body()["task_id"]]


def test_channel_missing_does_not_fall_back(host, shared_bus):
    from workerhost.busclient import BusError

    calls = []

    def missing(channel, since):
        calls.append(channel)
        raise BusError(404, "no such channel")

    host.bus.read_all = missing
    host.poll()
    assert calls == ["worker-hosts"] and host.channel_state == "missing"
    assert "channel-missing" in host_log(host)


def test_task_from_a_host_identity_is_ignored_and_logged(host, shared_bus):
    post(shared_bus, HOST_A, task_body())  # this host's own identity: never the coordinator
    host.poll()
    assert host.bus.posts == [] and host.pending == {}
    assert "reason=sender" in host_log(host)


@pytest.mark.parametrize("status,reply,shown", [
    (401, {"detail": "invalid credential"}, "invalid credential"),
    (422, {"detail": "agent name is outside the SPN prefix"}, "agent name is outside the SPN prefix"),
    (422, {"detail": [{"loc": ["body", "agent_name"], "input": "host-box1-host"}]}, None),  # structured: not shown
    (400, {"detail": "bad token sbsp1_" + "7f3e" * 10}, None),  # echoes the credential: not shown
])
def test_refused_enrolment_stores_and_prints_nothing(tmp_path, monkeypatch, capsys, status, reply, shown):
    import io

    from workerhost import busclient, cli

    secret = "sbsp1_" + "7f3e" * 10
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text('host_name = "dry"\nagent_prefix = "host-box1"\nscheduled_task = ""\n',
                                      encoding="utf-8")
    asked = []

    def refuse(self, method, path, *, body=None, query=None, token=None):
        asked.append((path, body["agent_name"]))
        return status, reply

    monkeypatch.setenv("WORKERHOST_HOME", str(home))  # cli.main sets it; restored after the test
    monkeypatch.setattr(busclient.Bus, "call", refuse)
    monkeypatch.setattr("sys.stdin", io.StringIO(secret + "\n"))
    code = cli.main(["--home", str(home), "enrol", "--spn-stdin"])
    out = capsys.readouterr()
    assert code == 1
    assert asked == [("/api/spn/onboarding-packages", "host-box1-host")]
    assert f"onboarding refused by the bus (HTTP {status}); nothing stored, nothing printed" in out.out
    assert "agent_prefix in config.toml must equal the SPN's name" in out.out
    if shown:
        assert f"the bus says: {shown}" in out.out
    else:
        assert "the bus says" not in out.out and "loc" not in out.out
    assert secret not in out.out + out.err
    creds_dir = home / "creds"
    assert not creds_dir.exists() or list(creds_dir.iterdir()) == []
    for f in home.rglob("*"):
        if f.is_file():
            assert secret.encode() not in f.read_bytes()

# --- B-751: WIP save on timeout, kill or unpushed exit ------------------------------------------

class FakeSession:
    def __init__(self):
        self.posts = []

    def post(self, kind, **extra):
        self.posts.append({"type": kind, **extra})
        return len(self.posts)


class FakeJob:
    def close(self):
        pass


class FakeRun:
    def __init__(self, worker, task_id, tmp_path, code=0):
        self.worker, self.task_id, self.code = worker, task_id, code
        self.session, self.job, self.model = FakeSession(), FakeJob(), "claude-opus-5.5"
        self.temp = tmp_path / "tmp-run"
        self.log = tmp_path / "run.log"
        self.started = self.last_output = time.time()
        self.warned = self.stalled = False
        self.killed = False

    def poll(self):
        return self.code

    def kill(self):
        self.killed = True


TASK = "6f1c2b9e-4d3a-4b8e-9f20-1a2b3c4d5e6f"


@pytest.fixture
def wip(host, remote_and_clone, tmp_path):
    origin, clone = remote_and_clone
    host.cfg.workers_root = clone.parent
    (clone / ".ds-worker.json").write_text(json.dumps({"name": "core14", "clone": str(clone), "branch": "work"}))
    host.st.set_task(TASK, status="started", worker="core14", session_id="none")
    run = FakeRun("core14", TASK, tmp_path)
    host.runs[TASK] = run
    return host, origin, clone, run


def og(origin, *args):
    r = subprocess.run(["git", f"--git-dir={origin}", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def origin_log(origin, branch):
    return og(origin, "log", "--format=%s%n%b", branch)



def origin_refs(origin):
    return og(origin, "for-each-ref", "--format=%(refname) %(objectname)")


WRITES = {"add", "commit", "push", "stash", "reset", "clean", "checkout", "switch", "restore", "merge", "rebase",
          "update-ref", "commit-tree", "fetch", "ls-remote"}


def git_calls_in(clone, calls):
    """The git subcommands the host ran in this clone, from recorded subprocess.run argument lists."""
    out = []
    for cmd in calls:
        if isinstance(cmd, list) and "-C" in cmd and cmd[cmd.index("-C") + 1] == str(clone):
            rest = cmd[cmd.index("-C") + 2:]
            out.append(next((a for a in rest if not a.startswith("-")), ""))
    return out


@pytest.mark.parametrize("ending", ["failed", "timed-out", "interrupted"])
def test_an_unfinished_workers_clone_is_held_exactly_as_it_was_left(wip, monkeypatch, ending):
    """B-64 (u64-security 30144, prox-manager 30133): the host never stages, commits or pushes a worker's leftovers.
    The clone is held as it is, tracked and untracked work alike; nothing changes in it or on the remote."""
    import workerhost.host as host_mod

    host, origin, clone, run = wip
    refs, head = origin_refs(origin), git(clone, "rev-parse", "HEAD")
    (clone / "new.py").write_text("print(1)\n")
    (clone / "README.md").write_text("changed\n")
    status = git(clone, "status", "--porcelain")
    calls, real = [], host_mod.subprocess.run
    monkeypatch.setattr(host_mod.subprocess, "run", lambda cmd, *a, **kw: (calls.append(cmd), real(cmd, *a, **kw))[1])
    if ending == "failed":
        run.code = 1
        host.supervise()
    elif ending == "timed-out":
        run.code = None
        run.started -= host.cfg.runtime.max_runtime_hours * 3600 + 1
        host.supervise()
    else:
        run.code = None
        host.stop_now()
    monkeypatch.setattr(host_mod.subprocess, "run", real)
    body = run.session.posts[-1]
    assert body["type"] == ending and body["clone"] == "held" and "wip_branch" not in body
    assert git_calls_in(clone, calls) == []          # no git at all in the clone, the whole failure path (30164)
    assert "pushed" not in body
    assert git(clone, "rev-parse", "HEAD") == head and git(clone, "status", "--porcelain") == status
    assert origin_refs(origin) == refs
    assert "core14" in host.held_reasons()
    assert "clone-held" in host_log(host) and " clone=" in host_log(host)


def test_a_clean_finish_leaves_its_leftovers_alone(wip):
    """The case bus-dev hit (#humans 30079): a worker finished with its branch pushed, and a stray download was pushed
    onto its reviewed pull request. Now nothing is committed or pushed; a tracked leftover holds the clone."""
    host, origin, clone, run = wip
    refs, head = origin_refs(origin), git(clone, "rev-parse", "HEAD")
    (clone / "nothing-0.0.3-py2.py3-none-any.whl").write_bytes(b"PK\x03\x04 a stray download")
    (clone / "README.md").write_text("a tracked leftover\n")
    run.code = 0
    host.supervise()
    body = run.session.posts[-1]
    assert body["type"] == "finished" and body["clone"] == "held" and "wip_branch" not in body  # Darkstar 31101
    assert origin_refs(origin) == refs and git(clone, "rev-parse", "HEAD") == head
    assert host.held_reasons().get("core14") == "uncommitted"
    assert (clone / "README.md").read_text() == "a tracked leftover\n"


def test_a_clean_finish_with_its_own_unpushed_commit_pushes_nothing_and_is_held(wip):
    host, origin, clone, run = wip
    refs = origin_refs(origin)
    (clone / "a.txt").write_text("a\n")
    git(clone, "add", "a.txt")
    git(clone, "commit", "-q", "-m", "worker commit")
    host.supervise()
    body = run.session.posts[-1]
    assert body["type"] == "finished" and body["pushed"] == "no" and body["clone"] == "held"
    assert origin_refs(origin) == refs
    assert host.held_reasons().get("core14") == "unpushed"


def test_a_hook_the_worker_planted_never_runs_at_exit(wip, tmp_path):
    """The clone's config is the worker's. At a failed exit the host runs nothing that would fire a hook."""
    host, origin, clone, run = wip
    hooks = tmp_path / "planted-hooks"
    hooks.mkdir()
    marker = tmp_path / "ran-as-host"
    for name in ("pre-commit", "post-commit", "pre-push", "reference-transaction"):
        (hooks / name).write_text(f"#!/bin/sh\necho {name} >> '{marker.as_posix()}'\n", newline="\n")
    git(clone, "config", "core.hooksPath", hooks.as_posix())
    (clone / "README.md").write_text("changed\n")
    run.code = 1
    host.supervise()
    assert run.session.posts[-1]["clone"] == "held"
    assert not marker.exists()


def test_finish_reports_nothing_held_when_the_clone_is_gone(wip):
    from workerhost.vault import remove_tree

    host, origin, clone, run = wip
    remove_tree(clone)
    run.code = 1
    host.supervise()
    assert "clone" not in run.session.posts[-1]


def test_finish_posts_even_when_git_is_missing(wip):
    host, origin, clone, run = wip
    host.cfg.git_exe = str(clone / "no-such-git.exe")
    host.supervise()
    body = run.session.posts[-1]
    assert body["type"] == "finished" and body["pushed"] == "no"
    assert TASK not in host.runs


# --- issue #28 ------------------------------------------------------------------------------------

def test_wip_ignores_a_line_ending_only_change(wip):
    from conftest import make_crlf_phantom

    host, origin, clone, run = wip
    make_crlf_phantom(clone)
    before = og(origin, "rev-parse", "work")
    host.supervise()
    body = run.session.posts[-1]
    assert body["type"] == "finished" and body["pushed"] == "yes" and "wip_branch" not in body
    assert "clone" not in body and "core14" not in host.held_reasons()  # cleaned, so not held
    assert og(origin, "rev-parse", "work") == before  # no WIP commit renormalising the file


def test_heartbeat_counts_clones_on_disk_and_only_held_clones_that_exist(host):
    root = host.cfg.workers_root
    for name in ("a", "b", "c"):
        (root / name / ".git").mkdir(parents=True)
    (root / "tmp").mkdir()
    host.st.data["held_clones"] = ["a", "deleted-long-ago"]
    line = host.heartbeat_line()
    assert "clones=3" in line and "held_clones=1" in line


def test_finished_workers_go_by_each_workers_latest_task(host):
    host.st.data["tasks"] = {
        "t1": {"worker": "a", "status": "finished", "cleaned": True, "updated": 1},
        "t2": {"worker": "a", "status": "failed", "cleaned": False, "updated": 2},
        "t3": {"worker": "b", "status": "finished", "cleaned": True, "updated": 1},
        "t4": {"worker": "c", "status": "finished", "cleaned": False, "updated": 1},
    }
    assert host.finished_workers() == {"b"}


def test_cleanup_keeps_reasons_and_the_retry_list(host, tmp_path, monkeypatch):
    monkeypatch.setenv("TEMP", str(tmp_path / "no-temp"))
    root = host.cfg.workers_root
    (root / "young" / ".git").mkdir(parents=True)  # held by end(), not idle long enough to be swept
    (root / "half" / "collectors").mkdir(parents=True)  # a delete that stopped half way
    host.st.data["held_reasons"] = {"young": "timed-out", "gone": "failed"}
    host.st.data["delete_failed"] = ["half"]
    report = host.run_cleanup()
    assert report["deleted"] == ["clone:half"]
    assert host.st.data["held_reasons"] == {"young": "timed-out"}
    assert host.st.data["held_clones"] == ["young"] and host.st.data["delete_failed"] == []
    assert "cleanup-done" in host_log(host)


def test_a_sweep_out_of_time_brings_the_next_one_forward(host, tmp_path, monkeypatch):
    import time

    monkeypatch.setenv("TEMP", str(tmp_path / "no-temp"))
    run_temp = host.cfg.workers_root / "tmp" / "core1-1"
    run_temp.mkdir(parents=True)
    old = time.time() - 5 * 86400
    import os
    os.utime(run_temp, (old, old))
    host.cfg.cleanup.sweep_budget_minutes = 0
    report = host.run_cleanup()
    assert report["deferred"] == 1 and run_temp.exists()
    wait = host.st.data["last_cleanup"] + 3600 * host.cfg.cleanup.sweep_hours - time.time()
    assert 800 < wait <= 900


# --- small hosts (capacity; bus-dev #humans-work 30365/30385) --------------------------------------------------------

def capacity_host(tmp_path, shared_bus, monkeypatch, *, installed_gb, commit_limit_gb, given, **res):
    """A host as config.load would make it: the [resources] keys config.toml sets are `given`."""
    from dataclasses import replace

    import workerhost.host as host_mod

    monkeypatch.setattr(host_mod.winapi, "installed_memory_gb", lambda: installed_gb)
    # As on a real host, Copilot is installed: the CI runner has none, and engine-missing would outrank every problem.
    monkeypatch.setattr(host_mod.engines_mod, "resolve", lambda name: "C:\\copilot.exe")
    monkeypatch.setattr(host_mod.winapi, "memory", lambda: {
        "commit_limit": int(commit_limit_gb * resources.GB), "committed": 2 * resources.GB,
        "free_phys": 12 * resources.GB, "total_phys": int(installed_gb * resources.GB)})
    monkeypatch.setattr(resources, "sample", lambda root: resources.Sample(
        int(commit_limit_gb * resources.GB), 2 * resources.GB, 12 * resources.GB, int(installed_gb * resources.GB),
        500 * resources.GB, set()))
    cfg = Config(host_name="alpha", agent_prefix="host-alpha", poll_seconds=0, settle_seconds=0,
                 workers_root=tmp_path / "w", repos={"app-core": "acme/app-core"},
                 allowed_models=["claude-opus-5.5"], home=tmp_path / "home",
                 hosts=[{"agent_name": HOST_A.agent_name, "agent_id": HOST_A.agent_id}],
                 resources_given=frozenset(given))
    cfg.resources = replace(cfg.resources, **res)
    return Host(cfg, bus=shared_bus.client(HOST_A), vault=FakeVault())


def test_a_key_the_config_leaves_out_follows_the_table_and_is_logged(tmp_path, shared_bus, monkeypatch):
    h = capacity_host(tmp_path, shared_bus, monkeypatch, installed_gb=16, commit_limit_gb=18.4, given=set())
    r = h.cfg.resources
    assert (r.max_workers, r.worker_commit_gb, r.min_free_ram_gb, r.guard_free_gb) == (2, 4, 3, 2)
    log = host_log(h)
    assert "resources-chosen key=worker_commit_gb value=4.0 source=table profile=12-24gb installed_gb=16" in log
    lim = hoststatus.build_v2(h.status_facts())["limits"]
    assert lim["profile"] == "12-24gb" and lim["installed_gb"] == 16 and lim["worker_commit_gb"] == 4
    assert lim["chosen"] == dict.fromkeys(("max_workers", "worker_commit_gb", "min_free_ram_gb", "guard_free_gb"),
                                          "table")


def test_a_set_that_can_never_admit_is_said_with_what_would_fit_and_nothing_is_changed(tmp_path, shared_bus,
                                                                                       monkeypatch):
    """The test VM: 8 and 6 written by the old installer, on 16 GB. Kept as they are; the host says why it can't
    work and what would (bus-dev 30385)."""
    keys = {"max_workers", "worker_commit_gb", "min_free_ram_gb", "guard_free_gb"}
    h = capacity_host(tmp_path, shared_bus, monkeypatch, installed_gb=16, commit_limit_gb=18.4, given=keys,
                      max_workers=2, worker_commit_gb=8, min_free_ram_gb=6, guard_free_gb=6)
    assert (h.cfg.resources.worker_commit_gb, h.cfg.resources.min_free_ram_gb) == (8, 6)     # unchanged
    assert "limits-cannot-admit reason=ram installed_gb=16" in host_log(h)
    status = hoststatus.build_v2(h.status_facts())
    # The figures are the host's settings, so they go only in the operator-only problem_detail; problem.text, which
    # every reader sees, stays the fixed sentence (prox-manager 30405).
    assert status["problem"] == {"code": "limits-cannot-admit", "text": hoststatus.PROBLEMS["limits-cannot-admit"]}
    assert status["problem_detail"] == (
        "By estimate, this machine cannot run a worker at its settings: 16 GB installed, about 3 GB used by "
        "Windows at idle, 8 GB reserved per worker, 6 GB to stay free. Settings that fit: 4 GB per worker, 3 GB free.")
    assert ("problem_detail",) in hoststatus.ADMIN_ONLY and "problem_detail" in hoststatus.NEWER_FIELDS
    assert "8 GB" not in status["problem"]["text"] and "16 GB" not in status["problem"]["text"]
    assert status["limits"]["chosen"] == dict.fromkeys(keys, "config")
    assert [e["type"] for e in h.log.events.load()].count("limits-cannot-admit") == 1


def test_the_surfaces_hand_set_limits_are_kept_and_raise_nothing(tmp_path, shared_bus, monkeypatch):
    keys = {"max_workers", "worker_commit_gb", "min_free_ram_gb", "guard_free_gb"}
    h = capacity_host(tmp_path, shared_bus, monkeypatch, installed_gb=16, commit_limit_gb=18.0, given=keys,
                      max_workers=2, worker_commit_gb=4, min_free_ram_gb=6, guard_free_gb=6)
    assert h.cfg.resources.worker_commit_gb == 4 and "limits-cannot-admit" not in host_log(h)
    assert hoststatus.build_v2(h.status_facts())["problem"] is None


def test_a_config_not_loaded_from_a_file_is_never_touched(host):
    assert host.capacity is None and host.cfg.resources.worker_commit_gb == 8
    assert "profile" not in (hoststatus.build_v2(host.status_facts()).get("limits") or {})


class PeakJob(FakeJob):
    def __init__(self, peak):
        self.peak = peak

    def peak_commit_bytes(self):
        return self.peak


def test_each_worker_reports_the_most_memory_it_committed(wip):
    """prox-manager 30364: read before the job closes; a figure that can't be read is left out, never zero."""
    host, origin, clone, run = wip
    run.job = PeakJob(1536 * 1024 * 1024)
    run.code = 0
    host.supervise()
    assert run.session.posts[-1]["peak_commit_mb"] == 1536
    assert "peak_commit_mb=1536" in host_log(host)


def test_a_peak_that_cannot_be_read_is_left_out_not_zero(wip):
    host, origin, clone, run = wip
    run.code = 1                                         # FakeJob has no peak to read
    host.supervise()
    assert "peak_commit_mb" not in run.session.posts[-1]
    assert "peak_commit_mb=-" in host_log(host)

# --- B-89: a Copilot worker that fails because Copilot isn't signed in, or refuses its model -----------------------

def copilot_home(tmp_path, monkeypatch, copilot_log: str, host=None):
    from pathlib import Path

    import workerhost.host as host_mod

    if host is not None:  # Copilot installed, through the host's own signed-out filter (conftest stubs the rest)
        monkeypatch.setattr(host_mod.Host, "available_engines", lambda self: self.without_signed_out(["ghcp"]))
        # Copilot installed, as on a real host: the CI runner has none, so the status would list no ghcp engine.
        monkeypatch.setattr(host_mod.engines_mod, "resolve", lambda name: "C:\\copilot.exe")

    home = tmp_path / "copilot-home"
    logs = home / ".copilot" / "logs"
    logs.mkdir(parents=True)
    (logs / "process-1-4242.log").write_text(copilot_log, encoding="utf-8")   # this worker's Copilot: pid 4242
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))


def test_a_copilot_worker_that_is_not_signed_in_is_named_and_the_engine_stops(wip, tmp_path, monkeypatch):
    """The Surface, 30 Nov 2026: every task failed in five seconds with exit code 1 and nothing said why."""
    from workerhost import hoststatus

    host, origin, clone, run = wip
    copilot_home(tmp_path, monkeypatch, host=host, copilot_log="[WARNING] failed to load the SDK session model catalog "
                                        '{"error":"GenericFailure, Session was not created with authentication info"}\n')
    # Copilot telling the user it has no sign-in: the evidence (the catalog warning alone is in healthy sessions too).
    run.log.write_text('Execution failed: Model "claude-opus-5.5" is not available.\n'
                       "Saved sign-in could not be read from credential storage.\n", encoding="utf-8")
    run.proc = SimpleNamespace(pid=4242)
    run.code = 1
    host.supervise()
    body = run.session.posts[-1]
    assert body["type"] == "failed" and body["failure"] == "engine-sign-in" and body["failure_model"] == "claude-opus-5.5"
    assert "engine-refused" in host_log(host) and "reason=engine-sign-in" in host_log(host)
    assert "ghcp" not in host.available_engines()
    ghcp = [e for e in host.status_facts().engines if e["name"] == "ghcp"][0]
    assert ghcp["signed_in"] is False and ghcp["usable"] is False
    assert hoststatus.build(host.status_facts())["problem"]["code"] == "sign-in-needed"


def test_one_refused_model_fails_only_that_task(wip, tmp_path, monkeypatch):
    host, origin, clone, run = wip
    copilot_home(tmp_path, monkeypatch, "[INFO] signed in, catalog loaded\n", host=host)
    run.log.write_text('Execution failed: Model "gpt-9" is not available.\n', encoding="utf-8")
    run.code = 1
    host.supervise()
    body = run.session.posts[-1]
    assert body["failure"] == "engine-model" and body["failure_model"] == "gpt-9"
    assert "ghcp" in host.available_engines()                     # the engine stays usable


def test_a_copilot_sign_in_that_succeeds_makes_it_usable_again(host):
    host.ghcp_signed_out = True
    host.signins.current = SimpleNamespace(tool="copilot", state="done")
    host.copilot_signed_in_again()
    assert not host.ghcp_signed_out and "engine-usable engine=ghcp reason=signed-in" in host_log(host)


def test_an_ordinary_failure_names_nothing(wip, tmp_path, monkeypatch):
    host, origin, clone, run = wip
    copilot_home(tmp_path, monkeypatch, "", host=host)
    run.log.write_text("tests failed\n", encoding="utf-8")
    run.code = 1
    host.supervise()
    assert "failure" not in run.session.posts[-1] and "ghcp" in host.available_engines()


def test_another_workers_copilot_log_never_decides_this_run(wip, tmp_path, monkeypatch):
    """prox-manager 30446: only this attempt's own Copilot log counts. Another worker's log says it isn't signed in,
    but this worker's (pid 4242) has no such words: only the worker log decides, and it names one model."""
    host, origin, clone, run = wip
    copilot_home(tmp_path, monkeypatch, "[INFO] catalog loaded\n", host=host)
    from pathlib import Path
    (Path.home() / ".copilot" / "logs" / "process-2-9999.log").write_text(
        "Session was not created with authentication info\n", encoding="utf-8")
    run.log.write_text('Execution failed: Model "gpt-9" is not available.\n', encoding="utf-8")
    run.proc = SimpleNamespace(pid=4242)
    run.code = 1
    host.supervise()
    assert run.session.posts[-1]["failure"] == "engine-model" and "ghcp" in host.available_engines()


def test_a_sign_in_block_lets_one_task_through_after_half_an_hour(host, monkeypatch):
    """A sign-in made by hand at the machine (the Surface can't take a signed command) restores Copilot without a
    restart: after GHCP_RETRY_SECONDS one task is let through (prox-manager 30446)."""
    import workerhost.host as host_mod

    host.ghcp_signed_out, host.ghcp_signed_out_at = True, 1000.0
    monkeypatch.setattr(host_mod.time, "time", lambda: 1000.0 + host_mod.GHCP_RETRY_SECONDS - 1)
    assert host.without_signed_out(["ghcp", "claude"]) == ["claude"]
    monkeypatch.setattr(host_mod.time, "time", lambda: 1000.0 + host_mod.GHCP_RETRY_SECONDS)
    assert host.without_signed_out(["ghcp", "claude"]) == ["ghcp", "claude"]
    assert "engine-usable engine=ghcp reason=retry" in host_log(host)


S_OLD, S_NEW, S_OTHER = ("11111111-2222-4333-8444-%012d" % n for n in (1, 2, 3))
C1 = {"agent_id": "c1", "agent_name": "coord-one"}
C2 = {"agent_id": "c2", "agent_name": "coord-two"}


def resume_records(host, monkeypatch, ok=(S_OLD, S_NEW), retask_by=C1):
    """Two earlier tasks of worker core9 (Claude) from coordinator C1, one of another worker; sessions in `ok` ran in
    core9's clone. The re-task's own record holds who tasked it, as reserve() writes it."""
    from workerhost import engines
    monkeypatch.setattr(engines, "claude_session_ok", lambda sid, clone: sid in ok and clone.name == "core9")
    host.st.data["tasks"].update({
        "t-old": {"worker": "core9", "engine": "claude", "session_id": S_OLD, "launched_at": 100.0, "coordinator": C1},
        "t-new": {"worker": "core9", "engine": "claude", "session_id": S_NEW, "launched_at": 200.0, "coordinator": C1},
        "t-else": {"worker": "core7", "engine": "claude", "session_id": S_OTHER, "launched_at": 300.0,
                   "coordinator": C1},
        "t-retask": {"worker": "core9", "status": "claiming", "coordinator": retask_by},
    })


def test_a_re_task_with_resume_continues_this_workers_last_session(host, monkeypatch):
    """busdev-bus1 (prox-manager 30856): a coordinator's re-task has a NEW task_id, and resume must still find the
    worker's own last session (coordinator-guide), not start afresh and then refuse its held clone as dirty."""
    resume_records(host, monkeypatch)
    assert host._session_for("t-retask", "core9", "claude", True, True, None) == (S_NEW, True)


def test_a_resume_never_continues_another_coordinators_session(host, monkeypatch):
    """prox-manager 30894, u64-security 30865: a held session holds its coordinator's work. The coordinator is the
    host's own record of who tasked each task."""
    resume_records(host, monkeypatch, retask_by=C2)
    assert host._session_for("t-retask", "core9", "claude", True, True, None)[1] is False
    resume_records(host, monkeypatch, retask_by=None)
    assert host._session_for("t-retask", "core9", "claude", True, True, None)[1] is False


def test_a_resume_never_takes_another_workers_or_another_engines_session(host, monkeypatch):
    resume_records(host, monkeypatch, ok=(S_OLD, S_NEW, S_OTHER))
    host.st.data["tasks"]["t-new"]["engine"] = "ghcp"
    assert host._session_for("t-retask", "core9", "claude", True, True, None) == (S_OLD, True)
    assert host._session_for("t-retask", "core8", "claude", True, True, None)[1] is False


def test_a_resume_skips_a_session_that_did_not_run_in_this_clone(host, monkeypatch):
    resume_records(host, monkeypatch, ok=(S_OLD,))
    assert host._session_for("t-retask", "core9", "claude", True, True, None) == (S_OLD, True)


def test_without_resume_or_any_usable_session_a_new_session_starts(host, monkeypatch):
    resume_records(host, monkeypatch, ok=())
    sid, resume = host._session_for("t-retask", "core9", "claude", True, True, None)
    assert resume is False and sid not in (S_OLD, S_NEW)
    sid, resume = host._session_for("t-retask", "core9", "claude", True, False, None)
    assert resume is False


def test_a_resume_with_no_session_is_refused_before_identity_started_or_clone(host, monkeypatch):
    """B-95 (bus-dev 30859, u64-security 30865, prox-manager 30894): refused with a reason that says why, before any
    identity is named, minted or released, before "started", and with the clone untouched."""
    from workerhost import launcher
    resume_records(host, monkeypatch, ok=())
    touched, posts = [], []
    monkeypatch.setattr(host, "task_agent", lambda *a: touched.append("name-identity"))
    monkeypatch.setattr(host, "release_identity", lambda *a: touched.append("release-identity"))
    monkeypatch.setattr(host, "_launch", lambda *a: touched.append("launch"))
    monkeypatch.setattr(launcher, "prepare_clone", lambda *a, **k: touched.append("clone"))
    plan = SimpleNamespace(resume=False, resume_wanted=True, project="p")
    monkeypatch.setattr(host, "_launch_plan", lambda p, sid: plan)
    session = SimpleNamespace(post=lambda kind, **k: posts.append((kind, k.get("reason"))))
    Host.start(host, SimpleNamespace(task={"worker": "core9", "task_id": "t-retask"}, session=session))  # the real one
    assert touched == [] and posts == [("failed", "no-session")]
    assert host.st.data["tasks"]["t-retask"]["status"] == "failed"


def test_a_planted_git_setting_holds_the_clone_runs_no_git_and_is_reported(wip, tmp_path, monkeypatch):
    """B-98 (u64-security 31186, 31231): a worker that plants core.fsmonitor finishes; the host runs no git in that
    clone, holds it as unsafe-config, says clone: held, and logs clone-unsafe-config (an event) with the key's name."""
    host, origin, clone, run = wip
    canary = tmp_path / "RAN-AS-HOST"
    plant = tmp_path / "plant.sh"
    plant.write_text(f"#!/bin/sh\necho ran >> '{canary.as_posix()}'\nexit 1\n", newline="\n")
    git(clone, "config", "core.fsmonitor", plant.as_posix())
    seen = []
    real_run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda cmd, *a, **k: seen.append(cmd) or real_run(cmd, *a, **k))
    run.code = 0
    host.supervise()
    body = run.session.posts[-1]
    assert body["type"] == "finished" and body["clone"] == "held"
    assert git_calls_in(clone, seen) == []
    assert host.held_reasons().get("core14") == "unsafe-config"
    log = host_log(host)
    assert "clone-unsafe-config worker=core14 reason=fsmonitor key=core.fsmonitor" in log
    assert plant.as_posix() not in log and not canary.exists()


def test_a_refused_model_with_the_healthy_sessions_warnings_never_blocks_the_engine(wip, tmp_path, monkeypatch):
    """The test VM, 2 Dec 2026: a task for "gpt-5.5" (not offered there) logged Copilot's routine catalog and policy
    lines, was taken as signed out, and blocked Copilot on the host for half an hour though it worked."""
    host, origin, clone, run = wip
    copilot_home(tmp_path, monkeypatch, host=host, copilot_log=(
        "[INFO] [managedSettings] server policy fetch skipped: no authenticated GitHub host available\n"
        "[WARNING] failed to load the SDK session model catalog "
        '{"error":"GenericFailure, Session was not created with authentication info"}\n'))
    run.log.write_text('Execution failed: Model "gpt-5.5" is not available.\n', encoding="utf-8")
    run.proc = SimpleNamespace(pid=4242)
    run.code = 1
    host.supervise()
    body = run.session.posts[-1]
    assert body["failure"] == "engine-model" and body["failure_model"] == "gpt-5.5"
    assert "ghcp" in host.available_engines() and not getattr(host, "ghcp_signed_out", False)


class BrowserJob(FakeJob):
    def __init__(self, ids):
        self.ids = ids

    def process_ids(self):
        return list(self.ids)


def test_a_worker_starting_a_browser_is_logged_once_as_browser_started(host, tmp_path, monkeypatch):
    """u64-security 37538: the host warns (warn only) when a worker's job holds a browser, once per task per browser,
    naming only the worker and a fixed code."""
    from workerhost import winapi

    images = {11: r"C:\Program Files\Git\cmd\git.exe", 12: r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"}
    monkeypatch.setattr(winapi, "process_image", lambda pid: images.get(pid, ""))
    monkeypatch.setattr(winapi, "process_modules", lambda pid: {"kernel32.dll"})
    run = FakeRun("core14", TASK, tmp_path, code=None)
    run.job = BrowserJob([11])
    host.runs[TASK] = run
    host.supervise()
    assert "browser-started" not in host_log(host)
    run.job.ids += [12, 13]
    images[13] = images[12]
    host.supervise()
    host.supervise()
    log = host_log(host)
    assert log.count("browser-started") == 1
    assert "browser-started worker=core14 code=msedge" in log
    assert run.killed is False                                       # warn only


def test_a_run_whose_job_cant_list_its_processes_is_left_alone(host, tmp_path):
    run = FakeRun("core14", TASK, tmp_path, code=None)               # FakeJob has no process_ids
    host.runs[TASK] = run
    host.supervise()
    assert "browser-started" not in host_log(host)
