"""How the test-ring hosts did with a worker-host release (B-108, worker-host/docs/release-rings.md 7a).

A host in the main ring asks, before it applies a release, how the hosts it names did with that
version. It takes those names from its own signed fleet, so the bus needs no ring data. The answer
is one short code per host and can only make the asking host wait, never apply sooner.

The bus derives each code from that host's stored events, newest last:
- the latest of ``update-applied``, ``update-failed`` or ``update-rolled-back`` for the version;
- ``self-check-failed`` instead, when the host raised one within ``SELF_CHECK_WINDOW`` after its
  ``update-applied`` for the version and before any later ``update-applied``: a host restarts and
  checks itself within seconds of applying, so a failure days later belongs to something else;
- ``none`` when the host has said nothing about the version, or is not a host the caller may ask
  about. A name the bus does not know answers ``none`` too, so the route reveals no host names.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

#: The most hosts one question may name.
MAX_HOSTS = 8
#: How long after a host applies a version a failed self-check still counts against that version.
SELF_CHECK_WINDOW = timedelta(minutes=30)
#: The event types the answer is derived from.
TYPES = ("update-applied", "update-failed", "update-rolled-back", "self-check-failed")
#: Every code the answer can hold.
OUTCOMES = ("applied", "update-failed", "update-rolled-back", "self-check-failed", "none")
#: A worker-host release version, as host events carry it.
VERSION = re.compile(r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}(?:\.[0-9]{1,3})?")
#: An agent name: lowercase kebab-case.
HOST_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+")
_HOST_NAME_MAX = 64


@dataclass(frozen=True)
class HostEvent:
    """One of a host's stored events, as the answer needs it."""

    type: str
    version: str | None
    received_at: datetime


class BadQuestionError(ValueError):
    """The question is not one the bus answers; the reason is a short code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _checked_name(name: object) -> str:
    """One host name as asked, or BadQuestionError."""
    if isinstance(name, str) and len(name) <= _HOST_NAME_MAX and HOST_NAME.fullmatch(name):
        return name
    raise BadQuestionError("bad-host")


def checked_question(version: str, hosts: Iterable[str]) -> tuple[str, list[str]]:
    """The version and the distinct host names, in the order asked, or BadQuestionError."""
    if not isinstance(version, str) or VERSION.fullmatch(version) is None:
        raise BadQuestionError("bad-version")
    names = list(dict.fromkeys(_checked_name(name) for name in hosts))
    if not names:
        raise BadQuestionError("no-hosts")
    if len(names) > MAX_HOSTS:
        raise BadQuestionError("too-many-hosts")
    return version, names


def outcome(events: Iterable[HostEvent], version: str) -> str:
    """One host's outcome for a version, from its events in the order the bus received them."""
    result = "none"
    applied_at: datetime | None = None
    for event in events:
        if event.type == "update-applied":
            if event.version == version:
                result, applied_at = "applied", event.received_at
            else:
                applied_at = None
        elif event.type in ("update-failed", "update-rolled-back"):
            if event.version == version:
                result, applied_at = event.type, None
        elif event.type == "self-check-failed":
            if applied_at is not None and event.received_at - applied_at <= SELF_CHECK_WINDOW:
                result = "self-check-failed"
    return result


def answer(version: str, names: list[str], events_by_host: Mapping[str, list[HostEvent]]) -> dict[str, object]:
    """The whole answer: a code for every name asked, ``none`` for any the bus holds nothing for."""
    return {"version": version, "hosts": {name: outcome(events_by_host.get(name, []), version) for name in names}}


def ask(store: object, caller_agent_id: str, version: str, hosts: Iterable[str]) -> dict[str, object]:
    """Checks the question, reads the named hosts' events and answers. NotAHostError for a non-host."""
    version, names = checked_question(version, hosts)
    rows = store.host_update_events(caller_agent_id, names, TYPES)  # type: ignore[attr-defined]
    events = {
        name: [HostEvent(type_, fields.get("version"), at) for type_, fields, at in rows.get(name, [])]
        for name in names
    }
    return answer(version, names, events)
