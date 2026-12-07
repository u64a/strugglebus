"""The stored event log: what worker hosts report, and what the bus records about itself."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from strugglebus import audit_feed, bus_events, capabilities, server_log
from strugglebus.maintenance_types import (
    MaintenanceAttempt, MaintenanceError, MaintenancePolicy, MaintenanceStatus,
)
from strugglebus.migrations import LATEST_SCHEMA_VERSION
from strugglebus.routes import mobile_admin
from strugglebus.retention import RetentionSweeper
from strugglebus.update_types import (
    UpdateDiscovery, UpdateError, UpdateObservation, UpdateOperation, UpdatePrepared, UpdateStatus,
)
from test_host_status import HOST, START, Clock, agent_id, hosts, mark  # noqa: F401
from test_mobile_write_path import _auth, surface  # noqa: F401
from test_operator_updates import observed
from test_site_documents import _agent_key

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "host-events"
PINNED = {
    "batch-21-events.json": "fd6829da23ad0ef0b08dcbe31b3e4892552cbd5098c274392d892e20a8a7dac6",
    "batch-free-text.json": "57c7d53c20999b248d6bcd54e7c176d02f7e3b6b588d88490201e66a460cf4d7",
    "batch-good.json": "5c44f56c43fecdef291402af215d66b2ba271a66bddc07561181634c935080ce",
    "batch-unknown-field.json": "1d18126b7320e48773ade472911b546e87ce6f74a7dc6eff2e0791b8c1a24554",
    "batch-unknown-type.json": "0635459985075b2b1347a8bde778a99f2be11f493ce5b1a47a4436e276b46bc5",
    "batch-wrong-agent.json": "7d28fc908d328aabd9b7d19c1940436dd279071a4d9ed79efc3575a8b72b3c9a",
    "expected.json": "a5c9b063253c8bc1d88041caea1816993143fb99e955a5d4f368b815bd07f801",
    "batch-command-refused.json": "012413ab19a99a168420b64f9e6900d203051c4f3f5079410252a9af737a969f",
    "batch-command-refused-no-seq.json": "a3d7674cf69d45b0233ba65125114651ae8d41b93ae5db401a7cbb15a1d218ac",
    "batch-limits-cannot-admit.json": "fc04d1f016dc040cc28086515d53a01bb84775c7487d6f68b457300da7cf1ec1",
    "batch-copilot-signin.json": "7449977f5e5d85005849b23b174f8d72839b86cc4ea7906d2fb168ec53c3b3df",
    "batch-clone-unsafe-config.json": "0f4071ff35df47c70a8ffea09caffd0f9e8ee9785f73d141751835e9b660b64b",
    "batch-worker-stopped.json": "f16dad77406a9be120797ef5112174ec8b5e1664ee9cd47fcb40fae235cf7587",
    "batch-self-check-failed.json": "b2d88c412d034841147f2fee40f898ab4df6b0e82dd5c6bcb9c6066d7e9a0112",
    "batch-app-restored.json": "8d758daa0008a77f1c5854157e4e65e626a5c0a13370d221cdd1952f9de9822b",
    "batch-host-offboarded.json": "77b3a08cf47cdd86f3c1ffc98c1f027d9637a7740de120ab0fb640924fa0b05e",
    "batch-browser-started.json": "054806b367ab0118995a6a0f766c145fdac832e2eee6d0b8c54072232e641f70",
    "batch-signers.json": "a1548f4ef8c384fbd586b58b025232563650e1fd02ec5edae046c709cab50f50",
}
#: Types and fields the bus accepts before the worker host sends them (B-82): the bus is released first.
BUS_FIRST_TYPES = {
    "command-refused", "limits-cannot-admit", "github-token-stored", "copilot-auth", "clone-unsafe-config",
    "worker-stopped", "self-check-failed", "app-restored", "held-by-test-ring", "clock-behind-release",
    "host-offboarded", "browser-started",
    "signers-pending", "signers-applied", "signers-cancelled", "signers-contested", "signers-refused",
}
BUS_FIRST_FIELDS = {
    "command_seq", "worker", "count", "test_host", "outcome", "record", "unsaved_folders",
    "unchecked_folders", "agents_retired", "agents_unconfirmed", "kv_deleted", "signed_out", "sign_outs",
    "sign_out_failed", "serial", "human", "wait_minutes",
}
EVENTS = "/api/hosts/events"
LOG = "/api/mobile/admin/logs"
FULL = "/api/mobile/admin/logs/full"


def contract_bytes(name: str) -> bytes:
    data = (CONTRACTS / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == PINNED[name], name
    return data


def contract(name: str) -> dict:
    return json.loads(contract_bytes(name))


def event(type_name: str = "started", **fields) -> dict:
    return {"id": str(uuid.uuid4()), "type": type_name, "at": "2026-11-27T04:01:00Z", **fields}


def batch(*events: dict, agent: str = HOST) -> dict:
    return {"v": 1, "agent": agent, "events": list(events) or [event()]}


def send(client, key: str, body: object):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    return client.post(EVENTS, content=data, headers={**_auth(key), "Content-Type": "application/json"})


@pytest.fixture
def log(hosts):  # noqa: F811
    """The marked host of ``hosts``, with the event log on the same clock."""
    client, secret, grant, key, target, clock, store, agents = hosts
    client.app.state.event_log = bus_events.BusEventLog(store, clock=clock)
    with sqlite3.connect(store.database_path) as connection:
        # The bus noted its own start; these tests count what they store themselves.
        connection.execute("DELETE FROM bus_events")
    return client, secret, grant, key, target, clock, store, agents


def full(client, secret, grant, **more) -> list[dict]:
    answer = client.post(FULL, json={"grant_secret": grant, **more}, headers=_auth(secret))
    assert answer.status_code == 200, answer.text
    return answer.json()["entries"]


def host_rows(entries: list[dict]) -> list[dict]:
    return [entry for entry in entries if entry["source"] == "host"]


# ---- the host contract ------------------------------------------------------------------------


def test_every_contract_batch_gets_the_answer_the_contract_gives(log) -> None:
    client, _, _, key, _, clock, *_ = log
    expected = contract("expected.json")
    assert expected["caller_agent"] == HOST

    for name, result in expected["results"].items():
        answer = send(client, key, contract_bytes(name))
        assert answer.status_code == result["status"], (name, answer.text)
        if result["reason"] is not None:
            assert answer.json() == {"detail": result["reason"]}, name
        clock.forward(5)


def test_the_good_batch_is_stored_with_the_bus_own_levels_and_time(log) -> None:
    client, secret, grant, key, _, clock, *_ = log

    assert send(client, key, contract_bytes("batch-good.json")).json() == {"stored": 8}

    rows = host_rows(full(client, secret, grant))
    assert [(row["event"], row["level"], row["detail"]) for row in reversed(rows)] == [
        ("started", "info", "at=2026-11-27T04:01:00Z"),
        ("update-found", "info", "version=2026.11.28 at=2026-11-27T04:02:00Z"),
        ("update-failed", "error", "reason=selftest-failed version=2026.11.28 at=2026-11-27T04:03:00Z"),
        ("restarted-after-crash", "warning", "attempt=2 exit_code=1 at=2026-11-27T04:04:00Z"),
        ("fatal", "error", "error=KeyError at=2026-11-27T04:05:00Z"),
        ("task-refused", "warning", "reason=memory-high at=2026-11-27T04:06:00Z"),
        ("problem-raised", "warning", "code=disk-low at=2026-11-27T04:07:00Z"),
        ("stopped", "info", "reason=drain at=2026-11-27T04:08:00Z"),
    ]
    assert {(row["subject"], row["ts"]) for row in rows} == {(HOST, "2026-11-27T04:00:00Z")}


def test_the_bus_and_the_host_agree_on_every_type() -> None:
    """The host's list is the contract; the bus gives each a level and nothing more."""
    import ast

    path = Path(__file__).resolve().parents[2] / "worker-host" / "workerhost" / "hostevents.py"
    if not path.exists():
        pytest.skip("the worker host's source is not beside the bus here")
    # Read, not imported: the host's module belongs to its own package.
    assigned = {
        node.targets[0].id: ast.literal_eval(node.value)
        for node in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id in {"TYPES", "FIELDS"}
    }

    bus_types = {name: fields for name, (fields, _) in bus_events.HOST_TYPES.items()}
    bus_fields = dict(bus_events.HOST_FIELDS)
    # Once the host sends what the bus took first, the two lists are equal again.
    for name in BUS_FIRST_TYPES - set(assigned["TYPES"]):
        del bus_types[name]
    host_first = BUS_FIRST_FIELDS - set(assigned["FIELDS"])
    for name in host_first:
        del bus_fields[name]
    # A field the bus takes first may also be new in a type the host already sends (sign_outs in
    # host-offboarded): until the host sends it, compare that type without it.
    bus_types = {
        name: tuple(field for field in fields if field not in host_first)
        for name, fields in bus_types.items()
    }
    assert bus_types == assigned["TYPES"]
    assert bus_fields == assigned["FIELDS"]
    assert {level for _, level in bus_events.HOST_TYPES.values()} == {"info", "warning", "error"}


@pytest.mark.parametrize("body,reason", [
    ([], "bad-batch"),
    ({"v": 1, "agent": HOST}, "bad-batch"),
    ({"v": 2, "agent": HOST, "events": [event()]}, "bad-batch"),
    ({"v": True, "agent": HOST, "events": [event()]}, "bad-batch"),
    ({"v": 1, "agent": HOST, "events": [event()], "more": 1}, "bad-batch"),
    (batch(agent="host-other-host"), "wrong-agent"),
    ({"v": 1, "agent": HOST, "events": []}, "bad-batch"),
    ({"v": 1, "agent": HOST, "events": "started"}, "bad-batch"),
    ({"v": 1, "agent": HOST, "events": ["started"]}, "duplicate-id"),
    ({"v": 1, "agent": HOST, "events": [event(), "started"]}, "duplicate-id"),
    ({"v": 1, "agent": HOST, "events": [event()] * 2}, "duplicate-id"),
    (batch({**event(), "type": ["x"]}), "unknown-type"),
    (batch({**event(), "id": "not-a-uuid"}), "bad-id"),
    (batch({**event(), "id": 7}), "bad-id"),
    (batch({**event(), "at": "yesterday"}), "bad-at"),
    (batch({"id": str(uuid.uuid4()), "type": "started"}), "bad-at"),
    (batch(event("update-found", version="v1")), "bad-value"),
    (batch(event("restarted-after-crash", exit_code=True)), "bad-value"),
    (batch(event("restarted-after-crash", exit_code=10_000_000)), "bad-value"),
    (batch(event("fatal", error="KeyError: 'secret'")), "bad-value"),
    (batch(event("task-refused", reason="x" * 65)), "bad-value"),
    (batch(event("started", reason="drain")), "unknown-field"),
])
def test_a_batch_that_does_not_fit_is_refused_whole(body, reason) -> None:
    assert bus_events.host_batch_refusal(body, HOST) == reason


# ---- a refused command ------------------------------------------------------------------------


def refused(**fields) -> dict:
    return batch(event("command-refused", **fields))


#: The largest bus number a host may send: 2^53 - 1, held exactly by every reader of the JSON.
MAX_SEQ = 9_007_199_254_740_991


@pytest.mark.parametrize("command_seq", [1, 1_000_001, 30186, MAX_SEQ])
def test_a_refused_command_with_its_bus_number_is_accepted(command_seq) -> None:
    assert bus_events.host_batch_refusal(refused(command_seq=command_seq, reason="bad-signature"), HOST) is None


@pytest.mark.parametrize("fields,reason", [
    ({"command_seq": 0, "reason": "bad-signature"}, "bad-value"),
    ({"command_seq": -1, "reason": "bad-signature"}, "bad-value"),
    ({"command_seq": True, "reason": "bad-signature"}, "bad-value"),
    ({"command_seq": "30186", "reason": "bad-signature"}, "bad-value"),
    ({"command_seq": 30186.0, "reason": "bad-signature"}, "bad-value"),
    ({"command_seq": MAX_SEQ + 1, "reason": "bad-signature"}, "bad-value"),
    ({"command_seq": 2**63, "reason": "bad-signature"}, "bad-value"),
    # A null is refused as a bad value, as a null in every other event field is today.
    ({"command_seq": None, "reason": "bad-signature"}, "bad-value"),
    ({"command_seq": 30186, "reason": "Bad Signature"}, "bad-value"),
    ({"command_seq": 30186, "reason": "bad-signature", "nonce": "abc"}, "unknown-field"),
])
def test_a_refused_command_that_does_not_fit_is_refused(fields, reason) -> None:
    assert bus_events.host_batch_refusal(refused(**fields), HOST) == reason


def test_a_refused_command_may_leave_out_either_field_as_any_event_may() -> None:
    assert bus_events.host_batch_refusal(refused(command_seq=30186), HOST) is None
    assert bus_events.host_batch_refusal(refused(reason="bad-signature"), HOST) is None
    assert bus_events.host_batch_refusal(refused(), HOST) is None
    assert bus_events.host_batch_refusal(batch(event("task-refused")), HOST) is None


def test_a_null_in_any_event_field_is_refused_as_a_bad_value() -> None:
    assert bus_events.host_batch_refusal(batch(event("task-refused", reason=None)), HOST) == "bad-value"
    assert bus_events.host_batch_refusal(batch(event("restarted-after-crash", exit_code=None)), HOST) == "bad-value"


def test_the_bus_number_does_not_loosen_the_int_kind() -> None:
    assert bus_events.host_batch_refusal(batch(event("restarted-after-crash", exit_code=1_000_001)), HOST) == "bad-value"
    assert bus_events._value_fits("seq", 1_000_001) and not bus_events._value_fits("int", 1_000_001)


def test_two_refusals_in_one_batch_are_both_stored_in_order_as_warnings(log) -> None:
    client, secret, grant, key, *_ = log

    assert send(client, key, contract_bytes("batch-command-refused.json")).json() == {"stored": 2}

    rows = host_rows(full(client, secret, grant))
    assert [(row["event"], row["level"], row["detail"]) for row in reversed(rows)] == [
        ("command-refused", "warning", "command_seq=2000001 reason=bad-signature at=2026-11-30T04:01:00Z"),
        ("command-refused", "warning", "command_seq=9007199254740991 reason=bad-signature at=2026-11-30T05:01:00Z"),
    ]


def test_two_refusals_without_a_bus_number_are_both_stored_as_warnings(log) -> None:
    client, secret, grant, key, *_ = log

    assert send(client, key, contract_bytes("batch-command-refused-no-seq.json")).json() == {"stored": 2}

    rows = host_rows(full(client, secret, grant))
    assert [(row["event"], row["level"], row["detail"]) for row in reversed(rows)] == [
        ("command-refused", "warning", "reason=bad-signature at=2026-11-30T04:01:00Z"),
        ("command-refused", "warning", "reason=bad-signature at=2026-11-30T05:01:00Z"),
    ]


def test_the_same_refusal_offered_again_is_stored_once(log) -> None:
    client, secret, grant, key, _, clock, *_ = log
    once = event("command-refused", command_seq=2_000_001, reason="bad-signature")

    assert send(client, key, batch(once)).json() == {"stored": 1}
    clock.forward(3600)
    assert send(client, key, batch(once)).json() == {"stored": 0}

    assert [row["event"] for row in host_rows(full(client, secret, grant))] == ["command-refused"]


# ---- limits that could never admit a worker ---------------------------------------------------


def cannot_admit(**fields) -> dict:
    return batch(event("limits-cannot-admit", **fields))


@pytest.mark.parametrize("reason", ["ram", "commit"])
def test_limits_that_cannot_admit_with_a_reason_are_accepted(reason) -> None:
    assert bus_events.host_batch_refusal(cannot_admit(reason=reason), HOST) is None


def test_limits_that_cannot_admit_may_leave_out_the_reason_as_any_event_may() -> None:
    assert bus_events.host_batch_refusal(cannot_admit(), HOST) is None


@pytest.mark.parametrize(("fields", "reason"), [
    ({"reason": "ram", "installed_gb": 8}, "unknown-field"),
    ({"reason": "ram", "code": "ram"}, "unknown-field"),
    ({"reason": "Not Enough RAM"}, "bad-value"),
    ({"reason": None}, "bad-value"),
])
def test_limits_that_cannot_admit_that_do_not_fit_are_refused(fields, reason) -> None:
    assert bus_events.host_batch_refusal(cannot_admit(**fields), HOST) == reason


def test_limits_that_cannot_admit_is_a_warning() -> None:
    assert bus_events.HOST_TYPES["limits-cannot-admit"] == (("reason",), "warning")


def test_two_limits_events_in_one_batch_are_both_stored_in_order_as_warnings(log) -> None:
    client, secret, grant, key, *_ = log

    assert send(client, key, contract_bytes("batch-limits-cannot-admit.json")).json() == {"stored": 2}

    rows = host_rows(full(client, secret, grant))
    assert [(row["event"], row["level"], row["detail"]) for row in reversed(rows)] == [
        ("limits-cannot-admit", "warning", "reason=ram at=2026-11-30T04:01:00Z"),
        ("limits-cannot-admit", "warning", "reason=commit at=2026-11-30T05:01:00Z"),
    ]


def test_the_same_limits_event_offered_again_is_stored_once(log) -> None:
    client, secret, grant, key, _, clock, *_ = log
    once = event("limits-cannot-admit", reason="commit")

    assert send(client, key, batch(once)).json() == {"stored": 1}
    clock.forward(3600)
    assert send(client, key, batch(once)).json() == {"stored": 0}

    assert [row["event"] for row in host_rows(full(client, secret, grant))] == ["limits-cannot-admit"]


# ---- a GitHub token arrived, and which sign-in Copilot uses ------------------------------------


@pytest.mark.parametrize("code", ["device", "token", "none"])
def test_which_sign_in_copilot_uses_is_accepted_with_each_code(code) -> None:
    assert bus_events.host_batch_refusal(batch(event("copilot-auth", code=code)), HOST) is None


@pytest.mark.parametrize("type_name", ["copilot-auth", "github-token-stored"])
def test_the_copilot_events_may_be_sent_without_fields(type_name) -> None:
    assert bus_events.host_batch_refusal(batch(event(type_name)), HOST) is None


@pytest.mark.parametrize(("fields", "reason"), [
    ({"code": "device", "reason": "switched"}, "unknown-field"),
    ({"code": "device", "account": "someone"}, "unknown-field"),
    ({"code": "Device Sign-In"}, "bad-value"),
    ({"code": None}, "bad-value"),
    ({"code": 1}, "bad-value"),
])
def test_which_sign_in_copilot_uses_that_does_not_fit_is_refused(fields, reason) -> None:
    assert bus_events.host_batch_refusal(batch(event("copilot-auth", **fields)), HOST) == reason


@pytest.mark.parametrize("fields", [{"code": "github"}, {"reason": "sealed"}, {"version": "2026.12.01"}])
def test_a_stored_github_token_carries_no_field(fields) -> None:
    assert bus_events.host_batch_refusal(batch(event("github-token-stored", **fields)), HOST) == "unknown-field"


def test_the_copilot_events_are_information() -> None:
    assert bus_events.HOST_TYPES["github-token-stored"] == ((), "info")
    assert bus_events.HOST_TYPES["copilot-auth"] == (("code",), "info")


def test_a_stored_token_and_copilots_sign_in_in_one_batch_are_both_stored_in_order(log) -> None:
    client, secret, grant, key, *_ = log

    assert send(client, key, contract_bytes("batch-copilot-signin.json")).json() == {"stored": 2}

    rows = host_rows(full(client, secret, grant))
    assert [(row["event"], row["level"], row["detail"]) for row in reversed(rows)] == [
        ("github-token-stored", "info", "at=2026-12-01T04:01:00Z"),
        ("copilot-auth", "info", "code=device at=2026-12-01T05:01:00Z"),
    ]


@pytest.mark.parametrize("once", [
    {"id": "00000000-0000-4000-8000-0000000000a1", "type": "github-token-stored", "at": "2026-12-01T04:01:00Z"},
    {"id": "00000000-0000-4000-8000-0000000000a2", "type": "copilot-auth", "at": "2026-12-01T04:01:00Z", "code": "token"},
])
def test_the_same_copilot_event_offered_again_is_stored_once(log, once) -> None:
    client, secret, grant, key, _, clock, *_ = log

    assert send(client, key, batch(once)).json() == {"stored": 1}
    clock.forward(3600)
    assert send(client, key, batch(once)).json() == {"stored": 0}

    assert [row["event"] for row in host_rows(full(client, secret, grant))] == [once["type"]]


# ---- a clone refused for a setting in its git configuration -----------------------------------


def unsafe_config(**fields) -> dict:
    return batch(event("clone-unsafe-config", **fields))


@pytest.mark.parametrize("fields", [
    {"worker": "w01", "reason": "fsmonitor"},
    {"worker": "busdev-bus3", "reason": "include"},
    {"worker": "Worker_7", "reason": "filter"},
    {"worker": "w" * 64, "reason": "r" * 64},
    {"worker": "w01", "reason": "hooks"},
    {"worker": "w01", "reason": "unparseable"},
    {"worker": "w01", "reason": "unknown"},
    {"worker": "w01"},
    {"reason": "fsmonitor"},
    {},
])
def test_a_refused_clone_is_accepted_with_both_fields_one_or_neither(fields) -> None:
    assert bus_events.host_batch_refusal(unsafe_config(**fields), HOST) is None


#: Forms neither field may take: empty, a space, a slash either way, a quote, an equals sign, a
#: newline, a number, a boolean, a null, a list, an object.
BAD_FORMS = ["", "a b", "a/b", "a\\b", 'a"b', "a'b", "a=b", "a\nb", "a\n", 1, 0, True, False, None, ["w01"], {"w01": 1}]


@pytest.mark.parametrize("value", [*BAD_FORMS, "w" * 65, "w.01", "w*", "w:01"])
def test_a_worker_that_does_not_fit_is_refused(value) -> None:
    assert bus_events.host_batch_refusal(unsafe_config(worker=value, reason="fsmonitor"), HOST) == "bad-value"


@pytest.mark.parametrize("value", [*BAD_FORMS, "r" * 65, "Include", "-include", "include-", "un_known"])
def test_a_reason_that_does_not_fit_is_refused(value) -> None:
    assert bus_events.host_batch_refusal(unsafe_config(worker="w01", reason=value), HOST) == "bad-value"


@pytest.mark.parametrize("reason", [
    "core.fsmonitor=calc.exe",
    "core.fsmonitor",
    "core.fsmonitor calc.exe",
    "core.sshCommand=ssh -o ProxyCommand=calc",
    "core.hooksPath=C:/Users/someone/hooks",
    "/etc/gitconfig",
    "C:\\Users\\someone\\.gitconfig",
    "..\\..\\hooks",
    "include.path=../x",
    "fsmonitor=calc",
    "fsmonitor calc",
    "hooks/pre-commit",
    "hooks\\pre-commit",
    'filter="calc"',
])
def test_a_value_can_never_ride_in_on_the_reason(reason) -> None:
    """A key and its value, a key's name, a space, a path: none fits, so none is stored."""
    assert bus_events.host_batch_refusal(unsafe_config(worker="w01", reason=reason), HOST) == "bad-value"
    # The host's own fixed category is what it sends, and it fits.
    assert bus_events.host_batch_refusal(unsafe_config(worker="w01", reason="fsmonitor"), HOST) is None


@pytest.mark.parametrize("fields", [
    {"worker": "w01", "reason": "fsmonitor", "key": "core.fsmonitor"},
    {"worker": "w01", "reason": "fsmonitor", "value": "calc"},
    {"worker": "w01", "code": "fsmonitor"},
    {"worker": "w01", "path": "core"},
])
def test_a_refused_clone_with_another_field_is_refused(fields) -> None:
    assert bus_events.host_batch_refusal(unsafe_config(**fields), HOST) == "unknown-field"


def test_the_worker_kind_does_not_loosen_the_others() -> None:
    assert "key" not in bus_events.HOST_FIELDS
    assert bus_events.host_batch_refusal(batch(event("stopped", reason="Worker_7")), HOST) == "bad-value"
    assert bus_events.host_batch_refusal(batch(event("stopped", worker="w01")), HOST) == "unknown-field"


def test_a_refused_clone_is_an_error() -> None:
    assert bus_events.HOST_TYPES["clone-unsafe-config"] == (("worker", "reason"), "error")


def test_two_refused_clones_in_one_batch_are_both_stored_in_order_as_errors(log) -> None:
    client, secret, grant, key, *_ = log

    assert send(client, key, contract_bytes("batch-clone-unsafe-config.json")).json() == {"stored": 2}

    rows = host_rows(full(client, secret, grant))
    assert [(row["event"], row["level"], row["detail"]) for row in reversed(rows)] == [
        ("clone-unsafe-config", "error", "reason=fsmonitor worker=w01 at=2026-12-01T04:01:00Z"),
        ("clone-unsafe-config", "error", "reason=include worker=w02 at=2026-12-01T05:01:00Z"),
    ]


def test_the_same_refused_clone_offered_again_is_stored_once(log) -> None:
    client, secret, grant, key, _, clock, *_ = log
    once = event("clone-unsafe-config", worker="w01", reason="fsmonitor")

    assert send(client, key, batch(once)).json() == {"stored": 1}
    clock.forward(3600)
    assert send(client, key, batch(once)).json() == {"stored": 0}

    assert [row["event"] for row in host_rows(full(client, secret, grant))] == ["clone-unsafe-config"]


# ---- a worker the owner stopped ---------------------------------------------------------------


def stopped_worker(**fields) -> dict:
    return batch(event("worker-stopped", **fields))


@pytest.mark.parametrize("fields", [
    {"worker": "w01", "command_seq": 31001, "reason": "operator"},
    {"worker": "w01", "command_seq": 31001, "reason": "coordinator"},
    {"worker": "Worker_7", "command_seq": MAX_SEQ, "reason": "r" * 64},
    {"worker": "w" * 64, "command_seq": 1},
    {"worker": "w01", "reason": "coordinator"},
    {"command_seq": 31001, "reason": "operator"},
    {"worker": "w01"},
    {"command_seq": 31001},
    {"reason": "operator"},
    {},
])
def test_a_stopped_worker_is_accepted_with_any_of_its_fields_or_none(fields) -> None:
    assert bus_events.host_batch_refusal(stopped_worker(**fields), HOST) is None


@pytest.mark.parametrize("value", [*BAD_FORMS, "w" * 65, "w.01", "w*", "w:01"])
def test_a_stopped_worker_whose_name_does_not_fit_is_refused(value) -> None:
    assert bus_events.host_batch_refusal(stopped_worker(worker=value, command_seq=31001), HOST) == "bad-value"


@pytest.mark.parametrize("value", [0, -1, MAX_SEQ + 1, 1.0, 31001.5, True, False, None, "31001", "", [31001]])
def test_a_stopped_worker_whose_bus_number_does_not_fit_is_refused(value) -> None:
    assert bus_events.host_batch_refusal(stopped_worker(worker="w01", command_seq=value), HOST) == "bad-value"


@pytest.mark.parametrize("value", [
    *BAD_FORMS, "r" * 65, "Operator", "op.erator", "the operator", "by=operator", "-operator", "operator-", "op_erator",
])
def test_a_stopped_worker_whose_reason_does_not_fit_is_refused(value) -> None:
    fields = {"worker": "w01", "command_seq": 31001, "reason": value}
    assert bus_events.host_batch_refusal(stopped_worker(**fields), HOST) == "bad-value"


@pytest.mark.parametrize("fields", [
    {"worker": "w01", "command_seq": 31001, "task_id": "00000000-0000-4000-8000-00000000a001"},
    {"worker": "w01", "command_seq": 31001, "launched_at": 1795749480},
    {"worker": "w01", "command_seq": 31001, "reason": "operator", "code": "stuck"},
    {"worker": "w01", "text": "stopped by the owner"},
])
def test_a_stopped_worker_with_another_field_is_refused(fields) -> None:
    assert bus_events.host_batch_refusal(stopped_worker(**fields), HOST) == "unknown-field"


def test_a_stopped_worker_is_a_warning() -> None:
    assert bus_events.HOST_TYPES["worker-stopped"] == (("worker", "command_seq", "reason"), "warning")


def test_two_stopped_workers_in_one_batch_are_both_stored_in_order_as_warnings(log) -> None:
    client, secret, grant, key, *_ = log

    assert send(client, key, contract_bytes("batch-worker-stopped.json")).json() == {"stored": 2}

    rows = host_rows(full(client, secret, grant))
    assert [(row["event"], row["level"], row["detail"]) for row in reversed(rows)] == [
        ("worker-stopped", "warning", "command_seq=31001 reason=operator worker=w01 at=2026-12-01T04:01:00Z"),
        ("worker-stopped", "warning", "command_seq=31002 reason=coordinator worker=Worker_7 at=2026-12-01T05:01:00Z"),
    ]


def test_the_same_stopped_worker_offered_again_is_stored_once(log) -> None:
    client, secret, grant, key, _, clock, *_ = log
    once = event("worker-stopped", worker="w01", command_seq=31001, reason="operator")

    assert send(client, key, batch(once)).json() == {"stored": 1}
    clock.forward(3600)
    assert send(client, key, batch(once)).json() == {"stored": 0}

    assert [row["event"] for row in host_rows(full(client, secret, grant))] == ["worker-stopped"]


# ---- a host whose own code failed its check at start ------------------------------------------


def self_check(**fields) -> dict:
    return batch(event("self-check-failed", **fields))


@pytest.mark.parametrize("fields", [
    {"reason": "tree-mismatch"},
    {"reason": "signature-invalid"},
    {"reason": "release-missing"},
    {"reason": "not-isolated"},
    {"reason": "restored"},
    {"reason": "r" * 64},
    {},
])
def test_a_failed_self_check_is_accepted_with_or_without_a_reason(fields) -> None:
    assert bus_events.host_batch_refusal(self_check(**fields), HOST) is None


@pytest.mark.parametrize("value", [
    *BAD_FORMS, "r" * 65, "tree.mismatch", "tree mismatch", "tree=mismatch", "Tree-Mismatch",
    "bin/host.py", "bin\\host.py", 7,
])
def test_a_failed_self_check_whose_reason_does_not_fit_is_refused(value) -> None:
    assert bus_events.host_batch_refusal(self_check(reason=value), HOST) == "bad-value"


@pytest.mark.parametrize("fields", [
    {"reason": "tree-mismatch", "path": "workerhost"},
    {"reason": "tree-mismatch", "code": "tree-mismatch"},
    {"reason": "signature-invalid", "version": "1.2.3"},
    {"worker": "w01"},
])
def test_a_failed_self_check_with_another_field_is_refused(fields) -> None:
    assert bus_events.host_batch_refusal(self_check(**fields), HOST) == "unknown-field"


def test_a_failed_self_check_is_an_error() -> None:
    assert bus_events.HOST_TYPES["self-check-failed"] == (("reason",), "error")


# ---- a host that put its own code back after it was changed (B-104 part 2) ---------------------


def restored(**fields) -> dict:
    return batch(event("app-restored", **fields))


def test_the_restored_contract_is_accepted() -> None:
    assert bus_events.host_batch_refusal(contract("batch-app-restored.json"), HOST) is None


@pytest.mark.parametrize("fields", [{"count": 1}, {"count": 24}, {"count": 1000}, {}])
def test_a_restore_is_accepted_with_or_without_its_count(fields) -> None:
    assert bus_events.host_batch_refusal(restored(**fields), HOST) is None


@pytest.mark.parametrize("value", ["1", 1.5, True, None, [], 1_000_001])
def test_a_restore_whose_count_is_not_a_whole_number_is_refused(value) -> None:
    assert bus_events.host_batch_refusal(restored(count=value), HOST) == "bad-value"


@pytest.mark.parametrize("fields", [
    {"count": 1, "path": "workerhost/host.py"},
    {"count": 1, "reason": "restored"},
    {"count": 1, "worker": "w01"},
])
def test_a_restore_with_another_field_is_refused(fields) -> None:
    assert bus_events.host_batch_refusal(restored(**fields), HOST) == "unknown-field"


def test_a_restore_is_an_error() -> None:
    assert bus_events.HOST_TYPES["app-restored"] == (("count",), "error")


# ---- a host that carried out its signed offboard command (B-30 part 2b) -------------------------


OFFBOARDED = {
    "record": "3f2c9a1e-5b7d-4c8e-9a10-2b3c4d5e6f70", "unsaved_folders": 0, "unchecked_folders": 0,
    "agents_retired": 2, "agents_unconfirmed": 0, "kv_deleted": 3, "signed_out": 4,
}


def offboarded(**fields) -> dict:
    return batch(event("host-offboarded", **fields))


def test_the_offboarded_contract_is_accepted() -> None:
    assert bus_events.host_batch_refusal(contract("batch-host-offboarded.json"), HOST) is None


def test_an_offboarded_event_with_its_counts_and_a_failed_sign_out_is_accepted() -> None:
    assert bus_events.host_batch_refusal(offboarded(**OFFBOARDED, sign_out_failed="claude"), HOST) is None


def test_an_offboarded_event_may_say_how_many_sign_outs_it_tried() -> None:
    assert bus_events.host_batch_refusal(offboarded(**OFFBOARDED, sign_outs=5), HOST) is None
    assert bus_events.host_batch_refusal(offboarded(**OFFBOARDED, sign_outs="5"), HOST) == "bad-value"


@pytest.mark.parametrize("field,value", [
    ("record", "not-a-uuid"), ("record", "3F2C9A1E-5B7D-4C8E-9A10-2B3C4D5E6F70"), ("record", 7),
    ("agents_retired", "2"), ("signed_out", 4.0), ("kv_deleted", None),
    ("sign_out_failed", "Copilot failed"), ("sign_out_failed", "C:/Users/x"),
])
def test_an_offboarded_event_with_a_bad_value_is_refused(field, value) -> None:
    assert bus_events.host_batch_refusal(offboarded(**{**OFFBOARDED, field: value}), HOST) == "bad-value"


@pytest.mark.parametrize("extra", [{"path": "C:/sb-workers"}, {"worker": "w01"}, {"agents": ["a"]}])
def test_an_offboarded_event_with_another_field_is_refused(extra) -> None:
    assert bus_events.host_batch_refusal(offboarded(**OFFBOARDED, **extra), HOST) == "unknown-field"


def test_an_offboarded_host_is_a_warning() -> None:
    assert bus_events.HOST_TYPES["host-offboarded"][1] == "warning"


def test_two_failed_self_checks_in_one_batch_are_both_stored_in_order_as_errors(log) -> None:
    client, secret, grant, key, *_ = log

    assert send(client, key, contract_bytes("batch-self-check-failed.json")).json() == {"stored": 2}

    rows = host_rows(full(client, secret, grant))
    assert [(row["event"], row["level"], row["detail"]) for row in reversed(rows)] == [
        ("self-check-failed", "error", "reason=tree-mismatch at=2026-12-01T04:01:00Z"),
        ("self-check-failed", "error", "reason=signature-invalid at=2026-12-01T05:01:00Z"),
    ]


def test_the_same_failed_self_check_offered_again_is_stored_once(log) -> None:
    client, secret, grant, key, _, clock, *_ = log
    once = event("self-check-failed", reason="tree-mismatch")

    assert send(client, key, batch(once)).json() == {"stored": 1}
    clock.forward(3600)
    assert send(client, key, batch(once)).json() == {"stored": 0}

    assert [row["event"] for row in host_rows(full(client, secret, grant))] == ["self-check-failed"]


def test_an_event_that_is_not_an_object_is_refused() -> None:
    assert bus_events._host_event_fault("started") == "bad-batch"
    assert bus_events._host_event_fault({"id": "x"}) == "unknown-type"


def test_one_bad_event_refuses_the_whole_batch_and_stores_none(log) -> None:
    client, secret, grant, key, *_ = log

    refused = send(client, key, batch(event(), event("fatal", error="a b")))

    assert (refused.status_code, refused.json()) == (400, {"detail": "bad-value"})
    assert host_rows(full(client, secret, grant)) == []


def test_a_batch_sent_again_makes_no_duplicate(log) -> None:
    client, secret, grant, key, _, clock, *_ = log
    first, second = event(), event("stopped", reason="drain")

    assert send(client, key, batch(first)).json() == {"stored": 1}
    clock.forward(5)
    assert send(client, key, batch(first, second)).json() == {"stored": 1}

    assert [row["event"] for row in host_rows(full(client, secret, grant))] == ["stopped", "started"]


def test_events_are_only_from_a_marked_host_at_most_every_five_seconds_and_not_too_large(log) -> None:
    client, _, _, key, _, clock, _, agents = log
    other = _agent_key(agents, "host-fake-host")

    assert send(client, other, batch(agent="host-fake-host")).json() == {"detail": "not-a-host"}
    assert send(client, key, batch()).status_code == 201
    clock.forward(2)
    early = send(client, key, batch())
    assert (early.status_code, early.headers["retry-after"]) == (429, "4")
    clock.forward(3)
    assert send(client, key, batch()).status_code == 201
    assert send(client, key, b" " * (16 * 1024 + 1)).status_code == 413
    assert send(client, key, b"{").json() == {"detail": "bad-json"}
    assert send(client, "sb1_nothing", batch()).status_code == 401


# ---- limits -----------------------------------------------------------------------------------


def stored_event(subject: str, source: str = "host") -> bus_events.Event:
    return bus_events.Event(str(uuid.uuid4()), source, "info", "started", subject, {})


def count(store, where: str = "1=1") -> int:
    with sqlite3.connect(store.database_path) as connection:
        return connection.execute(f"SELECT COUNT(*) FROM bus_events WHERE {where}").fetchone()[0]  # noqa: S608


def test_one_noisy_host_cannot_push_out_anothers_events_nor_the_buses_own(log) -> None:
    *_, target, clock, store, agents = log
    _agent_key(agents, "host-quiet-host")
    quiet = agent_id(store, "host-quiet-host")
    with sqlite3.connect(store.database_path) as connection:
        connection.execute(
            "INSERT INTO host_agents (agent_id, marked_at, marked_by) VALUES (?, ?, 'admin')", (quiet, "x"),
        )
    limits = {"minimum_gap": timedelta(0), "per_host": 3, "cap": 5}
    store.record_bus_event(stored_event("", "update"), received_at=clock.now, cap=10)

    store.record_host_events(quiet, [stored_event("host-quiet-host")] * 1, received_at=clock.now, **limits)
    for _ in range(4):
        store.record_host_events(target, [stored_event(HOST), stored_event(HOST)], received_at=clock.now, **limits)

    assert count(store, f"subject = '{HOST}'") == 3
    assert count(store, "subject = 'host-quiet-host'") == 1
    assert count(store, "source = 'update'") == 1


def test_all_hosts_together_keep_to_the_host_sources_share(log) -> None:
    *_, target, clock, store, _ = log

    for index in range(4):
        store.record_host_events(
            target, [stored_event(f"host-{index}"), stored_event(f"host-{index}")], received_at=clock.now,
            minimum_gap=timedelta(0), per_host=10, cap=5,
        )

    assert count(store) == 5
    assert count(store, "subject = 'host-0'") == 0


def test_a_source_of_the_buses_own_keeps_to_its_share(log) -> None:
    *_, clock, store, _ = log

    results = [store.record_bus_event(stored_event("", "update"), received_at=clock.now, cap=3) for _ in range(5)]
    again = bus_events.Event("11111111-1111-4111-8111-111111111111", "bus", "info", "started", "", {})

    assert results == [True] * 5 and count(store, "source = 'update'") == 3
    assert store.record_bus_event(again, received_at=clock.now, cap=3) is True
    assert store.record_bus_event(again, received_at=clock.now, cap=3) is False


def test_events_are_kept_thirty_days_and_never_removed_during_a_freeze(log) -> None:
    client, secret, grant, key, _, clock, store, _ = log
    send(client, key, batch())
    clock.forward(29 * 86400)
    send(client, key, batch())
    clock.forward(86400 + 1)
    sweep = {"now": clock.now, "keep": bus_events.KEEP}

    client.app.state.access_freeze_service.freeze("incident")
    assert store.remove_expired_bus_events(batch_size=10, **sweep) == 0
    client.app.state.access_freeze_service.unfreeze("over")

    assert store.remove_expired_bus_events(batch_size=10, **sweep) == 1
    assert store.remove_expired_bus_events(batch_size=10, **sweep) == 0
    assert count(store) == 1


def test_the_hourly_sweep_removes_old_events_and_old_samples(log) -> None:
    *_, target, clock, store, _ = log
    store.record_bus_event(stored_event("", "bus"), received_at=clock.now, cap=10)
    emitted: list[str] = []
    clock.forward(31 * 86400)

    RetentionSweeper(store, clock=clock, emit=emitted.append, batch_size=1).run_once()

    assert count(store) == 0


# ---- the bus's own events ---------------------------------------------------------------------


def test_the_bus_records_its_own_events_and_keeps_only_values_that_fit(log) -> None:
    client, secret, grant, *_ = log
    events = client.app.state.event_log

    assert events.record("update", "update-check-failed", reason="rate-limited") is True
    events.record("update", "update-failed", "0.2.75", version="0.2.75", previous="0.2.74",
                  reason="HTTP 500: <html>upstream said things</html>")
    events.record("security", "release-signature-refused", "0.2.75", version="0.2.75", extra="ignored")
    events.record("bus", "started", version="0.2.74", schema=25)

    rows = [row for row in full(client, secret, grant) if row["source"] != "host" and row["source"] in bus_events.ALL_SOURCES]
    assert [(row["source"], row["event"], row["level"], row["subject"], row["detail"]) for row in reversed(rows)] == [
        ("update", "update-check-failed", "warning", None, "reason=rate-limited"),
        # A reason that is not one of the bus's own short codes is left out, not stored.
        ("update", "update-failed", "error", "0.2.75", "previous=0.2.74 version=0.2.75"),
        ("security", "release-signature-refused", "error", "0.2.75", "version=0.2.75"),
        ("bus", "started", "info", None, "schema=25 version=0.2.74"),
    ]
    with pytest.raises(KeyError):
        events.record("update", "not-a-type")


def test_every_type_name_fits_the_tables_rule() -> None:
    names = set(bus_events.HOST_TYPES) | {name for types in bus_events.BUS_TYPES.values() for name in types}

    assert all(bus_events._KINDS["code"].fullmatch(name) and len(name) <= 64 for name in names)
    assert set(bus_events.BUS_TYPES) | {"host"} == set(bus_events.ALL_SOURCES) == set(bus_events.CAPS)
    assert set(bus_events.OPEN_SOURCES) < set(bus_events.ALL_SOURCES)


# ---- who reads what ---------------------------------------------------------------------------


def test_any_device_reads_update_and_bus_events_but_only_an_administrator_the_rest(log) -> None:
    client, secret, grant, key, *_ = log
    events = client.app.state.event_log
    send(client, key, batch())
    events.record("update", "update-found", "0.2.75", version="0.2.75")
    events.record("security", "release-signature-refused", "0.2.75", version="0.2.75")
    events.record("bus", "started", version="0.2.74", schema=25)

    device = client.get(LOG, headers=_auth(secret)).json()["entries"]
    admin = full(client, secret, grant)

    def stored(entries):
        return sorted((e["source"], e["event"]) for e in entries if e["source"] in bus_events.ALL_SOURCES)

    assert stored(device) == [("bus", "started"), ("update", "update-found")]
    assert stored(admin) == [
        ("bus", "started"), ("host", "started"), ("security", "release-signature-refused"), ("update", "update-found"),
    ]
    refused = client.post(FULL, json={"grant_secret": "wrong"}, headers=_auth(secret))
    assert refused.status_code == 401
    assert client.post(FULL, json={"grant_secret": grant}).status_code == 401
    assert client.post(FULL, json={"grant_secret": grant, "limit": 501}, headers=_auth(secret)).status_code == 422


def test_the_full_log_is_newest_first_keeps_to_its_limit_and_is_not_cached(log) -> None:
    client, secret, grant, key, _, clock, *_ = log
    for name in ("started", "pressure", "stopped"):
        send(client, key, batch(event(name)))
        clock.forward(5)

    answer = client.post(FULL, json={"grant_secret": grant, "limit": 2}, headers=_auth(secret))

    assert answer.headers["cache-control"] == "no-store"
    assert len(answer.json()["entries"]) == 2
    times = [entry["ts"] for entry in answer.json()["entries"]]
    assert times == sorted(times, reverse=True)


# ---- the audit feed ---------------------------------------------------------------------------


def test_every_stored_event_reaches_the_audit_feed_once(log) -> None:
    client, _, _, key, _, clock, store, _ = log
    lines: list[str] = []
    feed = audit_feed.AuditFeed(store, lines.append)
    send(client, key, batch(event("pressure")))
    feed.start_at_end()

    clock.forward(5)
    send(client, key, batch(event("fatal", error="KeyError")))
    client.app.state.event_log.record("update", "update-check-failed", reason="rate-limited")
    feed.poll_once()
    feed.poll_once()

    records = [json.loads(line.removeprefix("strugglebus-audit ")) for line in lines if '"bus_events"' in line]
    assert [(r["source"], r["event"], r["level"], r["subject"], r["fields"]) for r in records] == [
        ("host", "fatal", "error", HOST, {"error": "KeyError", "at": "2026-11-27T04:01:00Z"}),
        ("update", "update-check-failed", "warning", "", {"reason": "rate-limited"}),
    ]
    assert all(r["outcome"] == "ok" and r["ts"].startswith("2026-11-27T04:00:05") for r in records)
    plain = json.loads(audit_feed.request_line(ts="t", event="e", status=200, remote_address="a").removeprefix("strugglebus-audit "))
    assert set(records[0]) == set(plain)
    assert (plain["source"], plain["level"], plain["subject"], plain["fields"]) == (None, None, None, None)


def audit_records(lines: list[str]) -> list[dict]:
    return [json.loads(line.removeprefix("strugglebus-audit ")) for line in lines]


def offer_and_poll(client, key: str, body: bytes, feed: audit_feed.AuditFeed, lines: list[str]) -> list[dict]:
    """Offers a batch, lets the audit feed read the table once, and returns the audit lines that made."""
    before = len(lines)
    send(client, key, body)
    feed.poll_once()
    return audit_records(lines[before:])


@pytest.mark.parametrize(("name", "stored"), [
    ("batch-self-check-failed.json", [
        ("self-check-failed", "error", {"reason": "tree-mismatch", "at": "2026-12-01T04:01:00Z"}),
        ("self-check-failed", "error", {"reason": "signature-invalid", "at": "2026-12-01T05:01:00Z"}),
    ]),
    ("batch-worker-stopped.json", [
        ("worker-stopped", "warning", {
            "worker": "w01", "command_seq": 31001, "reason": "operator", "at": "2026-12-01T04:01:00Z",
        }),
        ("worker-stopped", "warning", {
            "worker": "Worker_7", "command_seq": 31002, "reason": "coordinator", "at": "2026-12-01T05:01:00Z",
        }),
    ]),
    ("batch-clone-unsafe-config.json", [
        ("clone-unsafe-config", "error", {"worker": "w01", "reason": "fsmonitor", "at": "2026-12-01T04:01:00Z"}),
        ("clone-unsafe-config", "error", {"worker": "w02", "reason": "include", "at": "2026-12-01T05:01:00Z"}),
    ]),
    ("batch-copilot-signin.json", [
        ("github-token-stored", "info", {"at": "2026-12-01T04:01:00Z"}),
        ("copilot-auth", "info", {"code": "device", "at": "2026-12-01T05:01:00Z"}),
    ]),
    ("batch-limits-cannot-admit.json", [
        ("limits-cannot-admit", "warning", {"reason": "ram", "at": "2026-11-30T04:01:00Z"}),
        ("limits-cannot-admit", "warning", {"reason": "commit", "at": "2026-11-30T05:01:00Z"}),
    ]),
    ("batch-command-refused.json", [
        ("command-refused", "warning", {"command_seq": 2000001, "reason": "bad-signature", "at": "2026-11-30T04:01:00Z"}),
        ("command-refused", "warning", {"command_seq": 9007199254740991, "reason": "bad-signature", "at": "2026-11-30T05:01:00Z"}),
    ]),
    ("batch-command-refused-no-seq.json", [
        ("command-refused", "warning", {"reason": "bad-signature", "at": "2026-11-30T04:01:00Z"}),
        ("command-refused", "warning", {"reason": "bad-signature", "at": "2026-11-30T05:01:00Z"}),
    ]),
])
def test_two_events_make_one_audit_line_each_and_offering_them_again_makes_only_a_request_line(
    log, monkeypatch, name, stored,
) -> None:
    client, _, _, key, target, clock, store, _ = log
    lines: list[str] = []
    monkeypatch.setattr("strugglebus.api.emit_audit", lines.append)
    feed = audit_feed.AuditFeed(store, lines.append)
    feed.start_at_end()
    body = contract_bytes(name)
    request = ("request", "POST /api/hosts/events", None, None)

    first = offer_and_poll(client, key, body, feed, lines)
    # One line for the request, then one for each newly stored event, in the order they were stored.
    assert [(r["table"], r["event"], r["level"], r["fields"]) for r in first] == [
        (*request[:2], None, None),
        *(("bus_events", *line) for line in stored),
    ]
    assert (first[0]["status"], first[0]["agent_name"], first[0]["agent_id"]) == (201, HOST, target)
    assert all(r["subject"] == HOST for r in first[1:])
    # No line carries the event's id or how many rows were new.
    assert all("00000000-0000-4000-8000-00000000000" not in json.dumps(r) for r in first)
    assert all(set(r) == set(first[0]) for r in first)

    clock.forward(2)
    too_soon = offer_and_poll(client, key, body, feed, lines)
    assert [(r["table"], r["event"], r["status"], r["outcome"]) for r in too_soon] == [
        ("request", "POST /api/hosts/events", 429, "refused"),
    ]

    clock.forward(3600)
    again = offer_and_poll(client, key, body, feed, lines)
    assert [(r["table"], r["event"], r["status"], r["outcome"], r["fields"]) for r in again] == [
        ("request", "POST /api/hosts/events", 201, "ok", None),
    ]
    events = [r["event"] for r in audit_records(lines) if r["table"] == "bus_events"]
    assert events == [kind for kind, *_ in stored]


# ---- a worker started a browser on its host (7 Dec 2026) -----------------------------------------


def browser(**fields) -> dict:
    return batch(event("browser-started", **fields))


def test_the_browser_started_contract_is_accepted() -> None:
    assert bus_events.host_batch_refusal(contract("batch-browser-started.json"), HOST) is None


@pytest.mark.parametrize("code", ["msedge", "chrome", "chromium", "chrome-headless-shell", "firefox", "other-chromium"])
def test_a_browser_started_event_names_the_browser_by_a_short_code(code) -> None:
    assert bus_events.host_batch_refusal(browser(worker="w01", code=code), HOST) is None


@pytest.mark.parametrize("field,value", [
    ("code", "msedge.exe"), ("code", "C:/Program Files/Edge/msedge.exe"), ("code", "MSEdge"),
    ("worker", "w 01"), ("worker", 1),
])
def test_a_browser_started_event_with_a_bad_value_is_refused(field, value) -> None:
    fields = {"worker": "w01", "code": "msedge", field: value}
    assert bus_events.host_batch_refusal(browser(**fields), HOST) == "bad-value"


@pytest.mark.parametrize("extra", [
    {"url": "https://example.com"}, {"command_line": "msedge --user-data-dir=x"}, {"path": "C:/x"},
])
def test_a_browser_started_event_carries_no_url_command_line_or_path(extra) -> None:
    assert bus_events.host_batch_refusal(browser(worker="w01", code="msedge", **extra), HOST) == "unknown-field"


def test_a_browser_started_on_a_host_is_a_warning() -> None:
    assert bus_events.HOST_TYPES["browser-started"][1] == "warning"


# ---- keys per human (B-121 phase 3): what a PC did with a signers document ---------------------
# Names and fields agreed with the worker host on strugglebus-work, 37920 and 37947. The bus takes them first.


def test_the_signers_contract_is_stored_with_the_bus_own_levels(log) -> None:
    client, secret, grant, key, *_ = log
    data = contract("batch-signers.json")
    assert bus_events.host_batch_refusal(data, HOST) is None
    assert send(client, key, contract_bytes("batch-signers.json")).json() == {"stored": 6}
    rows = {row["event"]: row for row in host_rows(full(client, secret, grant))}
    assert {name: rows[name]["level"] for name in rows} == {
        "signers-pending": "error", "signers-applied": "warning", "signers-cancelled": "warning",
        "signers-contested": "error", "signers-refused": "warning",
    }


@pytest.mark.parametrize("type_name,fields", [
    ("signers-pending", {"serial": 7, "human": "operator", "wait_minutes": 0}),
    ("signers-applied", {"serial": 1}),
    ("signers-cancelled", {"serial": 8, "human": "chris-breakglass"}),
    ("signers-contested", {"serial": 9, "human": "alice"}),
    ("signers-refused", {"serial": 10, "reason": "floor"}),
    ("signers-refused", {"serial": 10, "reason": "cancel-mismatch"}),
    # Refused before SYSTEM could read the serial (37947).
    ("signers-refused", {"serial": 0, "reason": "too-large"}),
])
def test_each_signers_event_is_accepted_with_its_fields(type_name, fields) -> None:
    assert bus_events.host_batch_refusal(batch(event(type_name, **fields)), HOST) is None


@pytest.mark.parametrize("type_name,fields,reason", [
    ("signers-pending", {"serial": 7, "human": "Operator"}, "bad-value"),
    ("signers-pending", {"serial": "7"}, "bad-value"),
    ("signers-pending", {"serial": 7, "apply_at": "2026-12-09T10:00:00Z"}, "unknown-field"),
    ("signers-applied", {"serial": 7, "key": "sk-ssh-ed25519@openssh.com AAAA"}, "unknown-field"),
    ("signers-applied", {"serial": 7, "human": "operator"}, "unknown-field"),
    ("signers-contested", {"serial": 7, "fingerprint": "SHA256:" + "A" * 43}, "unknown-field"),
    ("signers-refused", {"serial": 7, "reason": "the signature did not verify"}, "bad-value"),
])
def test_a_signers_event_carries_no_key_and_only_its_agreed_fields(type_name, fields, reason) -> None:
    assert bus_events.host_batch_refusal(batch(event(type_name, **fields)), HOST) == reason


def test_signers_published_is_the_bus_own_l10_event_with_no_key_material() -> None:
    assert bus_events.BUS_TYPES["security"]["signers-published"][1] == bus_events.BUS_TYPES["security"]["human-added"][1]
    made = bus_events.bus_event(
        "security", "signers-published", "signers", serial=7, kind="cancel", signer_count=2,
        by="operator", via="app", key="sk-ssh-ed25519@openssh.com AAAA", fingerprint="SHA256:x",
    )
    assert (made.level, made.subject) == ("warning", "signers")
    assert made.fields == {"serial": 7, "kind": "cancel", "signer_count": 2, "by": "operator", "via": "app"}

# ---- GET /api/mobile/admin/bus-status (B-140a): what the bus tells the App about itself -----------


STATUS_ROUTE = "/api/mobile/admin/bus-status"
STATUS_CONTRACTS = CONTRACTS.parent / "bus-status"
STATUS_PINNED = {
    "sample.json": "29acf29f01769e63ff8debe2fc6a5a946a0581253d53c7341f484a8fc22ebe7c",
    "sample-updates-null.json": "d0da7a1c3aa4fc766b51ca08a19904cc912bf49bb88bf0962ab93747d34bb263",
}
STATUS_POLICY = "f" * 64
STATUS_CHECKED = int(datetime(2026, 12, 8, 2, 0, tzinfo=UTC).timestamp())
STATUS_STARTED = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


def status_contract_bytes(name: str) -> bytes:
    data = (STATUS_CONTRACTS / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == STATUS_PINNED[name], name
    return data


def worker_status(**more) -> UpdateStatus:
    observation = UpdateObservation(
        "a" * 32, STATUS_CHECKED, STATUS_CHECKED + 900, "0.2.90", "0.2.90",
        UpdateDiscovery(None, True, 1, None, None),
    )
    return replace(UpdateStatus("idle", "0.2.90", STATUS_POLICY, None, observation, None, True), **more)


def maintenance_status(**more) -> MaintenanceStatus:
    policy = MaintenancePolicy(enabled=True, hour=2, minute=0)
    return replace(MaintenanceStatus(policy, "0.2.90", None, STATUS_CHECKED + 86400, None), **more)


class FakeUpdater:
    """An updater or maintenance client: answers ``value``, raises ``error`` or takes ``delay``."""

    def __init__(self, value=None, *, error: BaseException | None = None, delay: float = 0) -> None:
        self.value, self.error, self.delay = value, error, delay

    async def status(self):
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.value


def wire_updater(client, worker: FakeUpdater | None, maintenance: FakeUpdater | None) -> None:
    console = client.app.state.updater
    console.client, console.maintenance = worker, maintenance


def bus_status(client, secret: str) -> dict:
    answer = client.get(STATUS_ROUTE, headers=_auth(secret))
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_bus_status_the_route_is_a_device_read_and_refuses_no_credential(surface) -> None:  # noqa: F811
    client, *_ = surface
    assert capabilities.ROUTE_CAPABILITIES[("GET", STATUS_ROUTE)] == capabilities.MOBILE_READ
    assert client.get(STATUS_ROUTE).status_code == 401


def test_bus_status_without_an_updater_it_says_so_and_still_reports_itself(surface) -> None:  # noqa: F811
    client, secret, *_ = surface
    body = bus_status(client, secret)
    assert body["version"] == mobile_admin.__version__
    assert body["release_id"] == client.app.state.config.release_id
    assert body["schema"] == LATEST_SCHEMA_VERSION
    assert body["access"] == "available"
    assert body["updates"] is None and body["updates_unavailable"] == "not-self-updating"


def test_bus_status_the_freeze_is_reported_as_status_reports_it(surface) -> None:  # noqa: F811
    client, secret, _, store = surface
    store.set_access_freeze(frozen=True, reason="incident", changed_at=datetime.now(UTC))
    assert bus_status(client, secret)["access"] == "frozen"
    assert client.get("/api/mobile/status", headers=_auth(secret)).json()["state"] == "frozen"


def test_bus_status_an_install_running_is_the_state_and_the_operation(surface) -> None:  # noqa: F811
    client, secret, *_ = surface
    attempt = MaintenanceAttempt("b" * 32, "automatic", "maintenance", "running", int(time.time()))
    wire_updater(client, FakeUpdater(worker_status()), FakeUpdater(maintenance_status(attempt=attempt)))
    updates = bus_status(client, secret)["updates"]
    assert updates["state"] == "installing"
    assert updates["operation"] == {"action": "install", "phase": "running", "finished_at": None}
    assert updates["window"] == {"days": ["daily"], "start": "02:00", "timezone": "Australia/Brisbane"}


@pytest.mark.parametrize(
    ("discovery", "result"),
    [
        (UpdateDiscovery(None, True, 1, "0.2.91", "unsupported_release"), "blocked"),
        (UpdateDiscovery(None, False, 40, None, None), "incomplete"),
    ],
)
def test_bus_status_what_the_last_check_found_is_a_code(surface, discovery, result) -> None:  # noqa: F811
    client, secret, *_ = surface
    status = worker_status()
    wire_updater(client, FakeUpdater(replace(status, observation=replace(status.observation, discovery=discovery))), None)
    updates = bus_status(client, secret)["updates"]
    assert updates["last_check_result"] == result and updates["available_version"] is None


def test_bus_status_a_found_release_is_the_available_version(surface) -> None:  # noqa: F811
    client, secret, *_ = surface
    found = observed(client.app.state.config)
    wire_updater(client, FakeUpdater(found), None)
    updates = bus_status(client, secret)["updates"]
    assert updates["state"] == "observed" and updates["last_check_result"] == "update-available"
    assert updates["available_version"] == "0.2.28"
    candidate = found.observation.discovery.candidate
    prepared = replace(found, state="prepared", prepared=UpdatePrepared(candidate, int(time.time()), "d" * 32))
    wire_updater(client, FakeUpdater(prepared), None)
    assert bus_status(client, secret)["updates"]["available_version"] == "0.2.28"


def test_bus_status_a_failed_check_gives_its_code_and_an_old_one_is_not_news(surface) -> None:  # noqa: F811
    client, secret, *_ = surface
    now = int(time.time())
    failed = UpdateOperation("c" * 32, "check", "operator", "failed", now - 5, now, "rate_limited")
    wire_updater(client, FakeUpdater(worker_status(state="failed", operation=failed, observation=None)), None)
    updates = bus_status(client, secret)["updates"]
    assert updates["state"] == "failed" and updates["last_check_result"] == "rate-limited"
    assert updates["operation"]["action"] == "check" and updates["operation"]["phase"] == "failed"
    assert updates["automatic"] is False and updates["window"] is None

    old = replace(failed, started_at=now - 7205, finished_at=now - 7200)
    wire_updater(client, FakeUpdater(worker_status(operation=old)), None)
    assert bus_status(client, secret)["updates"]["operation"] is None


@pytest.mark.parametrize(
    ("error", "result"),
    [
        ("Connection refused: /run/x", "check-failed"),
        ("a" * 33, "check-failed"),
        ("a" * 32, "a" * 32),
        ("source_unavailable", "source-unavailable"),
    ],
)
def test_bus_status_a_check_error_that_is_not_a_short_code_is_check_failed(surface, error, result) -> None:  # noqa: F811
    client, secret, *_ = surface
    now = int(time.time())
    failed = UpdateOperation("c" * 32, "check", "operator", "failed", now - 5, now, "rate_limited")
    object.__setattr__(failed, "error", error)  # what a malformed updater record would carry
    wire_updater(client, FakeUpdater(worker_status(state="failed", operation=failed, observation=None)), None)
    response = client.get(STATUS_ROUTE, headers=_auth(secret))
    assert response.status_code == 200
    assert response.json()["updates"]["last_check_result"] == result
    assert "/run/x" not in response.text and "Connection refused" not in response.text


@pytest.mark.parametrize(
    ("worker", "maintenance", "code"),
    [
        (FakeUpdater(error=OSError("connect /run/strugglebus/updater/control.sock on bus-01.lan refused")), None,
         "updater-unreachable"),
        (FakeUpdater(error=RuntimeError("Traceback /opt/strugglebus/secret-path")), None, "updater-unreachable"),
        (FakeUpdater(error=UpdateError("timeout")), None, "timeout"),
        (FakeUpdater(worker_status()), FakeUpdater(error=MaintenanceError("unavailable")), "updater-unreachable"),
    ],
)
def test_bus_status_an_updater_failure_is_a_code_and_never_its_text(surface, worker, maintenance, code) -> None:  # noqa: F811
    client, secret, *_ = surface
    wire_updater(client, worker, maintenance)
    answer = client.get(STATUS_ROUTE, headers=_auth(secret))
    assert answer.status_code == 200
    assert answer.json()["updates"] is None and answer.json()["updates_unavailable"] == code
    for leaked in ("/run", "/opt", "bus-01", "secret", "refused", "Traceback"):
        assert leaked not in answer.text


def test_bus_status_a_slow_updater_neither_slows_nor_fails_the_route(surface, monkeypatch) -> None:  # noqa: F811
    client, secret, *_ = surface
    assert mobile_admin.UPDATER_SECONDS <= 2
    monkeypatch.setattr(mobile_admin, "UPDATER_SECONDS", 0.2)
    wire_updater(client, FakeUpdater(worker_status(), delay=30), FakeUpdater(maintenance_status()))
    began = time.monotonic()
    body = bus_status(client, secret)
    assert time.monotonic() - began < 5
    assert body["updates"] is None and body["updates_unavailable"] == "timeout"
    assert body["schema"] == LATEST_SCHEMA_VERSION


def test_bus_status_a_self_hosted_updater_is_read_from_its_files_as_codes(surface) -> None:  # noqa: F811
    client, secret, *_ = surface
    selfhost = client.app.state.updater.selfhost
    selfhost.switch_path.parent.mkdir(parents=True, exist_ok=True)
    selfhost.switch_path.write_text("off\n")
    selfhost.status_path.write_text(json.dumps({
        "checked_at": STATUS_CHECKED, "result": "unreachable", "latest_version": "0.2.91",
        "detail": "could not reach https://user:token@example.invalid/ from /srv/bus",
    }))
    updates = bus_status(client, secret)["updates"]
    assert updates == {
        "automatic": False, "state": "idle", "last_check_at": "2026-12-08T02:00:00Z",
        "last_check_result": "source-unreachable", "available_version": "0.2.91",
        "operation": None, "window": None,
    }
    selfhost.status_path.write_text(json.dumps({"checked_at": STATUS_CHECKED, "result": "a free sentence"}))
    assert bus_status(client, secret)["updates"]["last_check_result"] == "unknown"


@pytest.mark.parametrize(
    ("name", "worker"),
    [("sample.json", FakeUpdater(worker_status())), ("sample-updates-null.json", FakeUpdater(error=OSError("gone")))],
)
def test_bus_status_the_contract_is_served_byte_for_byte(surface, monkeypatch, name, worker) -> None:  # noqa: F811
    client, secret, *_ = surface
    monkeypatch.setattr(mobile_admin, "__version__", "0.2.90")
    monkeypatch.setattr(mobile_admin, "_schema_version", lambda store: 28)
    monkeypatch.setattr(server_log.RECENT, "started_at", STATUS_STARTED)
    monkeypatch.setattr(server_log.AUDIT_LOGGER, "handlers", [server_log.RECENT])
    monkeypatch.setattr(client.app.state, "config", replace(client.app.state.config, release_id="0.2.90"))
    wire_updater(client, worker, FakeUpdater(maintenance_status()))
    answer = client.get(STATUS_ROUTE, headers=_auth(secret))
    assert answer.status_code == 200
    assert answer.content == status_contract_bytes(name)
