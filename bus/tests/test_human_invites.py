"""B-121c: a human invites another, who sets a password on the console, and a human removes one."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from strugglebus.app import create_app
from strugglebus.auth import mint_human_invite, mint_mobile_credential, parse_human_invite
from strugglebus.errors import CredentialLimitError, DomainValidationError
from strugglebus.migrations import apply_migrations, load_packaged_migrations
from strugglebus.mobile import MobileService
from strugglebus.operator_auth import SESSION_COOKIE, PasswordVerifier, create_password_verifier
from strugglebus.store import HUMAN_ONE_ID, SQLiteStore
from strugglebus.store import _humans
from test_humans import PASSWORD, _csrf, _schema_26

ORIGIN = {"Origin": "https://bus.lan"}
NEW_PASSWORD = "a synthetic invited person password"
NOW = "2026-12-01T00:00:00Z"
INVITE_SHAPE = re.compile(r"sbhi1_(?P<lookup>[A-Za-z0-9_-]{22})_(?P<secret>[A-Za-z0-9_-]{43})")


# ---- fixtures -----------------------------------------------------------------------------


def _auth(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


def _verifier(password: str) -> str:
    return PasswordVerifier.parse(create_password_verifier(password)).text()


def _add_human(store, name: str, *, password: str | None = None) -> str:
    """A person inserted directly, with a password when one is given."""
    human_id, author = str(uuid.uuid4()), str(uuid.uuid4())
    with closing(sqlite3.connect(store.database_path)) as database, database:
        database.execute(
            "INSERT INTO agents (id, name, created_at) VALUES (?, ?, ?)", (author, f"human:{name}", NOW),
        )
        database.execute(
            "INSERT INTO humans (id, name, display_name, status, author_agent_id, verifier, "
            "created_at, created_by) VALUES (?, ?, ?, 'active', ?, ?, ?, 'test')",
            (human_id, name, name, author, None if password is None else _verifier(password), NOW),
        )
    return human_id


def _add_device(store, device_id: str, label: str, human_id: str) -> str:
    credential_id, secret_hash, secret = mint_mobile_credential()
    with closing(sqlite3.connect(store.database_path)) as database, database:
        database.execute(
            "INSERT INTO mobile_devices (id, label, status, created_at, human_id) "
            "VALUES (?, ?, 'enabled', ?, ?)",
            (device_id, label, NOW, human_id),
        )
        database.execute(
            "INSERT INTO mobile_device_credentials (id, device_id, kind, secret_hash, status, "
            "creation_method, creation_reason, issuance_request_id, created_at) "
            "VALUES (?, ?, 'sbm1', ?, 'active', 'enrollment', 'test', ?, ?)",
            (credential_id, device_id, secret_hash, str(uuid.uuid4()), NOW),
        )
    return secret


class Bus:
    """One app on the console's address, with human 1's phone and its write grant."""

    def __init__(self, client: TestClient, store, phone: str, grant: str) -> None:
        self.client, self.store, self.phone, self.grant = client, store, phone, grant

    def post(self, path: str, body: dict, *, phone: str | None = None, grant: str | None = None):
        return self.client.post(
            path, json={"grant_secret": grant or self.grant} | body, headers=_auth(phone or self.phone),
        )

    def invite(self, name: str, **body):
        return self.post("/api/mobile/humans/invite", {"name": name} | body)

    def remove(self, human_id: str, reason: str = "left the team", **body):
        return self.post(f"/api/mobile/humans/{human_id}/remove", {"reason": reason} | body)

    def redeem(self, invite: str, password: str = NEW_PASSWORD, confirmation: str | None = None):
        page = self.client.get("/invite")
        assert page.status_code == 200, page.text
        return self.client.post(
            "/invite",
            data={
                "csrf": _csrf(page), "invite": invite, "password": password,
                "confirmation": password if confirmation is None else confirmation,
            },
            headers=ORIGIN,
        )

    def sign_in(self, name: str, password: str):
        page = self.client.get("/login")
        return self.client.post(
            "/login", data={"csrf": _csrf(page), "name": name, "password": password}, headers=ORIGIN,
        )

    def rows(self, statement: str, *values):
        with closing(sqlite3.connect(self.store.database_path)) as database:
            return database.execute(statement, values).fetchall()

    def events(self, type_name: str):
        return [
            (level, subject, json.loads(fields))
            for level, subject, fields in self.rows(
                "SELECT level, subject, fields FROM bus_events WHERE type = ? ORDER BY seq", type_name,
            )
        ]


def _grant_for(client, phone: str, password: str) -> str:
    granted = client.post(
        "/api/mobile/grants",
        json={"request_id": str(uuid.uuid4()), "operator_password": password, "reason": "device setup"},
        headers=_auth(phone),
    )
    assert granted.status_code == 201, granted.text
    return granted.json()["grant_secret"]


@contextmanager
def _bus(config):
    store = _schema_26(config)
    phone = _add_device(store, "dev-1", "phone-one", HUMAN_ONE_ID)
    with TestClient(create_app(config=config), base_url="https://bus.lan", follow_redirects=False) as client:
        yield Bus(client, store, phone, _grant_for(client, phone, PASSWORD))


@pytest.fixture
def bus(app_config):
    with _bus(app_config) as made:
        yield made


@contextmanager
def _every_log_line(caplog):
    loggers = [logging.getLogger(name) for name in ("uvicorn.error", "uvicorn.access", "strugglebus")]
    for logger in loggers:
        logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.DEBUG):
            yield
    finally:
        for logger in loggers:
            logger.removeHandler(caplog.handler)


def _dump(store) -> str:
    with closing(sqlite3.connect(store.database_path)) as database:
        return "\n".join(database.iterdump())


# ---- the invite ---------------------------------------------------------------------------


def test_an_invite_is_shaped_long_and_kept_only_as_its_hash(bus, caplog):
    with _every_log_line(caplog):
        made = bus.invite("new-person")
        assert made.status_code == 201, made.text
        invite = made.json()["invite"]
        listed = bus.post("/api/mobile/humans/invites", {})
    shape = INVITE_SHAPE.fullmatch(invite)
    assert shape
    # 43 base64url characters of secret: 256 bits from secrets, well above 128.
    secret = shape["secret"]
    assert len(secret) * 6 >= 256
    assert made.headers["cache-control"] == "no-store"
    body = made.json()
    expires = datetime.fromisoformat(body["expires_at"]) - datetime.fromisoformat(body["created_at"])
    assert expires == timedelta(hours=1)
    invite_id, digest = parse_human_invite(invite)
    assert body["id"] == invite_id
    assert bus.rows("SELECT id, name, secret_hash, status FROM human_invites") == [
        (invite_id, "new-person", digest, "pending"),
    ]
    # Never on the bus, in a log, in an audit row or anywhere else the bus keeps.
    assert invite not in _dump(bus.store) and secret not in _dump(bus.store)
    assert secret not in caplog.text and secret not in listed.text
    assert bus.events("human-invited") == [
        ("info", "new-person", {"by": "operator", "via": "app"}),
    ]
    assert listed.json() == {"invites": [{
        "id": invite_id, "name": "new-person", "created_at": body["created_at"],
        "expires_at": body["expires_at"],
    }]}


def test_minted_invites_are_never_another_kind_of_secret():
    invites = {mint_human_invite()[2] for _ in range(64)}
    assert len(invites) == 64
    assert all(INVITE_SHAPE.fullmatch(invite) for invite in invites)
    assert parse_human_invite("sbhe1_" + "A" * 22 + "_" + "B" * 43) is None
    assert parse_human_invite("sbhi1_" + "A" * 22 + "_" + "B" * 42) is None
    assert parse_human_invite(None) is None


def test_an_invite_lasts_at_most_a_day_and_may_be_shorter(bus):
    short = bus.invite("short-lived", lifetime_seconds=60).json()
    assert datetime.fromisoformat(short["expires_at"]) - datetime.fromisoformat(short["created_at"]) == timedelta(minutes=1)
    long = bus.invite("whole-day", lifetime_seconds=86_400).json()
    assert datetime.fromisoformat(long["expires_at"]) - datetime.fromisoformat(long["created_at"]) == timedelta(days=1)
    assert bus.invite("too-long", lifetime_seconds=86_401).status_code == 422
    assert bus.invite("too-short", lifetime_seconds=0).status_code == 422
    with pytest.raises(DomainValidationError):
        bus.store.create_human_invite(
            creator_id=HUMAN_ONE_ID, name="direct", invite_id=mint_human_invite()[0],
            secret_hash="a" * 64, lifetime_seconds=86_401, at=datetime.now(UTC),
        )
    # The schema holds the cap too.
    with pytest.raises(sqlite3.IntegrityError), closing(sqlite3.connect(bus.store.database_path)) as database:
        database.execute(
            "INSERT INTO human_invites (id, name, secret_hash, created_by, created_at, expires_at, status) "
            "VALUES (?, 'direct', ?, ?, '2026-12-01T00:00:00.000000Z', '2026-12-02T00:00:01.000000Z', 'pending')",
            (mint_human_invite()[0], "b" * 64, HUMAN_ONE_ID),
        )


def test_the_name_must_be_free_among_agents_and_humans(bus):
    with closing(sqlite3.connect(bus.store.database_path)) as database, database:
        database.execute(
            "INSERT INTO agents (id, name, created_at) VALUES (?, 'builder-one', ?)", (str(uuid.uuid4()), NOW),
        )
    assert bus.invite("operator").status_code == 409
    assert bus.invite("builder-one").status_code == 409
    assert bus.invite("Not A Name").status_code == 422
    assert bus.invite("trailing-").status_code == 422
    assert bus.rows("SELECT COUNT(*) FROM human_invites") == [(0,)]


def test_a_person_may_have_three_invites_waiting_and_revokes_their_own(bus):
    made = [bus.invite(f"person-{n}").json() for n in range(3)]
    fourth = bus.invite("person-3")
    assert fourth.status_code == 409
    assert bus.rows("SELECT COUNT(*) FROM human_invites") == [(3,)]
    other = _add_human(bus.store, "someone-else")
    assert not bus.store.revoke_human_invite(other, made[0]["id"], at=datetime.now(UTC))

    revoked = bus.post(f"/api/mobile/humans/invites/{made[0]['id']}/revoke", {})
    assert revoked.status_code == 204, revoked.text
    assert bus.post(f"/api/mobile/humans/invites/{made[0]['id']}/revoke", {}).status_code == 404
    assert bus.post("/api/mobile/humans/invites/hin_unknown/revoke", {}).status_code == 404
    assert [invite["id"] for invite in bus.post("/api/mobile/humans/invites", {}).json()["invites"]] == [
        made[1]["id"], made[2]["id"],
    ]
    assert bus.invite("person-3").status_code == 201
    assert bus.events("human-invite-revoked") == [("info", "person-0", {"by": "operator", "via": "app"})]
    # A revoked invite is no use.
    assert bus.redeem(made[0]["invite"]).status_code == 401


def test_inviting_needs_the_write_grant_and_is_refused_while_frozen(bus):
    assert bus.invite("new-person", grant_secret="sbmw1_" + "A" * 43).status_code == 401
    assert bus.post("/api/mobile/humans/invites", {}, grant="sbmw1_" + "A" * 43).status_code == 401
    bus.store.set_access_freeze(frozen=True, reason="incident", changed_at=datetime.now(UTC))
    assert bus.invite("new-person").status_code == 503


# ---- redemption ---------------------------------------------------------------------------


def test_redeeming_sets_only_a_password_and_the_person_then_signs_in(bus):
    invite = bus.invite("new-person").json()["invite"]
    redeemed = bus.redeem(invite)
    assert redeemed.status_code == 303 and redeemed.headers["location"] == "/login"
    assert SESSION_COOKIE not in redeemed.headers.get("set-cookie", "")
    assert SESSION_COOKIE not in bus.client.cookies
    # No session: the console sends them to sign in, and the API does not know them.
    assert bus.client.get("/").headers["location"].startswith("/login")
    (human_id, author, verifier, created_by), = bus.rows(
        "SELECT id, author_agent_id, verifier, created_by FROM humans WHERE name = 'new-person'",
    )
    assert verifier.startswith("sbop1$") and created_by == "operator"
    assert bus.rows("SELECT name FROM agents WHERE id = ?", author) == [("human:new-person",)]
    assert bus.rows("SELECT COUNT(*) FROM agent_credentials WHERE agent_id = ?", author) == [(0,)]
    assert bus.rows("SELECT COUNT(*) FROM mobile_devices WHERE human_id = ?", human_id) == [(0,)]
    assert bus.rows("SELECT COUNT(*) FROM mobile_enrollments WHERE human_id = ?", human_id) == [(0,)]
    assert bus.rows("SELECT status FROM human_invites") == [("redeemed",)]
    assert bus.events("human-invite-redeemed") == [
        ("warning", "new-person", {"by": "new-person", "via": "console"}),
    ]
    assert bus.events("human-added") == [("warning", "new-person", {"by": "operator", "via": "console"})]
    # Works once.
    assert bus.redeem(invite).status_code == 401
    assert bus.rows("SELECT COUNT(*) FROM humans WHERE name = 'new-person'") == [(1,)]
    # Then they sign in by name, as anyone does.
    signed = bus.sign_in("new-person", NEW_PASSWORD)
    assert signed.status_code == 303 and signed.headers["location"] == "/"
    assert "human:new-person" in bus.client.get("/operator/session").text


def _expired_invite(bus) -> str:
    invite_id, digest, invite = mint_human_invite()
    bus.store.create_human_invite(
        creator_id=HUMAN_ONE_ID, name="late-person", invite_id=invite_id, secret_hash=digest,
        lifetime_seconds=60, at=datetime.now(UTC) - timedelta(minutes=5),
    )
    return invite


def _wrong_secret(bus) -> str:
    invite = bus.invite("wrong-person").json()["invite"]
    return invite[:-1] + ("A" if invite[-1] != "A" else "B")


def _used(bus) -> str:
    invite = bus.invite("used-person").json()["invite"]
    assert bus.redeem(invite).status_code == 303
    return invite


def _revoked(bus) -> str:
    made = bus.invite("revoked-person").json()
    bus.post(f"/api/mobile/humans/invites/{made['id']}/revoke", {})
    return made["invite"]


REFUSALS = {
    "not-an-invite": lambda bus: "nothing like an invite",
    "unknown": lambda bus: mint_human_invite()[2],
    "wrong-secret": _wrong_secret,
    "expired": _expired_invite,
    "revoked": _revoked,
    "redeemed": _used,
}


def test_every_refused_invite_gets_one_answer(app_config):
    roomy = replace(app_config, operator_login_source_per_minute=20, operator_login_global_per_minute=100)
    with _bus(roomy) as bus:
        _every_refusal_looks_the_same(bus)


def _every_refusal_looks_the_same(bus):
    answers = set()
    for make in REFUSALS.values():
        refused = bus.redeem(make(bus))
        answers.add((refused.status_code, refused.text))
    mismatched = bus.redeem(bus.invite("typo-person").json()["invite"], confirmation=NEW_PASSWORD + "!")
    answers.add((mismatched.status_code, mismatched.text))
    assert len(answers) == 1
    (code, text), = answers
    assert code == 401 and "The password was not set." in text
    assert bus.rows("SELECT name FROM humans ORDER BY name") == [("operator",), ("used-person",)]
    assert bus.rows("SELECT name FROM human_invites WHERE status = 'pending' ORDER BY name") == [
        ("typo-person",), ("wrong-person",),
    ]


def test_a_missed_lookup_still_runs_one_constant_time_compare(bus, monkeypatch):
    compared = []

    def counting(left, right):
        compared.append((left, right))
        return False

    monkeypatch.setattr(_humans.hmac, "compare_digest", counting)
    invite_id, digest = parse_human_invite(mint_human_invite()[2])
    assert not bus.store.redeem_human_invite(
        invite_id=invite_id, candidate_digest=digest, verifier=_verifier(NEW_PASSWORD),
        human_id=str(uuid.uuid4()), author_agent_id=str(uuid.uuid4()), at=datetime.now(UTC),
    )
    assert compared == [(_humans._DUMMY_KEY_HASH, digest)]


def test_the_name_is_checked_again_at_redemption(bus):
    first = bus.invite("taken-later").json()["invite"]
    with closing(sqlite3.connect(bus.store.database_path)) as database, database:
        database.execute(
            "INSERT INTO agents (id, name, created_at) VALUES (?, 'taken-later', ?)", (str(uuid.uuid4()), NOW),
        )
    assert bus.redeem(first).status_code == 401
    # Two invites for one name cannot both be redeemed, since the first takes it.
    two = bus.invite("claimed").json()["invite"]
    _add_human(bus.store, "claimed")
    assert bus.redeem(two).status_code == 401
    assert bus.rows("SELECT status FROM human_invites ORDER BY name") == [("pending",), ("pending",)]
    assert bus.events("human-added") == []


def test_a_name_the_schema_refuses_at_redemption_gets_the_same_answer(bus, monkeypatch):
    invite = bus.invite("taken-late").json()["invite"]
    with closing(sqlite3.connect(bus.store.database_path)) as database, database:
        database.execute(
            "INSERT INTO agents (id, name, created_at) VALUES (?, 'taken-late', ?)", (str(uuid.uuid4()), NOW),
        )
    wrong = bus.redeem(mint_human_invite()[2])
    monkeypatch.setattr(_humans, "_name_is_taken", lambda connection, name: False)

    refused = bus.redeem(invite)

    assert (refused.status_code, refused.text) == (wrong.status_code, wrong.text)
    assert refused.status_code == 401
    assert bus.rows("SELECT status FROM human_invites") == [("pending",)]
    assert bus.rows("SELECT name FROM humans WHERE name = 'taken-late'") == []
    assert bus.rows("SELECT id FROM agents WHERE name = 'human:taken-late'") == []
    assert bus.events("human-invite-redeemed") == [] and bus.events("human-added") == []


def test_an_invite_never_goes_in_a_url(bus):
    invite = bus.invite("new-person").json()["invite"]
    for path in (f"/invite?code={invite}", f"/invite?{invite}"):
        refused = bus.client.get(path)
        assert refused.status_code == 403
        assert invite not in refused.text
        posted = bus.client.post(path, data={"invite": invite}, headers=ORIGIN)
        assert posted.status_code in {401, 403} and invite not in posted.text
    in_path = bus.client.get(f"/invite/{invite}")
    assert in_path.status_code != 200 and invite not in in_path.text
    page = bus.client.get("/invite")
    assert '<form method="post" action="/invite"' in page.text and "<script" not in page.text
    assert bus.rows("SELECT status FROM human_invites") == [("pending",)]


def test_the_invite_page_is_rate_limited_like_sign_in(app_config):
    config = replace(app_config, operator_login_source_per_minute=3)
    with _bus(config) as limited:
        invite = mint_human_invite()[2]
        codes = []
        for _ in range(4):
            page = limited.client.get("/invite")
            codes.append(page.status_code)
            if page.status_code == 200:
                codes.append(limited.client.post(
                    "/invite",
                    data={"csrf": _csrf(page), "invite": invite, "password": NEW_PASSWORD,
                          "confirmation": NEW_PASSWORD},
                    headers=ORIGIN,
                ).status_code)
        assert 429 in codes


# ---- removal ------------------------------------------------------------------------------


def test_the_last_person_cannot_be_removed_not_even_by_themselves(bus):
    refused = bus.remove(HUMAN_ONE_ID)
    assert refused.status_code == 409
    assert bus.rows("SELECT status FROM humans") == [("active",)]
    assert bus.events("last-human-refused") == [("warning", "operator", {"by": "operator", "via": "app"})]
    assert bus.remove("no-such-person").status_code == 404
    assert bus.remove(HUMAN_ONE_ID, reason="\u0007").status_code == 422


def test_removing_oneself_is_allowed_while_another_remains(bus):
    _add_human(bus.store, "stays-on")
    removed = bus.remove(HUMAN_ONE_ID, reason="handing over")
    assert removed.status_code == 200, removed.text
    assert removed.json()["outcome"] == "removed" and removed.json()["devices_revoked"] == 1
    assert bus.rows("SELECT status, removed_by, removal_reason FROM humans WHERE id = ?", HUMAN_ONE_ID) == [
        ("removed", "operator", "handing over"),
    ]
    # Their own phone went with them.
    assert bus.client.get("/api/mobile/channels", headers=_auth(bus.phone)).status_code == 401


def test_a_second_removal_within_ten_minutes_needs_confirming(bus):
    first, second, third = (_add_human(bus.store, name) for name in ("first-one", "second-one", "third-one"))
    assert bus.remove(first).json()["outcome"] == "removed"

    held = bus.remove(second)
    assert held.status_code == 202
    confirmation = held.json()["confirmation_id"]
    assert held.json()["outcome"] == "confirm-needed" and len(confirmation) == 36
    assert bus.rows("SELECT status FROM humans WHERE id = ?", second) == [("active",)]
    # A wrong id only asks again.
    assert bus.remove(second, confirmation_id=str(uuid.uuid4())).status_code == 202
    # An id for one person never removes another.
    assert bus.remove(third, confirmation_id=confirmation).status_code == 202
    done = bus.remove(second, confirmation_id=confirmation)
    assert done.status_code == 200 and done.json()["outcome"] == "removed"
    # Single use.
    assert bus.remove(third, confirmation_id=confirmation).status_code == 202
    assert [subject for _level, subject, _fields in bus.events("human-removal-confirm-needed")] == [
        "second-one", "second-one", "third-one", "third-one",
    ]
    assert [(level, subject) for level, subject, _ in bus.events("human-removed")] == [
        ("warning", "first-one"), ("warning", "second-one"),
    ]


def test_the_confirmation_window_is_ten_minutes(bus):
    first, second = _add_human(bus.store, "first-one"), _add_human(bus.store, "second-one")
    start = datetime.now(UTC)

    def remove(target, at, confirmation_id=None):
        return bus.store.remove_human(
            remover_id=HUMAN_ONE_ID, target_id=target, reason="tidy", confirmation_id=confirmation_id,
            actor_type="remote-admin", actor_id="test", at=at,
        )

    assert remove(first, start).outcome == "removed"
    held = remove(second, start + timedelta(minutes=9))
    assert held.outcome == "confirm-needed"
    # A confirmation lasts ten minutes too.
    assert remove(second, start + timedelta(minutes=20), held.confirmation_id).outcome == "removed"
    third = _add_human(bus.store, "third-one")
    assert remove(third, start + timedelta(minutes=31)).outcome == "removed"


def test_removal_revokes_devices_and_ends_sessions_before_answering(bus):
    second = _add_human(bus.store, "second-person", password=NEW_PASSWORD)
    their_phone = _add_device(bus.store, "dev-2", "second-phone", second)
    their_grant = _grant_for(bus.client, their_phone, NEW_PASSWORD)
    assert bus.sign_in("second-person", NEW_PASSWORD).status_code == 303
    assert bus.client.get("/operator/session").status_code == 200

    removed = bus.remove(second)
    assert removed.status_code == 200, removed.text
    assert removed.json()["devices_revoked"] == 1
    assert removed.json()["human"]["status"] == "removed"
    # Already over by the time the answer came back.
    assert bus.client.get("/operator/session").headers["location"].startswith("/login")
    assert bus.client.get("/api/mobile/channels", headers=_auth(their_phone)).status_code == 401
    assert bus.post(
        "/api/mobile/humans/messages", {"body": "still here?"}, phone=their_phone, grant=their_grant,
    ).status_code == 401
    assert bus.rows("SELECT status FROM mobile_devices ORDER BY id") == [("enabled",), ("revoked",)]
    assert bus.rows(
        "SELECT reason FROM mobile_device_audit WHERE event_type = 'revoked' AND device_id = 'dev-2'",
    ) == [("person removed",)]


def test_a_removed_person_is_refused_everywhere_and_keeps_their_name(bus):
    second = _add_human(bus.store, "second-person", password=NEW_PASSWORD)
    invite_id, digest, their_invite = mint_human_invite()
    bus.store.create_human_invite(
        creator_id=second, name="their-friend", invite_id=invite_id, secret_hash=digest,
        lifetime_seconds=600, at=datetime.now(UTC),
    )
    enrolment, _ = MobileService(bus.store).mint_enrollment(
        device_label="their-new-phone", ttl_seconds=300, actor_id="operator:owner:" + "0" * 32,
        human_id=second,
    )
    assert bus.remove(second).status_code == 200

    assert bus.sign_in("second-person", NEW_PASSWORD).status_code == 401
    with pytest.raises(Exception, match="no longer enrol"):
        MobileService(bus.store).redeem_enrollment(enrolment, request_id=str(uuid.uuid4()))
    with closing(sqlite3.connect(bus.store.database_path)) as database:
        with pytest.raises(DomainValidationError):
            _humans.human_author_agent_id(database, second)
    with pytest.raises(DomainValidationError):
        bus.store.create_human_invite(
            creator_id=second, name="another-friend", invite_id=mint_human_invite()[0],
            secret_hash="c" * 64, lifetime_seconds=600, at=datetime.now(UTC),
        )
    # Their waiting invites went with them.
    assert bus.rows("SELECT status FROM human_invites WHERE id = ?", invite_id) == [("revoked",)]
    assert bus.redeem(their_invite).status_code == 401
    assert bus.events("human-invite-revoked") == [
        ("info", "their-friend", {"by": "operator", "via": "app"}),
    ]
    # And their name is never anyone else's.
    assert bus.invite("second-person").status_code == 409
    assert bus.remove(second).status_code == 404


# ---- the allowance's owner, as a column ---------------------------------------------------


def test_migration_28_gives_every_allowance_its_owner(app_config):
    path = app_config.database_path
    second = "00000000-0000-4000-8000-0000000000cc"
    with closing(sqlite3.connect(path, isolation_level=None)) as database:
        assert apply_migrations(database, load_packaged_migrations()[:27]) == 27
        database.execute(
            "INSERT INTO agents (id, name, created_at) VALUES (?, 'human:second-person', ?)",
            ("00000000-0000-4000-8000-0000000000dd", NOW),
        )
        database.execute(
            "INSERT INTO humans (id, name, display_name, status, author_agent_id, created_at, created_by) "
            "VALUES (?, 'second-person', 'Second', 'active', ?, ?, 'test')",
            (second, "00000000-0000-4000-8000-0000000000dd", NOW),
        )
        for enrollment in ("enr-second", "enr-older", "enr-stranger"):
            database.execute(
                "INSERT INTO mobile_enrollments (id, secret_hash, device_label, status, uses_allowed, "
                "uses_remaining, created_at, expires_at, actor_type, actor_id, creation_reason) "
                "VALUES (?, ?, ?, 'pending', 1, 1, ?, '2026-12-01T01:00:00Z', 'remote-admin', 'test', 'test')",
                (enrollment, uuid.uuid4().hex * 2, f"label-{enrollment[4:]}", NOW),
            )
        for enrollment, owner in (("enr-second", second), ("enr-stranger", "not-a-human")):
            database.execute(
                "INSERT INTO mobile_device_audit (id, event_type, actor_type, actor_id, reason, "
                "occurred_at, details_json) VALUES (?, 'enrollment-issued', 'remote-admin', 'test', "
                "'device enrollment issued', ?, ?)",
                (str(uuid.uuid4()), NOW, json.dumps({"enrollment_id": enrollment, "human_id": owner})),
            )
    SQLiteStore(path, backup_dir=app_config.backup_dir).initialize()
    with closing(sqlite3.connect(path, isolation_level=None)) as database:
        assert database.execute("PRAGMA user_version").fetchone()[0] == 28
        assert database.execute("SELECT id, human_id FROM mobile_enrollments ORDER BY id").fetchall() == [
            ("enr-older", HUMAN_ONE_ID), ("enr-second", second), ("enr-stranger", HUMAN_ONE_ID),
        ]
        assert database.execute("PRAGMA foreign_key_check").fetchall() == []
        with pytest.raises(sqlite3.IntegrityError, match="belongs to a human"):
            database.execute(
                "INSERT INTO mobile_enrollments (id, secret_hash, device_label, status, uses_allowed, "
                "uses_remaining, created_at, expires_at, actor_type, actor_id, creation_reason) "
                "VALUES ('enr-new', ?, 'label-new', 'pending', 1, 1, ?, '2026-12-01T01:00:00Z', "
                "'remote-admin', 'test', 'test')",
                (uuid.uuid4().hex * 2, NOW),
            )


def test_redemption_gives_the_device_to_the_human_in_the_column(bus):
    second = _add_human(bus.store, "second-person")
    mobile = MobileService(bus.store)
    token, _ = mobile.mint_enrollment(
        device_label="their-phone", ttl_seconds=300, actor_id="operator:owner:" + "0" * 32, human_id=second,
    )
    assert bus.rows("SELECT human_id FROM mobile_enrollments") == [(second,)]
    # The audit row is the record, not the source: a later one naming someone else changes nothing.
    enrollment_id = bus.rows("SELECT id FROM mobile_enrollments")[0][0]
    with closing(sqlite3.connect(bus.store.database_path)) as database, database:
        database.execute(
            "INSERT INTO mobile_device_audit (id, event_type, actor_type, actor_id, reason, "
            "occurred_at, details_json) VALUES (?, 'enrollment-issued', 'remote-admin', 'test', "
            "'device enrollment issued', ?, ?)",
            (str(uuid.uuid4()), NOW, json.dumps({"enrollment_id": enrollment_id, "human_id": HUMAN_ONE_ID})),
        )
    identity, _secret = mobile.redeem_enrollment(token, request_id=str(uuid.uuid4()))
    assert identity.human_id == second


def test_the_store_refuses_what_the_routes_never_send(bus):
    with pytest.raises(DomainValidationError):
        bus.store.create_human_invite(
            creator_id="no-such-person", name="nobody-asked", invite_id=mint_human_invite()[0],
            secret_hash="d" * 64, lifetime_seconds=60, at=datetime.now(UTC),
        )
    with pytest.raises(DomainValidationError):
        bus.store.remove_human(
            remover_id="no-such-person", target_id=HUMAN_ONE_ID, reason="none", confirmation_id=None,
            actor_type="remote-admin", actor_id="test", at=datetime.now(UTC),
        )
    with pytest.raises(DomainValidationError):
        _humans.removal_reason_text(42)
    with pytest.raises(CredentialLimitError):
        for n in range(4):
            bus.store.create_human_invite(
                creator_id=HUMAN_ONE_ID, name=f"limit-{n}", invite_id=mint_human_invite()[0],
                secret_hash=f"{n:064x}", lifetime_seconds=60, at=datetime.now(UTC),
            )
