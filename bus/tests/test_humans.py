"""Schema 26: named humans, with today's operator as human 1 (B-121a)."""

from __future__ import annotations

import getpass
import io
import json
import logging
import os
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from strugglebus import bus_events, cli
from strugglebus.app import create_app
from strugglebus.auth import mint_mobile_credential
from strugglebus.config import AppConfig, ConfigurationError
from strugglebus.errors import DuplicateAgentNameError, MigrationError, ServiceUpgradeRequiredError
from strugglebus.migrations import apply_migrations, load_packaged_migrations
from strugglebus.operator_auth import (
    OperatorAuth,
    OperatorFormError,
    PasswordVerifier,
    create_password_verifier,
    operator_password_import,
)
from strugglebus.operator_local import setup_human_password
from strugglebus.store import HUMAN_ONE_ID, SQLiteStore
from test_rest_api import _agent_headers, _register, rest_client  # noqa: F401 - fixture

PASSWORD = "synthetic schema twenty-six operator password"
OTHER_PASSWORD = "a different synthetic operator password"
OPERATOR_AUTHOR = "00000000-0000-4000-8000-000000000019"
REFUSAL = "start the service first, which upgrades the database to the current schema"
SECOND_AUTHOR = "00000000-0000-4000-8000-0000000000aa"
NOW = "2026-12-01T00:00:00Z"


class SyntheticTerminal(io.StringIO):
    def isatty(self) -> bool:
        return True


# ---- fixtures -----------------------------------------------------------------------------


def _version(path: Path) -> int:
    with closing(sqlite3.connect(path)) as database:
        return database.execute("PRAGMA user_version").fetchone()[0]


def _schema_25(config: AppConfig) -> SQLiteStore:
    """Production's shape: schema 25 with enabled and revoked devices, one with a credential."""
    with closing(sqlite3.connect(config.database_path, isolation_level=None)) as database:
        assert apply_migrations(database, load_packaged_migrations()[:25]) == 25
        database.executemany(
            "INSERT INTO mobile_devices (id, label, status, created_at, revoked_at, revocation_reason) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("dev-1", "phone-one", "enabled", NOW, None, None),
                ("dev-2", "phone-two", "enabled", NOW, None, None),
                ("dev-3", "phone-old", "revoked", NOW, NOW, "lost"),
            ],
        )
        credential_id, secret_hash, _ = mint_mobile_credential()
        database.execute(
            "INSERT INTO mobile_device_credentials (id, device_id, kind, secret_hash, status, "
            "creation_method, creation_reason, issuance_request_id, created_at) "
            "VALUES (?, 'dev-1', 'sbm1', ?, 'active', 'enrollment', 'test', ?, ?)",
            (credential_id, secret_hash, str(uuid.uuid4()), NOW),
        )
    return SQLiteStore(config.database_path, backup_dir=config.backup_dir)


def _devices(path: Path) -> list[tuple]:
    with closing(sqlite3.connect(path)) as database:
        return database.execute(
            "SELECT id, label, status, revoked_at, revocation_reason FROM mobile_devices ORDER BY id",
        ).fetchall()


def _credential(tmp_path: Path, monkeypatch, password: str = PASSWORD) -> Path:
    """The root-provisioned credential, as systemd projects it to the service."""
    projection = tmp_path / "projected-credentials"
    projection.mkdir(mode=0o700)
    path = projection / "operator-password"
    path.write_bytes(create_password_verifier(password))
    path.chmod(0o400)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(projection))
    return path


def _managed(config: AppConfig, password: str = PASSWORD) -> Path:
    """The first-use verifier a self-hosted bus keeps in its data directory."""
    directory = config.data_dir / "operator"
    directory.mkdir(mode=0o700)
    path = directory / "password"
    path.write_bytes(create_password_verifier(password))
    path.chmod(0o600)
    return path


def _stored(store: SQLiteStore) -> PasswordVerifier | None:
    text = store.human_password_verifier().verifier
    return None if text is None else PasswordVerifier.parse(text.encode("ascii"))


def _upgrade(store: SQLiteStore, config: AppConfig) -> int:
    return store.initialize(migration_steps={26: operator_password_import(config)})


def _schema_26(config: AppConfig, *, password: str | None = PASSWORD) -> SQLiteStore:
    store = SQLiteStore(config.database_path, backup_dir=config.backup_dir)
    store.initialize()
    if password is not None:
        verifier = PasswordVerifier.parse(create_password_verifier(password)).text()
        assert store.set_human_password(
            verifier, by="operator", via="console", at=datetime.now(UTC), only_if_unset=True,
        )
    return store


def _csrf(response) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', response.text)[1]


def _login(client, password: str = PASSWORD):
    page = client.get("/login")
    assert page.status_code == 200, page.headers.get("location")
    return client.post(
        "/login", data={"csrf": _csrf(page), "name": "operator", "password": password},
        headers={"Origin": "https://bus.lan"},
    )


def _console(config: AppConfig) -> TestClient:
    return TestClient(create_app(config=config), base_url="https://bus.lan", follow_redirects=False)


@contextmanager
def _service_log(caplog):
    """
    The service logs as ``uvicorn.error``. Once any test has run a real uvicorn server,
    that tree no longer propagates to the root, so the capture is attached to it directly.
    """
    logger = logging.getLogger("uvicorn.error")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
            yield
    finally:
        logger.removeHandler(caplog.handler)


# ---- the migration, from each password source ---------------------------------------------


def test_the_service_upgrade_moves_the_credential_into_human_one_and_keeps_every_device(
    app_config, tmp_path, monkeypatch,
):
    config = replace(app_config, operator_credential_path=_credential(tmp_path, monkeypatch))
    store = _schema_25(config)
    devices = _devices(config.database_path)

    assert _upgrade(store, config) == 28

    assert _devices(config.database_path) == devices
    with closing(sqlite3.connect(config.database_path)) as database:
        assert database.execute("SELECT DISTINCT human_id FROM mobile_devices").fetchall() == [
            (HUMAN_ONE_ID,),
        ]
        assert database.execute("PRAGMA foreign_key_check").fetchall() == []
        assert database.execute("SELECT count(*) FROM mobile_device_credentials").fetchone() == (1,)
        assert database.execute(
            "SELECT name, display_name, status, author_agent_id, created_by, removed_at FROM humans",
        ).fetchall() == [("operator", "Operator", "active", OPERATOR_AUTHOR, "migration", None)]
        assert database.execute(
            "SELECT count(*) FROM sqlite_schema WHERE name IN "
            "('mobile_devices_label_is_immutable', 'idx_mobile_devices_human')",
        ).fetchone() == (2,)
    assert _stored(store).verify(PASSWORD)
    assert _stored(store).text() == config.operator_credential_path.read_bytes().decode().strip()
    backups = list(config.backup_dir.glob("*.backup"))
    assert len(backups) == 1 and _version(backups[0]) == 25


def test_with_both_sources_the_credential_wins_as_it_did_at_start(app_config, tmp_path, monkeypatch):
    config = replace(app_config, operator_credential_path=_credential(tmp_path, monkeypatch))
    _managed(config, OTHER_PASSWORD)
    store = _schema_25(config)

    assert _upgrade(store, config) == 28

    assert _stored(store).verify(PASSWORD)
    assert not _stored(store).verify(OTHER_PASSWORD)


def test_a_first_use_bus_brings_its_managed_verifier(app_config):
    _managed(app_config)
    store = _schema_25(app_config)

    assert _upgrade(store, app_config) == 28

    assert _stored(store).verify(PASSWORD)


@pytest.mark.parametrize("setup_issued", [False, True])
def test_no_operator_configured_yet_leaves_the_password_unset(app_config, setup_issued):
    if setup_issued:
        # First-use setup pending: the code was issued, no password chosen yet.
        (app_config.data_dir / "operator").mkdir(mode=0o700)
    store = _schema_25(app_config)

    assert _upgrade(store, app_config) == 28

    assert store.human_password_verifier()[1] is None
    assert not store.human_has_password()


@pytest.mark.parametrize("source", ["missing-credential", "bad-credential", "bad-managed"])
def test_a_configured_source_that_cannot_be_read_fails_and_stays_at_25(
    app_config, tmp_path, monkeypatch, source,
):
    config = app_config
    if source == "missing-credential":
        config = replace(app_config, operator_credential_path=tmp_path / "not-there")
    elif source == "bad-credential":
        path = _credential(tmp_path, monkeypatch)
        path.chmod(0o600)
        path.write_bytes(b"sbop1$not-a-verifier\n")
        path.chmod(0o400)
        config = replace(app_config, operator_credential_path=path)
    else:
        _managed(app_config).write_bytes(b"not a verifier\n")
    store = _schema_25(config)
    devices = _devices(config.database_path)

    with pytest.raises(MigrationError, match="migration 26 failed"):
        _upgrade(store, config)

    assert _version(config.database_path) == 25
    assert _devices(config.database_path) == devices
    with closing(sqlite3.connect(config.database_path)) as database:
        assert database.execute("SELECT name FROM sqlite_schema WHERE name = 'humans'").fetchone() is None
        assert "human_id" not in {row[1] for row in database.execute("PRAGMA table_info(mobile_devices)")}


def test_a_failed_foreign_key_check_fails_the_upgrade_and_stays_at_25(app_config):
    store = _schema_25(app_config)
    with closing(sqlite3.connect(app_config.database_path)) as database:
        # A dangling reference SQLite let in while foreign keys were off.
        database.execute(
            "INSERT INTO mobile_device_credentials (id, device_id, kind, secret_hash, status, "
            "creation_method, creation_reason, issuance_request_id, created_at) "
            "VALUES ('orphan', 'no-such-device', 'sbm1', ?, 'active', 'enrollment', 'test', ?, ?)",
            ("f" * 64, str(uuid.uuid4()), NOW),
        )
        database.commit()

    with pytest.raises(MigrationError, match="mobile_device_credentials"):
        _upgrade(store, app_config)

    assert _version(app_config.database_path) == 25


# ---- only the service takes 25 to 26 ------------------------------------------------------


def test_any_other_process_refuses_a_schema_25_database_and_leaves_it(app_config):
    store = _schema_25(app_config)

    with pytest.raises(ServiceUpgradeRequiredError, match=REFUSAL):
        store.initialize()

    assert _version(app_config.database_path) == 25
    assert not app_config.backup_dir.exists() or not list(app_config.backup_dir.iterdir())


def test_a_cli_command_with_the_credential_configured_but_invisible_refuses(
    app_config, tmp_path, monkeypatch,
):
    # The service's unit gives it the credential; a CLI process does not see it.
    config = replace(app_config, operator_credential_path=tmp_path / "credentials" / "operator-password")
    _schema_25(config)
    monkeypatch.setattr(AppConfig, "from_env", lambda: config)
    stderr = io.StringIO()

    assert cli.main(["agent", "list"], stdout=io.StringIO(), stderr=stderr) != 0

    assert REFUSAL in stderr.getvalue()
    assert _version(config.database_path) == 25


# ---- signing in, before and after ---------------------------------------------------------


def test_the_same_password_signs_in_before_and_after_and_the_file_can_go(
    app_config, tmp_path, monkeypatch, caplog,
):
    credential = _credential(tmp_path, monkeypatch)
    config = replace(app_config, operator_credential_path=credential)
    _schema_25(config)
    assert PasswordVerifier.parse(credential.read_bytes()).verify(PASSWORD)

    with _service_log(caplog), _console(config) as client:
        assert _version(config.database_path) == 28
        assert _login(client).headers["location"] == "/"
        assert client.get("/").status_code == 200
    assert "the operator password now lives in the database; this file is no longer read" in caplog.text
    assert not list((config.data_dir / "operator").glob("setup-code")) if (
        config.data_dir / "operator"
    ).exists() else True

    # prox-manager's steps: drop the setting, restart, check sign-in, then delete the file.
    config = replace(config, operator_credential_path=None)
    caplog.clear()
    with _service_log(caplog), _console(config) as client:
        assert _login(client).headers["location"] == "/"
    assert "no longer read" not in caplog.text
    credential.chmod(0o600)
    credential.unlink()
    with _console(config) as client:
        assert _login(client, OTHER_PASSWORD).status_code != 303
        assert _login(client).headers["location"] == "/"


# ---- first-use setup only on a NULL verifier ----------------------------------------------


def test_a_configured_bus_never_issues_a_setup_code(app_config):
    _schema_26(app_config)
    with _console(app_config) as client:
        assert client.get("/setup").headers["location"] == "/login"
        assert not (app_config.data_dir / "operator" / "setup-code").exists()


@pytest.mark.parametrize("source", ["credential", "managed"])
def test_a_password_still_missing_at_start_is_taken_once_from_the_configured_source(
    app_config, tmp_path, monkeypatch, source,
):
    # A clean install: the service made schema 26 first, then root provisioned the password.
    store = _schema_26(app_config, password=None)
    config = app_config
    if source == "credential":
        config = replace(app_config, operator_credential_path=_credential(tmp_path, monkeypatch))
    else:
        _managed(app_config)
    with _console(config) as client:
        assert _login(client).headers["location"] == "/"
        assert not (config.data_dir / "operator" / "setup-code").exists()
    assert _stored(store).verify(PASSWORD)
    with closing(sqlite3.connect(config.database_path)) as database:
        assert database.execute(
            "SELECT count(*) FROM bus_events WHERE type = 'human-password-set'",
        ).fetchone() == (1,)


def test_a_configured_source_that_cannot_be_read_stops_the_start_and_issues_no_code(
    app_config, tmp_path,
):
    store = _schema_26(app_config, password=None)
    config = replace(app_config, operator_credential_path=tmp_path / "gone")
    with pytest.raises(ConfigurationError), _console(config):
        pass
    assert not store.human_has_password()
    assert not (config.data_dir / "operator" / "setup-code").exists()


def test_once_human_one_has_a_password_the_files_are_not_read(app_config, tmp_path, monkeypatch):
    _schema_26(app_config)
    config = replace(
        app_config, operator_credential_path=_credential(tmp_path, monkeypatch, OTHER_PASSWORD),
    )
    with _console(config) as client:
        assert _login(client, OTHER_PASSWORD).status_code != 303
        assert _login(client).headers["location"] == "/"


def test_first_use_setup_writes_human_one_and_a_network_client_cannot(app_config):
    store = _schema_26(app_config, password=None)
    with _console(app_config) as client:
        code = (app_config.data_dir / "operator" / "setup-code").read_text().strip()
        page = {"password": PASSWORD, "confirmation": PASSWORD}
        origin = {"Origin": "https://bus.lan"}
        # An ordinary client: no code, a wrong code, or a foreign origin.
        assert client.post("/setup", data=page, headers=origin).status_code in (400, 401)
        assert client.post("/setup", data={**page, "code": "0" * 24}, headers=origin).status_code == 401
        assert client.post(
            "/setup", data={**page, "code": code}, headers={"Origin": "https://evil.example"},
        ).status_code == 403
        assert not store.human_has_password()

        assert client.post("/setup", data={**page, "code": code}, headers=origin).status_code == 303
        assert store.human_has_password() and _stored(store).verify(PASSWORD)
        assert not (app_config.data_dir / "operator" / "password").exists()
        assert _login(client).headers["location"] == "/"


# ---- the root reset -----------------------------------------------------------------------


@pytest.fixture
def synthetic_root(monkeypatch):
    monkeypatch.setattr("strugglebus.operator_local.require_root_terminal", lambda stdin: None)
    monkeypatch.setattr("strugglebus.operator_local.require_resolved_maintenance", lambda: None)
    for name in [name for name in os.environ if "PASSWORD" in name.upper()]:
        monkeypatch.delenv(name)


def test_the_root_reset_writes_human_one_ends_sessions_and_is_recorded(
    app_config, monkeypatch, synthetic_root,
):
    store = _schema_26(app_config)
    monkeypatch.setattr(getpass, "getpass", lambda *args, **kwargs: OTHER_PASSWORD)
    with _console(app_config) as client:
        assert _login(client).headers["location"] == "/"
        assert client.get("/").status_code == 200

        with pytest.raises(ConfigurationError, match="explicit reset"):
            setup_human_password(store, reset=False, stdin=SyntheticTerminal(), stderr=io.StringIO())
        stderr = io.StringIO()
        setup_human_password(store, reset=True, stdin=SyntheticTerminal(), stderr=stderr)

        assert OTHER_PASSWORD not in stderr.getvalue()
        assert _stored(store).verify(OTHER_PASSWORD)
        assert client.get("/").headers["location"] == "/login"
        assert _login(client).status_code != 303
        assert _login(client, OTHER_PASSWORD).headers["location"] == "/"
    with closing(sqlite3.connect(app_config.database_path)) as database:
        rows = database.execute(
            "SELECT level, fields FROM bus_events WHERE type = 'human-password-set' ORDER BY seq",
        ).fetchall()
    assert [level for level, _ in rows] == ["warning", "error"]
    assert '"by":"root"' in rows[-1][1].replace(" ", "") and '"via":"root"' in rows[-1][1].replace(" ", "")
    assert all(_stored(store).text() not in fields for _, fields in rows)


def test_the_root_reset_keeps_the_fifteen_character_rule(app_config, monkeypatch, synthetic_root):
    store = _schema_26(app_config)
    before = store.human_password_verifier()
    monkeypatch.setattr(getpass, "getpass", lambda *args, **kwargs: "too short")
    with pytest.raises(OperatorFormError, match="invalid operator password"):
        setup_human_password(store, reset=True, stdin=SyntheticTerminal(), stderr=io.StringIO())
    assert store.human_password_verifier() == before


def test_the_password_command_writes_the_database_after_schema_26(
    app_config, monkeypatch, synthetic_root,
):
    store = _schema_26(app_config)
    monkeypatch.setattr(AppConfig, "from_env", lambda: app_config)
    monkeypatch.setattr("sys.stdin", SyntheticTerminal())
    monkeypatch.setattr(getpass, "getpass", lambda *args, **kwargs: OTHER_PASSWORD)

    assert cli.main(["operator", "password", "--reset"], stdout=io.StringIO(), stderr=io.StringIO()) == 0

    assert _stored(store).verify(OTHER_PASSWORD)


def test_the_password_command_refuses_a_schema_25_database_without_a_file(
    app_config, monkeypatch, synthetic_root,
):
    _schema_25(app_config)
    monkeypatch.setattr(AppConfig, "from_env", lambda: app_config)
    monkeypatch.setattr("sys.stdin", SyntheticTerminal())
    stderr = io.StringIO()

    assert cli.main(["operator", "password", "--reset"], stdout=io.StringIO(), stderr=stderr) != 0

    assert REFUSAL in stderr.getvalue()
    assert _version(app_config.database_path) == 25


SERVICE_UID, SERVICE_GID = 4242, 4343


@pytest.fixture
def simulated_root(monkeypatch, synthetic_root, app_config):
    """Root with a service-owned database: records every id change and every SQLite open."""
    from strugglebus import operator_local

    state = {"euid": 0, "egid": 0, "calls": [], "opened_as": [], "store": _schema_26(app_config)}

    def change(name, key=None):
        def apply(value):
            state["calls"].append((name, value))
            if key:
                state[key] = value
        return apply

    for name, key in [("seteuid", "euid"), ("setuid", "euid"), ("setegid", "egid"), ("setgid", "egid"),
                      ("setgroups", None)]:
        monkeypatch.setattr(os, name, change(name, key), raising=False)
    monkeypatch.setattr(os, "geteuid", lambda: state["euid"], raising=False)
    monkeypatch.setattr(os, "getegid", lambda: state["egid"], raising=False)
    monkeypatch.setattr(operator_local, "_running_as_root", lambda: state["euid"] == 0)
    monkeypatch.setattr(operator_local, "_database_owner", lambda path: (SERVICE_UID, SERVICE_GID))
    connect = sqlite3.connect

    def opened(*args, **kwargs):
        state["opened_as"].append(state["euid"])
        return connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", opened)
    monkeypatch.setattr(
        SQLiteStore, "initialize", lambda *args, **kwargs: pytest.fail("the reset must never migrate"),
    )
    monkeypatch.setattr(AppConfig, "from_env", lambda: app_config)
    monkeypatch.setattr("sys.stdin", SyntheticTerminal())
    monkeypatch.setattr(getpass, "getpass", lambda *args, **kwargs: OTHER_PASSWORD)
    return state


def test_the_root_reset_works_as_the_database_owner_and_never_migrates(app_config, simulated_root):
    store = simulated_root["store"]

    assert cli.main(["operator", "password", "--reset"], stdout=io.StringIO(), stderr=io.StringIO()) == 0

    # Every file SQLite creates beside the database is created by the owner, never by root.
    assert simulated_root["opened_as"] and set(simulated_root["opened_as"]) == {SERVICE_UID}
    assert simulated_root["calls"][-3:] == [
        ("setgroups", []), ("setgid", SERVICE_GID), ("setuid", SERVICE_UID),
    ]
    assert _stored(store).verify(OTHER_PASSWORD)


def test_the_root_reset_refuses_a_root_owned_database(app_config, simulated_root, monkeypatch):
    from strugglebus import operator_local

    store = simulated_root["store"]
    before = store.human_password_verifier()
    monkeypatch.setattr(operator_local, "_database_owner", lambda path: (0, 0))
    stderr = io.StringIO()

    assert cli.main(["operator", "password", "--reset"], stdout=io.StringIO(), stderr=stderr) != 0

    assert "owned by root" in stderr.getvalue()
    assert not [name for name, _ in simulated_root["calls"] if name in {"setuid", "seteuid"}]
    assert store.human_password_verifier() == before


# ---- every human's author row is guarded, not only human:operator -------------------------


def _second_human(database: sqlite3.Connection, name: str = "second-person") -> None:
    database.execute(
        "INSERT INTO agents (id, name, created_at) VALUES (?, ?, ?)", (SECOND_AUTHOR, f"human:{name}", NOW),
    )
    database.execute(
        "INSERT INTO humans (id, name, display_name, status, author_agent_id, created_at, created_by) "
        "VALUES ('human-two', ?, 'Second', 'active', ?, ?, 'test')",
        (name, SECOND_AUTHOR, NOW),
    )


def test_the_human_author_guards_apply_to_a_second_human(agent_service):
    with closing(sqlite3.connect(agent_service.store.database_path)) as database:
        _second_human(database)
        with pytest.raises(sqlite3.IntegrityError, match="cannot receive credentials"):
            database.execute(
                "INSERT INTO agent_credentials (id, agent_id, kind, secret_hash, status, creation_method, "
                "creation_reason, issuance_request_id, created_at, activated_at, identity_verified_at) "
                "VALUES ('c', ?, 'sb1', ?, 'active', 'test', 'test', ?, ?, ?, ?)",
                (SECOND_AUTHOR, "e" * 64, str(uuid.uuid4()), NOW, NOW, NOW),
            )
        with pytest.raises(sqlite3.IntegrityError, match="cannot reconnect"):
            database.execute(
                "INSERT INTO agent_reconnect_grants (id, agent_id, secret_hash, issuance_request_id, "
                "intent_sha256, bound_epoch, status, created_at, expires_at, actor_type, actor_id, reason) "
                "VALUES ('rcg_0123456789abcdefghijkl', ?, ?, ?, ?, 1, 'pending', ?, "
                "'2026-12-02T00:00:00Z', 'remote-admin', ?, 'test')",
                (SECOND_AUTHOR, "d" * 64, str(uuid.uuid4()), "c" * 64, NOW, "operator:owner:" + "0" * 32),
            )
        database.execute(
            "INSERT INTO channels (id, name, purpose, created_at) VALUES ('ch-status', 'status', 'test', ?)",
            (NOW,),
        )
        with pytest.raises(sqlite3.IntegrityError, match="may post only in #humans"):
            database.execute(
                "INSERT INTO messages (id, channel_id, agent_id, body, meta, created_at) "
                "SELECT ?, id, ?, 'x', '{}', ? FROM channels WHERE name = 'status'",
                (str(uuid.uuid4()), SECOND_AUTHOR, NOW),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            database.execute("UPDATE agents SET description = 'changed' WHERE id = ?", (SECOND_AUTHOR,))
        # The original row keeps its immutability.
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            database.execute("UPDATE agents SET description = 'changed' WHERE id = ?", (OPERATOR_AUTHOR,))
        for statement in (
            "UPDATE humans SET name = 'renamed' WHERE id = 'human-two'",
            "UPDATE humans SET author_agent_id = ? WHERE id = 'human-two'",
            "UPDATE humans SET created_at = '2027-01-01T00:00:00Z' WHERE id = 'human-two'",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                database.execute(statement, (OPERATOR_AUTHOR,) if "?" in statement else ())
        with pytest.raises(sqlite3.IntegrityError, match="never deleted"):
            database.execute("DELETE FROM humans WHERE id = 'human-two'")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            database.execute("UPDATE humans SET status = 'removed' WHERE id = 'human-two'")
        database.execute(
            "UPDATE humans SET display_name = 'Renamed', version = version + 1 WHERE id = 'human-two'",
        )


# ---- one namespace, both ways -------------------------------------------------------------


def test_agent_enrolment_refuses_a_human_name_active_or_removed(agent_service):
    with closing(sqlite3.connect(agent_service.store.database_path)) as database:
        _second_human(database, "team-lead")
        database.execute(
            "UPDATE humans SET status = 'removed', removed_at = ?, removed_by = 'test' WHERE id = 'human-two'",
            (NOW,),
        )
        database.commit()
    with pytest.raises(DuplicateAgentNameError):
        agent_service.create_agent("team-lead")
    issued = agent_service.create_enrollment(name_prefix="team")
    with pytest.raises(DuplicateAgentNameError):
        agent_service.redeem_enrollment(issued.token, claimed_name="team-lead")
    with closing(sqlite3.connect(agent_service.store.database_path)) as database:
        with pytest.raises(sqlite3.IntegrityError, match="belongs to a human"):
            database.execute("INSERT INTO agents (id, name, created_at) VALUES ('x', 'operator', ?)", (NOW,))


def test_a_human_cannot_take_a_name_an_agent_has_ever_had(agent_service):
    agent = agent_service.create_agent("build-agent").agent
    agent_service.revoke_agent(agent.id)
    with closing(sqlite3.connect(agent_service.store.database_path)) as database:
        with pytest.raises(sqlite3.IntegrityError, match="belongs to an agent"):
            _second_human(database, "build-agent")


def test_an_agent_cannot_post_as_a_human_by_any_route(rest_client):  # noqa: F811
    agent = _register(rest_client)
    headers = _agent_headers(agent)
    forged = {
        "agent_id": OPERATOR_AUTHOR, "author": "human:operator", "agent": "human:operator",
        "agent_name": "human:operator",
    }
    for channel in ("humans", "status"):
        rest_client.post(
            f"/api/channels/{channel}/messages", headers=headers, json={"body": "forged", **forged},
        )
        rest_client.post(
            f"/api/channels/{channel}/messages", headers=headers,
            json={"body": "forged", "metadata": forged},
        )
    with closing(sqlite3.connect(rest_client.app.state.agent_service.store.database_path)) as database:
        assert database.execute(
            "SELECT count(*) FROM messages WHERE agent_id IN (SELECT author_agent_id FROM humans)",
        ).fetchone() == (0,)
        assert database.execute(
            "SELECT count(*) FROM messages WHERE agent_id NOT IN (SELECT id FROM agents WHERE name = ?) "
            "AND agent_id NOT IN (SELECT id FROM agents WHERE name LIKE 'system:%')",
            (agent["name"],),
        ).fetchone() == (0,)


# ---- the verifier never leaves the server -------------------------------------------------


def test_humans_are_read_without_their_verifier(app_config):
    store = _schema_26(app_config)
    text = store.human_password_verifier()[1]
    humans = store.list_humans()
    assert [human.name for human in humans] == ["operator"]
    for human in humans:
        assert "verifier" not in human.to_dict()
        assert text not in repr(human)


def test_only_one_store_function_reads_the_verifier_column():
    source = Path(__file__).resolve().parents[1] / "src" / "strugglebus"
    readers = []
    for path in source.rglob("*.py"):
        for match in re.finditer(r"SELECT[^;\"]*\bverifier\b[^;\"]*FROM humans", path.read_text("utf-8")):
            readers.append((path.name, match.group(0)))
    # The one reader of the text (by id or by name, both in ``human_password_verifier``), and
    # yes/no probes that never return it.
    assert sorted(readers) == [
        ("_humans.py", "SELECT id, name, version, verifier FROM humans"),
        ("_humans.py", "SELECT id, name, version, verifier FROM humans"),
        ("_humans.py", "SELECT id, version, verifier IS NOT NULL FROM humans"),
        ("_humans.py", "SELECT verifier IS NOT NULL FROM humans"),
    ]


def test_no_console_or_api_response_carries_the_verifier(app_config, monkeypatch):
    store = _schema_26(app_config)
    text = store.human_password_verifier()[1]
    salt, digest = text.split("$")[2:]
    with _console(app_config) as client:
        _login(client)
        for route in client.app.routes:
            path = getattr(route, "path", "")
            if "{" in path or "GET" not in getattr(route, "methods", {"GET"}):
                continue
            body = client.get(path).text
            assert salt not in body and digest not in body, path


# ---- the events ---------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", [
    "human-invited", "human-invite-redeemed", "human-added", "human-removed", "human-password-set",
    "human-removed-key-still-trusted", "human-login-failed", "human-locked", "last-human-refused",
    "human-updated", "human-invite-revoked", "human-removal-confirm-needed",
])
def test_the_human_events_carry_who_and_how(event_type):
    assert event_type in bus_events.BUS_TYPES["security"]
    assert set(bus_events.HUMAN_VIAS) == {"app", "console", "root"}


def test_a_root_password_change_is_the_loudest(app_config):
    store = _schema_26(app_config, password=None)
    verifier = PasswordVerifier.parse(create_password_verifier(PASSWORD)).text()
    store.set_human_password(verifier, by="root", via="root", at=datetime.now(UTC), only_if_unset=False)
    with closing(sqlite3.connect(app_config.database_path)) as database:
        assert database.execute(
            "SELECT source, level FROM bus_events WHERE type = 'human-password-set'",
        ).fetchall() == [("security", "error")]
    with pytest.raises(ValueError, match="unknown via"):
        store.set_human_password(verifier, by="root", via="phone", at=datetime.now(UTC), only_if_unset=False)


def test_operator_auth_follows_the_database(app_config):
    store = _schema_26(app_config)
    authority = OperatorAuth(app_config, None, humans=store)
    try:
        assert authority.configured
        verifier = PasswordVerifier.parse(create_password_verifier(OTHER_PASSWORD)).text()
        store.set_human_password(verifier, by="root", via="root", at=datetime.now(UTC), only_if_unset=False)
        authority.refresh()
        assert authority._credential_for(name="operator").verifier.verify(OTHER_PASSWORD)
    finally:
        authority.close()


# ---- the root menu: add a person, set a person's password (B-121d) ------------------------

ROOT_PASSWORD = "a synthetic password typed at the root menu"
MENU_TEXT = "1 Status   2 Freeze   3 Unfreeze   4 Add a person   5 Set a person's password   0 Exit"


class TerminalOutput(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def menu(app_config, monkeypatch):
    """Runs ``operator emergency`` as the wrapper does, through a fake terminal."""
    from contextlib import nullcontext

    monkeypatch.setattr(AppConfig, "from_env", lambda: app_config)
    monkeypatch.setattr("strugglebus.operator_fence.delegated_release_fence", nullcontext)
    for name in [name for name in os.environ if "PASSWORD" in name.upper()]:
        monkeypatch.delenv(name)

    def run(lines, passwords=(), *, tty=True):
        typed = iter(passwords)

        def prompt(*args, **kwargs):
            answer = next(typed)
            if answer is KeyboardInterrupt:
                raise KeyboardInterrupt
            return answer

        monkeypatch.setattr(getpass, "getpass", prompt)
        monkeypatch.setattr("sys.stdin", SyntheticTerminal("".join(f"{line}\n" for line in lines)))
        stdout, stderr = TerminalOutput() if tty else io.StringIO(), io.StringIO()
        code = cli.main(["operator", "emergency"], stdout=stdout, stderr=stderr)
        assert next(typed, None) is None, "a password prompt was skipped"
        output = stdout.getvalue() + stderr.getvalue()
        for password in passwords:
            if isinstance(password, str):
                assert password not in output
        assert "sbop1$" not in output
        return code, stdout.getvalue(), stderr.getvalue()

    return run


def _rows(config: AppConfig, statement: str, *values) -> list[tuple]:
    with closing(sqlite3.connect(config.database_path)) as database:
        return database.execute(statement, values).fetchall()


def _events(config: AppConfig, type_name: str) -> list[tuple]:
    return [
        (level, subject, json.loads(fields))
        for level, subject, fields in _rows(
            config, "SELECT level, subject, fields FROM bus_events WHERE type = ? ORDER BY seq", type_name,
        )
    ]


def _sign_in(client, name: str, password: str):
    page = client.get("/login")
    return client.post(
        "/login", data={"csrf": _csrf(page), "name": name, "password": password},
        headers={"Origin": "https://bus.lan"},
    )


def test_the_root_menu_adds_a_person_who_then_signs_in_by_name(app_config, menu):
    _schema_26(app_config)

    code, output, diagnostics = menu(
        ["4", "new-person", "  New Person  ", "ADD", "0"], (ROOT_PASSWORD, ROOT_PASSWORD),
    )

    assert (code, diagnostics) == (0, "")
    assert MENU_TEXT in output
    assert "Added new-person." in output
    (human_id, display_name, created_by, author, verifier), = _rows(
        app_config,
        "SELECT id, display_name, created_by, author_agent_id, verifier FROM humans WHERE name = 'new-person'",
    )
    assert (display_name, created_by) == ("New Person", "root")
    assert PasswordVerifier.parse(verifier.encode("ascii")).verify(ROOT_PASSWORD)
    assert verifier not in output
    assert _rows(app_config, "SELECT name FROM agents WHERE id = ?", author) == [("human:new-person",)]
    assert _rows(app_config, "SELECT COUNT(*) FROM agent_credentials WHERE agent_id = ?", author) == [(0,)]
    # No device, no enrolment and no invite: they sign in as anyone does.
    assert _rows(app_config, "SELECT COUNT(*) FROM mobile_devices WHERE human_id = ?", human_id) == [(0,)]
    assert _rows(app_config, "SELECT COUNT(*) FROM mobile_enrollments WHERE human_id = ?", human_id) == [(0,)]
    assert _rows(app_config, "SELECT COUNT(*) FROM human_invites") == [(0,)]
    # L12, so u64-security sees it.
    assert _events(app_config, "human-added") == [("error", "new-person", {"by": "root", "via": "root"})]
    with _console(app_config) as client:
        assert _sign_in(client, "new-person", ROOT_PASSWORD).headers["location"] == "/"


@pytest.mark.parametrize(("lines", "passwords", "refusal"), [
    (["4", "operator", "0"], (), "Refused: that name is taken."),
    (["4", "root", "0"], (), "Refused: that name is taken."),
    (["4", "system", "0"], (), "Refused: that name is taken."),
    (["4", "Not A Name", "0"], (), "Refused: a name is 1 to 64 lower-case letters"),
    (["4", "new-person", "   ", "0"], (), "Refused: a display name is 1 to 128 characters"),
    (["4", "new-person", "Zero\u200bWidth", "0"], (), "Refused: a display name is 1 to 128 characters"),
    (["4", "new-person", "New Person", "0"], (ROOT_PASSWORD, "a different synthetic password"),
     "Refused: operator passwords did not match."),
    (["4", "new-person", "New Person", "0"], ("too short", "too short"),
     "Refused: a password is 15 characters or more."),
    (["4", "new-person", "New Person", "add", "0"], (ROOT_PASSWORD, ROOT_PASSWORD),
     "Cancelled; nobody was added."),
], ids=["human-name", "reserved-root", "reserved-system", "bad-name", "blank-display-name",
        "control-display-name", "mismatch", "short", "no-add"])
def test_the_root_menu_adds_nobody_when_refused(app_config, menu, lines, passwords, refusal):
    _schema_26(app_config)

    code, _output, diagnostics = menu(lines, passwords)

    assert code == 0 and refusal in diagnostics
    assert _rows(app_config, "SELECT name FROM humans") == [("operator",)]
    assert _rows(app_config, "SELECT COUNT(*) FROM agents WHERE name = 'human:new-person'") == [(0,)]
    assert _events(app_config, "human-added") == []


def test_a_name_an_agent_has_had_is_refused_by_the_menu_as_by_an_invite(app_config, menu, agent_service):
    agent = agent_service.create_agent("build-agent").agent
    agent_service.revoke_agent(agent.id)
    store = SQLiteStore(app_config.database_path, backup_dir=app_config.backup_dir)
    with pytest.raises(DuplicateAgentNameError) as invite_refused:
        store.create_human_invite(
            creator_id=HUMAN_ONE_ID, name="build-agent", invite_id="hin_synthetic",
            secret_hash="a" * 64, lifetime_seconds=60, at=datetime.now(UTC),
        )

    code, _output, diagnostics = menu(["4", "build-agent", "0"])

    assert code == 0
    assert f"Refused: {invite_refused.value}. Nothing was changed." in diagnostics
    # And the store refuses it the same way, whoever calls it.
    with pytest.raises(DuplicateAgentNameError, match=str(invite_refused.value)):
        store.add_human(
            name="build-agent", display_name="Build", verifier="unused", human_id="h", author_agent_id="a",
            by="root", via="root", at=datetime.now(UTC),
        )
    assert _rows(app_config, "SELECT COUNT(*) FROM humans WHERE name = 'build-agent'") == [(0,)]


@pytest.mark.parametrize("name", ["root", "system"])
def test_root_and_system_are_reserved_and_cannot_be_invited(app_config, agent_service, name):
    store = SQLiteStore(app_config.database_path, backup_dir=app_config.backup_dir)

    with pytest.raises(DuplicateAgentNameError, match="that name is taken"):
        store.create_human_invite(
            creator_id=HUMAN_ONE_ID, name=name, invite_id="hin_synthetic",
            secret_hash="a" * 64, lifetime_seconds=60, at=datetime.now(UTC),
        )

    assert _rows(app_config, "SELECT COUNT(*) FROM human_invites") == [(0,)]
    assert _rows(app_config, f"SELECT COUNT(*) FROM humans WHERE name = '{name}'") == [(0,)]
    assert _events(app_config, "human-invited") == []


def test_ctrl_c_at_the_root_menu_changes_nothing(app_config, menu):
    _schema_26(app_config)

    code, _output, diagnostics = menu(["4", "new-person", "New Person"], (KeyboardInterrupt,))

    assert code == cli.EXIT_INTERRUPTED and "interrupted" in diagnostics
    assert _rows(app_config, "SELECT name FROM humans") == [("operator",)]


def test_the_people_choices_need_a_terminal_for_output_too(app_config, menu):
    _schema_26(app_config)

    code, _output, diagnostics = menu(["4", "5", "0"], tty=False)

    assert code == 0
    assert diagnostics.count("Refused: operator controls require a real interactive terminal.") == 2


def test_the_people_choices_never_migrate(app_config, menu, monkeypatch):
    _schema_25(app_config)
    monkeypatch.setattr(SQLiteStore, "initialize", lambda *args, **kwargs: pytest.fail("the menu migrated"))

    code, _output, diagnostics = menu(["4", "5", "0"])

    assert code == 0
    assert diagnostics.count(f"Refused: {REFUSAL}.") == 2
    assert _version(app_config.database_path) == 25


def _signed_in(client, name: str, password: str) -> dict:
    client.cookies.clear()
    assert _sign_in(client, name, password).headers["location"] == "/"
    return dict(client.cookies)


def _still_signed_in(client, cookies: dict) -> bool:
    client.cookies.clear()
    client.cookies.update(cookies)
    return client.get("/").status_code == 200


def test_the_root_menu_sets_one_persons_password_and_ends_only_their_sessions(app_config, menu):
    store = _schema_26(app_config)
    store.add_human(
        name="second-person", display_name="Second", verifier=PasswordVerifier.parse(
            create_password_verifier(OTHER_PASSWORD)).text(),
        human_id=str(uuid.uuid4()), author_agent_id=str(uuid.uuid4()), by="operator", via="app",
        at=datetime.now(UTC),
    )
    with _console(app_config) as client:
        first = _signed_in(client, "operator", PASSWORD)
        second = _signed_in(client, "second-person", OTHER_PASSWORD)

        code, output, diagnostics = menu(
            ["5", "second-person", "SET", "0"], (ROOT_PASSWORD, ROOT_PASSWORD),
        )

        assert (code, diagnostics) == (0, "")
        assert "Active people:\n" in output
        assert "\n  operator (Operator)\n" in output and "\n  second-person (Second)\n" in output
        assert "Password set for second-person." in output
        assert _still_signed_in(client, first)
        assert not _still_signed_in(client, second)
        client.cookies.clear()
        assert _sign_in(client, "second-person", OTHER_PASSWORD).status_code == 401
        assert _sign_in(client, "second-person", ROOT_PASSWORD).headers["location"] == "/"
    assert _events(app_config, "human-password-set")[-1] == (
        "error", "second-person", {"by": "root", "via": "root"},
    )


@pytest.mark.parametrize(("name", "confirmation", "passwords", "refusal"), [
    ("nobody-here", None, (), "Refused: nobody has that name."),
    ("second-person", None, (), "Refused: that person was removed, and removal is final; add a new person"),
    ("operator", "set", (ROOT_PASSWORD, ROOT_PASSWORD), "Cancelled; no password was changed."),
    ("operator", None, ("too short", "too short"), "Refused: a password is 15 characters or more."),
], ids=["unknown", "removed", "no-set", "short"])
def test_the_root_menu_sets_no_password_when_refused(app_config, menu, name, confirmation, passwords, refusal):
    store = _schema_26(app_config)
    with closing(sqlite3.connect(app_config.database_path)) as database, database:
        _second_human(database)
        database.execute(
            "UPDATE humans SET status = 'removed', removed_at = ?, removed_by = 'test' WHERE id = 'human-two'",
            (NOW,),
        )
    before = (store.human_password_verifier(), _events(app_config, "human-password-set"))

    code, output, diagnostics = menu(["5", name, *([confirmation] if confirmation else []), "0"], passwords)

    assert code == 0 and refusal in diagnostics
    # Only active people are listed.
    assert "second-person" not in output
    assert (store.human_password_verifier(), _events(app_config, "human-password-set")) == before