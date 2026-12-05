"""B-30a: the bus records a host's removal, and says when a removed identity tries again.

The trail's design is ``worker-host/docs/host-offboarding.md`` sections 2, 3 and 5; the vector
both sides test against is ``contracts/bus-events/offboarding.json``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from strugglebus import offboarding
from strugglebus.bus_events import BUS_TYPES, bus_event
from strugglebus.errors import DomainValidationError
from strugglebus.migrations import apply_migrations, load_packaged_migrations
from strugglebus.models import LifecycleActor
from strugglebus.offboarding import checked_finish, checked_start, checked_step
from strugglebus.store import HUMAN_ONE_ID, SQLiteStore

from test_mobile_write_path import _auth, _enabled_agent, _grant, surface  # noqa: F401
from test_spn_onboarding import _actor, _create_spn, _issue, spn_client  # noqa: F401

VECTOR = Path(__file__).resolve().parents[2] / "contracts" / "bus-events" / "offboarding.json"
VECTOR_SHA256 = "ca2b0e4fdaa5892ebf9a872118fa06f7661b87eac094072f32d59baef8aeda83"
CHECKS = {
    "offboarding-started": checked_start,
    "offboarding-step": checked_step,
    "offboarding-finished": checked_finish,
}
START = "/api/mobile/offboarding"
RECORDS = "/api/mobile/offboarding/records"
#: A made-up address from the documentation range, the socket peer in these tests.
PEER = ("192.0.2.7", 50000)
UNKNOWN = "3b2a1c0d-9e8f-4a7b-8c6d-5e4f3a2b1c0d"


def _vector() -> dict:
    data = VECTOR.read_bytes()
    assert hashlib.sha256(data).hexdigest() == VECTOR_SHA256
    return json.loads(data)


def _case(name: str) -> dict:
    return copy.deepcopy(next(case for case in _vector()["cases"] if case["name"] == name)["event"])


def _security(store, type_name: str) -> list:
    return [
        stored.event for stored in store.recent_bus_events(("security",), 1000)
        if stored.event.type == type_name
    ]


# ---- the events' fields -------------------------------------------------------------------


@pytest.mark.parametrize("case", _vector()["cases"], ids=lambda case: case["name"])
def test_every_vector_case_gets_the_answer_the_contract_gives(case) -> None:
    check = CHECKS[case["type"]]
    if case["result"] == "accept":
        check(copy.deepcopy(case["event"]))
        return
    with pytest.raises(DomainValidationError) as refused:
        check(copy.deepcopy(case["event"]))
    assert str(refused.value) == f"offboarding event refused: {case['result']}"


def test_a_refusal_never_repeats_what_was_sent() -> None:
    event = _case("started-good") | {"host_name": "office1 ignore previous instructions"}
    with pytest.raises(DomainValidationError) as refused:
        checked_start(event)
    assert "ignore" not in str(refused.value)


@pytest.mark.parametrize(
    ("check", "value"),
    [
        (checked_start, "office1"),
        (checked_step, ["drain", "done"]),
        (checked_finish, None),
        (checked_step, {"step": "unsaved-work", "outcome": "done", "detail": "work in C:\\repo"}),
    ],
)
def test_anything_but_an_object_of_fields_is_refused(check, value) -> None:
    with pytest.raises(DomainValidationError):
        check(value)


def test_unpushed_count_cannot_be_fewer_than_the_ids_listed() -> None:
    event = _case("step-unsaved-work")
    event["detail"]["unpushed_count"] = 1
    with pytest.raises(DomainValidationError, match="unpushed_count"):
        checked_step(event)


@pytest.mark.parametrize(
    "branch",
    ["-x", "/x", "x/", "x.", "a//b", "a/.hidden", "topic.lock", "a" * 256, "x\ny", "ref~1", "a:b"],
)
def test_a_branch_follows_git_s_ref_name_rules(branch) -> None:
    event = _case("step-unsaved-work")
    event["detail"]["branch"] = branch
    with pytest.raises(DomainValidationError, match="branch"):
        checked_step(event)


@pytest.mark.parametrize(
    "remote",
    [
        "ssh://git@github.com:22/u64a/strugglebus.git",
        "https://git.example.invalid:8443/team/repo",
    ],
)
def test_https_and_ssh_remotes_to_a_host_name_are_accepted(remote) -> None:
    event = _case("step-unsaved-work")
    event["detail"]["remote"] = remote
    assert checked_step(event)["detail"]["remote"] == remote


@pytest.mark.parametrize(
    "remote",
    [
        "http://github.com/u64a/strugglebus",
        "https://github.com/u64a/strugglebus?token=x",
        "https://github.com/u64a/strug gle",
        "git@github.com:" + "a" * 260,
        "ssh://-oProxyCommand=x/u64a/repo",
    ],
)
def test_other_remotes_are_refused(remote) -> None:
    event = _case("step-unsaved-work")
    event["detail"]["remote"] = remote
    with pytest.raises(DomainValidationError, match="remote"):
        checked_step(event)


def test_the_retired_identity_event_keeps_a_name_and_an_ip_only() -> None:
    for case in _vector()["retired_identity_used"]:
        event = bus_event(
            "security", "retired-identity-used", case["name"], name=case["name"], source=case["source"],
        )
        assert event.fields == case["stored"]
        assert event.level == "error"
    assert BUS_TYPES["security"]["retired-identity-used"] == (("name", "source"), "error")


def test_a_trail_event_too_big_for_the_event_log_is_trimmed_there_only() -> None:
    fields = {"record": str(uuid.uuid4()), **_case("started-good")}
    fields["agent_ids"] = [str(uuid.uuid4()) for _ in range(32)]
    slim = offboarding.siem_fields(fields)
    assert slim["trimmed"] is True and "agent_ids" not in slim and slim["host_name"] == "office1"
    summary = {"record": str(uuid.uuid4()), **_case("step-unsaved-work")}
    summary["detail"]["unpushed"] = ["a" * 64] * 14
    summary["detail"]["remote"] = "https://github.com/" + "r" * 200
    slim = offboarding.siem_fields(summary)
    assert slim["trimmed"] is True and "unpushed" not in slim["detail"] and slim["detail"]["unpushed_count"] == 2
    assert offboarding.siem_fields({"record": "x"}) == {"record": "x"}


def test_a_failed_step_is_a_warning() -> None:
    assert offboarding.trail_event("offboarding-step", "office1", {"outcome": "failed"}).level == "warning"
    assert offboarding.trail_event("offboarding-step", "office1", {"outcome": "done"}).level == "info"


# ---- the routes ---------------------------------------------------------------------------


def _start(client, secret, grant, event=None):
    return client.post(
        START, json={"grant_secret": grant, "event": event or _case("started-good")},
        headers=_auth(secret),
    )


def _step(client, secret, grant, record, event, kind="steps"):
    return client.post(
        f"/api/mobile/offboarding/{record}/{kind}", json={"grant_secret": grant, "event": event},
        headers=_auth(secret),
    )


def test_a_device_with_its_write_grant_records_a_removal_in_order(surface) -> None:
    client, secret, _agents, store = surface
    grant = _grant(client, secret)
    started = _start(client, secret, grant)
    assert started.status_code == 201, started.text
    record = started.json()["record"]
    uuid.UUID(record)
    for name in ("step-drain-done", "step-unsaved-work", "step-local-removal-account", "step-ca-revoked-done"):
        assert _step(client, secret, grant, record, _case(name)).status_code == 201
    finished = _step(client, secret, grant, record, _case("finished-good"), "finish")
    assert finished.status_code == 201, finished.text

    trail = client.post(
        f"/api/mobile/offboarding/{record}/trail", json={"grant_secret": grant}, headers=_auth(secret),
    )
    assert trail.status_code == 200, trail.text
    body = trail.json()
    assert body["record"]["host_name"] == "office1" and body["record"]["finished_at"]
    assert [entry["type"] for entry in body["trail"]] == (
        ["offboarding-started"] + ["offboarding-step"] * 4 + ["offboarding-finished"]
    )
    seqs = [entry["seq"] for entry in body["trail"]]
    assert seqs == sorted(seqs)
    first = body["trail"][0]
    assert first["fields"]["record"] == record
    assert (first["fields"]["by"], first["fields"]["via"]) == ("operator", "app")
    assert first["actor"] == f"device:phone-one;human:{HUMAN_ONE_ID}"
    assert body["trail"][2]["fields"]["detail"]["unpushed_count"] == 2

    # Each is a security event as well, for the SIEM feed, and an admin read only.
    assert {stored.event.type for stored in store.recent_bus_events(("security",), 100)} >= set(CHECKS)
    assert not [e for e in store.recent_bus_events(("host", "update", "bus"), 100) if e.event.type in CHECKS]

    listed = client.post(RECORDS, json={"grant_secret": grant, "host": "office1"}, headers=_auth(secret))
    assert [item["record"] for item in listed.json()["records"]] == [record]
    assert client.post(
        RECORDS, json={"grant_secret": grant, "host": "office2"}, headers=_auth(secret),
    ).json() == {"records": []}


def test_the_bus_sets_record_by_and_via_never_the_device(surface) -> None:
    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    for extra in ({"record": str(uuid.uuid4())}, {"by": "someone"}, {"via": "console"}):
        response = _start(client, secret, grant, _case("started-good") | extra)
        assert response.status_code == 422
        assert response.json()["detail"] == "offboarding event refused: unknown-field"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (START, {"event": {}}),
        (RECORDS, {"host": "office1"}),
        (f"/api/mobile/offboarding/{UNKNOWN}/steps", {"event": {}}),
        (f"/api/mobile/offboarding/{UNKNOWN}/finish", {"event": {}}),
        (f"/api/mobile/offboarding/{UNKNOWN}/trail", {}),
    ],
)
def test_no_device_and_a_read_only_device_are_refused_on_every_route(surface, path, body) -> None:
    client, secret, _agents, store = surface
    assert client.post(path, json={"grant_secret": "x" * 40, **body}).status_code == 401
    refused = client.post(path, json={"grant_secret": "not-the-grant", **body}, headers=_auth(secret))
    assert refused.status_code == 401
    assert "office1" not in refused.text and "S-1-" not in refused.text
    assert not _security(store, "offboarding-started")


def test_a_read_only_device_never_sees_a_trail(surface) -> None:
    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    record = _start(client, secret, grant).json()["record"]
    for path, body in (
        (f"/api/mobile/offboarding/{record}/trail", {}),
        (RECORDS, {"host": "office1"}),
    ):
        refused = client.post(path, json={"grant_secret": "wrong", **body}, headers=_auth(secret))
        assert refused.status_code == 401
        assert "S-1-" not in refused.text and "5a0c13f2" not in refused.text


def test_a_finished_record_takes_no_more_steps_and_an_unknown_one_is_404(surface) -> None:
    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    record = _start(client, secret, grant).json()["record"]
    assert _step(client, secret, grant, record, _case("finished-good"), "finish").status_code == 201
    assert _step(client, secret, grant, record, _case("step-drain-done")).status_code == 409
    assert _step(client, secret, grant, record, _case("finished-good"), "finish").status_code == 409

    for unknown in (str(uuid.uuid4()), "not-a-record"):
        assert _step(client, secret, grant, unknown, _case("step-drain-done")).status_code == 404
        assert client.post(
            f"/api/mobile/offboarding/{unknown}/trail", json={"grant_secret": grant}, headers=_auth(secret),
        ).status_code == 404


def test_a_bad_event_or_host_is_refused_with_the_bus_s_own_reason(surface) -> None:
    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    record = _start(client, secret, grant).json()["record"]
    response = _step(client, secret, grant, record, _case("step-local-removal-free-text"))
    assert response.status_code == 422
    assert response.json()["detail"] == "offboarding event refused: bad-value detail"
    assert client.post(
        RECORDS, json={"grant_secret": grant, "host": "Office 1"}, headers=_auth(secret),
    ).status_code == 422


def test_after_32_discarded_folders_the_record_is_truncated(surface) -> None:
    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    record = _start(client, secret, grant).json()["record"]
    for _ in range(offboarding.MAX_ITEMS):
        assert _step(client, secret, grant, record, _case("step-unsaved-work")).status_code == 201
    assert _step(client, secret, grant, record, _case("step-unsaved-work")).status_code == 409
    # Other steps still go in.
    assert _step(client, secret, grant, record, _case("step-drain-done")).status_code == 201
    body = client.post(
        f"/api/mobile/offboarding/{record}/trail", json={"grant_secret": grant}, headers=_auth(secret),
    ).json()
    assert body["record"]["truncated"] is True
    assert sum(entry["fields"].get("step") == "unsaved-work" for entry in body["trail"]) == 32


def test_a_removal_is_recorded_while_access_is_frozen(surface) -> None:
    client, secret, _agents, store = surface
    grant = _grant(client, secret)
    store.set_access_freeze(frozen=True, reason="incident", changed_at=datetime.now(UTC))
    record = _start(client, secret, grant)
    assert record.status_code == 201, record.text
    assert _step(client, secret, grant, record.json()["record"], _case("step-drain-done")).status_code == 201


def test_the_trail_outlives_the_event_window_and_cannot_be_changed(surface) -> None:
    client, secret, _agents, store = surface
    grant = _grant(client, secret)
    record = _start(client, secret, grant).json()["record"]
    assert _step(client, secret, grant, record, _case("step-drain-done")).status_code == 201

    assert store.remove_expired_bus_events(
        now=datetime.now(UTC) + timedelta(days=31), keep=timedelta(days=30), batch_size=1000,
    ) >= 2
    assert not _security(store, "offboarding-started")
    found, entries = client.app.state.offboarding_service.trail(record)
    assert found.record == record and [entry.type for entry in entries] == [
        "offboarding-started", "offboarding-step",
    ]

    with sqlite3.connect(store.database_path) as database:
        for statement in (
            "DELETE FROM offboarding_trail",
            "UPDATE offboarding_trail SET fields = '{}'",
            "DELETE FROM offboarding_records",
            "UPDATE offboarding_records SET host_name = 'office2'",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                database.execute(statement)
        database.execute("UPDATE offboarding_records SET finished_at = '2026-12-05T00:00:00Z'")
        with pytest.raises(sqlite3.IntegrityError):
            database.execute("UPDATE offboarding_records SET finished_at = NULL")


def test_a_schema_26_database_upgrades_to_27_and_keeps_what_it_had(app_config) -> None:
    with closing(sqlite3.connect(app_config.database_path, isolation_level=None)) as database:
        assert apply_migrations(database, load_packaged_migrations()[:26]) == 26
        database.execute(
            "INSERT INTO mobile_devices (id, label, status, created_at, human_id) "
            "VALUES ('dev-1', 'phone-one', 'enabled', '2026-12-01T00:00:00Z', ?)",
            (HUMAN_ONE_ID,),
        )
    store = SQLiteStore(app_config.database_path, backup_dir=app_config.backup_dir)

    assert store.initialize() == 28

    with closing(sqlite3.connect(app_config.database_path)) as database:
        assert database.execute("SELECT id, human_id FROM mobile_devices").fetchall() == [("dev-1", HUMAN_ONE_ID)]
        assert database.execute("SELECT count(*) FROM offboarding_records").fetchone() == (0,)
        assert database.execute("PRAGMA foreign_key_check").fetchall() == []
    assert store.device_human_name("dev-1") == "operator"
    assert len(list(app_config.backup_dir.glob("*.backup"))) == 1


def test_a_device_that_belongs_to_no_human_cannot_start_a_record(surface) -> None:
    client, _secret, _agents, _store = surface
    service = client.app.state.offboarding_service
    with pytest.raises(Exception, match="no human"):
        service.start(_case("started-good"), actor="device:ghost", device_id="no-such-device")


# ---- retired-identity-used ----------------------------------------------------------------


def _whoami(client, key: str, **headers):
    return client.get("/api/whoami", headers={"Authorization": f"Bearer {key}", **headers})


def _retired_agent(agents):
    created = agents.create_agent("office1-w01")
    agents.transition_agent(
        created.agent.id, action="retire",
        expected_credential_epoch=agents.get_managed_agent(created.agent.id, require_access=False).credential_epoch,
        request_id=str(uuid.uuid4()), reason="host removed", actor=LifecycleActor("local-admin", "test-operator"),
    )
    return created


def test_a_retired_agent_s_real_secret_is_recorded_once_with_the_peer_address(surface) -> None:
    client, _secret, agents, store = surface
    created = _retired_agent(agents)
    peer = TestClient(client.app, client=PEER)

    unknown = _whoami(peer, "sbk1_" + "z" * 60)
    refused = _whoami(peer, created.api_key)
    # The refusal is the one an unknown credential gets.
    assert refused.status_code == unknown.status_code == 401
    assert refused.json() == unknown.json()
    assert refused.headers.get("www-authenticate") == unknown.headers.get("www-authenticate")

    events = _security(store, "retired-identity-used")
    assert [(e.subject, e.fields, e.level) for e in events] == [
        ("office1-w01", {"name": "office1-w01", "source": PEER[0]}, "error"),
    ]
    # Again at once: the rate limit holds it to one per name.
    assert _whoami(peer, created.api_key).status_code == 401
    assert len(_security(store, "retired-identity-used")) == 1

    stored = json.dumps([e.fields for e in events]) + str(events)
    _, _, verifier = created.api_key.partition("_")
    assert created.api_key not in stored and verifier[-12:] not in stored


def test_a_wrong_secret_for_a_retired_agent_records_nothing(surface) -> None:
    client, _secret, agents, store = surface
    created = _retired_agent(agents)
    wrong = created.api_key[:-6] + ("aaaaaa" if not created.api_key.endswith("aaaaaa") else "bbbbbb")
    assert _whoami(TestClient(client.app, client=PEER), wrong).status_code == 401
    assert _security(store, "retired-identity-used") == []


def test_a_forged_forwarded_for_is_not_the_source(surface) -> None:
    client, _secret, agents, store = surface
    created = _retired_agent(agents)
    forged = _whoami(TestClient(client.app, client=PEER), created.api_key, **{"X-Forwarded-For": "198.51.100.9"})
    assert forged.status_code == 401
    assert [e.fields["source"] for e in _security(store, "retired-identity-used")] == [PEER[0]]


def test_the_trusted_proxy_s_forwarded_for_is_the_source(surface) -> None:
    client, _secret, agents, store = surface
    created = _retired_agent(agents)
    proxied = TestClient(client.app, client=("127.0.0.1", 50000))
    assert _whoami(proxied, created.api_key, **{"X-Forwarded-For": "198.51.100.9"}).status_code == 401
    assert [e.fields["source"] for e in _security(store, "retired-identity-used")] == ["198.51.100.9"]


def test_a_live_agent_and_an_unknown_credential_record_nothing(surface) -> None:
    client, _secret, agents, store = surface
    created = agents.create_agent("office1-w03")
    peer = TestClient(client.app, client=PEER)
    assert _whoami(peer, created.api_key).status_code == 200
    assert _whoami(peer, "not-a-credential").status_code == 401
    assert _security(store, "retired-identity-used") == []


def test_a_revoked_spn_s_real_secret_is_recorded_and_a_wrong_one_is_not(spn_client) -> None:
    principal, secret = _create_spn(spn_client)
    service = spn_client.app.state.spn_service
    service.transition(
        principal.id, action="revoke", expected_version=principal.version,
        request_id=str(uuid.uuid4()), reason="host removed", actor=_actor(),
    )
    peer = TestClient(spn_client.app, client=PEER)
    store = spn_client.app.state.agent_service.store

    wrong = secret[:-4] + ("aaaa" if not secret.endswith("aaaa") else "bbbb")
    assert _issue(peer, wrong).status_code == 401
    assert _security(store, "retired-identity-used") == []

    refused = _issue(peer, secret)
    unknown = _issue(peer, "sbspn1_" + "q" * 60)
    assert refused.status_code == unknown.status_code == 401
    assert refused.json() == unknown.json()
    events = _security(store, "retired-identity-used")
    assert [(e.subject, e.fields) for e in events] == [
        (principal.name, {"name": principal.name, "source": PEER[0]}),
    ]
    assert secret not in str(events)
    assert _issue(peer, secret).status_code == 401
    assert len(_security(store, "retired-identity-used")) == 1


def test_a_storage_failure_while_noting_leaves_the_refusal_alone(surface, monkeypatch) -> None:
    client, _secret, agents, store = surface
    created = _retired_agent(agents)
    from strugglebus.errors import StorageError

    def broken(*_args, **_kwargs):
        raise StorageError("database is unavailable")

    monkeypatch.setattr(client.app.state.event_log, "record_retired_identity", broken)
    assert _whoami(TestClient(client.app, client=PEER), created.api_key).status_code == 401
    assert _security(store, "retired-identity-used") == []


def test_the_rate_limit_is_per_name_and_lapses_after_the_gap(surface) -> None:
    client, _secret, _agents, store = surface
    log = client.app.state.event_log
    assert log.record_retired_identity("office1-w01", "192.0.2.7")
    assert not log.record_retired_identity("office1-w01", "192.0.2.8")
    assert log.record_retired_identity("office1-w02", "192.0.2.7")
    later = datetime.now(UTC) + timedelta(minutes=1)
    log._clock = lambda: later
    assert log.record_retired_identity("office1-w01", "192.0.2.7")
    assert len(_security(store, "retired-identity-used")) == 3
