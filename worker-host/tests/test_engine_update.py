"""A dedicated host and the machine's engine updater (workerhost/engineupdate.py; #humans 29443-29445): it closes
admission while the marker is fresh, turns each new outcome into a host event once, takes Copilot's state from it, and
never runs winget itself."""
from __future__ import annotations

import json
import os
import time

import pytest

from workerhost import engineupdate, hostevents


def result(tmp_path, written_at=100, state="done", results=None):
    p = tmp_path / "result.json"
    p.write_text(json.dumps({"v": 1, "day": "2026-11-29", "state": state, "written_at": written_at, "busy": [],
                             "results": results if results is not None else [
                                 {"tool": "ghcp", "outcome": "updated", "before": "1.0.116", "after": "1.0.118",
                                  "reason": None},
                                 {"tool": "claude", "outcome": "failed", "before": "2.1.332", "after": None,
                                  "reason": "publisher-mismatch"}]}), encoding="utf-8")
    return p


def test_a_marker_closes_admission_however_old_and_a_stopped_heartbeat_is_an_interruption(tmp_path):
    """Fail closed (prox-manager #humans 29453, u64-security 29455): only the updater removes its marker."""
    m = tmp_path / "updating.json"
    assert not engineupdate.marker_present(m) and not engineupdate.marker_interrupted(m)
    m.write_text("{}", encoding="utf-8")
    assert engineupdate.marker_present(m) and not engineupdate.marker_interrupted(m)  # a live run, beating
    old = time.time() - engineupdate.STALE_SECONDS - 5
    os.utime(m, (old, old))
    assert engineupdate.marker_present(m) and engineupdate.marker_interrupted(m)  # died part-way: STILL closed
    old = time.time() - 30 * 24 * 3600
    os.utime(m, (old, old))
    assert engineupdate.marker_present(m)  # no age reopens it


def test_only_a_finished_run_is_read_and_only_what_fits(tmp_path):
    assert engineupdate.read_result(tmp_path / "none.json") is None
    assert engineupdate.read_result(result(tmp_path, state="waiting")) is None
    got = engineupdate.read_result(result(tmp_path, results=[
        {"tool": "ghcp", "outcome": "updated", "before": "1.0.116", "after": "1.0.118"},
        {"tool": "evil", "outcome": "updated"},                                  # not one of ours
        {"tool": "claude", "outcome": "failed", "reason": "Not A Code; rm -rf"},  # free text never passes
        {"tool": "ghcp", "outcome": "updated", "after": "1.0.118; x"}]))
    assert got["results"][0] == {"tool": "ghcp", "outcome": "updated", "before": "1.0.116", "after": "1.0.118",
                                 "reason": None}
    assert got["results"][1]["reason"] == "unknown" and got["results"][2]["after"] is None and len(got["results"]) == 3


def test_the_events_fit_the_contract_the_bus_holds():
    up = hostevents.make("tool-updated", code="ghcp", tool_version="1.0.118")
    failed = hostevents.make("tool-update-failed", code="claude", reason="publisher-mismatch")
    assert hostevents.event_problem(up) is None and up["tool_version"] == "1.0.118"
    assert hostevents.event_problem(failed) is None and failed["reason"] == "publisher-mismatch"
    assert "tool_version" not in hostevents.make("tool-updated", code="ghcp", tool_version="1.0.118; x")
    # and the log lines the host writes become them
    assert hostevents.SIMPLE["tool-updated"] == ("tool-updated", {"code": "tool", "tool_version": "version"})


@pytest.fixture
def dedicated(tmp_path, monkeypatch):
    from conftest import HOST_A, FakeVault, SharedBus
    from workerhost import engines as engines_mod
    from workerhost import ghcp, resources
    from workerhost.config import Config
    from workerhost.host import Host

    monkeypatch.setattr(resources, "sample", lambda root: None)
    monkeypatch.setattr(engines_mod, "resolve", lambda name: "C:\\bin\\copilot.exe")
    monkeypatch.setattr(ghcp, "version", lambda exe, run=None: "1.0.118")
    folder = tmp_path / "engine-update"
    folder.mkdir()
    monkeypatch.setattr(engineupdate, "folder", lambda: folder)
    h = Host(Config(host_name="box1", agent_prefix="host-box1", home=tmp_path / "home", workers_root=tmp_path / "w",
                    dedicated_account=True), bus=SharedBus().client(HOST_A), vault=FakeVault())
    h.pins = {"host": HOST_A, "coordinator": HOST_A}
    logged = []
    h.log = lambda event, **k: logged.append((event, k))
    return h, folder, logged


def test_a_dedicated_host_takes_no_task_while_the_machine_updates_its_tools(dedicated):
    h, folder, logged = dedicated
    assert not h.machine_updating_engines() and h.reported_state() != "maintenance"
    (folder / "updating.json").write_text("{}", encoding="utf-8")
    assert h.resource_verdict() == ("maintenance", {}) and h.reported_state() == "maintenance"
    from workerhost import hoststatus

    facts = h.status_facts()
    assert not facts.engine_update_interrupted  # a live run: closed, but no problem
    old = time.time() - engineupdate.STALE_SECONDS - 5
    os.utime(folder / "updating.json", (old, old))
    facts = h.status_facts()
    assert facts.engine_update_interrupted and hoststatus.problem_of(facts) == "engine-update-interrupted"
    assert h.resource_verdict() == ("maintenance", {})  # and still takes nothing
    h.cfg.dedicated_account = False  # a host on a shared account updates its own per-user tools as before
    assert not h.machine_updating_engines() and h.reported_state() != "maintenance"


def tick(h):
    h.engine_checked = 0.0
    h.engine_update_tick()


def test_a_result_already_there_at_the_first_look_is_history_not_news(dedicated, monkeypatch):
    """The test VM, 29 Nov: a host upgraded to code that reads the updater replayed an old failure as new, and the
    failure took its only engine offline. Now the first look only notes what is there."""
    from workerhost import ghcp

    h, folder, logged = dedicated
    monkeypatch.setattr(ghcp, "version", lambda exe, run=None: None)  # would make Copilot unusable, if it were read
    result(folder, written_at=100, results=[{"tool": "ghcp", "outcome": "failed", "reason": "winget-failed"}])
    tick(h)
    assert logged == [] and h.ghcp_ok is None and h.st.data["engine_result_at"] == 100
    tick(h)
    assert logged == []  # and never later either
    result(folder, written_at=200, results=[{"tool": "ghcp", "outcome": "current", "before": "1.0.116",
                                              "after": "1.0.116", "reason": None}])
    tick(h)
    assert h.ghcp_ok is True  # a run that finishes after the first look is read


def test_a_run_that_finishes_while_a_known_host_is_down_is_still_reported(dedicated):
    """prox-manager 29596: only a host's FIRST look is history. What it has seen is in its state on disk, so a host
    that restarts (an update, a crash, a reboot) still reports a run that finished while it was down."""
    from conftest import HOST_A, FakeVault, SharedBus
    from workerhost.host import Host

    h, folder, logged = dedicated
    result(folder, written_at=100, results=[{"tool": "ghcp", "outcome": "failed", "reason": "winget-failed"}])
    tick(h)
    assert logged == []  # the first look: history
    # The host stops; the updater finishes a run; the host starts again from the same home.
    result(folder, written_at=200, results=[{"tool": "ghcp", "outcome": "failed", "reason": "publisher-mismatch"}])
    again = Host(h.cfg, bus=SharedBus().client(HOST_A), vault=FakeVault())
    again.pins = h.pins
    seen = []
    again.log = lambda event, **k: seen.append((event, k))
    tick(again)
    assert seen == [("tool-update-failed", {"tool": "ghcp", "reason": "publisher-mismatch"})]
    tick(again)
    assert len(seen) == 1  # and only once
    third = Host(h.cfg, bus=SharedBus().client(HOST_A), vault=FakeVault())
    third.log = lambda event, **k: seen.append((event, k))
    tick(third)
    assert len(seen) == 1  # a restart after it was reported doesn't report it again


def test_the_first_look_with_no_result_yet_reports_the_first_run(dedicated):
    h, folder, logged = dedicated
    tick(h)
    assert h.st.data["engine_result_at"] == 0 and logged == []
    result(folder, written_at=50)
    tick(h)
    assert ("tool-updated", {"tool": "ghcp", "version": "1.0.118", "previous": "1.0.116"}) in logged


def test_a_failed_update_keeps_copilot_only_if_this_account_can_run_it(dedicated, monkeypatch):
    """u64-security 29593, prox-manager 29594: a finished run left the old program checked or restored, so a failure
    is no reason to go offline, but only if the host's own account can still run it."""
    from workerhost import ghcp

    h, folder, logged = dedicated
    tick(h)
    result(folder, written_at=200, results=[{"tool": "ghcp", "outcome": "failed", "reason": "publisher-mismatch"}])
    tick(h)
    assert ("tool-update-failed", {"tool": "ghcp", "reason": "publisher-mismatch"}) in logged
    assert h.ghcp_ok is True and h.ghcp_version == "1.0.118"  # restored, checked, and it runs as this account
    monkeypatch.setattr(ghcp, "version", lambda exe, run=None: None)
    result(folder, written_at=300, results=[{"tool": "ghcp", "outcome": "failed", "reason": "winget-failed"}])
    tick(h)
    assert h.ghcp_ok is False  # it doesn't run as this account: no Copilot work
    monkeypatch.setattr(ghcp, "version", lambda exe, run=None: "1.0.118")
    result(folder, written_at=400, results=[{"tool": "ghcp", "outcome": "failed", "reason": "restore-failed"}])
    tick(h)
    assert h.ghcp_ok is False  # never in a finished run, and refused anyway
    result(folder, written_at=500, results=[{"tool": "ghcp", "outcome": "updated", "before": "1.0.116",
                                              "after": "1.0.118", "reason": None}])
    monkeypatch.setattr(ghcp, "version", lambda exe, run=None: None)
    tick(h)
    assert h.ghcp_ok is False  # updated, but it doesn't run as this account


def test_each_new_outcome_is_logged_once_and_sets_copilots_state(dedicated, tmp_path):
    h, folder, logged = dedicated
    tick(h)  # the first look: no result yet
    result(folder, written_at=200)
    tick(h)
    assert ("tool-updated", {"tool": "ghcp", "version": "1.0.118", "previous": "1.0.116"}) in logged
    assert ("tool-update-failed", {"tool": "claude", "reason": "publisher-mismatch"}) in logged
    assert h.ghcp_ok is True and h.ghcp_version == "1.0.118"
    logged.clear()
    h.engine_checked = 0.0
    h.engine_update_tick()
    assert logged == []  # the same run is never reported twice
    result(folder, written_at=300, results=[{"tool": "ghcp", "outcome": "failed", "reason": "winget-failed"}])
    h.engine_checked = 0.0
    h.engine_update_tick()
    # a failed update left the old program in place, and it runs as this account: keep working on it
    assert logged == [("tool-update-failed", {"tool": "ghcp", "reason": "winget-failed"})] and h.ghcp_ok is True


def test_the_window_runs_the_hosts_own_update_only_on_a_shared_account(dedicated, monkeypatch):
    from workerhost import host as host_mod

    h, folder, logged = dedicated
    calls = []
    h.update_ghcp = lambda: calls.append("own")
    h.engine_update_tick = lambda: calls.append("machine")
    h.in_window = lambda: True
    h.ghcp_tick(time.time())
    assert calls == ["machine"]  # dedicated: read the machine's updater, never run its own
    h.cfg.dedicated_account = False
    calls.clear()
    h.ghcp_tick(time.time())
    assert calls == ["own"] and h.st.data["ghcp_attempt"] > 0
    calls.clear()
    h.ghcp_tick(time.time())
    assert calls == []  # not again before retry_minutes
    h.st.data["ghcp_attempt"] = 0
    h.runs = {"w1": object()}
    h.ghcp_tick(time.time())
    assert calls == [] and logged[-1] == ("ghcp-deferred", {"reason": "workers-running"})
    h.runs = {}
    h.st.data["last_ghcp_day"] = host_mod.datetime.now().strftime("%Y-%m-%d")
    h.st.data["ghcp_attempt"] = 0
    h.ghcp_tick(time.time())
    assert calls == []  # once a day
    h.update_when_idle = True
    h.ghcp_tick(time.time())
    assert calls == ["own"] and h.update_when_idle is False  # `wh update-ghcp`, when idle


def test_a_dedicated_host_never_runs_winget_itself(dedicated, monkeypatch):
    from workerhost import ghcp

    h, folder, logged = dedicated
    monkeypatch.setattr(ghcp, "update", lambda *a, **k: pytest.fail("a dedicated host ran winget"))
    h.update_ghcp()
    assert logged == [("ghcp-update-skipped", {"reason": "machine-task"})]



# --- B-104 part 2, P1: the machine's check of this host's code -----------------------------------------------------

def _app_check(folder, hosts, at=1000):
    (folder / "app-check.json").write_text(json.dumps({"v": 1, "written_at": at, "hosts": hosts}), encoding="utf-8")


def test_the_app_check_is_read_strictly(tmp_path):
    f = tmp_path / "app-check.json"
    f.write_text(json.dumps({"v": 1, "written_at": 7, "hosts": {
        "sbworker": {"state": "failed", "reason": "tree-mismatch", "serial": 29, "highest": 29},
        "other": {"state": "ok", "reason": None, "serial": 28},
        "odd": {"state": "fine"}, "../x": {"state": "ok"},
        "made": {"state": "failed", "reason": "made-up; rm -rf", "serial": "x"}}}), encoding="utf-8")
    got = engineupdate.read_app_check(f)
    assert got == {"written_at": 7, "hosts": {
        "sbworker": {"state": "failed", "reason": "tree-mismatch", "serial": 29},
        "other": {"state": "ok", "reason": None, "serial": 28},
        "made": {"state": "failed", "reason": None, "serial": 0}}}
    f.write_text("not json", encoding="utf-8")
    assert engineupdate.read_app_check(f) is None


def test_the_host_reports_the_machine_check_once_per_change(dedicated):
    from workerhost import hoststatus
    h, folder, logged = dedicated
    name = h.cfg.home.name
    _app_check(folder, {name: {"state": "ok", "reason": None, "serial": 29}})
    h.app_check_tick()
    assert logged == [("system-check", {"state": "ok", "serial": 29})] and not h.system_check_failed()
    h.app_check_read = 0
    h.app_check_tick()
    assert len(logged) == 1   # nothing new: not logged again
    _app_check(folder, {name: {"state": "failed", "reason": "tree-mismatch", "serial": 29}}, at=5000)
    h.app_check_read = 0
    h.app_check_tick()
    assert logged[-1] == ("self-check-failed", {"reason": "system-tree-mismatch", "detail": "machine-check",
                                                "enforced": False, "serial": 29})
    assert h.system_check_failed() and hoststatus.problem_of(h.status_facts()) == "self-check-failed"
    event = hostevents.make("self-check-failed", reason="system-tree-mismatch")
    assert hostevents.event_problem(event) is None   # the bus's own forms take the reason
    h.app_check_read = 0
    h.app_check_tick()
    assert len(logged) == 2   # the same failure isn't raised again every minute


def test_only_a_dedicated_host_reads_the_machine_check(dedicated):
    h, folder, logged = dedicated
    _app_check(folder, {h.cfg.home.name: {"state": "failed", "reason": "tree-mismatch", "serial": 1}})
    h.cfg.dedicated_account = False
    h.app_check_tick()
    assert logged == [] and not h.system_check_failed()
