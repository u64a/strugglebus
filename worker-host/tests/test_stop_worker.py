"""B-101: stop-worker, a signed command that ends ONE running task as an operator (u64-security 31466, prox-manager
31469, Chris's design 31463); and max_minutes, a task's own shorter time limit (Darkstar 31464, bus-dev 31472)."""
from __future__ import annotations

import time

import pytest

from conftest import task_body
from test_host import TASK, FakeRun, host, host_log, wip  # noqa: F401  (fixtures)
from workerhost import commands as commands_mod
from workerhost import hoststatus, validate

SEQ = 2000077


class LiveRun(FakeRun):
    """A worker that runs until killed; `dies` False models a Job that won't end."""

    def __init__(self, *a, dies=True, **k):
        super().__init__(*a, **k)
        self.code, self.dies = None, dies

    def poll(self):
        return -1 if (self.killed and self.dies) else self.code


@pytest.fixture
def live(wip, tmp_path):
    host, origin, clone, _ = wip
    run = LiveRun("core14", TASK, tmp_path)
    host.runs[TASK] = run
    host.st.set_task(TASK, status="started", worker="core14", session_id="none", launched_at=1764550000.73)
    return host, run


def stop(host, run, **override):
    fields = {"task_id": TASK, "worker": run.worker, "launched_at": host.launched_second(TASK, run), **override}
    host.run_command("stop-worker", "a" * 32, fields, seq=SEQ)


def test_an_exact_match_is_killed_and_ends_as_an_operator_interruption_with_the_clone_held(live):
    host, run = live
    stop(host, run)
    body = run.session.posts[-1]
    assert run.killed and TASK not in host.runs
    assert body["type"] == "interrupted" and body["cause"] == "operator" and body["clone"] == "held"
    rec = host.st.data["tasks"][TASK]
    assert rec["status"] == "interrupted" and rec["by_stop"] is True  # by_stop: never resumed automatically
    assert f"worker-stopped worker=core14 seq={SEQ} reason=operator" in host_log(host)


def test_launched_at_is_the_floor_of_what_was_stored_and_the_status_row_reports_the_same_integer(live):
    """u64-security 31476: one function for both, or every stop would be a mismatch."""
    host, run = live
    assert host.launched_second(TASK, run) == 1764550000
    row = next(r for r in host.status_facts().running if r["task_id"] == TASK)
    assert row["launched_at"] == 1764550000 and row["worker"] == "core14"
    stop(host, run, launched_at=row["launched_at"])
    assert run.killed


@pytest.mark.parametrize("override, reason", [
    ({"task_id": "00000000-0000-4000-8000-000000000000"}, "not-running"),
    ({"worker": "core15"}, "mismatch"),                     # a name since reused, or the wrong row
    ({"launched_at": 1764550001}, "mismatch"),              # the same name and task id, another launch
])
def test_anything_but_the_exact_running_task_is_refused_and_nothing_is_touched(live, override, reason):
    host, run = live
    with pytest.raises(commands_mod.Refused) as e:
        stop(host, run, **override)
    assert e.value.reason == reason
    assert not run.killed and TASK in host.runs and run.session.posts == []


def test_a_worker_that_ended_on_its_own_meanwhile_ends_normally_and_the_stop_is_not_running(live):
    """prox-manager 31469: a stop never takes credit for, or changes, a task that finished in the gap."""
    host, run = live
    run.code = 0
    with pytest.raises(commands_mod.Refused) as e:
        stop(host, run)
    assert e.value.reason == "not-running" and not run.killed
    assert run.session.posts[-1]["type"] == "finished" and "worker-stopped" not in host_log(host)


def test_a_job_that_will_not_end_is_kill_failed_and_nothing_is_reported_as_stopped(live, monkeypatch):
    host, _ = live
    run = LiveRun("core14", TASK, host.cfg.home, dies=False)
    host.runs[TASK] = run
    monkeypatch.setattr(type(host), "STOP_WAIT_SECONDS", 0.3)
    with pytest.raises(commands_mod.Refused) as e:
        stop(host, run)
    assert e.value.reason == "kill-failed" and TASK in host.runs
    assert "worker-stopped" not in host_log(host) and run.session.posts == []


def test_a_second_stop_for_the_same_task_is_not_running(live):
    host, run = live
    stop(host, run)
    with pytest.raises(commands_mod.Refused) as e:
        stop(host, run)
    assert e.value.reason == "not-running"
    assert host_log(host).count("worker-stopped") == 1


def test_a_refusal_after_the_signature_is_a_command_refused_with_its_reason(live, monkeypatch):
    """The command passed every signature check, then found nothing to stop: refused, recorded, and an event."""
    host, run = live
    cmd = commands_mod.Command("stop-worker", "b" * 32, 0.0, 0.0, "fp",
                               (("launched_at", 1), ("task_id", "00000000-0000-4000-8000-000000000000"),
                                ("worker", "core14")))
    monkeypatch.setattr(commands_mod, "carried", lambda md: (b"{}", b"sig"))
    monkeypatch.setattr(commands_mod, "check", lambda *a, **k: cmd)
    assert host.handle_command({"seq": SEQ, "metadata": {}}) is True
    assert f"command-refused seq={SEQ} reason=not-running verb=stop-worker" in host_log(host)
    assert host.st.data["last_command"]["result"] == "refused" and not run.killed


@pytest.mark.parametrize("fields, ok", [
    ({"task_id": TASK, "worker": "core14", "launched_at": 1764550000}, True),
    ({"task_id": TASK.upper(), "worker": "core14", "launched_at": 1764550000}, False),
    ({"task_id": TASK, "worker": "core 14", "launched_at": 1764550000}, False),
    ({"task_id": TASK, "worker": "core14", "launched_at": "1764550000"}, False),   # an integer, never a string
    ({"task_id": TASK, "worker": "core14", "launched_at": True}, False),
    ({"task_id": TASK, "worker": "core14"}, False),                                # all three required
])
def test_the_verbs_fields_are_checked_before_anything_runs(fields, ok):
    own = commands_mod.VERB_FIELDS["stop-worker"]
    assert (set(fields) == set(own) and all(check(fields.get(k)) for k, check in own.items())) is ok


# --- the status rows ---------------------------------------------------------------------------------------------

def facts_with(rows):
    return hoststatus.Facts(
        host="h", agent="host-h-host", version="v", serial=1, started_at=0, interval_s=60, reported_state="running",
        account="x", dedicated=True, engines=[{"name": "ghcp", "usable": True, "installed": True}], busy=len(rows),
        max_workers=4, claiming=0, held_clones=0, outbox=0, fleet={}, listed_in_fleet=True, running=rows)


ROW = {"slot": "core14", "engine": "ghcp", "model": "m", "minutes": 3, "task_id": TASK, "worker": "core14",
       "launched_at": 1764550000}


def test_running_rows_carry_the_exact_task_for_operators_only_and_the_worker_name_for_devices_too():
    s = hoststatus.build_v2(facts_with([ROW]))
    row = s["workers"]["running"][0]
    assert (row["task_id"], row["worker"], row["launched_at"]) == (TASK, "core14", 1764550000)
    dev = hoststatus.for_device(s)
    assert all(k not in dev["workers"]["running"][0] for k in hoststatus.ROW_DEVICE_HIDDEN)
    assert dev["workers"]["running"][0]["worker"] == "core14"         # the name is public on the bus already
    assert dev["workers"]["running"][0]["slot"] == "core14"           # the rest of the row is unchanged
    assert hoststatus.has_newer(s)
    old_bus = hoststatus.without_newer(s)
    assert all(k not in old_bus["workers"]["running"][0] for k in hoststatus.ROW_ADMIN_ONLY)


def test_the_buses_own_running_tasks_snapshot_is_what_the_host_makes_and_strips():
    """contracts/host-status/snapshot-v2-running-tasks.json (bus B-101a): every row the bus expects is one the host's
    row builder keeps exactly as it is, and the device view of it has no task id or start time in any row."""
    import json
    from vectors import path
    snap = json.loads(path("host-status", "snapshot-v2-running-tasks.json").read_text(encoding="utf-8"))
    rows = snap["workers"]["running"]
    assert [hoststatus._running_row(r) for r in rows] == rows
    assert any("task_id" in r for r in rows) and any("task_id" not in r for r in rows)   # with and without
    dev = hoststatus.for_device(snap)
    assert all(k not in r for r in dev["workers"]["running"] for k in hoststatus.ROW_DEVICE_HIDDEN)
    assert [r.get("worker") for r in dev["workers"]["running"]] == [r.get("worker") for r in rows]
    assert hoststatus.has_newer(snap)


@pytest.mark.parametrize("bad", [{"task_id": "x"}, {"worker": "a b"}, {"launched_at": 1.5}, {"launched_at": 0}])
def test_a_malformed_row_field_is_left_out_never_sent(bad):
    row = hoststatus.build_v2(facts_with([{**ROW, **bad}]))["workers"]["running"][0]
    assert next(iter(bad)) not in row


# --- max_minutes -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, ok", [(10, True), (330, True), (9, False), (0, False), ("30", False), (30.5, False),
                                       (True, False), (7 * 24 * 60 + 1, False)])
def test_max_minutes_is_a_json_integer_of_ten_or_more(value, ok):
    body = {**task_body(), "max_minutes": value}
    if ok:
        validate._check_task_flags(body)
    else:
        with pytest.raises(validate.ShapeError) as e:
            validate._check_task_flags(body)
        assert str(e.value) == "max_minutes"


def test_max_minutes_only_ever_shortens_the_hosts_limit(live):
    host, run = live
    host.cfg.runtime.max_runtime_hours = 6
    assert host.run_limit_seconds(run) == 6 * 3600
    run.max_minutes = 330
    assert host.run_limit_seconds(run) == 330 * 60
    run.max_minutes = 600                                   # longer than the host's: the host's stands
    assert host.run_limit_seconds(run) == 6 * 3600


def test_a_task_past_its_own_limit_times_out_by_the_ordinary_path(live):
    host, run = live
    run.max_minutes = 10
    run.started = time.time() - 11 * 60
    host.supervise()
    body = run.session.posts[-1]
    assert run.killed and body["type"] == "timed-out" and TASK not in host.runs


# --- a coordinator stopping its own started task (u64-security 31481/31486/31490, prox-manager 31485/31489) ----------

from datetime import datetime, timedelta, timezone  # noqa: E402

from conftest import COORD  # noqa: E402
from workerhost.validate import Pin  # noqa: E402

TASK_SEQ, BOUNDARY = 5000, 6000
OTHER = Pin("22222222-2222-4222-8222-222222222222", "coord-other")


def iso(minutes_ago=0.0):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def owned(live):
    host, run = live
    host.st.set_task(TASK, seq=TASK_SEQ, coordinator={"agent_id": COORD.agent_id, "agent_name": COORD.agent_name})
    host.st.data["running_cancel_boundary"] = BOUNDARY
    return host, run


def cancel(host, seq, by=COORD, stop_started=True, minutes_ago=0.0):
    host.cancel(TASK_SEQ, seq, by, stop_started=stop_started, created_at=iso(minutes_ago))


def refused(host, seq):
    return [line for line in host_log(host).splitlines() if f"command-refused seq={seq} " in line]


def test_c_a_fresh_flagged_cancel_from_the_owner_above_the_boundary_stops_it(owned):
    host, run = owned
    cancel(host, BOUNDARY + 1)
    body = run.session.posts[-1]
    assert run.killed and body["type"] == "interrupted" and body["cause"] == "coordinator"
    assert host.st.data["tasks"][TASK]["by_stop"] is True
    assert f"worker-stopped worker=core14 seq={BOUNDARY + 1} reason=coordinator" in host_log(host)


def test_a_a_cancel_from_before_the_boundary_replayed_by_catch_up_never_stops_it(owned):
    """prox-manager 31485: a pre-upgrade or delayed cancel keeps its pending-only meaning, flag or not."""
    host, run = owned
    cancel(host, BOUNDARY - 5)
    assert not run.killed and "reason=stale" in refused(host, BOUNDARY - 5)[0]


def test_b_a_flagged_cancel_older_than_ten_minutes_never_stops_it(owned):
    host, run = owned
    cancel(host, BOUNDARY + 2, minutes_ago=11)
    assert not run.killed and "reason=stale" in refused(host, BOUNDARY + 2)[0]


def test_d_the_same_cancel_twice_has_no_second_effect_and_no_second_report(owned):
    host, run = owned
    cancel(host, BOUNDARY + 3, stop_started=False)
    cancel(host, BOUNDARY + 3)  # re-delivered, even if it now claimed the flag
    assert not run.killed and len(refused(host, BOUNDARY + 3)) == 1


def test_an_old_style_cancel_of_a_started_task_is_not_pending_and_touches_nothing(owned):
    host, run = owned
    cancel(host, BOUNDARY + 4, stop_started=False)
    assert not run.killed and "reason=not-pending" in refused(host, BOUNDARY + 4)[0]


def test_another_coordinator_can_never_stop_it(owned):
    """The authority is the host's own record against the bus's authenticated sender, never a field."""
    host, run = owned
    cancel(host, BOUNDARY + 5, by=OTHER)
    assert not run.killed and "reason=not-owner" in refused(host, BOUNDARY + 5)[0]


def test_without_a_boundary_running_cancels_are_not_ready(owned):
    host, run = owned
    del host.st.data["running_cancel_boundary"]
    cancel(host, BOUNDARY + 6)
    assert not run.killed and "reason=not-ready" in refused(host, BOUNDARY + 6)[0]


def test_coordinator_stops_are_rate_limited_and_the_count_is_kept_in_state(owned):
    host, run = owned
    host.st.data["stop_counts"] = {f"coordinator:{COORD.agent_id}": [time.time() - 60] * 3}
    cancel(host, BOUNDARY + 7)
    assert not run.killed and "reason=rate-limited" in refused(host, BOUNDARY + 7)[0]
    host.st.data["stop_counts"] = {f"coordinator:{COORD.agent_id}": [time.time() - 3600] * 19}
    cancel(host, BOUNDARY + 8)                        # 19 today, none in 10 minutes: allowed, the 20th
    assert run.killed


def test_operator_stops_are_rate_limited_separately(live):
    host, run = live
    host.st.data["stop_counts"] = {"operator": [time.time() - 30] * 10}
    with pytest.raises(commands_mod.Refused) as e:
        stop(host, run)
    assert e.value.reason == "rate-limited" and not run.killed


def test_a_cancel_of_a_task_not_yet_started_is_unchanged_and_unlimited(owned):
    host, run = owned
    host.st.data["stop_counts"] = {f"coordinator:{COORD.agent_id}": [time.time()] * 50}
    host.runs.clear()
    cancel(host, BOUNDARY + 9)
    assert refused(host, BOUNDARY + 9) == []      # nothing running to stop: the pending path alone, as before


class Bus:
    def __init__(self, newest=None):
        self.newest, self.calls = newest, []

    def newest_seq(self, channel):
        self.calls.append("newest")
        if self.newest is None:
            raise OSError("down")
        return self.newest


def test_the_boundary_is_the_buses_live_newest_seq_read_once_and_kept(live):
    """prox-manager 31489, u64-security 31490: the live high-water mark, never the first seq catch-up delivers."""
    host, _ = live
    host.st.data.pop("running_cancel_boundary", None)
    host.bus = Bus(newest=None)
    host.ensure_running_cancel_boundary()
    assert "running_cancel_boundary" not in host.st.data          # unreadable: stays disabled
    host.bus = Bus(newest=31490)
    host.ensure_running_cancel_boundary()
    host.bus.newest = 99999
    host.ensure_running_cancel_boundary()                         # never moved once set
    assert host.st.data["running_cancel_boundary"] == 31490 and host.bus.calls == ["newest"]
    assert "running-cancel-boundary seq=31490" in host_log(host)


@pytest.mark.parametrize("flag, ok", [(True, True), (False, True), ("true", False), (1, False)])
def test_stop_started_is_a_json_boolean_only(flag, ok):
    obj = {"v": 1, "type": "cancel", "task": 5, "stop_started": flag}
    if ok:
        validate.check_control_fields(obj, None)
    else:
        with pytest.raises(validate.ShapeError):
            validate.check_control_fields(obj, None)
