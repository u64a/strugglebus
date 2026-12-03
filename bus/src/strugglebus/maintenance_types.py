"""Strict contracts for the root-owned self-update maintenance supervisor."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from functools import cache
import os
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from strugglebus.update_types import (
    JsonObject,
    JsonValue,
    MAX_TIMESTAMP,
    require_bool,
    require_error,
    require_hex,
    require_int,
    require_object,
    require_safe_text,
    require_version,
)

MAINTENANCE_PROTOCOL_VERSION = 1
MAINTENANCE_REQUEST_BYTES = 4096
MAINTENANCE_RESPONSE_BYTES = 16384
MAINTENANCE_ERROR_CODES = frozenset(
    {
        "invalid_request",
        "unavailable",
        "forbidden",
        "busy",
        "conflict",
        "paused",
        "outside_window",
        "no_candidate",
        "updater_unavailable",
        "preparation_failed",
        "installation_failed",
        "state_corrupt",
        "unknown_outcome",
        "internal_error",
        # Only ever the answer to a change of time zone; no older request can meet it.
        "rollback_unreadable",
    }
)
MAINTENANCE_PHASES = frozenset({"accepted", "running", "succeeded", "failed"})
MAINTENANCE_MODES = frozenset({"automatic", "manual"})
MAINTENANCE_ACTIONS = frozenset({"status", "configure", "install", "capabilities", "refused"})
REQUEST_KEYS = frozenset({"version", "action", "operation_id", "actor_id", "enabled", "hour", "minute"})
CAPABILITIES_KEYS = frozenset({"version", "ok", "error", "reads_timezone", "accepts_timezone"})
DEFAULT_TIMEZONE = "Australia/Brisbane"
# Zone keys and data come only from the machine's own root-owned zone database, never
# from a tzdata package in the bus's Python environment.
SYSTEM_TZPATH = "/usr/share/zoneinfo"
# Why the page turned a change of zone away before it reached the supervisor.
PAGE_REFUSALS = frozenset({"password", "csrf"})
# No automatic attempt starts within this long of the last attempt's start, in any zone.
ONCE_ONLY_SECONDS = 20 * 3600
_LOG_TOKEN = re.compile(r"[A-Za-z0-9:._@%\[\]-]{1,256}")
# The default needs nothing from the machine. Queensland has had no daylight saving
# since 1992, so the real zone and this fixed UTC+10 give the same instant for every
# date the bus will meet. It stands in only when the machine has no zone data.
_DEFAULT_FIXED = timezone(timedelta(hours=10), "AEST")
DEFAULT_WINDOW_MINUTES = 30
DEFAULT_NOTICE_SECONDS = 300


class MaintenanceError(Exception):
    """Sanitized supervisor failure; ``refused`` names a refused change of zone for its audit line."""

    def __init__(self, code: str, *, refused: str | None = None):
        self.code = code if code in MAINTENANCE_ERROR_CODES else "internal_error"
        self.refused = refused
        super().__init__(self.code)


def _maintenance_error(value: JsonValue) -> str | None:
    if value is None:
        return None
    text = require_safe_text(value)
    if text not in MAINTENANCE_ERROR_CODES:
        raise MaintenanceError("invalid_request")
    return text


@cache
def _zone_names() -> frozenset[str]:
    # Only keys the system database has a file for, so ZoneInfo never falls back to a
    # tzdata package; the supervisor also puts the system database alone on its TZPATH.
    return frozenset(
        key for key in available_timezones()
        if os.path.isfile(os.path.join(SYSTEM_TZPATH, key))
    )


def zone_names() -> list[str]:
    """Every zone key this machine accepts, sorted; the default is always one."""
    return sorted(_zone_names() | {DEFAULT_TIMEZONE})


def _zone_shaped(value: JsonValue) -> bool:
    """A short key with nothing in it that could be read as a path."""
    return (
        isinstance(value, str)
        and 0 < len(value) <= 64
        and not value.startswith("/")
        and not any(part in value for part in ("..", "\\", "\0"))
    )


def has_zone_data() -> bool:
    """Whether this machine has a zone database; without one only the default resolves."""
    return bool(_zone_names())


def require_timezone(value: JsonValue) -> str:
    """A zone is a key the zone database names, never a path; the default always is."""
    if value == DEFAULT_TIMEZONE:
        return DEFAULT_TIMEZONE
    if not _zone_shaped(value) or value not in _zone_names():
        raise MaintenanceError("invalid_request")
    return value


def _requested_zone(value: JsonValue) -> str:
    """A zone sent to the supervisor; a bad one is refused and audited as such."""
    try:
        return require_timezone(value)
    except MaintenanceError:
        raise MaintenanceError("invalid_request", refused="bad-key") from None


def _zone(name: str) -> tzinfo:
    # Only the validated key; never TZ, the environment or the machine's own zone.
    key = require_timezone(name)
    if key not in _zone_names():
        # Only the default gets here, and it needs no zone data.
        return _DEFAULT_FIXED
    try:
        return ZoneInfo(key)
    except ZoneInfoNotFoundError:
        if key != DEFAULT_TIMEZONE:
            raise MaintenanceError("invalid_request") from None
        return _DEFAULT_FIXED


def _first_after_gap(earlier: datetime, later: datetime, zone: tzinfo) -> datetime:
    """The first second on the far side of a clock change between two instants."""
    low, high = int(earlier.timestamp()), int(later.timestamp())
    offset = later.astimezone(zone).utcoffset()
    while high - low > 1:
        middle = (low + high) // 2
        if datetime.fromtimestamp(middle, zone).utcoffset() == offset:
            high = middle
        else:
            low = middle
    return datetime.fromtimestamp(high, UTC)


def _start(day: date, hour: int, minute: int, zone: tzinfo) -> datetime:
    """When a wall-clock time on a day first happens, as an instant in UTC.

    A time the clocks repeat starts at its first occurrence. A time the clocks
    skip starts at the first moment after the skipped stretch.
    """
    wall = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
    instant = wall.astimezone(UTC)
    if instant.astimezone(zone).replace(tzinfo=None) == wall.replace(tzinfo=None):
        return instant
    return _first_after_gap(wall.replace(fold=1).astimezone(UTC), instant, zone)


@dataclass(frozen=True, slots=True)
class MaintenancePolicy:
    enabled: bool = True
    hour: int = 1
    minute: int = 0
    timezone: str = DEFAULT_TIMEZONE
    window_minutes: int = DEFAULT_WINDOW_MINUTES
    notice_seconds: int = DEFAULT_NOTICE_SECONDS

    def __post_init__(self) -> None:
        require_bool(self.enabled)
        require_int(self.hour, 23)
        require_int(self.minute, 59)
        require_timezone(self.timezone)
        if self.window_minutes != DEFAULT_WINDOW_MINUTES:
            raise MaintenanceError("invalid_request")
        if self.notice_seconds != DEFAULT_NOTICE_SECONDS:
            raise MaintenanceError("invalid_request")

    def _start_on(self, day: date) -> datetime:
        return _start(day, self.hour, self.minute, _zone(self.timezone))

    def window(self, now: datetime) -> tuple[datetime, datetime, str]:
        """Today's window in the policy's zone, as instants; its name is the local date."""
        day = now.astimezone(_zone(self.timezone)).date()
        start = self._start_on(day)
        # The length is elapsed time, so a clock change inside it neither stretches nor cuts it.
        end = start + timedelta(minutes=self.window_minutes)
        return start, end, day.isoformat()

    def due(
        self, now: datetime, last_window: str | None, last_attempt_at: int | None = None,
    ) -> bool:
        """Whether an automatic attempt may start now.

        Once a day is counted in UTC as well as by window: never within twenty hours of
        the last attempt's start, whatever zone either window was in.
        """
        if not self.enabled:
            return False
        start, end, identity = self.window(now)
        if not start <= now < end or last_window == identity:
            return False
        return last_attempt_at is None or now.timestamp() >= last_attempt_at + ONCE_ONLY_SECONDS

    def used_by_change(
        self, now: datetime, last_attempt_at: int | None = None,
        previous: str = DEFAULT_TIMEZONE,
    ) -> str | None:
        """The window a change to this policy at ``now`` uses up, if any.

        Today's window when now is inside it, and the next window when it falls on the
        same day as the last automatic attempt, in the old zone or the new one. A window
        the twenty-hour rule already closes needs no mark, so one mark is always enough.
        """
        attempt = None if last_attempt_at is None else datetime.fromtimestamp(last_attempt_at, UTC)
        day = now.astimezone(_zone(self.timezone)).date()
        used = None
        for offset in range(3):
            current = day + timedelta(days=offset)
            start = self._start_on(current)
            end = start + timedelta(minutes=self.window_minutes)
            if end <= now:
                continue
            if start > now and not self._shares_day(start, attempt, previous):
                break
            if attempt is None or end > attempt + timedelta(seconds=ONCE_ONLY_SECONDS):
                used = current.isoformat()
        return used

    def _shares_day(self, start: datetime, attempt: datetime | None, previous: str) -> bool:
        if attempt is None:
            return False
        return any(
            start.astimezone(_zone(key)).date() == attempt.astimezone(_zone(key)).date()
            for key in {self.timezone, previous}
        )

    def next_attempt(
        self, now: datetime, last_window: str | None, last_attempt_at: int | None,
    ) -> int:
        """When the first window an automatic attempt could start in opens; it may have opened."""
        day = now.astimezone(_zone(self.timezone)).date()
        floor = now
        if last_attempt_at is not None:
            floor = max(now, datetime.fromtimestamp(last_attempt_at + ONCE_ONLY_SECONDS, UTC))
        for offset in range(3):
            current = day + timedelta(days=offset)
            start = self._start_on(current)
            end = start + timedelta(minutes=self.window_minutes)
            if current.isoformat() != last_window and max(start, floor) < end:
                return int(start.timestamp())
        return int(self._start_on(day + timedelta(days=3)).timestamp())

    def next_window(self, now: datetime) -> int:
        start, end, identity = self.window(now)
        if now >= end:
            start = self._start_on(date.fromisoformat(identity) + timedelta(days=1))
        return int(start.timestamp())


@dataclass(frozen=True, slots=True)
class MaintenanceAttempt:
    operation_id: str
    mode: str
    actor_id: str
    phase: str
    started_at: int
    finished_at: int | None = None
    candidate_version: str | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        require_hex(self.operation_id, 32)
        if self.mode not in MAINTENANCE_MODES or self.phase not in MAINTENANCE_PHASES:
            raise MaintenanceError("invalid_request")
        require_safe_text(self.actor_id, 256)
        require_int(self.started_at, MAX_TIMESTAMP)
        if self.finished_at is not None:
            require_int(self.finished_at, MAX_TIMESTAMP)
            if self.finished_at < self.started_at:
                raise MaintenanceError("invalid_request")
        if self.candidate_version is not None:
            require_version(self.candidate_version)
        _maintenance_error(self.error)
        self._require_coherent_outcome()

    def _require_coherent_outcome(self) -> None:
        """Only a finished attempt has an end time, and only a failed one an error."""
        if (self.phase in {"accepted", "running"}) != (self.finished_at is None):
            raise MaintenanceError("invalid_request")
        if self.phase == "succeeded" and self.error is not None:
            raise MaintenanceError("invalid_request")
        if self.phase == "failed" and self.error is None:
            raise MaintenanceError("invalid_request")


@dataclass(frozen=True, slots=True)
class MaintenanceStatus:
    policy: MaintenancePolicy
    current_version: str
    last_window: str | None
    next_window: int
    attempt: MaintenanceAttempt | None

    def __post_init__(self) -> None:
        require_version(self.current_version)
        if self.last_window is not None:
            require_safe_text(self.last_window, 10)
        require_int(self.next_window, MAX_TIMESTAMP)


@dataclass(frozen=True, slots=True)
class MaintenanceRequest:
    action: str
    operation_id: str | None = None
    actor_id: str | None = None
    enabled: bool | None = None
    hour: int | None = None
    minute: int | None = None
    # Optional on configure: the zone to keep, or to change to.
    timezone: str | None = None
    # Where the operator's change came from, for the audit line; only with a zone.
    source: str | None = None
    # Only on "refused": why the page turned a change of zone away (PAGE_REFUSALS).
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.action not in MAINTENANCE_ACTIONS:
            raise MaintenanceError("invalid_request")
        if self.action in {"status", "capabilities"}:
            _require_absent(
                self.operation_id, self.actor_id, self.enabled, self.hour, self.minute,
                self.timezone, self.source, self.reason,
            )
            return
        require_hex(self.operation_id, 32)
        require_safe_text(self.actor_id, 256)
        if self.action in {"install", "refused"}:
            _require_absent(self.enabled, self.hour, self.minute, self.timezone, self.source)
            if (self.action == "refused") != (self.reason in PAGE_REFUSALS):
                raise MaintenanceError("invalid_request")
            return
        _require_absent(self.reason)
        require_bool(self.enabled)
        require_int(self.hour, 23)
        require_int(self.minute, 59)
        if self.timezone is not None:
            _requested_zone(self.timezone)
        if self.source is not None and (self.timezone is None or not log_token(self.source)):
            raise MaintenanceError("invalid_request")


def log_token(value: object) -> bool:
    """Whether a value can go into a fixed-format audit line as it is."""
    return isinstance(value, str) and _LOG_TOKEN.fullmatch(value) is not None


def _require_absent(*values: object) -> None:
    if any(value is not None for value in values):
        raise MaintenanceError("invalid_request")


def policy_to_json(value: MaintenancePolicy) -> JsonObject:
    return {
        "enabled": value.enabled,
        "hour": value.hour,
        "minute": value.minute,
        "timezone": value.timezone,
        "window_minutes": value.window_minutes,
        "notice_seconds": value.notice_seconds,
    }


def policy_from_json(value: JsonValue) -> MaintenancePolicy:
    obj = require_object(
        value,
        {"enabled", "hour", "minute", "timezone", "window_minutes", "notice_seconds"},
    )
    return MaintenancePolicy(
        require_bool(obj["enabled"]),
        require_int(obj["hour"], 23),
        require_int(obj["minute"], 59),
        require_timezone(obj["timezone"]),
        require_int(obj["window_minutes"], DEFAULT_WINDOW_MINUTES, DEFAULT_WINDOW_MINUTES),
        require_int(obj["notice_seconds"], DEFAULT_NOTICE_SECONDS, DEFAULT_NOTICE_SECONDS),
    )


def attempt_to_json(value: MaintenanceAttempt) -> JsonObject:
    return {
        "operation_id": value.operation_id,
        "mode": value.mode,
        "actor_id": value.actor_id,
        "phase": value.phase,
        "started_at": value.started_at,
        "finished_at": value.finished_at,
        "candidate_version": value.candidate_version,
        "error": value.error,
    }


def attempt_from_json(value: JsonValue) -> MaintenanceAttempt:
    obj = require_object(
        value,
        {
            "operation_id", "mode", "actor_id", "phase", "started_at",
            "finished_at", "candidate_version", "error",
        },
    )
    return MaintenanceAttempt(
        require_hex(obj["operation_id"], 32),
        require_safe_text(obj["mode"]),
        require_safe_text(obj["actor_id"], 256),
        require_safe_text(obj["phase"]),
        require_int(obj["started_at"], MAX_TIMESTAMP),
        None if obj["finished_at"] is None else require_int(obj["finished_at"], MAX_TIMESTAMP),
        None if obj["candidate_version"] is None else require_version(obj["candidate_version"]),
        _maintenance_error(obj["error"]),
    )


def status_to_json(value: MaintenanceStatus) -> JsonObject:
    return {
        "policy": policy_to_json(value.policy),
        "current_version": value.current_version,
        "last_window": value.last_window,
        "next_window": value.next_window,
        "attempt": None if value.attempt is None else attempt_to_json(value.attempt),
    }


def status_from_json(value: JsonValue) -> MaintenanceStatus:
    obj = require_object(
        value, {"policy", "current_version", "last_window", "next_window", "attempt"},
    )
    return MaintenanceStatus(
        policy_from_json(obj["policy"]),
        require_version(obj["current_version"]),
        None if obj["last_window"] is None else require_safe_text(obj["last_window"], 10),
        require_int(obj["next_window"], MAX_TIMESTAMP),
        None if obj["attempt"] is None else attempt_from_json(obj["attempt"]),
    )


def request_to_json(value: MaintenanceRequest) -> JsonObject:
    request: JsonObject = {
        "version": MAINTENANCE_PROTOCOL_VERSION,
        "action": value.action,
        "operation_id": value.operation_id,
        "actor_id": value.actor_id,
        "enabled": value.enabled,
        "hour": value.hour,
        "minute": value.minute,
    }
    # Each key is sent only when it has a value, so a request without them keeps the old shape.
    for key in _OPTIONAL_REQUEST_KEYS:
        if getattr(value, key) is not None:
            request[key] = getattr(value, key)
    return request


_OPTIONAL_REQUEST_KEYS = ("timezone", "source", "reason")


def _optional_fields(obj: dict[str, JsonValue]) -> tuple[str | None, str | None, str | None]:
    """The keys a request carries only when they have a value."""
    timezone, source, reason = (obj.get(key) for key in _OPTIONAL_REQUEST_KEYS)
    return (
        None if "timezone" not in obj else _requested_zone(timezone),
        None if "source" not in obj else require_safe_text(source, 256),
        None if "reason" not in obj else require_safe_text(reason),
    )


def request_from_json(value: JsonValue) -> MaintenanceRequest:
    present = {key for key in _OPTIONAL_REQUEST_KEYS if isinstance(value, dict) and key in value}
    obj = require_object(value, set(REQUEST_KEYS | present))
    require_int(obj["version"], MAINTENANCE_PROTOCOL_VERSION, MAINTENANCE_PROTOCOL_VERSION)
    return MaintenanceRequest(
        require_safe_text(obj["action"]),
        None if obj["operation_id"] is None else require_hex(obj["operation_id"], 32),
        None if obj["actor_id"] is None else require_safe_text(obj["actor_id"], 256),
        None if obj["enabled"] is None else require_bool(obj["enabled"]),
        None if obj["hour"] is None else require_int(obj["hour"], 23),
        None if obj["minute"] is None else require_int(obj["minute"], 59),
        *_optional_fields(obj),
    )


_FRAME: JsonObject = {"version": MAINTENANCE_PROTOCOL_VERSION, "ok": True, "error": None}


@dataclass(frozen=True, slots=True)
class MaintenanceCapabilities:
    """What the supervisor says it can do with a site time zone. No to both by default."""

    reads_timezone: bool = False
    accepts_timezone: bool = False


def capabilities_to_json(accepts: bool = False) -> JsonObject:
    """The supervisor's answer to the capability probe; no other response changes shape.

    ``accepts`` is whether both releases a rollback could return to read a zone. A
    machine with no system zone data could resolve only the default, so it says it
    reads none and accepts none.
    """
    reads = has_zone_data()
    return _FRAME | {"reads_timezone": reads, "accepts_timezone": reads and accepts}


def capabilities_from_json(value: JsonValue) -> MaintenanceCapabilities:
    """The answer only when it is exactly that shape. A refusal, or anything else, is no to both."""
    if not isinstance(value, dict) or set(value) != CAPABILITIES_KEYS:
        return MaintenanceCapabilities()
    framed = all(
        type(value[key]) is type(expected) and value[key] == expected
        for key, expected in _FRAME.items()
    )
    reads, accepts = value["reads_timezone"], value["accepts_timezone"]
    if not framed or type(reads) is not bool or type(accepts) is not bool:
        return MaintenanceCapabilities()
    # A supervisor that cannot read a zone cannot take one either.
    return MaintenanceCapabilities(reads, reads and accepts)


def response_to_json(
    status: MaintenanceStatus | None, error: str | None = None,
) -> JsonObject:
    return {
        "version": MAINTENANCE_PROTOCOL_VERSION,
        "ok": error is None,
        "error": error,
        "status": None if status is None else status_to_json(status),
    }


def response_from_json(value: JsonValue) -> MaintenanceStatus:
    obj = require_object(value, {"version", "ok", "error", "status"})
    require_int(obj["version"], MAINTENANCE_PROTOCOL_VERSION, MAINTENANCE_PROTOCOL_VERSION)
    ok = require_bool(obj["ok"])
    error = _maintenance_error(obj["error"])
    if not ok:
        if error is None or obj["status"] is not None:
            raise MaintenanceError("invalid_request")
        raise MaintenanceError(error)
    if error is not None or obj["status"] is None:
        raise MaintenanceError("invalid_request")
    return status_from_json(obj["status"])
