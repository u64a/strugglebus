"""`strugglebus agent retire-plan` and `retire-apply`: retiring many idle agents safely."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import uuid
from datetime import timedelta
from pathlib import Path

import pytest

import strugglebus.cli as cli
from strugglebus import __version__
from strugglebus.auth import AgentService
from strugglebus.cli import EXIT_CONFIG, EXIT_OK, EXIT_SERVER, EXIT_USAGE, main
from strugglebus.errors import (
    CredentialConflictError,
    DomainValidationError,
    ProtectionsChangedError,
    StorageError,
)
from strugglebus.models import LifecycleActor
from strugglebus.site_documents import SiteDocumentService
from strugglebus.store import HUMAN_OPERATOR_AGENT_ID, MAINTENANCE_SYSTEM_AGENT_ID, SQLiteStore, utc_now

ACTOR = LifecycleActor("local-admin", "local-cli")
SIGNATURE = "-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----\n"
BASE_URL = "https://bus.lan"


class Bus:
    """The bus's own services over a test database, with a clock the test sets."""

    def __init__(self, tmp_path: Path) -> None:
        self.now = utc_now()
        self.store = SQLiteStore(tmp_path / "strugglebus.db", backup_dir=tmp_path / "backups")
        self.agents = AgentService(self.store, clock=lambda: self.now)
        self.agents.initialize()
        self.secrets: dict[str, str] = {}

    def agent(self, name: str, *, days_old: int = 60, seen_days_ago: int | None = None) -> str:
        self.now = utc_now() - timedelta(days=days_old)
        created = self.agents.create_agent(name, request_id=str(uuid.uuid4()))
        secret = created.issued_credential.secret
        if seen_days_ago is not None:
            identity = self.agents.verify_credential(secret)
            self.agents.prove(
                identity, request_id=str(uuid.uuid4()),
                expected_agent_id=identity.agent.id, expected_agent_name=identity.agent.name,
                expected_credential_epoch=identity.agent.credential_epoch,
                expected_credential_version=identity.credential.version,
            )
            self.see(secret, days_ago=seen_days_ago)
        self.now = utc_now()
        self.secrets[created.agent.id] = secret
        return created.agent.id

    def see(self, secret: str, *, days_ago: float = 0):
        self.now = utc_now() - timedelta(days=days_ago)
        identity = self.agents.authenticate(secret)
        assert identity is not None
        self.now = utc_now()
        return identity

    def rotate(self, agent_id: str) -> None:
        """The agent makes itself a new key, as a worker host's rotation does."""
        identity = self.see(self.secrets[agent_id], days_ago=20)
        self.agents.rotate(
            identity, request_id=str(uuid.uuid4()), expected_agent_id=agent_id,
            expected_credential_id=identity.credential.id,
            expected_credential_epoch=identity.agent.credential_epoch,
        )

    def get(self, agent_id: str):
        return self.agents.get_managed_agent(agent_id, require_access=False)

    def retire(self, agent_id: str, action: str = "retire") -> None:
        self.agents.transition_agent(
            agent_id, action=action, expected_credential_epoch=self.get(agent_id).credential_epoch,
            request_id=str(uuid.uuid4()), reason="test", actor=ACTOR,
        )

    def fleet(self, body: bytes) -> None:
        SiteDocumentService(self.store).publish(
            name="fleet", serial=1, body=body, signature=SIGNATURE,
            signer_fingerprint="", reason="test", actor=ACTOR,
        )

    def mark_host(self, agent_id: str) -> None:
        self.store.set_host_mark(
            agent_id, marked=True, expected_name=self.get(agent_id).name, reason="test",
            request_id=str(uuid.uuid4()), actor=ACTOR, changed_at=utc_now(),
        )


@pytest.fixture
def bus(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Bus:
    credential = tmp_path / "admin-token"
    credential.write_text("test-admin-token", encoding="utf-8")
    credential.chmod(0o600)
    for name, value in {
        "STRUGGLEBUS_DATA_DIR": str(tmp_path),
        "STRUGGLEBUS_RUNTIME_DIR": str(tmp_path / "run"),
        "STRUGGLEBUS_BACKUP_DIR": str(tmp_path / "backups"),
        "STRUGGLEBUS_DATABASE_PATH": str(tmp_path / "strugglebus.db"),
        "STRUGGLEBUS_ADMIN_CREDENTIAL_PATH": str(credential),
        "STRUGGLEBUS_PUBLIC_BASE_URL": BASE_URL,
        "CREDENTIALS_DIRECTORY": str(tmp_path),
    }.items():
        monkeypatch.setenv(name, value)
    return Bus(tmp_path)


def run(*arguments: str) -> tuple[int, str, str]:
    output, diagnostics = io.StringIO(), io.StringIO()
    code = main(["agent", *arguments], stdout=output, stderr=diagnostics)
    return code, output.getvalue(), diagnostics.getvalue()


def plan(tmp_path: Path, *extra: str, prefix: str = "host-office1-", days: int = 30) -> tuple[Path, dict]:
    path = tmp_path / f"plan-{uuid.uuid4().hex[:8]}.json"
    code, output, diagnostics = run(
        "retire-plan", "--name-prefix", prefix, "--idle-days", str(days), "--out", str(path), *extra,
    )
    assert code == EXIT_OK, diagnostics
    document = json.loads(path.read_text(encoding="ascii"))
    assert document["plan_sha256"] in output
    return path, document


def keep_sha256(text: str) -> str:
    """The exclusion file's SHA-256, worked out here independently of the bus's code."""
    entries = {line.strip() for line in text.lstrip("﻿").splitlines()}
    entries = sorted(entry for entry in entries if entry and not entry.startswith("#"))
    return hashlib.sha256("".join(f"{entry}\n" for entry in entries).encode()).hexdigest()


def apply(
    path: Path, digest: str, *extra: str, reason: str = "old host replaced", keep: str = "",
) -> tuple[int, str, str]:
    """Run retire-apply; a real run is given the keep-file's correct SHA-256."""
    exclusions = path.with_name(f"keep-{uuid.uuid4().hex[:8]}.txt")
    exclusions.write_text(keep, encoding="utf-8")
    bound = [] if "--dry-run" in extra else ["--keep-sha256", keep_sha256(keep)]
    return run(
        "retire-apply", "--plan", str(path), "--exclude-file", str(exclusions),
        "--reason", reason, "--confirm", digest, *bound, *extra,
    )


def rewrite(path: Path, change, *, reseal: bool = False) -> dict:
    """Edit a plan file. With ``reseal`` its hash is made to match again, as a forger would."""
    document = json.loads(path.read_text(encoding="ascii"))
    change(document)
    if reseal:
        document["plan_sha256"] = cli._retire_plan_sha256(document)
    os.remove(path)
    path.write_text(json.dumps(document), encoding="ascii")
    return document


def result_of(path: Path) -> dict:
    return json.loads(Path(f"{path}.result.json").read_text(encoding="ascii"))


def names(document: dict) -> list[str]:
    return [entry["name"] for entry in document["agents"]]


def database_state(path: Path) -> tuple[str, list[str]]:
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        dump = list(connection.iterdump())
    finally:
        connection.close()
    return hashlib.sha256(path.read_bytes()).hexdigest(), dump


# ---- retire-plan --------------------------------------------------------


def test_plan_lists_idle_agents_and_changes_nothing(bus: Bus, tmp_path: Path) -> None:
    old = bus.agent("host-office1-w01", seen_days_ago=45)
    never = bus.agent("host-office1-w02", days_old=40)
    bus.agent("host-office1-w03", seen_days_ago=2)
    bus.agent("host-office1-w04", days_old=5)
    bus.agent("other-office-w01", days_old=90)
    before = database_state(bus.store.database_path)

    path, document = plan(tmp_path)

    assert database_state(bus.store.database_path) == before
    assert names(document) == ["host-office1-w01", "host-office1-w02"]
    assert document["bus"] == {"base_url": BASE_URL, "version": __version__}
    assert document["name_prefixes"] == ["host-office1-"]
    assert document["idle_days"] == 30
    assert document["exclude"] == []
    assert document["left_out"]["not-idle"] == 2
    first, second = document["agents"]
    assert first["id"] == old and first["last_seen_at"] is not None
    assert second["id"] == never and second["last_seen_at"] is None
    assert set(first) == {"id", "name", "created_at", "last_seen_at", "credential_epoch"}
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0
    text = path.read_text(encoding="ascii")
    assert all(secret not in text for secret in bus.secrets.values())


def test_the_plan_hash_is_over_the_whole_canonical_plan(bus: Bus, tmp_path: Path) -> None:
    bus.agent("host-office1-w01")
    bus.agent("host-office1-w02")
    _, document = plan(tmp_path, "--exclude", "host-office1-w09")
    body = {key: value for key, value in document.items() if key != "plan_sha256"}
    body["agents"] = sorted(body["agents"], key=lambda entry: entry["id"])
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert document["plan_sha256"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    # The same plan in another order or layout is the same plan.
    shuffled = {**document, "agents": list(reversed(document["agents"]))}
    assert cli._retire_plan_sha256(shuffled) == document["plan_sha256"]


def test_plan_summary_says_what_a_person_must_check(bus: Bus, tmp_path: Path) -> None:
    for number in range(12):
        bus.agent(f"host-office1-w{number:02}", seen_days_ago=40 + number)
    bus.agent("host-office2-w01", days_old=50)
    path = tmp_path / "plan.json"
    code, output, _ = run(
        "retire-plan", "--name-prefix", "host-office1-", "--name-prefix", "host-office2-",
        "--idle-days", "30", "--exclude", "host-office1-w05", "--exclude", "host-offic1-w06",
        "--out", str(path),
    )
    assert code == EXIT_OK
    assert "Agents in the plan: 12" in output
    assert "  host-office1-: 11" in output and "  host-office2-: 1" in output
    assert "never seen (counted from when they were created): 1" in output
    assert "last seen, oldest:" in output
    assert "First 5 names:" in output and "  host-office1-w00" in output
    assert "Last 5 names:" in output and "  host-office2-w01" in output
    assert "  host-office1-w07" not in output
    assert "  named with --exclude: 1" in output
    assert "  host-offic1-w06" in output  # the misspelt exclusion is pointed out
    assert "Nothing has been retired." in output
    assert "--exclude-file" in output
    assert "Retiring cannot be undone." in output


@pytest.mark.parametrize("rule", ["blocked", "retired", "host", "marked-host", "coordinator", "excluded"])
def test_plan_never_includes(bus: Bus, tmp_path: Path, rule: str) -> None:
    keep = bus.agent("host-office1-w01")
    target = bus.agent("host-office1-host" if rule == "host" else "host-office1-w02")
    extra: tuple[str, ...] = ()
    if rule in {"blocked", "retired"}:
        bus.retire(target, "block" if rule == "blocked" else "retire")
    elif rule == "marked-host":
        bus.mark_host(target)
    elif rule == "coordinator":
        bus.fleet(f'serial = 1\n\n[[coordinator]]\nagent_name = "x"\nagent_id = "{target}"\n'.encode())
    elif rule == "excluded":
        extra = ("--exclude", "host-office1-w02")
    _, document = plan(tmp_path, *extra)
    assert [entry["id"] for entry in document["agents"]] == [keep]
    expected = {"blocked": "not-enabled", "retired": "not-enabled", "host": "worker-host",
                "marked-host": "worker-host", "coordinator": "coordinator",
                "excluded": "excluded"}[rule]
    assert document["left_out"][expected] == 1


def test_plan_never_includes_reserved_identities(bus: Bus, tmp_path: Path) -> None:
    # The bus's own authors (human:operator, system:...) never list, and the
    # rule refuses them too should one ever be handed to it.
    for prefix in ("h", "human", "s", "system"):
        _, document = plan(tmp_path, prefix=prefix, days=1)
        assert document["agents"] == []
    reserved = cli.Agent(
        id=HUMAN_OPERATOR_AGENT_ID, name="human:operator", description="", host="",
        created_at=utc_now(), last_seen_at=None, revoked_at=None, credential_epoch=0,
    )
    nothing = cli._Protected(frozenset(), frozenset(), "0" * 64)
    assert cli._retire_left_out(reserved, frozenset(), nothing) == "reserved"


def test_plan_coordinator_named_in_fleet_by_name(bus: Bus, tmp_path: Path) -> None:
    bus.agent("host-office1-coord")
    bus.fleet(b'[[coordinator]]\nagent_name = "host-office1-coord"\n')
    _, document = plan(tmp_path)
    assert document["agents"] == [] and document["left_out"]["coordinator"] == 1


@pytest.mark.parametrize("body", [b"\xff", b"not = [toml", b"coordinator = 3\n", b"coordinator = [1]\n"])
def test_plan_refuses_when_coordinators_cannot_be_told(bus: Bus, tmp_path: Path, body: bytes) -> None:
    bus.agent("host-office1-w01")
    bus.fleet(body)
    path = tmp_path / "plan.json"
    code, _, diagnostics = run(
        "retire-plan", "--name-prefix", "host-", "--idle-days", "1", "--out", str(path),
    )
    assert code == EXIT_CONFIG and "coordinators" in diagnostics
    assert not path.exists()


@pytest.mark.parametrize("arguments", [
    ["--name-prefix", "", "--idle-days", "1"],
    ["--idle-days", "1"],
    ["--name-prefix", "host-", "--idle-days", "0"],
    ["--name-prefix", "host-", "--idle-days", "36501"],
    ["--name-prefix", "host-"],
    ["--name-prefix", "host-\x1b[2J", "--idle-days", "1"],
])
def test_plan_refuses_bad_arguments(bus: Bus, tmp_path: Path, arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        main(["agent", "retire-plan", *arguments, "--out", str(tmp_path / "plan.json")])
    assert exited.value.code == EXIT_USAGE
    assert not (tmp_path / "plan.json").exists()


def test_plan_matches_the_start_of_the_name_exactly(bus: Bus, tmp_path: Path) -> None:
    bus.agent("host-office1-w01")
    bus.agent("host-office10-w01")
    bus.agent("old-host-office1-w01")
    _, document = plan(tmp_path, prefix="host-office1-")
    assert names(document) == ["host-office1-w01"]


def test_plan_refuses_to_overwrite(bus: Bus, tmp_path: Path) -> None:
    path = tmp_path / "plan.json"
    path.write_text("keep", encoding="ascii")
    code, _, diagnostics = run(
        "retire-plan", "--name-prefix", "host-", "--idle-days", "1", "--out", str(path),
    )
    assert code == EXIT_CONFIG and "already exists" in diagnostics
    assert path.read_text(encoding="ascii") == "keep"


def test_plan_refuses_a_database_at_another_schema(bus: Bus, tmp_path: Path) -> None:
    connection = sqlite3.connect(bus.store.database_path)
    connection.execute("PRAGMA user_version = 1")
    connection.close()
    code, _, diagnostics = run(
        "retire-plan", "--name-prefix", "host-", "--idle-days", "1",
        "--out", str(tmp_path / "plan.json"),
    )
    assert code == EXIT_CONFIG and "schema" in diagnostics


def test_plan_refuses_a_missing_database(bus: Bus, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STRUGGLEBUS_DATABASE_PATH", str(tmp_path / "missing.db"))
    code, _, diagnostics = run(
        "retire-plan", "--name-prefix", "host-", "--idle-days", "1",
        "--out", str(tmp_path / "plan.json"),
    )
    assert code == EXIT_CONFIG and "no bus database" in diagnostics
    assert not (tmp_path / "missing.db").exists()


def test_plan_pages_through_more_than_one_roster_page(bus: Bus, tmp_path: Path) -> None:
    for number in range(205):
        bus.agent(f"host-office1-w{number:03}")
    _, document = plan(tmp_path)
    assert len(document["agents"]) == 205


# ---- retire-apply -------------------------------------------------------


def test_apply_retires_through_the_console_step_with_the_reason(bus: Bus, tmp_path: Path) -> None:
    first = bus.agent("host-office1-w01", seen_days_ago=40)
    second = bus.agent("host-office1-w02")
    path, document = plan(tmp_path)

    code, output, _ = apply(path, document["plan_sha256"], reason="host office1 replaced")

    assert code == EXIT_OK
    assert "Retired: 2" in output and "Skipped: 0" in output and "Failed: 0" in output
    for agent_id in (first, second):
        assert bus.get(agent_id).state == "retired"
        event = bus.store.list_agent_lifecycle_events(agent_id, require_access=False)[-1]
        assert (event.action, event.resulting_state) == ("retire", "retired")
        assert event.reason == "host office1 replaced"
        assert (event.actor_type, event.actor_id) == ("local-admin", "local-cli")
    assert bus.agents.authenticate(bus.secrets[first]) is None
    result = result_of(path)
    assert [item["id"] for item in result["retired"]] == [first, second]
    assert result["skipped"] == result["failed"] == result["not_attempted"] == []
    assert result["reason"] == "host office1 replaced"
    assert result["plan_sha256"] == document["plan_sha256"]
    # A retired agent's name can never be used again.
    with pytest.raises(StorageError):
        bus.agents.create_agent("host-office1-w01")


def test_apply_works_while_agent_access_is_frozen(bus: Bus, tmp_path: Path) -> None:
    target = bus.agent("host-office1-w01")
    path, document = plan(tmp_path)
    assert main(["access-freeze", "freeze", "--reason", "retiring old host"]) == EXIT_OK
    code, _, _ = apply(path, document["plan_sha256"])
    assert code == EXIT_OK and bus.get(target).state == "retired"


def test_dry_run_checks_everything_and_retires_nothing(bus: Bus, tmp_path: Path) -> None:
    target = bus.agent("host-office1-w01")
    seen = bus.agent("host-office1-w02", seen_days_ago=40)
    path, document = plan(tmp_path)
    bus.see(bus.secrets[seen])
    before = database_state(bus.store.database_path)

    code, output, _ = apply(path, document["plan_sha256"], "--dry-run")

    assert code == EXIT_OK
    assert "nothing was retired" in output and "Would retire: 1" in output
    assert "host-office1-w02" in output and "seen since the plan was made" in output
    assert database_state(bus.store.database_path) == before
    assert bus.get(target).state == "enabled"
    assert not Path(f"{path}.result.json").exists()


@pytest.mark.parametrize("confirm", ["", "0" * 64, "abc", "é"])
def test_wrong_confirm_retires_nothing(bus: Bus, tmp_path: Path, confirm: str) -> None:
    target = bus.agent("host-office1-w01")
    path, document = plan(tmp_path)
    code, _, diagnostics = apply(path, confirm)
    assert code == EXIT_CONFIG and "--confirm" in diagnostics
    code, _, _ = apply(path, document["plan_sha256"][:-1])
    assert code == EXIT_CONFIG
    code, _, _ = apply(path, document["plan_sha256"].upper())
    assert code == EXIT_CONFIG
    assert bus.get(target).state == "enabled"
    assert not Path(f"{path}.result.json").exists()


def test_missing_confirm_reason_or_exclusion_file_retires_nothing(bus: Bus, tmp_path: Path) -> None:
    target = bus.agent("host-office1-w01")
    path, document = plan(tmp_path)
    keep = tmp_path / "keep.txt"
    keep.write_text("", encoding="utf-8")
    digest = document["plan_sha256"]
    for arguments in (
        ["--plan", str(path), "--exclude-file", str(keep), "--reason", "r"],
        ["--plan", str(path), "--exclude-file", str(keep), "--confirm", digest],
        ["--plan", str(path), "--reason", "r", "--confirm", digest],
        ["--plan", str(path), "--exclude-file", str(keep), "--confirm", digest, "--reason", " padded "],
    ):
        with pytest.raises(SystemExit) as exited:
            main(["agent", "retire-apply", *arguments])
        assert exited.value.code == EXIT_USAGE
    # A real run without the keep-file's SHA-256 retires nothing.
    code, _, diagnostics = run(
        "retire-apply", "--plan", str(path), "--exclude-file", str(keep),
        "--reason", "r", "--confirm", digest,
    )
    assert code == EXIT_CONFIG and "--keep-sha256 is required" in diagnostics
    assert bus.get(target).state == "enabled"
    assert not Path(f"{path}.result.json").exists()


@pytest.mark.parametrize("field, change", [
    ("a name", lambda plan: plan["agents"][0].update(name="host-office1-w99")),
    ("a last-seen time", lambda plan: plan["agents"][0].update(last_seen_at=None)),
    ("an epoch", lambda plan: plan["agents"][0].update(credential_epoch=7)),
    ("an id", lambda plan: plan["agents"][0].update(id=str(uuid.uuid4()))),
    ("a creation time", lambda plan: plan["agents"][0].update(created_at=utc_now().isoformat())),
    ("an added agent", lambda plan: plan["agents"].append({**plan["agents"][0], "id": str(uuid.uuid4())})),
    ("a removed agent", lambda plan: plan["agents"].pop()),
    ("an exclusion", lambda plan: plan["exclude"].append("host-office1-w03")),
    ("a prefix", lambda plan: plan["name_prefixes"].append("host-")),
    ("the cut-off", lambda plan: plan.update(idle_cutoff=utc_now().isoformat())),
    ("the idle days", lambda plan: plan.update(idle_days=1)),
    ("the time made", lambda plan: plan.update(made_at=utc_now().isoformat())),
    ("the bus", lambda plan: plan["bus"].update(base_url="https://other.lan")),
    ("the version", lambda plan: plan["bus"].update(version="0.0.1")),
    ("the counts", lambda plan: plan["left_out"].update(reserved=3)),
    ("the protections", lambda plan: plan.update(protections_sha256="0" * 64)),
    ("the hash", lambda plan: plan.update(plan_sha256="0" * 64)),
])
def test_a_plan_edited_after_it_was_made_is_refused(bus: Bus, tmp_path: Path, field: str, change) -> None:
    targets = [bus.agent("host-office1-w01", seen_days_ago=40), bus.agent("host-office1-w02")]
    path, document = plan(tmp_path)
    rewrite(path, change)
    code, _, diagnostics = apply(path, document["plan_sha256"])
    assert code == EXIT_CONFIG, field
    assert "changed since it was made" in diagnostics
    assert [bus.get(target).state for target in targets] == ["enabled", "enabled"]
    assert not Path(f"{path}.result.json").exists()


def test_a_stale_plan_is_refused(bus: Bus, tmp_path: Path, monkeypatch) -> None:
    target = bus.agent("host-office1-w01")
    path, document = plan(tmp_path)
    later = utc_now() + timedelta(hours=24, minutes=1)
    monkeypatch.setattr(cli, "utc_now", lambda: later)
    code, _, diagnostics = apply(path, document["plan_sha256"])
    assert code == EXIT_CONFIG and "24 hours" in diagnostics
    assert bus.get(target).state == "enabled"


def test_a_plan_from_another_version_or_bus_is_refused(bus: Bus, tmp_path: Path, monkeypatch) -> None:
    target = bus.agent("host-office1-w01")
    path, document = plan(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(cli, "__version__", "999.0.0")
        code, _, diagnostics = apply(path, document["plan_sha256"])
    assert code == EXIT_CONFIG and "version" in diagnostics
    monkeypatch.setenv("STRUGGLEBUS_PUBLIC_BASE_URL", "https://other-bus.lan")
    code, _, diagnostics = apply(path, document["plan_sha256"])
    assert code == EXIT_CONFIG and "make a new plan on this bus" in diagnostics
    assert bus.get(target).state == "enabled"


@pytest.mark.parametrize("made_at, message", [
    (lambda: (utc_now() + timedelta(hours=1)).isoformat(), "future"),
    (lambda: "yesterday", "time"),
    (lambda: "2026-11-30T00:00:00", "time"),
])
def test_a_sealed_plan_with_a_bad_time_is_refused(bus: Bus, tmp_path: Path, made_at, message) -> None:
    target = bus.agent("host-office1-w01")
    path, _ = plan(tmp_path)
    document = rewrite(path, lambda plan: plan.update(made_at=made_at()), reseal=True)
    code, _, diagnostics = apply(path, document["plan_sha256"])
    assert code == EXIT_CONFIG and message in diagnostics
    assert bus.get(target).state == "enabled"


@pytest.mark.parametrize("change", [
    lambda plan: plan["agents"].append(plan["agents"][0]),
    lambda plan: plan.update(kind="something-else"),
    lambda plan: plan.update(idle_days=True),
    lambda plan: plan.pop("exclude"),
    lambda plan: plan["agents"][0].update(credential_epoch="1"),
    lambda plan: plan.update(name_prefixes=[""]),
    lambda plan: plan.update(exclude=[1]),
    lambda plan: plan.update(bus={"base_url": BASE_URL}),
    lambda plan: plan.update(protections_sha256="not-a-hash"),
    lambda plan: plan.pop("protections_sha256"),
])
def test_a_damaged_plan_is_refused(bus: Bus, tmp_path: Path, change) -> None:
    bus.agent("host-office1-w01")
    path, document = plan(tmp_path)
    rewrite(path, change)
    code, _, diagnostics = apply(path, document["plan_sha256"])
    assert code == EXIT_CONFIG and "not a plan" in diagnostics


@pytest.mark.parametrize(
    "content", [b"", b"[]", b"{" * 100_000, b"\xff"], ids=["empty", "list", "deep", "binary"],
)
def test_apply_refuses_a_file_that_is_not_a_plan(bus: Bus, tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "plan.json"
    path.write_bytes(content)
    code, _, diagnostics = apply(path, "0" * 64)
    assert code == EXIT_CONFIG and "not a plan" in diagnostics


def test_apply_refuses_an_unreadable_or_oversized_plan(bus: Bus, tmp_path: Path, monkeypatch) -> None:
    code, _, diagnostics = apply(tmp_path / "absent.json", "0" * 64)
    assert code == EXIT_CONFIG and "cannot be read" in diagnostics
    path = tmp_path / "big.json"
    path.write_bytes(b" " * 101 + b"{}")
    monkeypatch.setattr(cli, "_RETIRE_PLAN_MAX_BYTES", 100)
    code, _, diagnostics = apply(path, "0" * 64)
    assert code == EXIT_CONFIG and "not a plan" in diagnostics


def test_the_exclusion_file_keeps_agents_the_plan_names(bus: Bus, tmp_path: Path) -> None:
    by_name = bus.agent("host-office1-w01")
    by_id = bus.agent("host-office1-w02")
    gone = bus.agent("host-office1-w03")
    path, document = plan(tmp_path)
    keep = f"﻿# held by the host, from its operator\n\n  host-office1-w01  \r\n{by_id}\nnot-in-plan\n"

    code, output, _ = apply(path, document["plan_sha256"], keep=keep)

    assert code == EXIT_OK
    assert [bus.get(agent_id).state for agent_id in (by_name, by_id, gone)] == [
        "enabled", "enabled", "retired"]
    result = result_of(path)
    assert {item["id"]: item["reason"] for item in result["skipped"]} == {
        by_name: "it is named in the exclusion file", by_id: "it is named in the exclusion file"}
    assert result["exclude_file_entries"] == 3
    assert output.count("named in the exclusion file") == 2


@pytest.mark.parametrize("problem, message", [
    ("absent", "cannot be read"), ("binary", "not UTF-8"), ("large", "larger than 1 MiB"),
])
def test_a_bad_exclusion_file_retires_nothing(
    bus: Bus, tmp_path: Path, monkeypatch, problem: str, message: str,
) -> None:
    target = bus.agent("host-office1-w01")
    path, document = plan(tmp_path)
    keep = tmp_path / "keep.txt"
    if problem == "binary":
        keep.write_bytes(b"\xff\xfe\x00")
    elif problem == "large":
        keep.write_bytes(b"x" * 11)
        monkeypatch.setattr(cli, "_RETIRE_EXCLUDE_MAX_BYTES", 10)
    code, _, diagnostics = run(
        "retire-apply", "--plan", str(path), "--exclude-file", str(keep),
        "--reason", "r", "--confirm", document["plan_sha256"],
    )
    assert code == EXIT_CONFIG and message in diagnostics
    assert bus.get(target).state == "enabled"


def test_an_agent_seen_between_plan_and_apply_is_skipped(bus: Bus, tmp_path: Path) -> None:
    returned = bus.agent("host-office1-w01", seen_days_ago=40)
    idle = bus.agent("host-office1-w02", seen_days_ago=40)
    path, document = plan(tmp_path)
    bus.see(bus.secrets[returned])

    code, output, _ = apply(path, document["plan_sha256"])

    assert code == EXIT_OK
    assert bus.get(returned).state == "enabled"
    assert bus.get(idle).state == "retired"
    assert result_of(path)["skipped"] == [{
        "id": returned, "name": "host-office1-w01",
        "reason": "it has been seen since the plan was made",
    }]
    assert "Skipped: 1" in output


@pytest.mark.parametrize("change, reason", [
    ("blocked", "it is blocked now"),
    ("retired", "it is retired now"),
    ("rekeyed", "credential epoch changed"),
    ("rotated", "credential epoch changed"),
])
def test_an_agent_changed_between_plan_and_apply_is_skipped(
    bus: Bus, tmp_path: Path, change: str, reason: str,
) -> None:
    target = bus.agent("host-office1-w01", seen_days_ago=40)
    other = bus.agent("host-office1-w02")
    path, document = plan(tmp_path)
    agent = bus.get(target)
    if change in {"blocked", "retired"}:
        bus.retire(target, "block" if change == "blocked" else "retire")
    elif change == "rekeyed":
        bus.agents.recover_agent(
            agent.name, request_id=str(uuid.uuid4()),
            expected_credential_epoch=agent.credential_epoch, reason="test",
            actor_type="local-admin", actor_id="local-cli",
        )
    elif change == "rotated":
        bus.rotate(target)

    code, output, _ = apply(path, document["plan_sha256"])

    assert code == EXIT_OK, output
    assert reason in output
    assert bus.get(other).state == "retired"
    if change != "retired":
        assert bus.get(target).state != "retired"
    result = result_of(path)
    assert len(result["skipped"]) == 1 and reason in result["skipped"][0]["reason"]
    assert [item["id"] for item in result["retired"]] == [other]


@pytest.mark.parametrize("change, reason", [
    ("renamed", "its name is not the one in the plan"),
    ("gone", "it no longer exists"),
    ("doctored-seen", "seen since the plan was made"),
    ("prefix", "prefixes"),
    ("idle", "not idle"),
    ("excluded", "named with --exclude"),
])
def test_a_sealed_plan_that_does_not_match_the_bus_is_skipped(
    bus: Bus, tmp_path: Path, change: str, reason: str,
) -> None:
    """Even a plan whose hash was made to match is checked against the bus, agent by agent."""
    target = bus.agent("host-office1-w01", seen_days_ago=40)
    other = bus.agent("host-office1-w02")
    path, _ = plan(tmp_path)
    if change == "doctored-seen":
        bus.see(bus.secrets[target])
    edits = {
        "renamed": lambda plan: plan["agents"][0].update(name="host-office1-w99"),
        "gone": lambda plan: plan["agents"][0].update(id=str(uuid.uuid4())),
        "doctored-seen": lambda plan: plan["agents"][0].update(
            last_seen_at=bus.get(target).last_seen_at.isoformat()),
        "prefix": lambda plan: plan.update(name_prefixes=["host-office1-w02"]),
        "idle": lambda plan: plan.update(idle_cutoff=(utc_now() - timedelta(days=50)).isoformat()),
        "excluded": lambda plan: plan.update(exclude=["host-office1-w01"]),
    }
    document = rewrite(path, edits[change], reseal=True)

    code, output, _ = apply(path, document["plan_sha256"])

    assert code == EXIT_OK and reason in output
    assert bus.get(target).state == "enabled"
    assert bus.get(other).state == "retired"


def test_a_host_or_reserved_identity_is_never_retired_however_the_plan_was_made(
    bus: Bus, tmp_path: Path,
) -> None:
    host = bus.agent("host-office1-host")
    bus.agent("host-office1-w01")
    path, _ = plan(tmp_path)

    def add_forbidden(plan: dict) -> None:
        epoch = bus.get(host).credential_epoch
        plan["agents"] += [
            {"id": host, "name": "host-office1-host", "created_at": utc_now().isoformat(),
             "last_seen_at": None, "credential_epoch": epoch},
            {"id": HUMAN_OPERATOR_AGENT_ID, "name": "human:operator",
             "created_at": utc_now().isoformat(), "last_seen_at": None, "credential_epoch": 0},
            {"id": MAINTENANCE_SYSTEM_AGENT_ID, "name": "host-office1-maintenance",
             "created_at": utc_now().isoformat(), "last_seen_at": None, "credential_epoch": 0},
        ]

    document = rewrite(path, add_forbidden, reseal=True)
    code, _, _ = apply(path, document["plan_sha256"])

    assert code == EXIT_OK
    assert bus.get(host).state == "enabled"
    skipped = {item["id"]: item["reason"] for item in result_of(path)["skipped"]}
    assert "worker host" in skipped[host]
    assert skipped[HUMAN_OPERATOR_AGENT_ID] == "it is reserved by the bus"
    assert skipped[MAINTENANCE_SYSTEM_AGENT_ID] == "it is reserved by the bus"
    assert len(result_of(path)["retired"]) == 1


@pytest.mark.parametrize("race", ["reconnect", "rotate", "block"])
def test_a_race_between_the_check_and_the_retire_is_skipped_not_retired(
    bus: Bus, tmp_path: Path, monkeypatch, race: str,
) -> None:
    """The agent comes back after its last check but before the retire: the retire's own
    transaction sees it and refuses."""
    target = bus.agent("host-office1-w01", seen_days_ago=40)
    path, document = plan(tmp_path)
    checked = cli._retire_skip_reason

    def check_then_race(run, entry):
        reason = checked(run, entry)
        assert reason is None
        {"reconnect": lambda: bus.see(bus.secrets[target]),
         "rotate": lambda: bus.rotate(target),
         "block": lambda: bus.retire(target, "block")}[race]()
        return reason

    monkeypatch.setattr(cli, "_retire_skip_reason", check_then_race)
    code, output, _ = apply(path, document["plan_sha256"])

    assert code == EXIT_OK
    assert "changed while it was being retired" in output
    assert bus.get(target).state != "retired"
    assert result_of(path)["retired"] == []


def test_the_service_method_refuses_a_changed_name_or_a_sighting(bus: Bus) -> None:
    target = bus.agent("host-office1-w01", seen_days_ago=40)
    since = utc_now()
    epoch = bus.get(target).credential_epoch

    def retire(**conditions):
        bus.agents.transition_agent(
            target, action="retire", expected_credential_epoch=epoch,
            request_id=str(uuid.uuid4()), reason="test", actor=ACTOR, **conditions,
        )

    with pytest.raises(CredentialConflictError, match="name"):
        retire(expected_name="host-office1-w02")
    bus.see(bus.secrets[target])
    with pytest.raises(CredentialConflictError, match="seen"):
        retire(expected_name="host-office1-w01", not_seen_since=since)
    assert bus.get(target).state == "enabled"
    # Without the conditions, the console's own call is unchanged.
    retire()
    assert bus.get(target).state == "retired"


def test_an_agent_that_changes_during_its_own_retire_is_skipped(
    bus: Bus, tmp_path: Path, monkeypatch,
) -> None:
    target = bus.agent("host-office1-w01")
    path, document = plan(tmp_path)
    real = AgentService.transition_agent

    def block_first(self, agent_id, **kwargs):
        agent = bus.get(agent_id)
        real(
            bus.agents, agent_id, action="block", expected_credential_epoch=agent.credential_epoch,
            request_id=str(uuid.uuid4()), reason="race", actor=ACTOR,
        )
        return real(self, agent_id, **kwargs)

    monkeypatch.setattr(AgentService, "transition_agent", block_first)
    code, output, _ = apply(path, document["plan_sha256"])
    assert code == EXIT_OK and "changed while it was being retired" in output
    assert bus.get(target).state == "blocked"


@pytest.mark.parametrize("failure", [StorageError("SQLite operation failed"), KeyboardInterrupt()])
def test_a_failure_part_way_keeps_what_was_done_and_says_where_it_stopped(
    bus: Bus, tmp_path: Path, monkeypatch, failure: BaseException,
) -> None:
    ids = [bus.agent(f"host-office1-w0{number}") for number in range(1, 5)]
    path, document = plan(tmp_path)
    real = AgentService.transition_agent
    calls = []

    def fail_second(self, agent_id, **kwargs):
        calls.append(agent_id)
        if len(calls) == 2:
            raise failure
        return real(self, agent_id, **kwargs)

    monkeypatch.setattr(AgentService, "transition_agent", fail_second)
    code, output, _ = apply(path, document["plan_sha256"])

    assert code == EXIT_SERVER
    assert [bus.get(agent_id).state for agent_id in ids] == ["retired", "enabled", "enabled", "enabled"]
    assert "Stopped at host-office1-w02" in output and "number 2 of 4" in output
    assert "the 2 after it were not tried" in output
    result = result_of(path)
    assert [item["id"] for item in result["retired"]] == ids[:1]
    assert [item["id"] for item in result["failed"]] == ids[1:2]
    assert [item["id"] for item in result["not_attempted"]] == ids[2:]
    assert result["stopped_at"]["id"] == ids[1]


def test_a_plan_is_applied_once(bus: Bus, tmp_path: Path) -> None:
    bus.agent("host-office1-w01")
    path, document = plan(tmp_path)
    assert apply(path, document["plan_sha256"])[0] == EXIT_OK
    code, _, diagnostics = apply(path, document["plan_sha256"])
    assert code == EXIT_CONFIG and "applied before" in diagnostics


def test_names_are_shown_without_terminal_controls() -> None:
    assert cli._shown("host-\x1b[2Jx") == "host-?[2Jx"


def test_help_says_freezing_is_not_needed_and_where_exclusions_come_from(capsys) -> None:
    with pytest.raises(SystemExit):
        main(["agent", "retire-apply", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "does not need agent access frozen" in text and "separate decision" in text
    assert "cannot be undone" in text
    assert "immediately before you apply" in text
    assert "--keep-sha256" in text


# ---- the protections: marked worker hosts and the fleet's coordinators ----


@pytest.mark.parametrize("change", [
    "coordinator-by-name", "coordinator-by-id", "fleet-other-edit", "marked-candidate", "marked-other",
])
def test_a_protection_change_between_plan_and_apply_retires_nothing(
    bus: Bus, tmp_path: Path, change: str,
) -> None:
    """Fail closed: the plan's protections digest no longer matches, so no agent is retired."""
    target = bus.agent("host-office1-w01")
    other = bus.agent("host-office1-w02")
    unrelated = bus.agent("other-office-w01", days_old=1)
    path, document = plan(tmp_path)
    {
        "coordinator-by-name": lambda: bus.fleet(b'[[coordinator]]\nagent_name = "host-office1-w01"\n'),
        "coordinator-by-id": lambda: bus.fleet(f'[[coordinator]]\nagent_id = "{target}"\n'.encode()),
        "fleet-other-edit": lambda: bus.fleet(b"# no coordinators\n"),
        "marked-candidate": lambda: bus.mark_host(target),
        "marked-other": lambda: bus.mark_host(unrelated),
    }[change]()

    for extra in (["--dry-run"], []):
        code, _, diagnostics = apply(path, document["plan_sha256"], *extra)
        assert code == EXIT_CONFIG, change
        assert "nothing was retired" in diagnostics and "Make a new plan" in diagnostics
    assert [bus.get(agent_id).state for agent_id in (target, other)] == ["enabled", "enabled"]
    assert not Path(f"{path}.result.json").exists()


@pytest.mark.parametrize("change", ["coordinator", "marked-host"])
def test_a_protection_change_during_the_run_is_caught_by_the_retire_itself(
    bus: Bus, tmp_path: Path, monkeypatch, change: str,
) -> None:
    """The fleet or a host marker changes after the second agent's last check but before
    its retire: the retire's own transaction sees it, and the run stops there."""
    ids = [bus.agent(f"host-office1-w0{number}") for number in range(1, 4)]
    path, document = plan(tmp_path)
    real = AgentService.transition_agent
    calls = []

    def change_then_retire(self, agent_id, **kwargs):
        calls.append(agent_id)
        if len(calls) == 2:
            if change == "coordinator":
                bus.fleet(f'[[coordinator]]\nagent_id = "{agent_id}"\n'.encode())
            else:
                bus.mark_host(agent_id)
        return real(self, agent_id, **kwargs)

    monkeypatch.setattr(AgentService, "transition_agent", change_then_retire)
    code, output, _ = apply(path, document["plan_sha256"])

    assert code == EXIT_SERVER
    assert [bus.get(agent_id).state for agent_id in ids] == ["retired", "enabled", "enabled"]
    assert calls == ids[:2]
    assert "fleet document has changed" in output and "number 2 of 3" in output
    result = result_of(path)
    assert [item["id"] for item in result["retired"]] == ids[:1]
    assert [item["id"] for item in result["failed"]] == ids[1:2]
    assert "Make a new plan" in result["failed"][0]["error"]
    assert [item["id"] for item in result["not_attempted"]] == ids[2:]
    assert result["protections_sha256"] == document["protections_sha256"]


def test_a_protection_change_between_two_agents_stops_before_the_next(
    bus: Bus, tmp_path: Path, monkeypatch,
) -> None:
    ids = [bus.agent(f"host-office1-w0{number}") for number in range(1, 4)]
    path, document = plan(tmp_path)
    real = AgentService.transition_agent

    def retire_then_mark(self, agent_id, **kwargs):
        retired = real(self, agent_id, **kwargs)
        bus.mark_host(ids[2])
        return retired

    monkeypatch.setattr(AgentService, "transition_agent", retire_then_mark)
    code, _, _ = apply(path, document["plan_sha256"])
    assert code == EXIT_SERVER
    assert [bus.get(agent_id).state for agent_id in ids] == ["retired", "enabled", "enabled"]
    assert result_of(path)["stopped_at"]["id"] == ids[1]


def test_the_service_method_refuses_changed_protections_in_its_own_transaction(bus: Bus) -> None:
    target = bus.agent("host-office1-w01")
    before = bus.store.retire_protections().sha256
    bus.fleet(b"# changed\n")
    assert bus.store.retire_protections().sha256 != before

    def retire(protections: str) -> None:
        bus.agents.transition_agent(
            target, action="retire", expected_credential_epoch=bus.get(target).credential_epoch,
            request_id=str(uuid.uuid4()), reason="test", actor=ACTOR,
            expected_protections_sha256=protections,
        )

    with pytest.raises(ProtectionsChangedError):
        retire(before)
    with pytest.raises(DomainValidationError):
        retire("not-a-hash")
    assert bus.get(target).state == "enabled"
    retire(bus.store.retire_protections().sha256)
    assert bus.get(target).state == "retired"


def test_the_plan_records_the_protections_it_was_made_with(bus: Bus, tmp_path: Path) -> None:
    host = bus.agent("host-office1-w09")
    bus.mark_host(host)
    bus.fleet(b'[[coordinator]]\nagent_name = "host-office1-w08"\n')
    bus.agent("host-office1-w08")
    bus.agent("host-office1-w01")
    _, document = plan(tmp_path)
    assert names(document) == ["host-office1-w01"]
    assert document["protections_sha256"] == bus.store.retire_protections().sha256


def test_a_protection_change_while_the_plan_is_made_writes_no_plan(
    bus: Bus, tmp_path: Path, monkeypatch,
) -> None:
    target = bus.agent("host-office1-w01")
    listed = cli._retire_candidates

    def list_then_mark(*args, **kwargs):
        chosen = listed(*args, **kwargs)
        bus.mark_host(target)
        return chosen

    monkeypatch.setattr(cli, "_retire_candidates", list_then_mark)
    out = tmp_path / "plan.json"
    code, _, diagnostics = run(
        "retire-plan", "--name-prefix", "host-office1-", "--idle-days", "30", "--out", str(out),
    )
    assert code == EXIT_CONFIG and "no plan was written" in diagnostics
    assert not out.exists()


# ---- the exclusion file is bound to the confirmation ----------------------


def test_the_dry_run_lists_every_id_and_prints_the_keep_sha256(bus: Bus, tmp_path: Path) -> None:
    ids = [bus.agent(f"host-office1-w{number:02}") for number in range(1, 14)]
    path, document = plan(tmp_path)
    text = "# from the host's operator\nhost-office1-w13\n"
    code, output, _ = apply(path, document["plan_sha256"], "--dry-run", keep=text)
    assert code == EXIT_OK
    assert all(agent_id in output for agent_id in ids[:12])
    assert f"Exclusion file SHA-256: {keep_sha256(text)}" in output
    assert f"--keep-sha256 {keep_sha256(text)}" in output
    assert "  host-office1-w13" in output


def test_a_keep_file_edited_between_the_dry_run_and_the_real_run_is_refused(
    bus: Bus, tmp_path: Path,
) -> None:
    held = bus.agent("host-office1-w01")
    other = bus.agent("host-office1-w02")
    path, document = plan(tmp_path)
    keep = tmp_path / "keep.txt"
    keep.write_text("host-office1-w01\n", encoding="utf-8")
    common = ["retire-apply", "--plan", str(path), "--exclude-file", str(keep),
              "--reason", "r", "--confirm", document["plan_sha256"]]
    code, output, _ = run(*common, "--dry-run")
    assert code == EXIT_OK
    reviewed = output.split("Exclusion file SHA-256: ")[1].split()[0]

    keep.write_text("", encoding="utf-8")  # the held worker taken out of the file
    code, _, diagnostics = run(*common, "--keep-sha256", reviewed)
    assert code == EXIT_CONFIG and "not the one the dry run checked" in diagnostics
    code, _, diagnostics = run(*common, "--dry-run", "--keep-sha256", reviewed)
    assert code == EXIT_CONFIG and "nothing was retired" in diagnostics
    assert [bus.get(agent_id).state for agent_id in (held, other)] == ["enabled", "enabled"]
    assert not Path(f"{path}.result.json").exists()

    # Comments, spacing, order and line endings are not a change to the keep-set.
    keep.write_text("# re-saved\r\n\r\n   host-office1-w01   \r\n", encoding="utf-8")
    code, _, _ = run(*common, "--keep-sha256", reviewed)
    assert code == EXIT_OK
    assert [bus.get(agent_id).state for agent_id in (held, other)] == ["enabled", "retired"]


@pytest.mark.parametrize("given", ["0" * 64, "", "abc"])
def test_a_wrong_keep_sha256_retires_nothing(bus: Bus, tmp_path: Path, given: str) -> None:
    target = bus.agent("host-office1-w01")
    path, document = plan(tmp_path)
    keep = tmp_path / "keep.txt"
    keep.write_text("", encoding="utf-8")
    code, _, diagnostics = run(
        "retire-apply", "--plan", str(path), "--exclude-file", str(keep), "--reason", "r",
        "--confirm", document["plan_sha256"], "--keep-sha256", given,
    )
    assert code == EXIT_CONFIG and "nothing was retired" in diagnostics
    assert bus.get(target).state == "enabled"


def test_the_keep_set_and_its_digest_are_in_the_result_file(bus: Bus, tmp_path: Path) -> None:
    kept = bus.agent("host-office1-w01")
    bus.agent("host-office1-w02")
    path, document = plan(tmp_path)
    text = f"# held\n{kept}\nhost-office1-w05\n\nhost-office1-w05\n"
    code, _, _ = apply(path, document["plan_sha256"], keep=text)
    assert code == EXIT_OK
    result = result_of(path)
    assert result["keep_sha256"] == keep_sha256(text)
    assert result["keep_entries"] == sorted([kept, "host-office1-w05"])
    assert bus.get(kept).state == "enabled"
