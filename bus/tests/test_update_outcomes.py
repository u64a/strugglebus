"""B-108 release rings: how the test-ring hosts a host names did with a worker-host release."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from strugglebus import bus_events, host_status, update_outcomes
from strugglebus.update_outcomes import HostEvent, SELF_CHECK_WINDOW
from test_bus_events import batch, event, log, send  # noqa: F401
from test_host_status import HOST, hosts  # noqa: F401
from test_mobile_write_path import _auth, surface  # noqa: F401
from test_site_documents import _agent_key

OUTCOMES = "/api/hosts/update-outcomes"
V = "2026.12.05"
OTHER = "2026.12.06"
T0 = datetime(2026, 12, 5, 3, 0, tzinfo=UTC)
CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "host-events"
#: The contract batch's sha256, pinned: the worker host pins the same file in vectors.py when it sends these.
RINGS_SHA256 = "b9fed60203cd020b5febe9591c7cb8af0797834e5b115b92cd7d91f8f9c5436f"


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def ev(type_: str, minutes: float, version: str | None = None) -> HostEvent:
    return HostEvent(type_, version, at(minutes))


# ---- the outcome, from one host's events ---------------------------------------------------------


@pytest.mark.parametrize(("events", "expected"), [
    ([], "none"),
    ([ev("update-applied", 0, OTHER)], "none"),
    ([ev("update-applied", 0, V)], "applied"),
    ([ev("update-failed", 0, V)], "update-failed"),
    ([ev("update-rolled-back", 0, V)], "update-rolled-back"),
    ([ev("update-applied", 0, V), ev("self-check-failed", 1)], "self-check-failed"),
    ([ev("update-applied", 0, V), ev("self-check-failed", 30)], "self-check-failed"),
    ([ev("update-applied", 0, V), ev("update-rolled-back", 2, V)], "update-rolled-back"),
    ([ev("update-failed", 0, V), ev("update-applied", 60, V)], "applied"),
])
def test_one_host_outcome(events, expected) -> None:
    assert update_outcomes.outcome(events, V) == expected


def test_a_self_check_failure_long_after_the_apply_belongs_to_something_else() -> None:
    late = SELF_CHECK_WINDOW.total_seconds() / 60 + 1
    assert update_outcomes.outcome([ev("update-applied", 0, V), ev("self-check-failed", late)], V) == "applied"


def test_a_self_check_failure_after_a_newer_apply_does_not_count_against_the_older_version() -> None:
    events = [ev("update-applied", 0, V), ev("update-applied", 5, OTHER), ev("self-check-failed", 6)]
    assert update_outcomes.outcome(events, V) == "applied"
    assert update_outcomes.outcome(events, OTHER) == "self-check-failed"


def test_a_self_check_failure_with_no_apply_of_the_version_counts_for_nothing() -> None:
    assert update_outcomes.outcome([ev("self-check-failed", 0)], V) == "none"


# ---- the question --------------------------------------------------------------------------------


@pytest.mark.parametrize(("version", "names", "reason"), [
    ("", ["host-a-host"], "bad-version"),
    ("1.2.3", ["host-a-host"], "bad-version"),
    ("2026.12.05; drop", ["host-a-host"], "bad-version"),
    (V, [], "no-hosts"),
    (V, ["Host-A"], "bad-host"),
    (V, ["host_a"], "bad-host"),
    (V, ["x" * 70 + "-host"], "bad-host"),
    (V, [f"host-{n}-host" for n in range(9)], "too-many-hosts"),
])
def test_a_question_the_bus_does_not_answer(version, names, reason) -> None:
    with pytest.raises(update_outcomes.BadQuestionError) as refused:
        update_outcomes.checked_question(version, names)
    assert refused.value.reason == reason


def test_a_name_asked_twice_is_answered_once() -> None:
    assert update_outcomes.checked_question(V, ["host-a-host", "host-a-host"]) == (V, ["host-a-host"])


# ---- the route -----------------------------------------------------------------------------------


def ask(client, key: str, version: str, *names: str):
    query = "&".join([f"version={version}", *(f"host={name}" for name in names)])
    return client.get(f"{OUTCOMES}?{query}", headers=_auth(key))


def test_a_host_learns_how_a_named_host_did_and_nothing_more(log) -> None:  # noqa: F811
    client, _, _, key, _, clock, *_ = log
    assert send(client, key, batch(
        event("update-applied", version=V, previous="2026.12.04"),
        event("self-check-failed", reason="tree-mismatch"),
    )).status_code == 201

    answer = ask(client, key, V, HOST, "host-unknown-host")

    assert answer.status_code == 200, answer.text
    assert answer.json() == {"version": V, "hosts": {HOST: "self-check-failed", "host-unknown-host": "none"}}


def test_an_applied_release_reads_applied(log) -> None:  # noqa: F811
    client, _, _, key, *_ = log
    assert send(client, key, batch(event("update-applied", version=V, previous="2026.12.04"))).status_code == 201
    assert ask(client, key, V, HOST).json() == {"version": V, "hosts": {HOST: "applied"}}
    assert ask(client, key, OTHER, HOST).json() == {"version": OTHER, "hosts": {HOST: "none"}}


def test_an_agent_that_is_not_a_host_may_not_ask(log) -> None:  # noqa: F811
    client, *_, agents = log
    stranger = _agent_key(agents, "someone-lab-linux")
    answer = ask(client, stranger, V, HOST)
    assert answer.status_code == 403
    assert answer.json() == {"detail": "not-a-host"}


def test_a_bad_question_is_refused_with_its_reason(log) -> None:  # noqa: F811
    client, _, _, key, *_ = log
    assert ask(client, key, "latest", HOST).json() == {"detail": "bad-version"}
    assert ask(client, key, V).json() == {"detail": "no-hosts"}


def test_the_route_needs_an_agent_credential(log) -> None:  # noqa: F811
    client, *_ = log
    assert client.get(f"{OUTCOMES}?version={V}&host={HOST}").status_code == 401


# ---- the two new events, and the status fields ---------------------------------------------------


def test_the_release_rings_contract_batch_is_accepted() -> None:
    data = (CONTRACTS / "batch-release-rings.json").read_bytes()
    assert hashlib.sha256(data).hexdigest() == RINGS_SHA256
    assert bus_events.host_batch_refusal(json.loads(data), HOST) is None


@pytest.mark.parametrize(("type_name", "fields"), [
    ("held-by-test-ring", {"version": V, "test_host": "host-sbtest2-host", "outcome": "update-failed"}),
    ("held-by-test-ring", {"version": V, "test_host": "host-sbtest2-host", "outcome": "self-check-failed"}),
    ("clock-behind-release", {"version": V}),
])
def test_the_rings_events_are_accepted(type_name, fields) -> None:
    assert bus_events.host_batch_refusal(batch(event(type_name, **fields)), HOST) is None


@pytest.mark.parametrize("fields", [
    {"version": V, "test_host": "Host Two", "outcome": "update-failed"},
    {"version": V, "test_host": "host-sbtest2-host", "outcome": "Update Failed"},
    {"version": "latest", "test_host": "host-sbtest2-host", "outcome": "update-failed"},
])
def test_a_rings_event_whose_field_does_not_fit_is_refused(fields) -> None:
    assert bus_events.host_batch_refusal(batch(event("held-by-test-ring", **fields)), HOST) == "bad-value"


def test_the_rings_events_are_warnings() -> None:
    assert bus_events.HOST_TYPES["held-by-test-ring"] == (("version", "test_host", "outcome"), "warning")
    assert bus_events.HOST_TYPES["clock-behind-release"] == (("version",), "warning")


def test_the_ring_fields_are_for_the_operator_only() -> None:
    update = {"version": V, "when": "2026-12-05T03:00:00Z", "ring": "main", "due_at": "2026-12-06T03:00:00Z",
              "held_by": "test-ring", "held_version": V}
    shown = host_status.for_device({"update": dict(update)})
    assert shown["update"] == {"version": V, "when": "2026-12-05T03:00:00Z"}

