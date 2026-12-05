"""Each human signs in as themselves, posts as themselves and owns their devices (B-121b)."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime

import pytest

from strugglebus import bus_events
from strugglebus.auth import mint_mobile_credential
from strugglebus.bus_events import BusEventLog
from strugglebus.errors import DomainValidationError
from strugglebus.mobile import MobileService
from strugglebus.operator_auth import (
    LOCK_FAILURES,
    LOCK_SECONDS,
    LOCK_WINDOW_SECONDS,
    UNKNOWN_NAME_EVENTS_PER_ADDRESS,
    OperatorAuth,
    OperatorAuthError,
    PasswordVerifier,
    create_password_verifier,
    typed_name_subject,
)
from strugglebus.store import HUMAN_ONE_ID
from test_humans import PASSWORD, _console, _csrf, _schema_26
from test_mobile_write_path import OPERATOR_PASSWORD, _auth, _grant, surface  # noqa: F401 - fixture

SECOND_PASSWORD = "synthetic second person password"
SECOND_ID = "human-two"
SECOND_AUTHOR = "00000000-0000-4000-8000-0000000000bb"
NOW = "2026-12-01T00:00:00Z"

# Five failures for one (name, address) in ten minutes lock that pair for fifteen.
assert (LOCK_FAILURES, LOCK_WINDOW_SECONDS, LOCK_SECONDS) == (5, 600, 900)


def _verifier_text(password: str) -> str:
    return PasswordVerifier.parse(create_password_verifier(password)).text()


def _add_second_human(database_path, *, password: str = SECOND_PASSWORD) -> None:
    """A second person, inserted directly: invites come with B-121c."""
    with closing(sqlite3.connect(database_path)) as database, database:
        database.execute(
            "INSERT INTO agents (id, name, created_at) VALUES (?, 'human:second-person', ?)",
            (SECOND_AUTHOR, NOW),
        )
        database.execute(
            "INSERT INTO humans (id, name, display_name, status, author_agent_id, verifier, "
            "created_at, created_by) VALUES (?, 'second-person', 'Second', 'active', ?, ?, ?, 'test')",
            (SECOND_ID, SECOND_AUTHOR, _verifier_text(password), NOW),
        )


def _update_second(database_path, statement: str, *values) -> None:
    with closing(sqlite3.connect(database_path)) as database, database:
        database.execute(statement, (*values, SECOND_ID))


class Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []

    def __call__(self, source: str, type_name: str, subject: str = "", **fields) -> bool:
        assert source == "security"
        # Each one must be a valid bus event, with every field kept.
        event = bus_events.bus_event(source, type_name, subject, **fields)
        assert set(event.fields) == {"via", "address", "reason"}
        self.events.append((type_name, subject, fields))
        return True


@pytest.fixture
def clock():
    return [1000.0]


@pytest.fixture
def named(app_config, clock):
    store = _schema_26(app_config)
    _add_second_human(store.database_path)
    recorder = Recorder()
    authority = OperatorAuth(
        app_config, None, humans=store, clock=lambda: clock[0], events=recorder,
    )
    yield authority, store, recorder
    authority.close()


async def _sign_in(authority, name, password, *, source="198.51.100.7", clock=None):
    if clock is not None:
        # Past the per-address login and challenge budgets of a minute.
        clock[0] += 61
    challenge, csrf = authority.challenge(source)
    return await authority.login(
        source=source, challenge=challenge, csrf=csrf, name=name, password=password,
        guard=lambda: None,
    )


# ---- sign-in by name ----------------------------------------------------------------------


async def test_each_human_signs_in_by_name_as_themselves(named):
    authority, _store, _ = named
    _, first = await _sign_in(authority, " Operator ", PASSWORD)
    _, second = await _sign_in(authority, "second-person", SECOND_PASSWORD)
    assert (first.human_id, first.human_name) == (HUMAN_ONE_ID, "operator")
    assert (second.human_id, second.human_name) == (SECOND_ID, "second-person")
    assert re.fullmatch(r"operator:owner:[0-9a-f]{32}", second.actor_id)
    # One human's password is not another's.
    with pytest.raises(OperatorAuthError):
        await _sign_in(authority, "operator", SECOND_PASSWORD)


@pytest.mark.parametrize("case", ["wrong-password", "unknown-name", "removed", "bad-name"])
async def test_every_refusal_looks_the_same_and_costs_one_password_check(named, monkeypatch, case):
    authority, store, _ = named
    if case == "removed":
        _update_second(
            store.database_path,
            "UPDATE humans SET status = 'removed', removed_at = ?, removed_by = 'test' WHERE id = ?", NOW,
        )
    name, password = {
        "wrong-password": ("second-person", "not the synthetic password"),
        "unknown-name": ("nobody-here", SECOND_PASSWORD),
        "removed": ("second-person", SECOND_PASSWORD),
        "bad-name": ("Ünïcode name!", SECOND_PASSWORD),
    }[case]
    runs = []
    original = authority._password_work

    async def counted(function, value):
        runs.append(function)
        return await original(function, value)

    monkeypatch.setattr(authority, "_password_work", counted)
    with pytest.raises(OperatorAuthError) as refused:
        await _sign_in(authority, name, password)
    assert str(refused.value) == "invalid operator login"
    # Exactly one KDF run, the same work whoever was named, so the time tells nothing.
    assert len(runs) == 1
    assert not authority._sessions


async def test_the_console_asks_for_a_name_and_refuses_alike(app_config):
    store = _schema_26(app_config)
    _add_second_human(store.database_path)
    with _console(app_config) as client:
        page = client.get("/login")
        assert 'name="name"' in page.text and 'autocomplete="username"' in page.text
        assert "<code>operator</code> unless you were added by invite" in page.text
        answers = []
        for name, password in (
            ("second-person", "not the synthetic password"), ("nobody-here", SECOND_PASSWORD),
        ):
            page = client.get("/login")
            refused = client.post(
                "/login", data={"csrf": _csrf(page), "name": name, "password": password},
                headers={"Origin": "https://bus.lan"},
            )
            answers.append((refused.status_code, refused.text.split("<main", 1)[-1]))
        assert answers[0][0] == answers[1][0] == 401
        assert answers[0][1] == answers[1][1]


# ---- the lockout ---------------------------------------------------------------------------


async def test_five_failures_lock_one_name_at_one_address(named, clock):
    authority, _store, recorder = named
    for _ in range(LOCK_FAILURES):
        with pytest.raises(OperatorAuthError):
            await _sign_in(authority, "operator", "wrong synthetic password", source="203.0.113.9", clock=clock)
    assert [event[0] for event in recorder.events] == ["human-login-failed"] * LOCK_FAILURES + ["human-locked"]
    assert recorder.events[-1][1:] == (
        "operator", {"via": "console", "address": "203.0.113.9", "reason": "password"},
    )
    for _type, _subject, fields in recorder.events:
        assert "wrong synthetic password" not in json.dumps(fields)
    # The right password from the locked address is refused, and still recorded.
    with pytest.raises(OperatorAuthError):
        await _sign_in(authority, "operator", PASSWORD, source="203.0.113.9", clock=clock)
    assert recorder.events[-1][2]["reason"] == "locked"
    # The same name from anywhere else is not stopped: the attacker locked only themselves.
    _, context = await _sign_in(authority, "operator", PASSWORD, source="198.51.100.20", clock=clock)
    assert context.human_id == HUMAN_ONE_ID
    # Nor is another human at the locked address.
    await _sign_in(authority, "second-person", SECOND_PASSWORD, source="203.0.113.9", clock=clock)
    clock[0] += LOCK_SECONDS
    await _sign_in(authority, "operator", PASSWORD, source="203.0.113.9", clock=clock)


async def test_a_new_password_from_root_ends_a_lockout(named, clock):
    authority, store, recorder = named
    for _ in range(LOCK_FAILURES):
        with pytest.raises(OperatorAuthError):
            await _sign_in(authority, "second-person", "wrong synthetic password", source="203.0.113.9", clock=clock)
    assert recorder.events[-1][0] == "human-locked"
    new_password = "a synthetic password set by root"
    assert store.set_human_password(
        _verifier_text(new_password), by="root", via="root", at=datetime.now(UTC),
        only_if_unset=False, human_id=SECOND_ID,
    )

    _, context = await _sign_in(authority, "second-person", new_password, source="203.0.113.9", clock=clock)

    assert context.human_id == SECOND_ID


async def test_failures_spread_beyond_the_window_never_lock(named, clock):
    authority, _store, recorder = named
    for _ in range(LOCK_FAILURES * 2):
        clock[0] += LOCK_WINDOW_SECONDS / (LOCK_FAILURES - 1)
        with pytest.raises(OperatorAuthError):
            await _sign_in(authority, "operator", "wrong synthetic password", source="203.0.113.9")
    assert "human-locked" not in [event[0] for event in recorder.events]
    await _sign_in(authority, "operator", PASSWORD, source="203.0.113.9", clock=clock)


async def test_an_unknown_name_is_recorded_but_never_locked_and_never_floods(named, clock):
    authority, _store, recorder = named
    for _ in range(3):
        with pytest.raises(OperatorAuthError):
            await _sign_in(authority, "nobody-here", PASSWORD, clock=None)
    # Once a minute for one typed name.
    assert recorder.events == [
        ("human-login-failed", "nobody-here", {"via": "console", "address": "198.51.100.7", "reason": "unknown-name"}),
    ]
    # And a cap per address, however many names a script tries.
    clock[0] += 61
    for number in range(UNKNOWN_NAME_EVENTS_PER_ADDRESS + 3):
        if number % 4 == 0:
            clock[0] += 13  # Inside the minute, past the per-address login budget.
        with pytest.raises(OperatorAuthError):
            await _sign_in(authority, f"guess-{number}", PASSWORD, source="192.0.2.44")
    assert len([event for event in recorder.events if event[2]["address"] == "192.0.2.44"]) == (
        UNKNOWN_NAME_EVENTS_PER_ADDRESS
    )
    # Never a lock entry for a name nobody has: the lock table stays bounded.
    assert authority._lockout._failures == {} and authority._lockout._until == {}


def test_a_typed_name_is_cut_and_escaped_for_the_event():
    assert typed_name_subject("someone") == "someone"
    assert typed_name_subject("x" * 80) == "x" * 64
    escaped = typed_name_subject("<b>ä\n")
    assert escaped == "%3Cb%3E%E4%0A"
    assert len(typed_name_subject("\n" * 64)) == 64


async def test_the_events_reach_the_security_log(app_config, clock):
    store = _schema_26(app_config)
    log = BusEventLog(store, clock=lambda: datetime.now(UTC))
    authority = OperatorAuth(app_config, None, humans=store, clock=lambda: clock[0], events=log.record)
    try:
        for _ in range(LOCK_FAILURES):
            with pytest.raises(OperatorAuthError):
                await _sign_in(authority, "operator", "wrong synthetic password", clock=clock)
    finally:
        authority.close()
    with closing(sqlite3.connect(store.database_path)) as database:
        rows = database.execute(
            "SELECT source, type, subject, fields FROM bus_events "
            "WHERE type IN ('human-login-failed', 'human-locked') ORDER BY seq",
        ).fetchall()
    assert [row[1] for row in rows] == ["human-login-failed"] * LOCK_FAILURES + ["human-locked"]
    assert {(row[0], row[2]) for row in rows} == {("security", "operator")}
    assert json.loads(rows[0][3]) == {"address": "198.51.100.7", "reason": "password", "via": "console"}


# ---- sessions follow their own human ------------------------------------------------------


async def test_one_humans_password_change_ends_only_their_sessions(named):
    authority, store, _ = named
    first_token, first = await _sign_in(authority, "operator", PASSWORD)
    second_token, _second = await _sign_in(authority, "second-person", SECOND_PASSWORD)
    _update_second(
        store.database_path, "UPDATE humans SET verifier = ?, version = version + 1 WHERE id = ?",
        _verifier_text("a newer synthetic second password"),
    )
    assert authority.authenticate(second_token) is None
    assert authority.authenticate(first_token) is first
    with pytest.raises(OperatorAuthError):
        await _sign_in(authority, "second-person", SECOND_PASSWORD)
    await _sign_in(authority, "second-person", "a newer synthetic second password")


async def test_reauthentication_checks_the_sessions_own_human(named):
    authority, _store, _ = named
    _, second = await _sign_in(authority, "second-person", SECOND_PASSWORD)
    with pytest.raises(OperatorAuthError):
        await authority.reauthenticate(second, PASSWORD, source="198.51.100.7")
    await authority.reauthenticate(second, SECOND_PASSWORD, source="198.51.100.7")


# ---- the console: posts and your name -----------------------------------------------------


def _console_sign_in(client, name, password):
    page = client.get("/login")
    signed = client.post(
        "/login", data={"csrf": _csrf(page), "name": name, "password": password},
        headers={"Origin": "https://bus.lan"},
    )
    assert signed.status_code == 303, signed.text


def test_a_console_post_is_the_session_humans_and_their_name_is_theirs(app_config):
    store = _schema_26(app_config)
    _add_second_human(store.database_path)
    with _console(app_config) as client:
        _console_sign_in(client, "second-person", SECOND_PASSWORD)
        page = client.get("/humans")
        assert "You post as human:second-person." in page.text
        fields = {
            name: value for name, value in re.findall(r'name="(csrf|request_id)" value="([^"]+)"', page.text)
        }
        posted = client.post(
            "/humans", data=fields | {"body": "hello from the second person", "kind": "chat"},
            headers={"Origin": "https://bus.lan"},
        )
        assert posted.status_code == 303, posted.text

        session = client.get("/operator/session")
        assert 'Second (<code class="human-name">human:second-person</code>)' in session.text
        changed = client.post(
            "/operator/session/display-name",
            data={"csrf": _csrf(session), "display_name": "  Sam  "},
            headers={"Origin": "https://bus.lan"},
        )
        assert changed.status_code == 303, changed.text
        refused = client.post(
            "/operator/session/display-name",
            data={"csrf": _csrf(session), "display_name": "bad\u0007name"},
            headers={"Origin": "https://bus.lan"},
        )
        assert refused.status_code == 422
    with closing(sqlite3.connect(store.database_path)) as database:
        assert database.execute(
            "SELECT agent_id FROM messages WHERE body = 'hello from the second person'",
        ).fetchall() == [(SECOND_AUTHOR,)]
        assert database.execute(
            "SELECT id, display_name FROM humans ORDER BY id",
        ).fetchall() == [(HUMAN_ONE_ID, "Operator"), (SECOND_ID, "Sam")]
        assert database.execute(
            "SELECT level, subject, fields FROM bus_events WHERE type = 'human-updated'",
        ).fetchall() == [("info", "second-person", '{"by":"second-person","via":"console"}')]


@pytest.mark.parametrize("value", ["", "   ", "x" * 129, "tab\there", "line\nbreak", "\u202eflip"])
def test_a_display_name_is_plain_text_of_one_to_128_characters(app_config, value):
    store = _schema_26(app_config)
    with pytest.raises(DomainValidationError):
        store.set_human_display_name(HUMAN_ONE_ID, value, by="operator", via="console", at=datetime.now(UTC))
    assert store.set_human_display_name(
        HUMAN_ONE_ID, "x" * 128, by="operator", via="console", at=datetime.now(UTC),
    ).display_name == "x" * 128


# ---- devices are their human's ------------------------------------------------------------


@pytest.fixture
def second_device(surface):  # noqa: F811 - the imported fixture
    client, _secret, agents, store = surface
    _add_second_human(store.database_path)
    credential_id, secret_hash, secret = mint_mobile_credential()
    with closing(sqlite3.connect(store.database_path)) as database, database:
        database.execute(
            "INSERT INTO mobile_devices (id, label, status, created_at, human_id) "
            "VALUES ('dev-2', 'second-phone', 'enabled', ?, ?)",
            (NOW, SECOND_ID),
        )
        database.execute(
            "INSERT INTO mobile_device_credentials (id, device_id, kind, secret_hash, status, "
            "creation_method, creation_reason, issuance_request_id, created_at) "
            "VALUES (?, 'dev-2', 'sbm1', ?, 'active', 'enrollment', 'test', ?, ?)",
            (credential_id, secret_hash, str(uuid.uuid4()), NOW),
        )
    return client, secret, agents, store, _secret


def _second_grant(client, secret, password=SECOND_PASSWORD):
    return client.post(
        "/api/mobile/grants",
        json={"request_id": str(uuid.uuid4()), "operator_password": password, "reason": "device setup"},
        headers=_auth(secret),
    )


def test_a_device_needs_its_own_humans_password_and_posts_as_them(second_device):
    client, secret, _agents, store, _first = second_device
    assert _second_grant(client, secret, OPERATOR_PASSWORD).status_code == 401
    granted = _second_grant(client, secret)
    assert granted.status_code == 201, granted.text
    grant = granted.json()["grant_secret"]
    posted = client.post(
        "/api/mobile/humans/messages",
        json={"body": "from the second phone", "grant_secret": grant},
        headers=_auth(secret),
    )
    assert posted.status_code == 201, posted.text
    assert posted.json()["agent_name"] == "human:second-person"
    with closing(sqlite3.connect(store.database_path)) as database:
        assert database.execute(
            "SELECT agent_id FROM messages WHERE body = 'from the second phone'",
        ).fetchall() == [(SECOND_AUTHOR,)]
        assert database.execute(
            "SELECT actor_id FROM mobile_device_audit WHERE event_type = 'write-grant-issued'",
        ).fetchall()[-1] == (f"device:second-phone;human:{SECOND_ID}",)


def test_the_app_lists_humans_without_a_verifier_and_names_only_its_own(second_device):
    client, secret, _agents, store, _first = second_device
    grant = _second_grant(client, secret).json()["grant_secret"]
    listed = client.post("/api/mobile/humans/list", json={"grant_secret": grant}, headers=_auth(secret))
    assert listed.status_code == 200, listed.text
    humans = listed.json()["humans"]
    assert sorted((human["name"], human["display_name"]) for human in humans) == [
        ("operator", "Operator"), ("second-person", "Second"),
    ]
    for human in humans:
        assert set(human) == {"id", "name", "display_name", "status", "created_at"}
    # "you" is the human this device belongs to: the second person, never the first.
    assert set(listed.json()) == {"humans", "you"}
    assert listed.json()["you"] == SECOND_ID
    assert "sbop1" not in listed.text and "verifier" not in listed.text
    assert listed.headers["cache-control"] == "no-store"
    assert client.post(
        "/api/mobile/humans/list", json={"grant_secret": "sbmw1_" + "A" * 43}, headers=_auth(secret),
    ).status_code == 401

    changed = client.post(
        "/api/mobile/humans/self/display-name",
        json={"grant_secret": grant, "display_name": "Sam"}, headers=_auth(secret),
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["name"] == "second-person" and changed.json()["display_name"] == "Sam"
    assert client.post(
        "/api/mobile/humans/self/display-name",
        json={"grant_secret": grant, "display_name": "\u0000"}, headers=_auth(secret),
    ).status_code == 422
    assert client.post(
        "/api/mobile/humans/self/display-name",
        json={"grant_secret": "sbmw1_" + "A" * 43, "display_name": "Mallory"}, headers=_auth(secret),
    ).status_code == 401
    with closing(sqlite3.connect(store.database_path)) as database:
        assert database.execute("SELECT display_name FROM humans ORDER BY id").fetchall() == [
            ("Operator",), ("Sam",),
        ]
        assert database.execute(
            "SELECT subject, fields FROM bus_events WHERE type = 'human-updated'",
        ).fetchall() == [("second-person", '{"by":"second-person","via":"app"}')]


def test_an_enrolment_belongs_to_the_human_who_minted_it(second_device):
    _client, _secret, _agents, store, _first = second_device
    mobile = MobileService(store)
    token, _ = mobile.mint_enrollment(
        device_label="third-phone", ttl_seconds=300, actor_id="operator:owner:" + "0" * 32,
        human_id=SECOND_ID,
    )
    identity, _secret = mobile.redeem_enrollment(token, request_id=str(uuid.uuid4()))
    assert identity.human_id == SECOND_ID
    with closing(sqlite3.connect(store.database_path)) as database:
        assert database.execute(
            "SELECT human_id FROM mobile_devices WHERE label = 'third-phone'",
        ).fetchall() == [(SECOND_ID,)]
        assert json.loads(database.execute(
            "SELECT details_json FROM mobile_device_audit WHERE event_type = 'issued' AND device_id = ?",
            (identity.device_id,),
        ).fetchone()[0]) == {"human_id": SECOND_ID}
    # A removed human's allowance is refused at redemption.
    token, _ = mobile.mint_enrollment(
        device_label="fourth-phone", ttl_seconds=300, actor_id="operator:owner:" + "0" * 32,
        human_id=SECOND_ID,
    )
    _update_second(
        store.database_path,
        "UPDATE humans SET status = 'removed', removed_at = ?, removed_by = 'test' WHERE id = ?", NOW,
    )
    with pytest.raises(Exception, match="no longer enrol"):
        mobile.redeem_enrollment(token, request_id=str(uuid.uuid4()))


def test_revoking_a_humans_devices_leaves_everyone_elses(second_device):
    client, _secret, _agents, store, first_secret = second_device
    first_grant = _grant(client, first_secret)
    revoked = store.revoke_human_devices(
        SECOND_ID, reason="person removed", actor_type="remote-admin",
        actor_id="operator:owner:" + "0" * 32, revoked_at=datetime.now(UTC),
    )
    assert revoked == 1
    assert store.revoke_human_devices(
        SECOND_ID, reason="person removed", actor_type="remote-admin",
        actor_id="operator:owner:" + "0" * 32, revoked_at=datetime.now(UTC),
    ) == 0
    with closing(sqlite3.connect(store.database_path)) as database:
        assert database.execute(
            "SELECT id, status FROM mobile_devices ORDER BY id",
        ).fetchall() == [("dev-1", "enabled"), ("dev-2", "revoked")]
        assert database.execute(
            "SELECT status FROM mobile_device_credentials WHERE device_id = 'dev-2'",
        ).fetchall() == [("revoked",)]
        assert json.loads(database.execute(
            "SELECT details_json FROM mobile_device_audit WHERE event_type = 'revoked' AND device_id = 'dev-2'",
        ).fetchone()[0]) == {"human_id": SECOND_ID}
    # Human 1's device and its grant still work.
    assert client.post(
        "/api/mobile/humans/messages",
        json={"body": "still here", "grant_secret": first_grant}, headers=_auth(first_secret),
    ).status_code == 201
