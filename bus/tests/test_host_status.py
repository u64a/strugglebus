"""Worker hosts report what they are doing; the App's Hosts page reads it."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from strugglebus.store._humans import HUMAN_ONE_ID
from strugglebus import host_status
from strugglebus.errors import AgentNotFoundError, CredentialConflictError, DomainValidationError
from strugglebus.migrations import LATEST_SCHEMA_VERSION
from strugglebus.models import LifecycleActor
from test_mobile_write_path import _auth, _grant, surface  # noqa: F401
from test_site_documents import _agent_key
from test_spn_onboarding import _actor, _create_spn, spn_client  # noqa: F401
from test_spn_worker_lifecycle import _worker

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "host-status"
#: The contract files, pinned: one changed by accident fails here, not by quietly agreeing with itself.
PINNED = {
    "snapshot-v2.json": "4e6d449980447d716b369ad195ea950a6f406f8e46f145e484469e6c660dffbf",
    "snapshot-v2-device.json": "e9ee32d76babf60045491e8ea5a4e2b8cd937a251b00cdaba56823271ebad30f",
    "sample-v2.json": "f0377cc9142d2c9a2382d18ae9d9c5eaeb2d89a5815077964f45b238fa1e3ca3",
    "snapshot-v2-command-seq.json": "95690f35ae7cb5c6da559f89dbcb2fab83862e70c6641ce52c71f4de1a7f0c72",
    "snapshot-v2-limits.json": "da08672d8ba01266ff72d03ec74c25e746ede75752cfdaa9fa940e10bee177ab",
    "snapshot-v2-copilot-signin.json": "f216d166ec4298949d6672d7a870ecb9ce6a54a4dc18acedd25b8b3c7a477d98",
    "snapshot-v2-running-tasks.json": "e78d77dbfeced3ab2a374b4c3c468ccff7e0aa72ef2d56f5c0996474cdcb6ff7",
    "snapshot-v2-tools.json": "91717a91598105a716ec8045315c0d876a5b008443613f7db957575093e8801c",
}
STATUS = "/api/hosts/status"
HOSTS = "/api/mobile/hosts/status"
ADMIN_HOSTS = "/api/mobile/admin/hosts/status"
HOST = "host-box1-host"
START = datetime(2026, 11, 27, 4, 0, 0, tzinfo=UTC)


def contract(name: str) -> dict:
    data = (CONTRACTS / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == PINNED[name], f"{name} changed: {hashlib.sha256(data).hexdigest()}"
    return json.loads(data)


def snapshot(**changed) -> dict:
    return {**contract("snapshot-v2.json"), **changed}


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def forward(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def agent_id(store, name: str) -> str:
    with sqlite3.connect(store.database_path) as connection:
        return connection.execute("SELECT id FROM agents WHERE name = ?", (name,)).fetchone()[0]


def mark(client, secret, grant, target: str, name: str, action: str = "mark", **changed):
    body = {
        "request_id": str(uuid.uuid4()), "action": action, "expected_name": name,
        "reason": "enrolled before host codes", "grant_secret": grant, **changed,
    }
    return client.post(f"/api/mobile/admin/agents/{target}/host", json=body, headers=_auth(secret))


@pytest.fixture
def hosts(surface):  # noqa: F811
    """A bus with one marked host, a clock the test moves, and the device's grant."""
    client, secret, agents, store = surface
    clock = Clock()
    client.app.state.host_status_service = host_status.HostStatusService(store, clock=clock)
    key = _agent_key(agents, HOST)
    grant = _grant(client, secret)
    target = agent_id(store, HOST)
    assert mark(client, secret, grant, target, HOST).status_code == 200
    return client, secret, grant, key, target, clock, store, agents


def report(client, key: str, body: object = None, **changed):
    payload = snapshot(**changed) if body is None else body
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return client.post(STATUS, content=data, headers={**_auth(key), "Content-Type": "application/json"})


# ---- the schema -------------------------------------------------------------------------------


def test_schema_twenty_five_adds_the_host_and_event_tables(surface) -> None:  # noqa: F811
    _, _, _, store = surface
    assert LATEST_SCHEMA_VERSION >= 25
    with sqlite3.connect(store.database_path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
        assert {"host_agents", "host_agent_audit", "host_status", "host_status_samples", "bus_events"} <= tables
        connection.execute(
            "INSERT INTO bus_events (event_id, received_at, source, level, type, subject, fields) "
            "VALUES (?, 'now', 'bus', 'info', 'started', '', '{}')", (str(uuid.uuid4()),),
        )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("UPDATE bus_events SET level = 'error'")
        connection.execute("DELETE FROM bus_events")


# ---- the check of a snapshot ------------------------------------------------------------------


def test_the_contract_snapshot_is_accepted_and_its_filter_and_sample_match_the_contract() -> None:
    whole = contract("snapshot-v2.json")

    assert host_status.refusal(whole, HOST) is None
    assert host_status.for_device(whole) == contract("snapshot-v2-device.json")
    assert host_status.sample(whole, "2026-11-27T04:00:00Z") == contract("sample-v2.json")
    # The filter works on a copy.
    assert whole["account"] == "sbworker" and whole["bus"]["channel"] == "worker-hosts"


@pytest.mark.parametrize("change,reason", [
    ({"agent": "host-other-host"}, "wrong-agent"),
    ({"v": 1}, "bad-value:v"),
    ({"v": 2.0}, "bad-value:v"),
    ({"v": True}, "bad-value:v"),
    ({"state": "sleeping"}, "bad-value:state"),
    ({"host": "x" * 32}, "bad-value:host"),
    ({"serial": -1}, "bad-value:serial"),
    ({"serial": True}, "bad-value:serial"),
    ({"dedicated": 1}, "bad-value:dedicated"),
    ({"outbox": "0"}, "bad-value:outbox"),
    ({"warnings": ["x"] * 9}, "bad-value:warnings"),
    ({"warnings": [7]}, "bad-value:warnings"),
    ({"warnings": "isolation-weak"}, "bad-value:warnings"),
    ({"problem": {"code": "disk-low"}}, "missing-field:problem"),
    ({"problem": {"code": "disk-low", "text": "Low.", "path": "C:\\\\x"}}, "unknown-field:problem"),
    ({"update": "soon"}, "bad-value:update"),
    ({"task_id": "abc"}, "unknown-field"),
    ({"machine": {"cpu_pct": 1.0}}, "missing-field:machine"),
    ({"machine": {"cpu_pct": float("inf"), "ram_free_gb": 1, "disk_free_gb": 1, "commit_pct": 1}}, "bad-value:machine.cpu_pct"),
    ({"machine": {"cpu_pct": "37", "ram_free_gb": 1, "disk_free_gb": 1, "commit_pct": 1}}, "bad-value:machine.cpu_pct"),
    ({"bus": {"state": "ok", "channel": "c", "channel_state": "lost"}}, "bad-value:bus.channel_state"),
    ({"engines": [{"name": "ghcp"}]}, "missing-field:engines"),
    ({"workers": {"busy": 0, "max": 1, "claiming": 0, "running": [{"slot": "w", "engine": "e", "model": "m", "minutes": 1, "task": "t"}]}},
     "unknown-field:workers.running"),
])
def test_a_snapshot_that_does_not_fit_is_refused_with_the_place_and_never_its_text(change, reason) -> None:
    assert host_status.refusal(snapshot(**change), HOST) == reason


@pytest.mark.parametrize("value", [None, [], "text", 7])
def test_something_that_is_not_a_snapshot_is_refused(value) -> None:
    assert host_status.refusal(value, HOST) == "bad-snapshot"


def test_a_missing_top_level_field_is_refused() -> None:
    short = snapshot()
    del short["tasks"]
    assert host_status.refusal(short, HOST) == "missing-field"


@pytest.mark.parametrize("pwsh", ["7.5.4", None])
def test_a_field_added_later_is_accepted_with_or_without_it_and_checked_when_sent(hosts, pwsh) -> None:
    """A host and its bus are not updated at the same moment: neither order may break reporting."""
    client, secret, grant, key, *_ = hosts

    assert host_status.refusal(snapshot(), HOST) is None
    assert report(client, key, pwsh=pwsh).status_code == 201

    shown = client.get(HOSTS, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert shown["pwsh"] == pwsh
    assert host_status.refusal(snapshot(pwsh=7), HOST) == "bad-value:pwsh"
    assert host_status.refusal(snapshot(pwsh="x" * 33), HOST) == "bad-value:pwsh"


COMMAND = {"nonce": "n-1", "verb": "pause", "result": "refused", "reason": "bad-signature"}


def test_the_contract_snapshot_with_a_command_number_is_accepted_and_shown_to_every_device(hosts) -> None:
    client, secret, _, key, *_ = hosts
    whole = contract("snapshot-v2-command-seq.json")

    assert host_status.refusal(whole, HOST) is None
    assert host_status.for_device(whole)["last_command"] == whole["last_command"]
    assert report(client, key, whole).status_code == 201
    shown = client.get(HOSTS, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert shown["last_command"]["command_seq"] == 9_007_199_254_740_991


@pytest.mark.parametrize("command_seq", [1, 1_000_001, 9_007_199_254_740_991, None])
def test_the_last_command_may_carry_the_bus_number_or_null(command_seq) -> None:
    assert host_status.refusal(snapshot(last_command={**COMMAND, "command_seq": command_seq}), HOST) is None


def test_the_last_command_without_the_bus_number_is_accepted_as_before() -> None:
    assert host_status.refusal(snapshot(last_command=COMMAND), HOST) is None
    assert host_status.refusal(snapshot(last_command=None), HOST) is None


@pytest.mark.parametrize("command_seq", [0, -1, True, False, "30186", 30186.0, 9_007_199_254_740_992, 2**63])
def test_a_bad_bus_number_in_the_last_command_is_refused(command_seq) -> None:
    changed = snapshot(last_command={**COMMAND, "command_seq": command_seq})
    assert host_status.refusal(changed, HOST) == "bad-value:last_command.command_seq"


# ---- the limits a host is using ---------------------------------------------------------------


LIMITS = contract("snapshot-v2-limits.json")["limits"]
#: Each number in the limits with its lowest and highest value.
LIMIT_BOUNDS = {
    "max_workers": (1, 256),
    "worker_commit_gb": (0, 1024),
    "min_free_ram_gb": (0, 1024),
    "guard_free_gb": (0, 1024),
    "max_commit_pct": (1, 100),
    "guard_commit_pct": (1, 100),
    "installed_gb": (0, 65536),
}
#: The numbers that may be a float as well as an int.
LIMIT_NUMBERS = sorted(set(LIMIT_BOUNDS) - {"max_workers"})


def limits_refusal(**limits) -> str | None:
    return host_status.refusal(snapshot(limits=limits), HOST)


def test_the_contract_snapshot_with_limits_is_accepted_and_shown_to_an_operator_only(hosts) -> None:
    client, secret, grant, key, target, *_ = hosts
    whole = contract("snapshot-v2-limits.json")

    assert set(whole) - set(contract("snapshot-v2.json")) == {"limits"}
    assert host_status.refusal(whole, HOST) is None
    assert "limits" not in host_status.for_device(whole)
    assert report(client, key, whole).status_code == 201

    shown = client.get(HOSTS, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert "limits" not in shown
    assert shown == contract("snapshot-v2-device.json")
    admin = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert admin["limits"] == LIMITS
    # A chart has no use for them, so the history sample leaves them out.
    [kept] = history(client, secret, target).json()["samples"]
    assert "limits" not in kept


DETAIL = "free memory 3.1 GB of 7.8 GB, below the 4 GB floor; commit 91% of 95%"


def test_the_problem_detail_and_limits_reach_an_operator_and_no_other_device(hosts) -> None:
    client, secret, grant, key, *_ = hosts
    whole = {**contract("snapshot-v2-limits.json"), "problem_detail": DETAIL}

    assert report(client, key, whole).status_code == 201

    answer = client.get(HOSTS, headers=_auth(secret))
    shown = answer.json()["hosts"][0]["snapshot"]
    assert "limits" not in shown and "problem_detail" not in shown
    assert shown == contract("snapshot-v2-device.json")
    # Nor any of their values anywhere in the answer.
    assert DETAIL not in answer.text
    for name in ("worker_commit_gb", "max_commit_pct", "guard_free_gb", "installed_gb", "profile", "chosen", "migrated"):
        assert name not in answer.text
    admin = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert admin["limits"] == LIMITS
    assert admin["problem_detail"] == DETAIL


def test_a_status_without_limits_or_problem_detail_is_served_to_both_readers_as_before(hosts) -> None:
    client, secret, grant, key, *_ = hosts
    assert report(client, key, contract("snapshot-v2.json")).status_code == 201

    shown = client.get(HOSTS, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert shown == contract("snapshot-v2-device.json")
    admin = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert admin == contract("snapshot-v2.json")


@pytest.mark.parametrize("detail", ["", "x", "x" * 256])
def test_a_problem_detail_up_to_256_characters_is_accepted(detail) -> None:
    assert host_status.refusal(snapshot(problem_detail=detail), HOST) is None


@pytest.mark.parametrize("detail", ["x" * 257, None, 7, ["x"], {"text": "x"}])
def test_a_problem_detail_that_is_not_short_text_is_refused(detail) -> None:
    assert host_status.refusal(snapshot(problem_detail=detail), HOST) == "bad-value:problem_detail"


def test_a_status_without_limits_is_accepted_as_before() -> None:
    assert "limits" not in contract("snapshot-v2.json")
    assert host_status.refusal(snapshot(), HOST) is None


def test_chosen_takes_exactly_four_words_and_the_shared_case_uses_the_first_three() -> None:
    assert host_status.SOURCES == ("table", "config", "migrated", "app")
    assert set(LIMITS["chosen"].values()) == set(host_status.SOURCES) - {"app"}


def test_a_limit_set_from_the_app_is_accepted() -> None:
    # B-88: set-limits. The shared contract gains "app" when the host sends it; the bus is first.
    assert limits_refusal(**{**LIMITS, "chosen": {**LIMITS["chosen"], "max_workers": "app"}}) is None
    assert limits_refusal(**{**LIMITS, "chosen": {**LIMITS["chosen"], "max_workers": "owner"}}) == "bad-value:limits.chosen.max_workers"


def test_empty_limits_are_accepted() -> None:
    assert limits_refusal() is None
    assert limits_refusal(chosen={}) is None


@pytest.mark.parametrize("name", sorted(LIMITS))
def test_each_limit_may_be_sent_alone(name) -> None:
    assert limits_refusal(**{name: LIMITS[name]}) is None


@pytest.mark.parametrize("name", sorted(host_status.CHOSEN))
@pytest.mark.parametrize("source", host_status.SOURCES)
def test_each_chosen_limit_may_be_sent_alone(name, source) -> None:
    assert limits_refusal(chosen={name: source}) is None


@pytest.mark.parametrize("profile", host_status.PROFILES)
def test_every_profile_is_accepted(profile) -> None:
    assert limits_refusal(profile=profile) is None


@pytest.mark.parametrize("name", sorted(LIMIT_BOUNDS))
def test_each_limit_is_accepted_at_its_bounds_and_refused_one_past_them(name) -> None:
    lowest, highest = LIMIT_BOUNDS[name]
    assert limits_refusal(**{name: lowest}) is None
    assert limits_refusal(**{name: highest}) is None
    assert limits_refusal(**{name: lowest - 1}) == f"bad-value:limits.{name}"
    assert limits_refusal(**{name: highest + 1}) == f"bad-value:limits.{name}"


@pytest.mark.parametrize("name", LIMIT_NUMBERS)
def test_a_number_limit_may_be_a_float_and_is_refused_just_past_its_bounds(name) -> None:
    lowest, highest = LIMIT_BOUNDS[name]
    assert limits_refusal(**{name: float(lowest)}) is None
    assert limits_refusal(**{name: highest - 0.5}) is None
    assert limits_refusal(**{name: lowest - 0.01}) == f"bad-value:limits.{name}"
    assert limits_refusal(**{name: highest + 0.01}) == f"bad-value:limits.{name}"


@pytest.mark.parametrize("name", sorted(LIMIT_BOUNDS))
@pytest.mark.parametrize("value", [True, False, "2", None, float("nan"), float("inf"), float("-inf"), [2], {}])
def test_a_limit_that_is_not_a_number_is_refused(name, value) -> None:
    assert limits_refusal(**{name: value}) == f"bad-value:limits.{name}"


@pytest.mark.parametrize("value", [2.0, 2.5])
def test_the_most_workers_is_a_whole_number(value) -> None:
    assert limits_refusal(max_workers=value) == "bad-value:limits.max_workers"


@pytest.mark.parametrize("profile", ["16gb", "12-24GB", "", "under-12gb ", 12, None])
def test_a_profile_outside_the_list_is_refused(profile) -> None:
    assert limits_refusal(profile=profile) == "bad-value:limits.profile"


@pytest.mark.parametrize("source", ["default", "Table", "Migrated", "", None, True, 1])
def test_a_chosen_value_outside_the_list_is_refused(source) -> None:
    assert limits_refusal(chosen={"max_workers": source}) == "bad-value:limits.chosen.max_workers"


@pytest.mark.parametrize(("limits", "reason"), [
    ({**LIMITS, "max_ram_gb": 8}, "unknown-field:limits"),
    ({"note": "small host"}, "unknown-field:limits"),
    ({"chosen": {**LIMITS["chosen"], "installed_gb": "table"}}, "unknown-field:limits.chosen"),
    # A limit that is reported but cannot be chosen is not a key of chosen.
    ({"chosen": {"max_commit_pct": "config"}}, "unknown-field:limits.chosen"),
    ({"chosen": ["max_workers"]}, "bad-value:limits.chosen"),
])
def test_an_unknown_key_in_the_limits_or_in_chosen_is_refused(limits, reason) -> None:
    assert limits_refusal(**limits) == reason


@pytest.mark.parametrize("limits", [None, [], "none", 2])
def test_limits_that_are_not_an_object_are_refused(limits) -> None:
    assert host_status.refusal(snapshot(limits=limits), HOST) == "bad-value:limits"


def test_the_limits_do_not_loosen_the_other_numbers() -> None:
    assert host_status.refusal(snapshot(machine={**contract("snapshot-v2.json")["machine"], "cpu_pct": True}), HOST) == "bad-value:machine.cpu_pct"
    assert host_status.refusal(snapshot(workers={**contract("snapshot-v2.json")["workers"], "max": 2.0}), HOST) == "bad-value:workers.max"


# ---- which sign-in the host's Copilot uses -----------------------------------------------------


def test_the_contract_snapshot_with_copilot_auth_is_accepted_and_shown_to_an_operator_only(hosts) -> None:
    client, secret, grant, key, target, *_ = hosts
    whole = contract("snapshot-v2-copilot-signin.json")

    assert set(whole) - set(contract("snapshot-v2.json")) == {"copilot_auth"}
    assert whole["copilot_auth"] == "device"
    assert host_status.refusal(whole, HOST) is None
    assert host_status.for_device(whole) == contract("snapshot-v2-device.json")
    assert report(client, key, whole).status_code == 201

    # A device without the operator grant: the field is not there, nor its value anywhere in the answer.
    answer = client.get(HOSTS, headers=_auth(secret))
    shown = answer.json()["hosts"][0]["snapshot"]
    assert "copilot_auth" not in shown
    assert shown == contract("snapshot-v2-device.json")
    assert "copilot_auth" not in answer.text and '"device"' not in answer.text
    # An operator, with the grant: the whole snapshot, the field with it.
    admin = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert admin == whole
    # A chart has no use for it, so the history sample leaves it out.
    [kept] = history(client, secret, target).json()["samples"]
    assert "copilot_auth" not in kept


@pytest.mark.parametrize("value", ["device", "token", "none"])
def test_each_copilot_sign_in_is_accepted_and_reaches_an_operator_alone(hosts, value) -> None:
    client, secret, grant, key, *_ = hosts

    assert host_status.refusal(snapshot(copilot_auth=value), HOST) is None
    assert report(client, key, copilot_auth=value).status_code == 201

    shown = client.get(HOSTS, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert "copilot_auth" not in shown
    admin = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert admin["copilot_auth"] == value


def test_a_status_without_copilot_auth_is_accepted_as_before() -> None:
    assert "copilot_auth" not in contract("snapshot-v2.json")
    assert host_status.refusal(snapshot(), HOST) is None


# Refused like the other `_later` fields of fixed words (`limits.profile`, `sign_in.state`): a null is
# refused too, since a host that does not know leaves the field out.
@pytest.mark.parametrize("value", ["Device", "token ", "", "github", "oauth", 1, 0, True, False, None, ["device"], {"device": True}])
def test_a_copilot_sign_in_outside_the_three_words_is_refused(value) -> None:
    assert host_status.refusal(snapshot(copilot_auth=value), HOST) == "bad-value:copilot_auth"


FINGERPRINT = "SHA256:" + "A" * 43
NEWER = {
    "signers": [{"fingerprint": FINGERPRINT, "key_type": "sk-ssh-ed25519@openssh.com", "namespaces": "strugglebus-fleet,strugglebus-host-command"}],
    "signers_total": 3,
    # The signers document this PC applied (B-121 phase 3); bus first, until the host's PR B sends it.
    "signers_serial": 7,
    "sign_in": {"nonce": "n-1", "tool": "gh", "state": "code", "code": "AB12-CD34", "expires_at": "2026-11-28T05:00:00Z"},
    "sign_in_key": {"x25519": "B" * 43 + "=", "fingerprint": FINGERPRINT},
    "claude_token_since": "2026-11-28",
    "github_token_since": "2026-11-28",
    "github_token_expires": "2027-02-26",
}


def test_the_newer_admin_only_fields_are_accepted_together_or_not_at_all_and_hidden_from_devices(hosts) -> None:
    """What a host trusts and how it is signed in: sent by newer hosts, never required, never shown without the grant."""
    client, secret, grant, key, target, *_ = hosts

    assert host_status.refusal(snapshot(), HOST) is None
    assert host_status.refusal(snapshot(**NEWER), HOST) is None
    assert report(client, key, **NEWER).status_code == 201

    shown = client.get(HOSTS, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert not set(NEWER) & set(shown)
    whole = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert {name: whole[name] for name in NEWER} == NEWER
    [kept] = history(client, secret, target).json()["samples"]
    assert not set(NEWER) & set(kept)


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"signers": "none"}, "bad-value:signers"),
        ({"signers": [{"fingerprint": FINGERPRINT, "key_type": "ssh-ed25519"}]}, "missing-field:signers"),
        ({"signers": [{"fingerprint": "MD5:abc", "key_type": "ssh-ed25519", "namespaces": ""}]}, "bad-value:signers.fingerprint"),
        ({"signers": [{"fingerprint": FINGERPRINT, "key_type": "ssh-ed25519", "namespaces": "a b"}]}, "bad-value:signers.namespaces"),
        ({"signers": [{"fingerprint": FINGERPRINT, "key_type": "ssh-ed25519", "namespaces": "", "key": "AAAA"}]}, "unknown-field:signers"),
        ({"signers": [NEWER["signers"][0]] * 17}, "bad-value:signers"),
        ({"signers_total": -1}, "bad-value:signers_total"),
        ({"signers_total": 1001}, "bad-value:signers_total"),
        ({"signers_serial": 0}, "bad-value:signers_serial"),
        ({"signers_serial": "7"}, "bad-value:signers_serial"),
        ({"signers_serial": True}, "bad-value:signers_serial"),
        ({"signers_serial": 2**53}, "bad-value:signers_serial"),
        ({"sign_in": {"nonce": "n", "tool": "gh"}}, "missing-field:sign_in"),
        ({"sign_in": {"nonce": "n", "tool": "gh", "state": "waiting"}}, "bad-value:sign_in.state"),
        ({"sign_in": {"nonce": "n", "tool": "gh", "state": "code", "code": "a token, not a code"}}, "bad-value:sign_in.code"),
        ({"sign_in": {"nonce": "n", "tool": "gh", "state": "done", "token": "x"}}, "unknown-field:sign_in"),
        ({"sign_in_key": {"x25519": "short", "fingerprint": FINGERPRINT}}, "bad-value:sign_in_key.x25519"),
        ({"claude_token_since": "yesterday"}, "bad-value:claude_token_since"),
        ({"claude_token_since": "2026-11-28\n"}, "bad-value:claude_token_since"),
        ({"github_token_since": "yesterday"}, "bad-value:github_token_since"),
        ({"github_token_since": "2026-11-28T05:00:00Z"}, "bad-value:github_token_since"),
        ({"github_token_since": "2026-11-28\n"}, "bad-value:github_token_since"),
        ({"github_token_since": 20261128}, "bad-value:github_token_since"),
        ({"github_token_expires": "next year"}, "bad-value:github_token_expires"),
        ({"github_token_expires": "2027-02-26T05:00:00Z"}, "bad-value:github_token_expires"),
        ({"github_token_expires": "2027-02-26\n"}, "bad-value:github_token_expires"),
        ({"github_token_expires": 20270226}, "bad-value:github_token_expires"),
    ],
)
def test_a_newer_field_that_is_sent_is_checked_as_hard_as_any_other(changed, reason) -> None:
    assert host_status.refusal(snapshot(**changed), HOST) == reason


def test_a_failed_sign_in_may_say_why_and_one_with_no_code_carries_none() -> None:
    assert host_status.refusal(snapshot(sign_in={"nonce": "n", "tool": "claude", "state": "failed", "reason": None}), HOST) is None
    assert host_status.refusal(snapshot(sign_in={"nonce": "n", "tool": "claude", "state": "failed", "reason": "timed out"}), HOST) is None
    assert host_status.refusal(snapshot(sign_in={"nonce": "n", "tool": "gh", "state": "starting"}), HOST) is None


def test_fields_that_may_be_empty_are_accepted_empty() -> None:
    quiet = snapshot(
        update=None, last_command=None, problem=None, model=None, ghcp_ok=None, warnings=[],
        machine=dict.fromkeys(host_status.MACHINE), engines=[],
        fleet={"source": None, "serial": None, "coordinators": None, "state": None},
    )
    assert host_status.refusal(quiet, HOST) is None
    assert host_status.for_device({**quiet, "bus": None})["bus"] is None


# ---- a host reports ---------------------------------------------------------------------------


def test_a_marked_host_reports_and_the_bus_stamps_its_own_time(hosts) -> None:
    client, secret, grant, key, target, clock, *_ = hosts

    stored = report(client, key, started_at="1999-01-01T00:00:00Z")

    assert stored.status_code == 201, stored.text
    assert stored.json() == {"received_at": "2026-11-27T04:00:00Z"}
    clock.forward(30)
    listed = client.get(HOSTS, headers=_auth(secret)).json()
    assert listed["now"] == "2026-11-27T04:00:30Z"
    [host] = listed["hosts"]
    assert (host["agent_id"], host["agent"], host["received_at"]) == (target, HOST, "2026-11-27T04:00:00Z")
    assert host["snapshot"] == {**contract("snapshot-v2-device.json"), "started_at": "1999-01-01T00:00:00Z"}


def test_only_an_administrator_gets_the_account_the_warnings_and_the_channel(hosts) -> None:
    client, secret, grant, key, *_ = hosts
    report(client, key)

    device = client.get(HOSTS, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    admin = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret))

    assert admin.status_code == 200 and admin.headers["cache-control"] == "no-store"
    assert admin.json()["hosts"][0]["snapshot"] == contract("snapshot-v2.json")
    for hidden in ("account", "dedicated", "warnings"):
        assert hidden not in device
    assert device["bus"] == {"state": "ok"}
    assert client.post(ADMIN_HOSTS, json={"grant_secret": "wrong"}, headers=_auth(secret)).status_code == 401
    assert client.post(ADMIN_HOSTS, json={"grant_secret": grant}).status_code == 401
    assert client.get(HOSTS).status_code == 401


def test_an_agent_that_is_not_marked_may_not_report_whatever_its_name(hosts) -> None:
    client, *_, agents = hosts
    lookalike = _agent_key(agents, "host-fake-host")

    refused = report(client, lookalike, agent="host-fake-host")

    assert refused.status_code == 403 and refused.json() == {"detail": "not-a-host"}
    assert report(client, "sb1_not-a-credential").status_code == 401


def test_a_report_under_another_hosts_name_is_refused(hosts) -> None:
    client, secret, grant, key, *_ = hosts

    refused = report(client, key, agent="host-other-host")

    assert refused.status_code == 400 and refused.json() == {"detail": "wrong-agent"}
    assert client.get(HOSTS, headers=_auth(secret)).json()["hosts"][0]["snapshot"] is None


@pytest.mark.parametrize("body,status,detail", [
    (b"{not json", 400, "bad-json"),
    (b"[" * 100_0 + b"]" * 100_0, 400, "bad-snapshot"),
    (b"[]", 400, "bad-snapshot"),
    (b" " * (16 * 1024 + 1), 413, "too-large"),
])
def test_a_report_that_cannot_be_read_is_refused(hosts, body, status, detail) -> None:
    client, _, _, key, *_ = hosts

    refused = report(client, key, body)

    assert (refused.status_code, refused.json()) == (status, {"detail": detail})


def test_a_report_exactly_at_the_size_limit_is_read(hosts) -> None:
    client, _, _, key, *_ = hosts
    body = json.dumps(snapshot()).encode()

    assert report(client, key, body + b" " * (16 * 1024 - len(body))).status_code == 201


def test_a_host_may_report_once_every_ten_seconds(hosts) -> None:
    client, _, _, key, _, clock, *_ = hosts
    assert report(client, key).status_code == 201

    clock.forward(4)
    early = report(client, key)
    clock.forward(6)
    on_time = report(client, key)

    assert (early.status_code, early.json(), early.headers["retry-after"]) == (429, {"detail": "too-soon"}, "7")
    assert on_time.status_code == 201


def test_a_clock_set_back_does_not_shut_a_host_out_for_long(hosts) -> None:
    client, _, _, key, _, clock, *_ = hosts
    report(client, key)

    clock.forward(-3600)
    refused = report(client, key)

    assert refused.status_code == 429 and refused.headers["retry-after"] == "10"


def test_storage_trouble_is_unavailable(hosts, monkeypatch) -> None:
    from strugglebus.errors import StorageError

    client, secret, _, key, target, *_ = hosts

    def broken(*args, **kwargs):
        raise StorageError("disk")

    service = client.app.state.host_status_service
    monkeypatch.setattr(service._store, "record_host_status", broken)
    monkeypatch.setattr(service._store, "host_statuses", broken)
    monkeypatch.setattr(service._store, "host_status_samples", broken)

    assert report(client, key).status_code == 503
    assert client.get(HOSTS, headers=_auth(secret)).status_code == 503
    assert client.get(f"/api/mobile/hosts/{target}/status/history", headers=_auth(secret)).status_code == 503


# ---- history ----------------------------------------------------------------------------------


def history(client, secret, target, **query):
    return client.get(f"/api/mobile/hosts/{target}/status/history", params=query, headers=_auth(secret))


def test_history_is_a_sample_of_each_report_oldest_first(hosts) -> None:
    client, secret, _, key, target, clock, *_ = hosts
    for busy in (1, 2, 3):
        workers = {**snapshot()["workers"], "busy": busy}
        assert report(client, key, workers=workers).status_code == 201
        clock.forward(60)

    answer = history(client, secret, target).json()

    assert answer["agent_id"] == target and answer["now"] == "2026-11-27T04:03:00Z"
    assert [(s["received_at"], s["workers"]["busy"]) for s in answer["samples"]] == [
        ("2026-11-27T04:00:00Z", 1), ("2026-11-27T04:01:00Z", 2), ("2026-11-27T04:02:00Z", 3),
    ]
    assert answer["samples"][1] == {**contract("sample-v2.json"), "received_at": "2026-11-27T04:01:00Z"}
    later = history(client, secret, target, since="2026-11-27T04:01:30Z").json()
    assert [s["workers"]["busy"] for s in later["samples"]] == [3]


def test_history_keeps_twelve_hours_and_no_more(hosts) -> None:
    client, secret, _, key, target, clock, *_ = hosts
    report(client, key)
    clock.forward(11 * 3600)
    report(client, key)
    clock.forward(3600 + 1)
    report(client, key)

    kept = [s["received_at"] for s in history(client, secret, target, since="2020-01-01T00:00:00Z").json()["samples"]]

    assert kept == ["2026-11-27T15:00:00Z", "2026-11-27T16:00:01Z"]


def test_history_is_only_for_a_marked_host_and_needs_a_time_zone(hosts) -> None:
    client, secret, _, _, target, *_, agents = hosts
    _agent_key(agents, "plain-agent")
    plain = agent_id(hosts[6], "plain-agent")

    assert history(client, secret, plain).status_code == 404
    assert history(client, secret, str(uuid.uuid4())).status_code == 404
    assert history(client, secret, target, since="2026-11-27T04:00:00").status_code == 422
    assert client.get(f"/api/mobile/hosts/{target}/status/history").status_code == 401


def test_samples_of_a_host_that_stopped_reporting_are_removed_by_the_sweep(hosts) -> None:
    client, secret, _, key, target, clock, store, _ = hosts
    report(client, key)
    clock.forward(60)
    report(client, key)

    assert store.remove_expired_host_status_samples(now=clock.now, keep=host_status.HISTORY, batch_size=10) == 0
    clock.forward(12 * 3600)
    assert store.remove_expired_host_status_samples(now=clock.now, keep=host_status.HISTORY, batch_size=1) == 1
    assert store.remove_expired_host_status_samples(now=clock.now, keep=host_status.HISTORY, batch_size=10) == 0
    assert len(history(client, secret, target).json()["samples"]) == 1


# ---- the mark ---------------------------------------------------------------------------------


def test_a_hosts_own_enrolment_marks_its_host_agent_and_not_its_workers(spn_client) -> None:  # noqa: F811
    store = spn_client.app.state.agent_service.store
    enrolment = spn_client.app.state.host_enrollment_service
    issued = enrolment.mint(
        host_prefix="host-office1", request_id=str(uuid.uuid4()), reason="new host", actor=_actor(),
    )
    principal = enrolment.redeem(issued.code, request_id=str(uuid.uuid4()), source="test").credential

    _worker(spn_client, principal, "host-office1-host")
    _worker(spn_client, principal, "host-office1-w01")

    assert store.is_host(agent_id(store, "host-office1-host"))
    assert not store.is_host(agent_id(store, "host-office1-w01"))
    with sqlite3.connect(store.database_path) as connection:
        [record] = connection.execute(
            "SELECT agent_name, action, actor_type, actor_id, reason, request_id FROM host_agent_audit",
        ).fetchall()
        [(enrolment_id,)] = connection.execute("SELECT id FROM host_enrollments").fetchall()
        [(marked_by,)] = connection.execute("SELECT marked_by FROM host_agents").fetchall()
    assert record == (
        "host-office1-host", "marked", "host-enrolment", f"host-enrolment:{enrolment_id}",
        "registered by the service principal of its host enrolment", None,
    )
    assert marked_by == "enrolment"


def test_a_name_that_looks_like_a_hosts_is_not_marked_without_a_host_enrolment(spn_client) -> None:  # noqa: F811
    """An ordinary service principal whose prefix happens to fit registers an ordinary agent."""
    store = spn_client.app.state.agent_service.store
    _, secret = _create_spn(spn_client, prefix="host-office1")

    _worker(spn_client, secret, "host-office1-host")

    assert not store.is_host(agent_id(store, "host-office1-host"))


def test_an_administrator_marks_and_unmarks_a_host_and_both_are_recorded(hosts) -> None:
    client, secret, grant, key, target, _, store, _ = hosts
    report(client, key)

    again = mark(client, secret, grant, target, HOST)
    removed = mark(client, secret, grant, target, HOST, "unmark", reason="retired")

    assert again.json() == {
        "action": "mark", "target_id": target, "target_label": HOST, "applied": False,
        "state": "a worker host", "detail": "Nothing changed. Agent is a worker host.",
        "secret": None, "secret_kind": None,
    }
    assert removed.json()["applied"] is True and removed.json()["detail"] == "Agent is now not a worker host."
    assert client.get(HOSTS, headers=_auth(secret)).json()["hosts"] == []
    assert report(client, key).status_code == 403
    with sqlite3.connect(store.database_path) as connection:
        records = connection.execute(
            "SELECT action, actor_type, actor_id, reason FROM host_agent_audit ORDER BY seq",
        ).fetchall()
        left = [connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
                for table in ("host_agents", "host_status", "host_status_samples")]
    assert records == [
        ("marked", "remote-admin", f"device:phone-one;human:{HUMAN_ONE_ID}", "enrolled before host codes"),
        ("unmarked", "remote-admin", f"device:phone-one;human:{HUMAN_ONE_ID}", "retired"),
    ]
    assert left == [0, 0, 0]


def test_a_repeated_request_changes_nothing(hosts) -> None:
    client, secret, grant, _, target, *_ = hosts
    request_id = str(uuid.uuid4())

    first = mark(client, secret, grant, target, HOST, "unmark", request_id=request_id)
    marked_again = mark(client, secret, grant, target, HOST)
    replayed = mark(client, secret, grant, target, HOST, "unmark", request_id=request_id)

    assert (first.json()["applied"], marked_again.json()["applied"], replayed.json()["applied"]) == (True, True, False)
    assert client.get(HOSTS, headers=_auth(secret)).json()["hosts"][0]["agent"] == HOST


def test_marking_needs_the_grant_the_right_agent_and_a_reason(hosts) -> None:
    client, secret, grant, _, target, *_ = hosts

    assert mark(client, secret, "wrong", target, HOST).status_code == 401
    assert mark(client, secret, grant, target, "another-name").status_code == 409
    assert mark(client, secret, grant, str(uuid.uuid4()), HOST).status_code == 404
    assert mark(client, secret, grant, target, HOST, reason="").status_code == 422
    assert mark(client, secret, grant, target, HOST, action="promote").status_code == 422
    assert mark(client, secret, grant, target, HOST, request_id="not-a-uuid").status_code == 422


def test_the_store_checks_the_mark_request_itself(hosts) -> None:
    *_, target, _, store, _ = hosts
    actor = LifecycleActor(actor_type="local-admin", actor_id="console")
    fine = {"marked": True, "expected_name": HOST, "reason": "r", "request_id": str(uuid.uuid4()),
            "actor": actor, "changed_at": START}

    with pytest.raises(DomainValidationError):
        store.set_host_mark(target, **{**fine, "request_id": "x"})
    with pytest.raises(DomainValidationError):
        store.set_host_mark(target, **{**fine, "reason": " padded "})
    with pytest.raises(DomainValidationError):
        store.set_host_mark(target, **{**fine, "actor": "someone"})
    with pytest.raises(AgentNotFoundError):
        store.set_host_mark(str(uuid.uuid4()), **fine)
    with pytest.raises(CredentialConflictError):
        store.set_host_mark(target, **{**fine, "expected_name": "other"})


# ---- the audit feed ---------------------------------------------------------------------------


def test_every_report_stored_or_refused_reaches_the_audit_feed_with_who_and_how_large(hosts, monkeypatch) -> None:
    client, _, _, key, target, clock, *_ = hosts
    emitted: list[str] = []
    monkeypatch.setattr("strugglebus.api.emit_audit", emitted.append)
    body = json.dumps(snapshot()).encode()

    report(client, key, body)
    report(client, key, body)
    client.get("/api/whoami", headers=_auth(key))

    lines = [json.loads(line.removeprefix("strugglebus-audit ")) for line in emitted]
    assert [(l["event"], l["status"], l["outcome"], l["agent_name"], l["agent_id"], l["request_bytes"]) for l in lines] == [
        ("POST /api/hosts/status", 201, "ok", HOST, target, len(body)),
        ("POST /api/hosts/status", 429, "refused", HOST, target, len(body)),
    ]


def test_marks_reach_the_audit_feed_and_the_devices_log(hosts) -> None:
    from strugglebus import audit_feed

    client, secret, grant, _, target, _, store, _ = hosts
    feed_lines: list[str] = []
    feed = audit_feed.AuditFeed(store, feed_lines.append)
    feed.start_at_end()

    mark(client, secret, grant, target, HOST, "unmark", reason="retired")
    feed.poll_once()

    [line] = [json.loads(text.removeprefix("strugglebus-audit ")) for text in feed_lines if "host_agent_audit" in text]
    assert (line["event"], line["agent_name"], line["agent_id"], line["actor_id"], line["request_bytes"]) == (
        "host-unmarked", HOST, target, f"device:phone-one;human:{HUMAN_ONE_ID}", None,
    )
    assert "retired" not in json.dumps(line)
    shown = client.get("/api/mobile/admin/logs", headers=_auth(secret)).json()["entries"]
    assert [(e["event"], e["subject"]) for e in shown if e["event"].startswith("host-")] == [
        ("host-unmarked", HOST), ("host-marked", HOST),
    ]


def test_reports_that_worked_stay_out_of_the_devices_short_log_and_refusals_stay_in() -> None:
    from strugglebus import audit_feed, server_log

    def line(event: str, status: int) -> str:
        return audit_feed.request_line(ts="2026-11-27T04:00:00.000000Z", event=event, status=status, remote_address="a")

    assert server_log._request_entry(line("POST /api/hosts/status", 201)) is None
    assert server_log._request_entry(line("POST /api/hosts/events", 201)) is None
    assert server_log._request_entry(line("POST /api/hosts/status", 403))["level"] == "warning"
    assert server_log._request_entry(line("POST /api/enrollments/redeem", 201))["level"] == "info"


# ---- which task each running worker has, for the owner's stop-worker command ------------------


RUNNING_TASKS = "snapshot-v2-running-tasks.json"
#: The key in a running row a device is given too: the worker's name, public on the bus already.
DEVICE_TASK_KEYS = ("worker",)
#: The keys in a running row that only an operator is given: with the name, a stop command's target.
ADMIN_TASK_KEYS = ("task_id", "launched_at")
TASK_KEYS = DEVICE_TASK_KEYS + ADMIN_TASK_KEYS
TASK = {"task_id": "00000000-0000-4000-8000-00000000a001", "worker": "w01", "launched_at": 1795749480}


def running_refusal(**row) -> str | None:
    return host_status.refusal(running_snapshot(**row), HOST)


def running_snapshot(**row) -> dict:
    whole = contract("snapshot-v2.json")
    rows = [{"slot": "w01", "engine": "ghcp", "model": "claude-opus-5.5", "minutes": 42, **row}]
    return {**whole, "workers": {**whole["workers"], "running": rows}}


def device_rows(snapshot: dict) -> list[dict]:
    return snapshot["workers"]["running"]


def assert_no_task_keys(answer) -> None:
    """Not in any row, and none of the shared case's task ids or start times anywhere in what was sent."""
    for host in answer.json().get("hosts", []):
        for row in device_rows(host["snapshot"]):
            assert not set(row) & set(ADMIN_TASK_KEYS), row
    for value in ("task_id", "launched_at", "00000000-0000-4000-8000-00000000a00", "179574"):
        assert value not in answer.text, value


def assert_no_stop_target(snapshot: dict) -> None:
    """No row a device gets has what a stop command names besides the worker."""
    for row in device_rows(snapshot):
        assert not ("task_id" in row or "launched_at" in row), row


def test_the_contract_snapshot_with_running_tasks_is_accepted_and_a_device_gets_only_the_worker_names() -> None:
    whole = contract(RUNNING_TASKS)
    before = json.loads(json.dumps(whole))

    assert host_status.refusal(whole, HOST) is None
    rows = device_rows(whole)
    assert [set(TASK_KEYS) <= set(row) for row in rows] == [True, True, False]
    shown = host_status.for_device(whole)
    # Only the task id and start time go: the rest of every row, the worker's name included, and of the
    # snapshot, is what the host sent.
    assert device_rows(shown) == [{k: v for k, v in row.items() if k not in ADMIN_TASK_KEYS} for row in rows]
    assert [row.get("worker") for row in device_rows(shown)] == ["w01", "Worker_7", None]
    assert_no_stop_target(shown)
    device = contract("snapshot-v2-device.json")
    assert {**shown, "workers": None} == {**device, "workers": None}
    # The filter works on a copy.
    assert whole == before


def test_a_device_gets_the_worker_names_but_never_the_tasks_in_the_status_or_its_history_and_an_operator_gets_them_whole(hosts) -> None:
    client, secret, grant, key, target, clock, *_ = hosts
    whole = contract(RUNNING_TASKS)

    assert report(client, key, whole).status_code == 201
    clock.forward(60)
    # A second report replaces the first: neither is ever served with the tasks to a device.
    later = json.loads(json.dumps(whole))
    later["workers"]["running"][0]["minutes"] = 43
    assert report(client, key, later).status_code == 201

    answer = client.get(HOSTS, headers=_auth(secret))
    assert answer.status_code == 200
    assert_no_task_keys(answer)
    assert_no_stop_target(answer.json()["hosts"][0]["snapshot"])
    assert device_rows(answer.json()["hosts"][0]["snapshot"]) == device_rows(host_status.for_device(later))
    assert [row.get("worker") for row in device_rows(answer.json()["hosts"][0]["snapshot"])] == ["w01", "Worker_7", None]

    kept = history(client, secret, target)
    assert kept.status_code == 200 and len(kept.json()["samples"]) == 2
    assert_no_task_keys(kept)
    # The sample a chart reads carries no running rows at all, so no worker names either.
    assert all("running" not in sample["workers"] for sample in kept.json()["samples"])
    assert '"worker"' not in kept.text and "Worker_7" not in kept.text

    admin = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret))
    assert admin.json()["hosts"][0]["snapshot"] == later
    assert [{k: row.get(k) for k in TASK_KEYS} for row in device_rows(admin.json()["hosts"][0]["snapshot"])] == [
        {k: row.get(k) for k in TASK_KEYS} for row in device_rows(whole)
    ]


def test_a_status_whose_rows_have_no_tasks_is_served_to_both_readers_as_before(hosts) -> None:
    client, secret, grant, key, *_ = hosts
    assert report(client, key, contract("snapshot-v2.json")).status_code == 201

    assert client.get(HOSTS, headers=_auth(secret)).json()["hosts"][0]["snapshot"] == contract("snapshot-v2-device.json")
    assert [row["worker"] for row in device_rows(contract("snapshot-v2-device.json"))] == ["acme-dev1", "acme-dev2"]
    assert_no_stop_target(contract("snapshot-v2-device.json"))
    admin = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret)).json()["hosts"][0]["snapshot"]
    assert admin == contract("snapshot-v2.json")


@pytest.mark.parametrize("name", TASK_KEYS)
def test_each_task_key_may_be_sent_alone(name) -> None:
    assert running_refusal(**{name: TASK[name]}) is None


@pytest.mark.parametrize("row", [
    {},
    TASK,
    {"task_id": "ffffffff-ffff-ffff-ffff-ffffffffffff", "worker": "w" * 64, "launched_at": 9_999_999_999},
    {"task_id": "00000000-0000-0000-0000-000000000000", "worker": "a", "launched_at": 1},
    {"worker": "Worker_7-b"},
])
def test_the_task_keys_are_accepted_at_their_bounds_or_left_out(row) -> None:
    assert running_refusal(**row) is None


@pytest.mark.parametrize("task_id", [
    "00000000-0000-4000-8000-00000000A001",
    "00000000000040008000000000000a001",
    "00000000-0000-4000-8000-00000000a00",
    "00000000-0000-4000-8000-00000000a001 ",
    " 00000000-0000-4000-8000-00000000a001",
    "00000000-0000-4000-8000-00000000a001\n",
    "{00000000-0000-4000-8000-00000000a001}",
    "",
    1,
    None,
    True,
])
def test_a_task_id_that_is_not_a_lower_case_uuid_is_refused(task_id) -> None:
    assert running_refusal(task_id=task_id) == "bad-value:workers.running.task_id"


@pytest.mark.parametrize("worker", ["", "w" * 65, "w 01", "w/01", "w\01", "w.01", "w01\n", 1, None, True, ["w01"]])
def test_a_worker_name_that_does_not_fit_is_refused(worker) -> None:
    assert running_refusal(worker=worker) == "bad-value:workers.running.worker"


@pytest.mark.parametrize("launched_at", [
    0, -1, 10_000_000_000, 1795749480.0, 1795749480.5, True, False, "1795749480", None, [1795749480],
])
def test_a_launch_time_that_is_not_whole_seconds_since_1970_is_refused(launched_at) -> None:
    assert running_refusal(launched_at=launched_at) == "bad-value:workers.running.launched_at"


@pytest.mark.parametrize("row", [
    {**TASK, "task": "x"},
    {"pid": 4242},
    {"path": "C:/work/w01"},
    {"launched": 1795749480},
])
def test_a_running_row_with_any_other_key_is_still_refused(row) -> None:
    assert running_refusal(**row) == "unknown-field:workers.running"


def test_a_running_row_without_its_first_keys_is_still_refused() -> None:
    whole = contract("snapshot-v2.json")
    rows = [{"engine": "ghcp", "model": "claude-opus-5.5", "minutes": 42, **TASK}]
    snapshot_ = {**whole, "workers": {**whole["workers"], "running": rows}}
    assert host_status.refusal(snapshot_, HOST) == "missing-field:workers.running"


def test_the_task_id_and_start_time_are_kept_from_devices_in_rows_only() -> None:
    assert ("worker",) not in host_status.ADMIN_ONLY
    assert {name for _, name in host_status.ADMIN_ONLY_IN_EACH_ROW} == set(ADMIN_TASK_KEYS)
    # A snapshot with no rows, or rows without them, comes through untouched.
    whole = contract("snapshot-v2.json")
    empty = {**whole, "workers": {**whole["workers"], "running": []}}
    assert host_status.for_device(empty)["workers"] == empty["workers"]


@pytest.mark.parametrize("worker", ["w01", "Worker_7-b", "acme-dev1", "w" * 64])
def test_a_device_is_given_a_well_formed_worker_name(worker) -> None:
    shown = host_status.for_device(running_snapshot(worker=worker, **{k: TASK[k] for k in ADMIN_TASK_KEYS}))
    assert device_rows(shown) == [{"slot": "w01", "engine": "ghcp", "model": "claude-opus-5.5", "minutes": 42, "worker": worker}]
    assert_no_stop_target(shown)


@pytest.mark.parametrize("worker", [
    "w 01", "w" * 65, "", "w01\n", "w\x0001", "w\x1b[31m", "https://example.test/w01", "w01/../x", "wörker",
    None, 1, True, ["w01"], {"name": "w01"},
])
def test_a_malformed_worker_name_is_left_out_of_a_devices_row_never_passed_on(worker) -> None:
    """The bus refuses these on the way in; a device still never gets one that got stored somehow."""
    whole = running_snapshot(worker=worker, **{k: TASK[k] for k in ADMIN_TASK_KEYS})
    shown = host_status.for_device(whole)
    assert device_rows(shown) == [{"slot": "w01", "engine": "ghcp", "model": "claude-opus-5.5", "minutes": 42}]
    assert device_rows(whole)[0]["worker"] == worker

def test_a_history_from_before_and_after_the_task_keys_is_read_safely_by_a_device_and_whole_by_an_operator(hosts) -> None:
    """One report as a host sent it before these keys existed, then one with them."""
    client, secret, grant, key, target, clock, *_ = hosts
    before, after = contract("snapshot-v2.json"), contract(RUNNING_TASKS)

    def both_reads():
        device = client.get(HOSTS, headers=_auth(secret))
        admin = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret))
        kept = history(client, secret, target)
        assert device.status_code == admin.status_code == kept.status_code == 200
        assert_no_task_keys(device)
        assert_no_task_keys(kept)
        return device.json()["hosts"][0]["snapshot"], admin.json()["hosts"][0]["snapshot"], kept.json()["samples"]

    assert report(client, key, before).status_code == 201
    device, admin, samples = both_reads()
    assert (device, admin, len(samples)) == (contract("snapshot-v2-device.json"), before, 1)

    clock.forward(60)
    assert report(client, key, after).status_code == 201
    device, admin, samples = both_reads()
    assert device == host_status.for_device(after)
    assert admin == after
    assert [sample["workers"] for sample in samples] == [{"busy": 2, "max": 12}, {"busy": 3, "max": 12}]
    assert all("running" not in json.dumps(sample) for sample in samples)


# ---- the tools a host installed ---------------------------------------------------------------

TOOLS_CASE = "snapshot-v2-tools.json"
TOOLS = contract(TOOLS_CASE)["tools"]
INSTALLED = TOOLS["installed"][0]
FAILED = TOOLS["failed"][0]


def tools_refusal(**changed) -> str | None:
    return host_status.refusal(snapshot(tools={**TOOLS, **changed}), HOST)


def assert_no_tools(answer) -> None:
    """Not in any snapshot or sample, and none of the shared case's values anywhere in what was sent."""
    for host in answer.json().get("hosts", []):
        assert "tools" not in host["snapshot"]
    for value in ('"tools"', "installed", "psgallery", "Pester", "0123456789abcdef", "PyYAML", "hash-mismatch"):
        assert value not in answer.text, value


def test_the_contract_snapshot_with_tools_is_accepted_and_kept_from_every_device() -> None:
    whole = contract(TOOLS_CASE)
    before = json.loads(json.dumps(whole))

    assert set(whole) - set(contract("snapshot-v2.json")) == {"tools"}
    assert host_status.refusal(whole, HOST) is None
    assert host_status.for_device(whole) == contract("snapshot-v2-device.json")
    assert whole == before
    assert {row["kind"] for row in whole["tools"]["installed"]} == set(host_status.TOOL_KINDS)


def test_a_device_never_gets_the_tools_in_the_status_or_its_history_and_an_operator_gets_them_whole(hosts) -> None:
    client, secret, grant, key, target, clock, *_ = hosts
    whole = contract(TOOLS_CASE)

    assert report(client, key, contract("snapshot-v2.json")).status_code == 201
    clock.forward(60)
    assert report(client, key, whole).status_code == 201

    device = client.get(HOSTS, headers=_auth(secret))
    assert device.status_code == 200
    assert_no_tools(device)
    assert device.json()["hosts"][0]["snapshot"] == contract("snapshot-v2-device.json")
    kept = history(client, secret, target)
    assert kept.status_code == 200 and len(kept.json()["samples"]) == 2
    assert_no_tools(kept)

    admin = client.post(ADMIN_HOSTS, json={"grant_secret": grant}, headers=_auth(secret))
    assert admin.json()["hosts"][0]["snapshot"] == whole


def test_a_status_without_tools_is_accepted_as_before() -> None:
    assert "tools" not in contract("snapshot-v2.json")
    assert host_status.refusal(snapshot(), HOST) is None


def test_empty_tool_lists_and_serial_zero_are_accepted() -> None:
    assert tools_refusal(serial=0, installed=[], failed=[]) is None
    assert tools_refusal(serial=host_status.MAX_SEQ) is None


@pytest.mark.parametrize("row", [
    {**INSTALLED, "kind": "wheel"},
    {**INSTALLED, "name": "a"},
    {**INSTALLED, "name": "A" * 100},
    {**INSTALLED, "name": "my.pkg-name_2"},
    {**INSTALLED, "version": "1.0.0+local_build-3"},
    {**INSTALLED, "version": "9" * 64},
])
def test_installed_rows_are_accepted_at_their_bounds(row) -> None:
    assert tools_refusal(installed=[row]) is None


def test_two_hundred_rows_are_accepted_and_two_hundred_and_one_are_not() -> None:
    assert tools_refusal(installed=[INSTALLED] * 200, failed=[FAILED] * 200) is None
    assert tools_refusal(installed=[INSTALLED] * 201) == "bad-value:tools.installed"
    assert tools_refusal(failed=[FAILED] * 201) == "bad-value:tools.failed"


@pytest.mark.parametrize(("changed", "reason"), [
    ({"kind": "npm"}, "bad-value:tools.installed.kind"),
    ({"kind": "Wheel"}, "bad-value:tools.installed.kind"),
    ({"sha256": "0123456789abcde"}, "bad-value:tools.installed.sha256"),
    ({"sha256": "0123456789abcdef0"}, "bad-value:tools.installed.sha256"),
    ({"sha256": "0123456789ABCDEF"}, "bad-value:tools.installed.sha256"),
    ({"sha256": "0123456789abcdeg"}, "bad-value:tools.installed.sha256"),
    ({"name": "Pester 5"}, "bad-value:tools.installed.name"),
    ({"name": "a/b"}, "bad-value:tools.installed.name"),
    ({"name": 'Pester"'}, "bad-value:tools.installed.name"),
    ({"name": ""}, "bad-value:tools.installed.name"),
    ({"name": "A" * 101}, "bad-value:tools.installed.name"),
    ({"version": "5.7 1"}, "bad-value:tools.installed.version"),
    ({"version": ""}, "bad-value:tools.installed.version"),
    ({"version": "9" * 65}, "bad-value:tools.installed.version"),
    ({"version": 5}, "bad-value:tools.installed.version"),
    ({"path": "C:/x"}, "unknown-field:tools.installed"),
])
def test_an_installed_row_that_does_not_fit_is_refused(changed, reason) -> None:
    assert tools_refusal(installed=[{**INSTALLED, **changed}]) == reason


def test_an_installed_row_missing_a_key_is_refused() -> None:
    for name in INSTALLED:
        row = {k: v for k, v in INSTALLED.items() if k != name}
        assert tools_refusal(installed=[row]) == "missing-field:tools.installed"


@pytest.mark.parametrize(("changed", "reason"), [
    ({"reason": "hash.mismatch"}, "bad-value:tools.failed.reason"),
    ({"reason": "hash mismatch"}, "bad-value:tools.failed.reason"),
    ({"reason": "Hash-mismatch"}, "bad-value:tools.failed.reason"),
    ({"reason": "-hash"}, "bad-value:tools.failed.reason"),
    ({"reason": "hash--mismatch"}, "bad-value:tools.failed.reason"),
    ({"reason": ""}, "bad-value:tools.failed.reason"),
    ({"reason": "a" * 65}, "bad-value:tools.failed.reason"),
    ({"name": "Py YAML"}, "bad-value:tools.failed.name"),
    ({"name": "py/yaml"}, "bad-value:tools.failed.name"),
    ({"name": "'PyYAML'"}, "bad-value:tools.failed.name"),
    ({"detail": "x"}, "unknown-field:tools.failed"),
])
def test_a_failed_row_that_does_not_fit_is_refused(changed, reason) -> None:
    assert tools_refusal(failed=[{**FAILED, **changed}]) == reason


def test_a_failed_reason_of_64_characters_is_accepted() -> None:
    assert tools_refusal(failed=[{**FAILED, "reason": "a" * 64}]) is None


@pytest.mark.parametrize("serial", [-1, 1.0, 0.5, True, False, "1", None, 2**53])
def test_a_tools_serial_that_is_not_a_whole_number_from_0_is_refused(serial) -> None:
    assert tools_refusal(serial=serial) == "bad-value:tools.serial"


@pytest.mark.parametrize(("tools", "reason"), [
    ({**TOOLS, "source": "bus"}, "unknown-field:tools"),
    ({"installed": [], "failed": []}, "missing-field:tools"),
    (None, "bad-value:tools"),
    ([], "bad-value:tools"),
    ("tools", "bad-value:tools"),
    ({**TOOLS, "installed": {}}, "bad-value:tools.installed"),
    ({**TOOLS, "failed": None}, "bad-value:tools.failed"),
])
def test_tools_of_another_shape_are_refused(tools, reason) -> None:
    assert host_status.refusal(snapshot(tools=tools), HOST) == reason


def test_a_pc_with_no_signers_document_applied_reports_a_null_serial() -> None:
    assert host_status.refusal(snapshot(signers_serial=None), HOST) is None
    assert host_status.refusal(snapshot(signers_serial=2**53 - 1), HOST) is None
