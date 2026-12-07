"""The bus's stored event log: what happened, kept so it can still be found afterwards.

The short log a device reads is held in memory and shows what is happening now. A failed update
last night, or a host that crashed and recovered, has left it by morning. An event here is kept
for thirty days.

An event is a fixed type with a few checked fields. Nothing that is free text from a host or from
an upstream server is stored: a type, a version, a short code, a number. So the log can be shown
and searched without it ever carrying a token, a path or someone's message.

Sources:

- ``host``: what a worker host reports about itself (``POST /api/hosts/events``). These are the
  host's own claims and are shown to administrators only.
- ``update``: the bus's own updates: checked, found, prepared, applied, failed, rolled back.
- ``security``: a release or a request the bus refused on a security check, and what is done to
  the bus's humans: added, removed, a password set, a sign-in refused.
- ``bus``: the bus starting and its database changing.

The host contract is ``worker-host/docs/app-host-integration.md`` section 1b, tested against the
files in ``contracts/host-events/``.
"""

from __future__ import annotations

import ipaddress
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Protocol

from strugglebus.host_status import MAX_BYTES, MAX_SEQ, RefusedError, parsed

#: How long an event is kept.
KEEP = timedelta(days=30)
#: A host sends events at most this often.
MINIMUM_GAP = timedelta(seconds=5)
MAX_EVENTS = 20
#: The most rows each source may hold. One noisy source cannot push out another's events.
CAPS = {"host": 5000, "update": 2000, "security": 5000, "bus": 1000}
#: And the most one host may hold of the host source's share.
PER_HOST = 500
#: Sources any enrolled device may read. The rest need the operator grant.
OPEN_SOURCES = ("update", "bus")
ALL_SOURCES = ("host", "update", "security", "bus")

_KINDS = {
    "version": re.compile(r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}(?:\.[0-9]{1,3})?|manual"),
    "bus-version": re.compile(r"(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})"),
    "code": re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*"),
    "uuid": re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
    "type-name": re.compile(r"[A-Za-z_][A-Za-z0-9_.]*"),
    "tool-version": re.compile(r"[0-9]+(?:\.[0-9]+){1,3}(?:-[0-9A-Za-z.]+)?"),
    # A worker's short name on its host.
    "worker": re.compile(r"[A-Za-z0-9_-]+"),
    # A client's network address as the bus saw it: IPv4, IPv6 or a test client's name.
    "address": re.compile(r"[0-9A-Za-z.:%_\[\]-]+"),
}
_SHORT = 64
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_AT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_EVENT_KEYS = frozenset({"id", "type", "at"})

#: What each field of a host's event may hold.
HOST_FIELDS = {
    "version": "version", "previous": "version", "reason": "code", "code": "code", "step": "code",
    "error": "type-name", "exit_code": "int", "attempt": "int", "tool_version": "tool-version",
    "command_seq": "seq", "worker": "worker", "count": "int",
    # B-108: the test-ring host a held host waited on (an agent name), and how it did.
    "test_host": "code", "outcome": "code",
    # A host's own removal (B-30 part 2b): the offboarding record it belongs to, and counts.
    "record": "uuid", "unsaved_folders": "int", "unchecked_folders": "int", "agents_retired": "int",
    "agents_unconfirmed": "int", "kv_deleted": "int", "signed_out": "int", "sign_outs": "int",
    "sign_out_failed": "code",
    # B-121 phase 3: a signers document's serial, the applied human whose key signed or
    # cancelled it (a bus name, never a key), and the minutes left of its 24-hour wait, as agreed
    # with the host (strugglebus-work 37920, 37947). A serial is 0 when SYSTEM refused a document
    # before reading it; the host's `int` kind takes it.
    "serial": "int", "human": "code", "wait_minutes": "int",
}
#: A host's event types: the fields each may carry, and the level the bus gives it. A host sends
#: no level; how much an event matters is the bus's judgement.
HOST_TYPES: dict[str, tuple[tuple[str, ...], str]] = {
    "update-found": (("version",), "info"),
    "update-applied": (("version", "previous"), "info"),
    "update-failed": (("version", "reason"), "error"),
    "update-rolled-back": (("version",), "error"),
    "update-missed": (("version",), "warning"),
    "release-source-unreachable": ((), "warning"),
    "release-redirect-refused": ((), "error"),
    "started": ((), "info"),
    "stopped": (("reason",), "info"),
    "restarted-after-crash": (("exit_code", "attempt"), "warning"),
    "fatal": (("error",), "error"),
    "bus-lost": ((), "warning"),
    "bus-back": ((), "info"),
    "openbao-lost": ((), "warning"),
    "openbao-back": ((), "info"),
    "leaf-renew-failed": ((), "error"),
    "task-refused": (("reason",), "warning"),
    "wip-save-failed": (("step",), "warning"),
    "copilot-update-failed": ((), "warning"),
    "pressure": ((), "warning"),
    "problem-raised": (("code",), "warning"),
    "problem-cleared": (("code",), "info"),
    # Signing in again (worker-host/docs/app-host-integration.md 4a): the tool in `code`, never the one-time code.
    "sign-in-requested": (("code",), "info"),
    "sign-in-code-issued": (("code",), "info"),
    "sign-in-done": (("code",), "info"),
    "sign-in-failed": (("reason",), "warning"),
    "claude-token-stored": ((), "info"),
    # A GitHub token sealed to the host from the App arrived and was stored.
    "github-token-stored": ((), "info"),
    # The sign-in the host's Copilot uses changed, or was first known: `device`, `token` or `none` in `code`.
    "copilot-auth": (("code",), "info"),
    # The machine's engine updater on a dedicated host (worker-host setup\Update-Engines.ps1): the tool in `code`.
    "tool-updated": (("code", "tool_version"), "info"),
    "tool-update-failed": (("code", "reason"), "warning"),
    # A signed command the host refused, named by the bus's number for the message that carried it.
    "command-refused": (("command_seq", "reason"), "warning"),
    # Raised once at start when the host's limits could never admit a first worker, even idle: `ram` or `commit`.
    "limits-cannot-admit": (("reason",), "warning"),
    # The host refused a worker's clone: its `.git/config` held a key outside the host's short
    # allowlist, which could make the host's own git run a command. The worker in `worker`, and in
    # `reason` the host's own fixed category (`include`, `fsmonitor`, `hooks`, `unknown`...), never
    # the key's name nor its value, both of which the worker chose. A sign of an attack, or of an
    # agent steered by something it read.
    "clone-unsafe-config": (("worker", "reason"), "error"),
    # The host stopped a worker: the worker in `worker`; in `command_seq` the bus's number for the
    # message that carried the signed `stop-worker` command; in `reason` who stopped it, as the
    # host's own short code (`operator`, `coordinator`).
    "worker-stopped": (("worker", "command_seq", "reason"), "warning"),
    # The host's check of its own installed code against the signed release, at start and before
    # any work, failed, so it refuses work. In `reason` the host's own short code
    # (`tree-mismatch`, `signature-invalid`, `release-missing`, `not-isolated`); the bus does not
    # list them. The security reviewer alerts on it.
    "self-check-failed": (("reason",), "error"),
    # The host's SYSTEM task found its installed code changed and put back the signed release's
    # files (B-104 part 2, worker-host/docs/host-code-integrity.md 4.4). In `count` how many times
    # it has done so in the last 24 hours: a host restored again and again is a worker persisting.
    # Sent beside `self-check-failed` with the reason `restored`. Never healed quietly.
    "app-restored": (("count",), "error"),
    # The host carried out its signed `offboard` command (B-30 part 2b): it reported its unsaved
    # work, retired its agents (an unconfirmed one is never counted as retired), deleted its own
    # vault entries and signed out of gh, Copilot, Claude and its stored GitHub token
    # (`signed_out` of the `sign_outs` it tried, the first failure in `sign_out_failed`). Counts and
    # codes only. `sign_outs` grows with the host's engines (B-111 adds Codex), so a reader compares
    # the two rather than assuming four.
    "host-offboarded": ((
        "record", "unsaved_folders", "unchecked_folders", "agents_retired", "agents_unconfirmed",
        "kv_deleted", "signed_out", "sign_outs", "sign_out_failed",
    ), "warning"),
    # A worker started a web browser on the host (7 Dec 2026). Each new browser profile costs a
    # failed sign-in on the host's Windows account, and a burst locks the account out, so the
    # host's preamble forbids it and the host reports any it sees in a worker's job: the worker
    # in `worker`, and in `code` the host's own short name for the browser (`msedge`, `chrome`,
    # `chromium`, `chrome-headless-shell`, `firefox`, `other-chromium`). Once per task per
    # browser. Never a URL, command line or profile path.
    "browser-started": (("worker", "code"), "warning"),
    # Release rings (B-108, worker-host/docs/release-rings.md 7a): a main-ring host held a due
    # release because a test-ring host reported `update-failed`, `update-rolled-back` or
    # `self-check-failed` for it. Once per version. Only ever a wait: it never makes a host
    # apply sooner.
    "held-by-test-ring": (("version", "test_host", "outcome"), "warning"),
    # The host's clock is behind a release's `not_before`, so it waits. Once per version.
    "clock-behind-release": (("version",), "warning"),
    # Keys per human (B-121 phase 3, design section 4): what this PC's SYSTEM task did with a
    # signers document, reported by the host from SYSTEM's record. The bus never verifies one.
    # A one-human document waits 24 hours (`wait_minutes` left of it, by the PC's own clock;
    # `at` plus that is when it may apply): L12, so it never passes unseen.
    "signers-pending": (("serial", "human", "wait_minutes"), "error"),
    "signers-applied": (("serial",), "warning"),
    "signers-cancelled": (("serial", "human"), "warning"),
    # A cancel came from a key the pending change would remove: nothing applies until two
    # applied humans sign, or an admin re-pins. L12.
    "signers-contested": (("serial", "human"), "error"),
    # A document SYSTEM refused, with its short code (`signature-invalid`, `floor`, ...).
    "signers-refused": (("serial", "reason"), "warning"),
}

#: The bus's own event types, by source: the fields each may carry and its level. ``reason`` is
#: always one of the bus's own short codes, never an upstream message.
#: ``by`` names who acted (a human's name, or ``root``); ``via`` is where they acted from.
BUS_FIELDS = {
    "version": "bus-version", "previous": "bus-version", "reason": "code", "schema": "int",
    "by": "code", "via": "code", "address": "address",
    # retired-identity-used: the retired agent's or revoked service principal's name, and the
    # caller's address as the bus's other security records take it.
    "name": "identity-name", "source": "ip",
    # signers-published: the document's serial, its kind, and how many SSHSIG blocks signed it.
    "serial": "seq", "kind": "code", "signer_count": "int",
}
#: Where a person acted from: the App, the web console, or root on the server.
HUMAN_VIAS = ("app", "console", "root")
_HUMAN = ("by", "via")
#: A refused sign-in: where from, and the bus's short code for why (``password``,
#: ``unknown-name``, ``locked``). Never the password.
_HUMAN_LOGIN = ("via", "address", "reason")
BUS_TYPES: dict[str, dict[str, tuple[tuple[str, ...], str]]] = {
    "update": {
        "update-check-failed": (("reason",), "warning"),
        "update-found": (("version",), "info"),
        "update-blocked": (("version", "reason"), "warning"),
        "update-prepared": (("version",), "info"),
        "update-prepare-failed": (("version", "reason"), "error"),
        "update-started": (("version", "previous"), "info"),
        "update-applied": (("version", "previous"), "info"),
        "update-failed": (("version", "previous", "reason"), "error"),
        "update-rolled-back": (("version", "previous", "reason"), "error"),
    },
    "security": {
        "release-signature-refused": (("version",), "error"),
        "release-files-refused": (("version", "reason"), "error"),
        # Named humans (B-121). The human the event is about is the subject, by name; a
        # password or a verifier is never part of an event. The design's levels map as the
        # release events do: L5 is info, L8 and L10 are warning, L12 is error.
        "human-invited": (_HUMAN, "info"),
        # L5: an unused invite revoked by its creator, or with its creator's removal.
        "human-invite-revoked": (_HUMAN, "info"),
        "human-invite-redeemed": (_HUMAN, "warning"),
        # L10, or L12 when added as root on the server.
        "human-added": (_HUMAN, "warning"),
        "human-removed": (_HUMAN, "warning"),
        # L8: a second removal by the same human within ten minutes, held for confirmation.
        "human-removal-confirm-needed": (_HUMAN, "warning"),
        # L10, or L12 when set as root on the server (see ``_ROOT_LEVELS``).
        "human-password-set": (_HUMAN, "warning"),
        "human-removed-key-still-trusted": (_HUMAN, "warning"),
        # L3: a human changed their own display name.
        "human-updated": (_HUMAN, "info"),
        # The name that was tried, never the password. An unknown name is kept as typed,
        # cut to the name rules' length and escaped.
        "human-login-failed": (_HUMAN_LOGIN, "warning"),
        # A (name, address) pair refused for a while after repeated failures.
        "human-locked": (_HUMAN_LOGIN, "warning"),
        "last-human-refused": (_HUMAN, "warning"),
        # Someone holding a retired agent's real secret, or a revoked service principal's, tried
        # to authenticate. Never sent for a wrong secret. u64-security alerts on it at level 12.
        "retired-identity-used": (("name", "source"), "error"),
        # The trail of a host's removal (B-30). Their fields are checked by
        # ``strugglebus.offboarding``, which builds these events itself: these entries name them.
        "offboarding-started": ((), "info"),
        "offboarding-step": ((), "info"),
        "offboarding-finished": ((), "info"),
        # B-121 phase 3: a signers document (`kind` `signers`, or `cancel` for a cancellation)
        # was published, signed by `signer_count` SSHSIG blocks. L10, as `human-added`. The bus
        # never verifies it, and the event carries no key, fingerprint or name from it.
        "signers-published": (("serial", "kind", "signer_count", *_HUMAN), "warning"),
    },
    "bus": {
        "started": (("version", "schema"), "info"),
    },
}

#: Events raised to L12 when done as root on the server, from its emergency menu, so that
#: u64-security sees every use.
_ROOT_LEVELS = {"human-added": "error", "human-password-set": "error"}


def _value_fits(kind: str | None, value: object) -> bool:
    check = _CHECKED_KINDS.get(kind or "")
    if check is not None:
        return check(value)
    pattern = _KINDS.get(kind or "")
    return pattern is not None and type(value) is str and len(value) <= _SHORT and bool(pattern.fullmatch(value))


def _is_ip(value: object) -> bool:
    """An address in its plain written form: an IP and nothing else."""
    if type(value) is not str or len(value) > 45:
        return False
    try:
        return str(ipaddress.ip_address(value)) == value
    except ValueError:
        return False


#: The kinds checked by a function rather than one pattern.
_CHECKED_KINDS = {
    "int": lambda value: type(value) is int and -1_000_000 <= value <= 1_000_000,
    "seq": lambda value: type(value) is int and 1 <= value <= MAX_SEQ,
    "ip": _is_ip,
    "identity-name": lambda value: (
        type(value) is str and len(value) <= 128 and _KINDS["code"].fullmatch(value) is not None
    ),
}


def _matches(value: object, pattern: re.Pattern[str]) -> bool:
    return type(value) is str and pattern.fullmatch(value) is not None


def _host_event_type(event: object) -> str | None:
    """The type of one of a host's events, when it is an object with a type the bus knows."""
    if type(event) is not dict:
        return None
    name = event.get("type")
    return name if type(name) is str and name in HOST_TYPES else None


def _stamp_fault(event: dict) -> str | None:
    """Why an event's id or time is refused, or None."""
    if not _matches(event.get("id"), _UUID):
        return "bad-id"
    return None if _matches(event.get("at"), _AT) else "bad-at"


def _host_event_fault(event: object) -> str | None:
    """Why one of a host's events is refused, or None."""
    name = _host_event_type(event)
    if name is None:
        return "unknown-type" if type(event) is dict else "bad-batch"
    extra = {key: value for key, value in event.items() if key not in _EVENT_KEYS}  # type: ignore[union-attr]
    if set(extra) - set(HOST_TYPES[name][0]):
        return "unknown-field"
    fault = _stamp_fault(event)  # type: ignore[arg-type]
    if fault is not None:
        return fault
    return None if all(_value_fits(HOST_FIELDS[key], value) for key, value in extra.items()) else "bad-value"


def _events_fault(events: object) -> str | None:
    """Why a batch's list of events is refused as a list, before any one event is looked at."""
    if type(events) is not list or not events:
        return "bad-batch"
    if len(events) > MAX_EVENTS:
        return "too-many-events"
    if len({event.get("id") for event in events if type(event) is dict}) != len(events):
        return "duplicate-id"
    return None


def host_batch_refusal(batch: object, caller_agent: str) -> str | None:
    """Why a host's batch of events is refused whole, or None to store it."""
    if type(batch) is not dict or set(batch) != {"v", "agent", "events"} or type(batch["v"]) is not int or batch["v"] != 1:
        return "bad-batch"
    if batch["agent"] != caller_agent:
        return "wrong-agent"
    fault = _events_fault(batch["events"])
    if fault is not None:
        return fault
    return next((fault for fault in map(_host_event_fault, batch["events"]) if fault is not None), None)


@dataclass(frozen=True)
class Event:
    """One event as it is stored."""

    event_id: str
    source: str
    level: str
    type: str
    subject: str
    fields: dict[str, Any]
    reported_at: str | None = None


@dataclass(frozen=True)
class StoredEvent:
    """One event as it is read back, with the time the bus received it."""

    received_at: datetime
    event: Event


def bus_event(source: str, type_name: str, subject: str = "", /, **fields: object) -> Event:
    """
    One of the bus's own events. An unknown type is a mistake in the bus and raises. A field
    that is missing, None or does not fit its kind is left out, so that a strange value from
    outside can never stop an event being recorded, nor be stored.
    """
    allowed, level = BUS_TYPES[source][type_name]
    if fields.get("via") == "root":
        level = _ROOT_LEVELS.get(type_name, level)
    kept = {
        name: fields[name] for name in allowed
        if fields.get(name) is not None and _value_fits(BUS_FIELDS[name], fields[name])
    }
    return Event(str(uuid.uuid4()), source, level, type_name, subject[:128], kept)


class _Store(Protocol):
    def record_host_events(
        self, agent_id: str, events: list[Event], *, received_at: datetime, minimum_gap: timedelta,
        per_host: int, cap: int,
    ) -> int: ...

    def record_bus_event(self, event: Event, *, received_at: datetime, cap: int) -> bool: ...

    def record_bus_event_unless_recent(
        self, event: Event, *, received_at: datetime, cap: int, gap: timedelta,
    ) -> bool: ...

    def host_update_events(
        self, caller_agent_id: str, names: list[str], types: tuple[str, ...],
    ) -> dict[str, list[tuple[str, dict, datetime]]]: ...

    def recent_bus_events(self, sources: tuple[str, ...], limit: int) -> list[StoredEvent]: ...


class BusEventLog:
    def __init__(self, store: _Store, *, clock: Callable[[], datetime]) -> None:
        self._store = store
        self._clock = clock

    def record_from_host(self, agent_id: str, agent_name: str, body: bytes) -> int:
        """Stores a host's batch of events and returns how many were new."""
        batch = parsed(body)
        reason = host_batch_refusal(batch, agent_name)
        if reason is not None:
            raise RefusedError(reason)
        events = [
            Event(
                event_id=item["id"], source="host", level=HOST_TYPES[item["type"]][1], type=item["type"],
                subject=agent_name, reported_at=item["at"],
                fields={name: value for name, value in item.items() if name not in _EVENT_KEYS},
            )
            for item in batch["events"]  # type: ignore[index]
        ]
        return self._store.record_host_events(
            agent_id, events, received_at=self._clock(), minimum_gap=MINIMUM_GAP,
            per_host=PER_HOST, cap=CAPS["host"],
        )

    def host_update_events(
        self, caller_agent_id: str, names: list[str], types: tuple[str, ...],
    ) -> dict[str, list[tuple[str, dict, datetime]]]:
        """Named hosts' stored events of these types, for a caller marked as a host (B-108)."""
        return self._store.host_update_events(caller_agent_id, names, types)

    def record(self, source: str, type_name: str, subject: str = "", /, **fields: object) -> bool:
        """Records one of the bus's own events. Returns whether it was stored."""
        event = bus_event(source, type_name, subject, **fields)
        return self._store.record_bus_event(event, received_at=self._clock(), cap=CAPS[source])

    def record_retired_identity(self, name: str, source: str) -> bool:
        """
        Records that a retired agent's or a revoked service principal's real secret was used,
        at most once per name in each ``MINIMUM_GAP``, so a lost PC retrying in a loop cannot
        flood the log. Returns whether it was stored.
        """
        event = bus_event("security", "retired-identity-used", name, name=name, source=source)
        return self._store.record_bus_event_unless_recent(
            event, received_at=self._clock(), cap=CAPS["security"], gap=MINIMUM_GAP,
        )

    def store(self, event: Event) -> bool:
        """Stores an event that already has its id. Returns whether it was new."""
        return self._store.record_bus_event(event, received_at=self._clock(), cap=CAPS[event.source])

    def recent(self, limit: int, *, admin: bool) -> list[StoredEvent]:
        """The newest events, newest first. Without the grant, only the sources any device may read."""
        return self._store.recent_bus_events(ALL_SOURCES if admin else OPEN_SOURCES, limit)


def detail(event: Event) -> str:
    """An event's fields as one short line, for a log row."""
    parts = [f"{name}={value}" for name, value in sorted(event.fields.items())]
    if event.reported_at is not None:
        # The reporter's own time, shown beside the bus's and never sorted by.
        parts.append(f"at={event.reported_at}")
    return " ".join(parts)


def stored_fields(event: Event) -> str:
    return json.dumps(event.fields, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


__all__ = [
    "ALL_SOURCES", "BUS_TYPES", "BusEventLog", "CAPS", "Event", "HOST_TYPES", "KEEP", "MAX_BYTES",
    "MINIMUM_GAP", "OPEN_SOURCES", "PER_HOST", "StoredEvent", "bus_event", "detail",
    "host_batch_refusal", "stored_fields",
]
