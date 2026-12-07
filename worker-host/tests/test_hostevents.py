"""Host events for the bus's event log (workerhost/hostevents.py; docs/app-host-integration.md section 1b)."""
from __future__ import annotations

import json

import pytest

from workerhost import hostevents

CALLER = "host-box1-host"


def ev(n: int, etype: str, **fields) -> dict:
    """An event with a fixed id and time, so the contract files are the same on every run."""
    return {"id": f"00000000-0000-4000-8000-{n:012d}", "type": etype, "at": f"2026-11-27T04:{n % 60:02d}:00Z", **fields}


GOOD_EVENTS = [
    ev(1, "started"),
    ev(2, "update-found", version="2026.11.28"),
    ev(3, "update-failed", version="2026.11.28", reason="selftest-failed"),
    ev(4, "restarted-after-crash", exit_code=1, attempt=2),
    ev(5, "fatal", error="KeyError"),
    ev(6, "task-refused", reason="memory-high"),
    ev(7, "problem-raised", code="disk-low"),
    ev(8, "stopped", reason="drain"),
]


def batch(events, agent=CALLER) -> dict:
    return hostevents.body(agent, events)


# The contract files (contracts/host-events/): one good batch, one of each refusal bus-dev asked for (28850).
VECTORS = {
    "batch-good.json": (batch(GOOD_EVENTS), None),
    "batch-unknown-type.json": (batch([ev(1, "started"), ev(2, "host-hacked")]), "unknown-type"),
    "batch-unknown-field.json": (batch([ev(1, "update-applied", version="2026.11.28", note="x")]), "unknown-field"),
    "batch-free-text.json": (batch([ev(1, "task-refused", reason="refused: disk full on D:")]), "bad-value"),
    "batch-wrong-agent.json": (batch([ev(1, "started")], agent="host-other-host"), "wrong-agent"),
    "batch-21-events.json": (batch([ev(n, "pressure") for n in range(1, 22)]), "too-many-events"),
    # B-88a (bus PR 164): a host whose limits could never admit a first worker, for each of the two reasons.
    "batch-limits-cannot-admit.json": (batch([
        {"id": "00000000-0000-4000-8000-000000000001", "type": "limits-cannot-admit", "at": "2026-11-30T04:01:00Z",
         "reason": "ram"},
        {"id": "00000000-0000-4000-8000-000000000002", "type": "limits-cannot-admit", "at": "2026-11-30T05:01:00Z",
         "reason": "commit"}]), None),    # B-82 (bus PR 158): two refusals in one batch, the second at the shared bound 2^53 - 1; and the fallback with no
    # command_seq at all (left out, never null: a null event field is bad-value).
    "batch-command-refused.json": (batch([
        {"id": "00000000-0000-4000-8000-000000000001", "type": "command-refused", "at": "2026-11-30T04:01:00Z",
         "command_seq": 2000001, "reason": "bad-signature"},
        {"id": "00000000-0000-4000-8000-000000000002", "type": "command-refused", "at": "2026-11-30T05:01:00Z",
         "command_seq": 2 ** 53 - 1, "reason": "bad-signature"}]), None),
    "batch-command-refused-no-seq.json": (batch([
        {"id": "00000000-0000-4000-8000-000000000001", "type": "command-refused", "at": "2026-11-30T04:01:00Z",
         "reason": "bad-signature"},
        {"id": "00000000-0000-4000-8000-000000000002", "type": "command-refused", "at": "2026-11-30T05:01:00Z",
         "reason": "bad-signature"}]), None),
    # B-94 (bus-dev 30797): a sealed GitHub token kept, then Copilot's own sign-in taking over from it (B-93).
    "batch-copilot-signin.json": (batch([
        {"id": "00000000-0000-4000-8000-000000000001", "type": "github-token-stored", "at": "2026-12-01T04:01:00Z"},
        {"id": "00000000-0000-4000-8000-000000000002", "type": "copilot-auth", "at": "2026-12-01T05:01:00Z",
         "code": "device"}]), None),
    # B-98 (u64-security 31231, bus-dev 31243): a clone the host refused to run git in, `reason` a fixed category the
    # host chose (safegit.CATEGORIES), never anything from the clone. The bytes are the bus's own (B-100, PR 195).
    "batch-clone-unsafe-config.json": (batch([
        {"id": "00000000-0000-4000-8000-000000000001", "type": "clone-unsafe-config", "at": "2026-12-01T04:01:00Z",
         "worker": "w01", "reason": "fsmonitor"},
        {"id": "00000000-0000-4000-8000-000000000002", "type": "clone-unsafe-config", "at": "2026-12-01T05:01:00Z",
         "worker": "w02", "reason": "include"}]), None),
    # B-101 (bus B-101a, PR 198): an operator's stop and a coordinator's, each with the bus seq of what asked for it.
    # The bytes are the bus's own.
    "batch-worker-stopped.json": (batch([
        {"id": "00000000-0000-4000-8000-000000000001", "type": "worker-stopped", "at": "2026-12-01T04:01:00Z",
         "worker": "w01", "reason": "operator", "command_seq": 31001},
        {"id": "00000000-0000-4000-8000-000000000002", "type": "worker-stopped", "at": "2026-12-01T05:01:00Z",
         "worker": "Worker_7", "reason": "coordinator", "command_seq": 31002}]), None),
}

# B-104 (bus B-104a, PR 211): the host's check of its own code failed. The bus committed this batch without adding it
# to expected.json (its own test holds the answer), so it is checked here on its own: the host makes the same bytes,
# and its reference check takes them.
SELF_CHECK_BATCH = batch([
    {"id": "00000000-0000-4000-8000-000000000001", "type": "self-check-failed", "at": "2026-12-01T04:01:00Z",
     "reason": "tree-mismatch"},
    {"id": "00000000-0000-4000-8000-000000000002", "type": "self-check-failed", "at": "2026-12-01T05:01:00Z",
     "reason": "signature-invalid"}])


def vector_bytes(data) -> bytes:
    return (json.dumps(data, indent=1, ensure_ascii=True) + "\n").encode("ascii")


def expected() -> dict:
    return {"caller_agent": CALLER,
            "results": {name: {"status": 201 if reason is None else 400, "reason": reason}
                        for name, (_, reason) in VECTORS.items()}}


def contract(name: str) -> bytes:
    from vectors import path

    return path("host-events", name).read_bytes()


@pytest.mark.parametrize("name", list(VECTORS) + ["expected.json"])
def test_the_contract_files_are_what_this_test_makes(name):
    want = expected() if name == "expected.json" else VECTORS[name][0]
    assert contract(name) == vector_bytes(want)


@pytest.mark.parametrize("name", list(VECTORS))
def test_the_reference_check_gives_each_vector_its_expected_answer(name):
    data, reason = VECTORS[name]
    assert hostevents.validate_batch(data, CALLER) == reason


def test_every_type_and_field_is_in_the_fixed_lists():
    # 22 agreed in 1b, plus section 4a's 4 device-code sign-in types and claude-token-stored, plus the machine's
    # engine updater's tool-updated and tool-update-failed (#humans 29444), plus command-refused (#humans 30190), plus limits-cannot-admit (#humans-work 30385), plus github-token-stored and
    # copilot-auth (B-94, bus-dev 30797).
    # ... plus clone-unsafe-config (B-98, u64-security 31231), plus worker-stopped (B-101), plus self-check-failed
    # (B-104, bus first as B-104a), plus host-offboarded (B-30 part 2b, bus first as PR 293), plus browser-started
    # (u64-security 37538), plus the five signers-* outcomes (B-121 3a, 37920; bus first as bus 3b).
    assert len(hostevents.TYPES) == 43
    assert all(f in hostevents.FIELDS for fields in hostevents.TYPES.values() for f in fields)


@pytest.mark.parametrize("name, value, ok", [
    ("version", "2026.11.27.3", True), ("version", "manual", True), ("version", "v1; rm", False),
    ("reason", "memory-high", True), ("reason", "Memory High", False), ("reason", "a" * 65, False),
    ("error", "KeyError", True), ("error", "json.JSONDecodeError", True), ("error", "C:\\x", False),
    ("exit_code", -1, True), ("exit_code", "1", False), ("exit_code", True, False),
    ("unknown", "x", False),
])
def test_values_are_of_fixed_kinds_never_free_text(name, value, ok):
    assert hostevents.value_ok(name, value) is ok


def test_make_leaves_out_what_does_not_fit_rather_than_sending_a_refusable_event():
    e = hostevents.make("task-refused", at=1_800_000_000, reason="refused because of C:\\secret", task_id="abc")
    assert set(e) == {"id", "type", "at"} and e["type"] == "task-refused" and e["at"].endswith("Z")
    assert hostevents.make("not-a-type") is None
    assert hostevents.event_problem(e) is None


def test_other_refusals():
    assert hostevents.validate_batch({"v": 1, "agent": CALLER, "events": []}, CALLER) == "bad-batch"
    assert hostevents.validate_batch({"v": 2, "agent": CALLER, "events": [ev(1, "started")]}, CALLER) == "bad-batch"
    assert hostevents.validate_batch(batch([ev(1, "started"), ev(1, "stopped")]), CALLER) == "duplicate-id"
    bad_id = dict(ev(1, "started"), id="not-a-uuid")
    assert hostevents.validate_batch(batch([bad_id]), CALLER) == "bad-id"
    # 20 valid events stay under 4 KB, so only a body padded with something else can pass 16 KB: refused for size.
    padded = dict(ev(1, "started"), note="x" * 17000)
    assert hostevents.validate_batch(batch([padded]), CALLER) == "too-large"
    assert hostevents.validate_batch(batch(GOOD_EVENTS), "host-other-host") == "wrong-agent"


# --- the queue and the tap ---------------------------------------------------------------------------------------

def test_the_queue_is_bounded_and_keeps_update_failures_longest(tmp_path):
    q = hostevents.Queue(tmp_path)
    q.add(hostevents.make("update-failed", version="2026.11.28", reason="selftest-failed"))
    for _ in range(hostevents.QUEUE_MAX + 5):
        q.add(hostevents.make("pressure"))
    events = q.load()
    assert len(events) == hostevents.QUEUE_MAX and events[0]["type"] == "update-failed"


def test_the_queue_gives_at_most_20_per_call_and_removes_what_was_stored(tmp_path):
    q = hostevents.Queue(tmp_path)
    for _ in range(25):
        q.add(hostevents.make("pressure"))
    first = q.first(CALLER)
    assert len(first) == hostevents.MAX_EVENTS and hostevents.validate_batch(batch(first), CALLER) is None
    q.remove({e["id"] for e in first})
    assert len(q.load()) == 5


def test_a_broken_queue_file_never_breaks_logging(tmp_path):
    (tmp_path / hostevents.QUEUE_FILE).write_text("{not json", encoding="utf-8")
    q = hostevents.Queue(tmp_path)
    assert q.load() == []
    q.add(hostevents.make("started"))
    assert [e["type"] for e in q.load()] == ["started"]


def test_the_log_writes_its_line_first_and_queues_only_mapped_events(tmp_path):
    log = hostevents.EventLog(tmp_path / "logs", tmp_path / "state")
    log("host-start", host="box1", channel="worker-hosts", ghcp="1.0.116")
    log("poll", n=3)  # not in the table: a line only
    log("update-failed", version="2026.11.28", reason="selftest-failed", detail="C:\\long\\path")
    log("task-refused", reason="memory-high")
    lines = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "logs").glob("*.log"))
    assert "host-start" in lines and "poll" in lines and "detail=" in lines  # the local log keeps everything
    events = log.events.load()
    assert [e["type"] for e in events] == ["started", "update-failed", "task-refused"]
    assert events[1] == {**events[1], "version": "2026.11.28", "reason": "selftest-failed"} and "detail" not in events[1]


def test_repeating_lines_become_one_event_per_change(tmp_path):
    log = hostevents.EventLog(tmp_path / "logs", tmp_path / "state")
    for _ in range(3):
        log("bus-unreachable")
    log("bus-back")
    log("bus-error", status=503)
    for _ in range(2):
        log("leaf-renew-failed", status=0)
    log("leaf-renewed")
    log("leaf-renew-failed", status=0)
    for _ in range(2):
        log("update-check", status="ok", release="2026.11.28", serial=9, installed="2026.11.27.3", newer=True)
    log("update-check", status="ok", release="2026.11.28", serial=9, installed="2026.11.28", newer=False)
    assert [e["type"] for e in log.events.load()] == [
        "bus-lost", "bus-back", "bus-lost", "leaf-renew-failed", "leaf-renew-failed", "update-found"]


def test_the_supervisor_lines_a_crash_and_a_rollback_but_not_a_planned_restart(tmp_path):
    log = hostevents.EventLog(tmp_path / "logs", tmp_path / "state")
    log("supervisor-restart", reason="updated", exit_code=75, delay=0)
    log("supervisor-restart", exit_code=1, ran_seconds=12, delay=30, attempt=2)
    log("supervisor-rollback", version="2026.11.28", restored=True, failures=3)
    log("ghcp-update", ok=True, before="1.0.1", after="1.0.2")
    log("ghcp-update", ok=False, before="1.0.1", after="1.0.1")
    types = [(e["type"], e.get("exit_code"), e.get("attempt"), e.get("version")) for e in log.events.load()]
    assert types == [("restarted-after-crash", 1, 2, None), ("update-rolled-back", None, None, "2026.11.28"),
                     ("copilot-update-failed", None, None, None)]


def test_an_error_line_becomes_a_fatal_with_the_type_only(tmp_path):
    log = hostevents.EventLog(tmp_path / "logs", tmp_path / "state")
    try:
        raise KeyError("C:\\Users\\me\\secret.txt")
    except KeyError as e:
        log.error("fatal", e)
    (event,) = log.events.load()
    assert event["type"] == "fatal" and event["error"] == "KeyError" and "secret" not in json.dumps(event)


# --- command-refused: one event per refused signed command (u64-security 30190, prox-manager 30189/30191) -------------

def test_two_refusals_before_one_push_are_two_events_in_order_and_a_retry_keeps_their_ids(tmp_path):
    q = hostevents.Queue(tmp_path)
    tap = hostevents.Tap(q)
    tap.on_log("command-refused", {"seq": 30068, "reason": "bad-signature", "verb": "-", "nonce": "-"})
    tap.on_log("command-refused", {"seq": 30071, "reason": "bad-signature", "verb": "-", "nonce": "-"})
    batch = q.first("host-surface-host")
    assert [(e["type"], e["command_seq"], e["reason"]) for e in batch] == [
        ("command-refused", 30068, "bad-signature"), ("command-refused", 30071, "bad-signature")]
    assert hostevents.validate_batch(hostevents.body("host-surface-host", batch), "host-surface-host") is None
    again = q.first("host-surface-host")                  # not acknowledged, so offered again: the very same events
    assert [e["id"] for e in again] == [e["id"] for e in batch]
    q.remove({e["id"] for e in batch})
    assert q.first("host-surface-host") == []


def test_a_command_for_another_host_is_no_event():
    assert hostevents.Tap(hostevents.Queue.__new__(hostevents.Queue))._event(
        "command-refused", {"seq": 5, "reason": "not-this-host"}) is None


@pytest.mark.parametrize("value, ok", [(1, True), (30068, True), (2_000_000, True), (2 ** 53 - 1, True),
                                       (0, False), (-1, False), (2 ** 53, False), ("30068", False), (True, False)])
def test_a_command_seq_is_a_bus_seq_with_no_small_cap(value, ok):
    assert hostevents.value_ok("command_seq", value) is ok


def test_clone_unsafe_config_carries_the_worker_and_a_category_never_the_key():
    """B-98 (bus-dev 31243, prox-manager 31240): the host's log line also names the exact key, which is the worker's
    own text; the event takes only `worker` and `reason`, so the key never reaches the bus or the SIEM."""
    event = hostevents.Tap(hostevents.Queue.__new__(hostevents.Queue))._event(
        "clone-unsafe-config", {"worker": "core14", "reason": "unknown", "key": "evil.key"})
    assert set(event) == {"id", "type", "at", "worker", "reason"}
    assert event["type"] == "clone-unsafe-config" and event["worker"] == "core14" and event["reason"] == "unknown"
    assert "evil" not in json.dumps(event)
    assert "clone-unsafe-config" in hostevents.SECURITY


def test_a_seq_beyond_the_bound_still_sends_the_refusal_never_drops_it():
    """prox-manager 30200: a valid bus seq beyond what the host can send must not lose the refusal itself."""
    event = hostevents.Tap(hostevents.Queue.__new__(hostevents.Queue))._event(
        "command-refused", {"seq": hostevents.SEQ_MAX + 1, "reason": "bad-signature"})
    assert event["type"] == "command-refused" and event["reason"] == "bad-signature" and "command_seq" not in event


def test_the_bus_self_check_failed_batch_is_what_the_host_makes_and_takes():
    assert contract("batch-self-check-failed.json") == vector_bytes(SELF_CHECK_BATCH)
    assert hostevents.validate_batch(SELF_CHECK_BATCH, CALLER) is None


# B-30 part 2b (bus PR 293, 0.2.88): the host carried out its signed offboard. The bus's own bytes; the host makes
# them from the log line's fields and its reference check takes them.
OFFBOARDED = [
    dict(record="3f2c9a1e-5b7d-4c8e-9a10-2b3c4d5e6f70", unsaved_folders=1, unchecked_folders=0, agents_retired=3,
         agents_unconfirmed=0, kv_deleted=4, signed_out=4),
    dict(record="3f2c9a1e-5b7d-4c8e-9a10-2b3c4d5e6f71", unsaved_folders=0, unchecked_folders=2, agents_retired=1,
         agents_unconfirmed=1, kv_deleted=1, signed_out=3, sign_out_failed="copilot"),
]


def test_the_bus_host_offboarded_batch_is_what_the_host_makes_and_takes():
    made = []
    for n, (fields, at) in enumerate(zip(OFFBOARDED, ("2026-12-05T06:00:00Z", "2026-12-05T06:10:00Z")), start=1):
        e = hostevents.make("host-offboarded", **fields)
        e.update(id=f"00000000-0000-4000-8000-{n:012d}", at=at)
        made.append(e)
    assert contract("batch-host-offboarded.json") == vector_bytes(batch(made))
    assert hostevents.validate_batch(batch(made), CALLER) is None


def test_the_bus_browser_started_batch_is_what_the_host_makes_and_takes():
    """u64-security 37538, bus PR 325: worker and a fixed code, nothing else."""
    made = []
    for n, (worker, code, at) in enumerate((("w01", "msedge", "2026-12-07T09:00:00Z"),
                                            ("w02", "other-chromium", "2026-12-07T09:05:00Z")), start=1):
        e = hostevents.make("browser-started", worker=worker, code=code)
        e.update(id=f"00000000-0000-4000-8000-{n:012d}", at=at)
        made.append(e)
    assert contract("batch-browser-started.json") == vector_bytes(batch(made))
    assert hostevents.validate_batch(batch(made), CALLER) is None


def test_the_host_log_line_becomes_browser_started_with_only_worker_and_code(tmp_path):
    from workerhost import browsers
    log = hostevents.EventLog(tmp_path / "logs", tmp_path / "state")
    for code in sorted(browsers.CODES):
        log("browser-started", worker="core1405", code=code)
    events = log.events.load()
    assert [(e["type"], e["worker"], e["code"]) for e in events] == \
        [("browser-started", "core1405", c) for c in sorted(browsers.CODES)]
    assert all(set(e) == {"id", "type", "at", "worker", "code"} for e in events)
    assert hostevents.validate_batch(hostevents.body(CALLER, events), CALLER) is None
    assert "browser-started" in hostevents.SECURITY             # kept longest when the park is full


def test_the_bus_signers_batch_is_what_the_host_makes_and_takes():
    """B-121 3a/3b (37920, 37947; bus PR 332): the five signers-* outcomes, serial 0 for a refusal before parsing."""
    rows = [("signers-pending", "2026-12-08T09:00:00Z", dict(serial=7, human="operator", wait_minutes=1440)),
            ("signers-applied", "2026-12-09T09:05:00Z", dict(serial=7)),
            ("signers-cancelled", "2026-12-10T09:00:00Z", dict(serial=8, human="chris-breakglass")),
            ("signers-contested", "2026-12-11T09:00:00Z", dict(serial=9, human="alice")),
            ("signers-refused", "2026-12-12T09:00:00Z", dict(serial=10, reason="signature-invalid")),
            ("signers-refused", "2026-12-12T09:05:00Z", dict(serial=0, reason="too-large"))]
    made = []
    for n, (etype, at, fields) in enumerate(rows, start=1):
        e = hostevents.make(etype, **fields)
        e.update(id=f"00000000-0000-4000-8000-{n:012d}", at=at)
        made.append(e)
    assert contract("batch-signers.json") == vector_bytes(batch(made))
    assert hostevents.validate_batch(batch(made), CALLER) is None
