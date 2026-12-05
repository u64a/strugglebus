"""The trail of a worker host's removal (B-30), kept on the bus as audit history.

The App's Remove screen starts a record, then records each step of the removal and its end. The
design is ``worker-host/docs/host-offboarding.md`` sections 2, 3 and 5. Every value is a checked
field: names, ids, serials and fixed codes. Nothing is free text and nothing is a credential, so a
hostile host cannot write a sentence into the audit trail through a step's summary.

A record and its steps are kept in a table of their own, which nothing ages out, and each is
also stored as a ``security`` event so the SIEM feed carries it.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Protocol

from strugglebus.bus_events import Event
from strugglebus.errors import CredentialNotFoundError, DomainValidationError

#: The most items in any list, and the most discarded-folder summaries one record holds.
MAX_ITEMS = 32
MODES = ("normal", "lost")
OUTCOMES = ("done", "failed", "skipped")
#: The design's steps (sections 3 and 5), with ``old-leaf-refused``: a login with the host's
#: old leaf is refused at OpenBao and at the bus.
STEPS = (
    "out-of-fleet", "drain", "unsaved-work", "host-tidy", "bus-revoked", "openbao-revoked",
    "old-leaf-refused", "ca-revoked", "device-revoked", "siem-removed", "outside-services",
    "local-removal", "leftovers-check",
)
#: The sub-steps of local removal: one event each, so a failure names which one.
LOCAL_REMOVAL = (
    "stopped", "task", "workers", "home", "machine-records", "profile", "user-rights", "account",
)
#: What the removal leaves in place. ``profile-loaded``: the profile's hive was still loaded, so
#: its removal waits for a reboot, which the script never does by itself.
#: ``local-not-removed``: a normal removal finished without the host's report, so the PC still
#: holds the host's home, creds and account (u64-security, note 35619).
LEFT = (
    "tools", "updater", "signers", "setup-policy", "profile-loaded", "local-not-removed",
)
#: Steps another agent performs and reports on the bus. Their ``done`` must name that report:
#: ``proof`` is the bus post's sequence number, so the trail points at the evidence and a tick
#: without a post cannot be recorded (u64-security, note 35619).
PROVED_STEPS = ("openbao-revoked", "old-leaf-refused", "siem-removed", "ca-revoked")
#: Where an unsaved-work summary came from: the host's own report, or the admin's read of the
#: repository's ref files (sbworkerhost-project, note 35618).
UNSAVED_SOURCES = ("host-reported", "admin-checked")

_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SERIAL = re.compile(r"[0-9a-f]{1,64}")
_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = rf"{_LABEL}(?:\.{_LABEL})*"
_SAN = re.compile(_HOST)
_SID = re.compile(r"S-1-[0-9]{1,13}(?:-[0-9]{1,10}){1,15}")
#: A Windows local account name: at most 20 characters.
_ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,19}")
_PROOF = re.compile(r"seq-[1-9][0-9]{0,11}")
_CONFIRMATION = re.compile(r"[0-9A-Z]{2,8}(?:-[0-9A-Z]{2,8}){0,3}")
_PATH = r"[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)*"
#: A repository's remote: https or ssh to a host name, never with a user name or password in
#: an https address.
_REMOTES = (
    re.compile(rf"https://{_HOST}(?::[0-9]{{1,5}})?/{_PATH}"),
    re.compile(rf"ssh://(?:[a-z_][a-z0-9_-]{{0,31}}@)?{_HOST}(?::[0-9]{{1,5}})?/{_PATH}"),
    re.compile(rf"git@{_HOST}:{_PATH}"),
)
_BRANCH_CHARACTERS = re.compile(r"[A-Za-z0-9._/+-]+")
_MAX_COUNT = 1_000_000
#: The longest any one text field may be.
_LONGEST = 255
#: What a stored event's fields may weigh (the ``bus_events`` table's limit, with room to spare).
_EVENT_BYTES = 1000


def _text(pattern: re.Pattern[str], longest: int = 64) -> Callable[[object], bool]:
    return lambda value: type(value) is str and len(value) <= longest and pattern.fullmatch(value) is not None


def _one_of(choices: tuple[str, ...]) -> Callable[[object], bool]:
    return lambda value: type(value) is str and value in choices


def _list_of(item: Callable[[object], bool]) -> Callable[[object], bool]:
    def check(value: object) -> bool:
        return (
            type(value) is list and len(value) <= MAX_ITEMS
            and len(set(map(repr, value))) == len(value) and all(map(item, value))
        )
    return check


def _count(value: object) -> bool:
    return type(value) is int and 0 <= value <= _MAX_COUNT


def _remote(value: object) -> bool:
    return (
        type(value) is str and len(value) <= _LONGEST
        and any(pattern.fullmatch(value) for pattern in _REMOTES)
    )


def _branch(value: object) -> bool:
    """A branch name by git's ref-name rules, in a short set of plain characters."""
    if type(value) is not str or not 0 < len(value) <= _LONGEST or not _BRANCH_CHARACTERS.fullmatch(value):
        return False
    return _branch_shape_fits(value)


def _branch_shape_fits(value: str) -> bool:
    if value.startswith(("-", "/")) or value.endswith(("/", ".")) or ".." in value or "//" in value:
        return False
    return not any(part.startswith(".") or part.endswith(".lock") for part in value.split("/"))


_STARTED_FIELDS: dict[str, Callable[[object], bool]] = {
    "host_name": _text(_NAME),
    "spn": _text(_NAME),
    "agent_ids": _list_of(_text(_UUID)),
    "leaf_san": _text(_SAN, 253),
    "leaf_serials": _list_of(_text(_SERIAL)),
    "ca_serials": _list_of(_text(_SERIAL)),
    "mode": _one_of(MODES),
    "account": _text(_ACCOUNT),
    "sid": _text(_SID, 184),
}
#: ``account`` and ``sid`` are sent together or not at all: a host enrolled without the
#: installer's account record has neither.
_STARTED_OPTIONAL = frozenset({"account", "sid"})

_UNSAVED_FIELDS: dict[str, Callable[[object], bool]] = {
    "remote": _remote,
    "branch": _branch,
    "head": _text(_COMMIT),
    "unpushed_count": _count,
    "unpushed": _list_of(_text(_COMMIT)),
    "uncommitted_count": _count,
    "source": _one_of(UNSAVED_SOURCES),
}
#: A detached HEAD has no branch.
#: The host never writes an origin that is not a plain https address (an ssh one, or one carrying
#: a user name or token), and a clone with no commit yet has no head; the counts are always known
#: (sbworkerhost-project 35820).
_UNSAVED_OPTIONAL = frozenset({"branch", "source", "remote", "head"})


def _flag(value: object) -> bool:
    return type(value) is bool


#: What the CA script reports for ``ca-revoked`` (bus-dev, note 35555): how many serials it
#: revoked, the name of the ``ca.json`` backup it took, and three checks.
_CA_REVOKED_FIELDS: dict[str, Callable[[object], bool]] = {
    "serials": _count,
    "backup": _text(re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*"), 128),
    "provisioner_absent": _flag,
    "token_mint_refused": _flag,
    "health_ok": _flag,
    "proof": _text(_PROOF, 16),
}
_PROOF_FIELDS: dict[str, Callable[[object], bool]] = {"proof": _text(_PROOF, 16)}
_CA_CHECKS = ("provisioner_absent", "token_mint_refused", "health_ok")

_FINISHED_FIELDS: dict[str, Callable[[object], bool]] = {
    "confirmation": _text(_CONFIRMATION, 35),
    "left": _list_of(_one_of(LEFT)),
}


class OffboardingRecordNotFoundError(LookupError):
    """No offboarding record has that id."""


class OffboardingRecordClosedError(Exception):
    """The record is finished, or holds the most summaries it may."""


def _refuse(reason: str) -> DomainValidationError:
    # The reason is the bus's own; nothing the caller sent is repeated back.
    return DomainValidationError(f"offboarding event refused: {reason}")


def _check_fields(
    value: object, fields: dict[str, Callable[[object], bool]], optional: frozenset[str],
) -> dict[str, Any]:
    if type(value) is not dict:
        raise _refuse("not-an-object")
    if set(value) - set(fields):
        raise _refuse("unknown-field")
    if set(fields) - optional - set(value):
        raise _refuse("missing-field")
    bad = sorted(name for name, item in value.items() if not fields[name](item))
    if bad:
        raise _refuse(f"bad-value {bad[0]}")
    return dict(value)


def checked_start(value: object) -> dict[str, Any]:
    """The fields of ``offboarding-started`` the App sent, checked. The bus adds the rest."""
    fields = _check_fields(value, _STARTED_FIELDS, _STARTED_OPTIONAL)
    if ("account" in fields) != ("sid" in fields):
        raise _refuse("account-and-sid-go-together")
    return fields


#: What the removal script's file-only check found in a folder (worker-host/docs/host-offboarding.md,
#: "The report"; sbworkerhost-project 35808, 35811). A fixed set: the script maps anything else to
#: ``refused:other``, and never a message's text, which could name a path.
FINDINGS = (
    "in-sync", "differs", "no-remote-ref", "detached",
    "possibly-unsaved:no-git", "possibly-unsaved:git-file", "possibly-unsaved:head-unreadable",
    "possibly-unsaved:no-local-tip",
    "refused:folder-is-a-link", "refused:git-is-a-link", "refused:refs-is-a-link", "refused:a-link",
    "refused:too-big", "refused:too-many-refs", "refused:other",
)
#: An ``admin-checked`` summary comes from reading a repository's ref files, never from running git
#: as an administrator, so it can't count commits or uncommitted files, or know the remote's address.
#: It must say where it came from; everything else it knows is optional, and ``finding`` says why the
#: folder is at risk.
_ADMIN_CHECKED_FIELDS = {**_UNSAVED_FIELDS, "finding": _one_of(FINDINGS)}
_ADMIN_CHECKED_OPTIONAL = frozenset(_ADMIN_CHECKED_FIELDS) - {"source"}
#: A clone the host couldn't check (its hardened git refused the clone's config, or git failed): the
#: host says so and knows nothing more.
_UNCHECKED_FIELDS: dict[str, Callable[[object], bool]] = {
    "source": _one_of(("host-reported",)), "unchecked": lambda value: value is True,
}


def _unsaved_shape(detail: object) -> tuple[dict[str, Callable[[object], bool]], frozenset[str]]:
    if type(detail) is dict and detail.get("source") == "admin-checked":
        return _ADMIN_CHECKED_FIELDS, _ADMIN_CHECKED_OPTIONAL
    if type(detail) is dict and "unchecked" in detail:
        return _UNCHECKED_FIELDS, frozenset()
    return _UNSAVED_FIELDS, _UNSAVED_OPTIONAL


def _check_unsaved(detail: object) -> dict[str, Any]:
    fields, optional = _unsaved_shape(detail)
    summary = _check_fields(detail, fields, optional)
    if "unpushed" in summary and summary.get("unpushed_count", len(summary["unpushed"])) < len(
        summary["unpushed"]
    ):
        raise _refuse("bad-value unpushed_count")
    return summary


def _require_proof(fields: dict[str, Any], detail: dict[str, Any]) -> None:
    if fields["outcome"] == "done" and "proof" not in detail:
        raise _refuse("done-needs-proof")


def _check_ca_revoked(fields: dict[str, Any]) -> None:
    detail = _check_fields(fields.get("detail"), _CA_REVOKED_FIELDS, frozenset({"proof"}))
    if fields["outcome"] == "done" and not all(detail[name] for name in _CA_CHECKS):
        # The CA is revoked only once all three checks hold.
        raise _refuse("done-needs-every-check")
    _require_proof(fields, detail)
    fields["detail"] = detail


def _check_proved(fields: dict[str, Any]) -> None:
    if "detail" not in fields:
        _require_proof(fields, {})
        return
    detail = _check_fields(fields["detail"], _PROOF_FIELDS, frozenset({"proof"}))
    _require_proof(fields, detail)
    fields["detail"] = detail


def _check_detail(step: str, fields: dict[str, Any]) -> None:
    if step == "local-removal":
        if not _one_of(LOCAL_REMOVAL)(fields.get("detail")):
            raise _refuse("bad-value detail")
    elif step == "unsaved-work":
        # A summary is required for ``done``. ``skipped`` or ``failed`` may come without one:
        # the App records "not checked" honestly rather than inventing a summary (B-30b).
        if "detail" in fields or fields["outcome"] == "done":
            fields["detail"] = _check_unsaved(fields.get("detail"))
    elif step == "ca-revoked":
        _check_ca_revoked(fields)
    elif step in PROVED_STEPS:
        _check_proved(fields)
    elif "detail" in fields:
        raise _refuse("unknown-field")


def checked_step(value: object) -> dict[str, Any]:
    """An ``offboarding-step`` the App sent, checked: ``step``, ``outcome`` and its ``detail``."""
    if type(value) is not dict:
        raise _refuse("not-an-object")
    if set(value) - {"step", "outcome", "detail"}:
        raise _refuse("unknown-field")
    fields = dict(value)
    if not _one_of(STEPS)(fields.get("step")):
        raise _refuse("bad-value step")
    if not _one_of(OUTCOMES)(fields.get("outcome")):
        raise _refuse("bad-value outcome")
    _check_detail(fields["step"], fields)
    return fields


def checked_finish(value: object) -> dict[str, Any]:
    """An ``offboarding-finished`` the App sent, checked: ``confirmation`` and ``left``."""
    return _check_fields(value, _FINISHED_FIELDS, frozenset())


def host_name_fits(value: object) -> bool:
    return _STARTED_FIELDS["host_name"](value)


def record_id_fits(value: object) -> bool:
    return _text(_UUID)(value)


def _without_lists(value: dict[str, Any]) -> dict[str, Any]:
    return {
        name: _without_lists(item) if type(item) is dict else item
        for name, item in value.items() if type(item) is not list
    }


def _weight(fields: dict[str, Any]) -> int:
    return len(json.dumps(fields, ensure_ascii=True, separators=(",", ":"), sort_keys=True))


def siem_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """
    The fields as the ``security`` event carries them. A stored event is small, so when the
    whole does not fit, its lists are left out and ``trimmed`` says so (without its lists every
    event fits). The record's own table always keeps all of it.
    """
    if _weight(fields) <= _EVENT_BYTES:
        return fields
    return {**_without_lists(fields), "trimmed": True}


def trail_event(type_name: str, host_name: str, fields: dict[str, Any]) -> Event:
    """One entry of the trail as a ``security`` event. A failed step is a warning."""
    level = "warning" if fields.get("outcome") == "failed" else "info"
    return Event(str(uuid.uuid4()), "security", level, type_name, host_name, siem_fields(fields))


@dataclass(frozen=True)
class TrailEntry:
    seq: int
    type: str
    recorded_at: datetime
    actor: str
    fields: dict[str, Any]


@dataclass(frozen=True)
class OffboardingRecord:
    record: str
    host_name: str
    mode: str
    started_at: datetime
    finished_at: datetime | None
    truncated: bool


class _Store(Protocol):
    def start_offboarding(
        self, record: str, host_name: str, mode: str, fields: dict[str, Any], event: Event, *,
        actor: str, at: datetime,
    ) -> None: ...

    def add_offboarding_entry(
        self, record: str, type_name: str, fields: dict[str, Any], *,
        make_event: Callable[[str], Event], actor: str, at: datetime, max_unsaved: int,
    ) -> int: ...

    def offboarding_trail(self, record: str) -> tuple[OffboardingRecord, list[TrailEntry]] | None: ...

    def offboarding_records(self, host_name: str, limit: int) -> list[OffboardingRecord]: ...

    def device_human_name(self, device_id: str) -> str | None: ...


class OffboardingService:
    """Starts records, adds their steps and end, and reads them back."""

    def __init__(self, store: _Store, *, clock: Callable[[], datetime]) -> None:
        self._store = store
        self._clock = clock

    def start(self, value: object, *, actor: str, device_id: str, via: str = "app") -> str:
        """
        Starts a record. ``by`` is the name of the human the device belongs to (B-121; today
        always human 1), never anything the device sent.
        """
        fields = checked_start(value)
        by = self._store.device_human_name(device_id)
        if by is None or not host_name_fits(by):
            raise CredentialNotFoundError("the device belongs to no human")
        record = str(uuid.uuid4())
        fields = {"record": record, **fields, "by": by, "via": via}
        self._store.start_offboarding(
            record, fields["host_name"], fields["mode"], fields,
            trail_event("offboarding-started", fields["host_name"], fields),
            actor=actor, at=self._clock(),
        )
        return record

    def _add(self, record: str, type_name: str, fields: dict[str, Any], actor: str) -> int:
        if not record_id_fits(record):
            raise OffboardingRecordNotFoundError("no such offboarding record")
        fields = {"record": record, **fields}
        seq = self._store.add_offboarding_entry(
            record, type_name, fields,
            make_event=lambda host_name: trail_event(type_name, host_name, fields),
            actor=actor, at=self._clock(), max_unsaved=MAX_ITEMS,
        )
        if not seq:
            raise OffboardingRecordClosedError("the record holds the most summaries it may")
        return seq

    def step(self, record: str, value: object, *, actor: str) -> int:
        return self._add(record, "offboarding-step", checked_step(value), actor)

    def finish(self, record: str, value: object, *, actor: str) -> int:
        return self._add(record, "offboarding-finished", checked_finish(value), actor)

    def trail(self, record: str) -> tuple[OffboardingRecord, list[TrailEntry]]:
        found = self._store.offboarding_trail(record) if record_id_fits(record) else None
        if found is None:
            raise OffboardingRecordNotFoundError("no such offboarding record")
        return found

    def records(self, host_name: str, limit: int = 100) -> list[OffboardingRecord]:
        if not host_name_fits(host_name):
            raise _refuse("bad-value host")
        return self._store.offboarding_records(host_name, limit)
