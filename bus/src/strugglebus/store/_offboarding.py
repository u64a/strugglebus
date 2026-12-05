from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any, Callable

from strugglebus.bus_events import CAPS, Event
from strugglebus.errors import StorageError
from strugglebus.offboarding import (
    OffboardingRecord,
    OffboardingRecordClosedError,
    OffboardingRecordNotFoundError,
    TrailEntry,
)
from strugglebus.store._bus_events import _insert, _keep_newest
from strugglebus.store._common import _format_utc, _parse_utc


def _dumped(fields: dict[str, Any]) -> str:
    return json.dumps(fields, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def _time(value: str | None) -> datetime:
    parsed = _parse_utc(value)
    if parsed is None:
        raise StorageError("database contains an offboarding entry without its time")
    return parsed


def _record(row: sqlite3.Row) -> OffboardingRecord:
    return OffboardingRecord(
        record=row["record_id"], host_name=row["host_name"], mode=row["mode"],
        started_at=_time(row["started_at"]),
        finished_at=None if row["finished_at"] is None else _time(row["finished_at"]),
        truncated=bool(row["truncated"]),
    )


def _append(
    connection: sqlite3.Connection, record: str, event: Event, fields: dict[str, Any],
    actor: str, timestamp: str,
) -> int:
    """Adds one entry to the trail and its copy to the security events, in one transaction."""
    cursor = connection.execute(
        """
        INSERT INTO offboarding_trail (record_id, event_id, type, fields, actor_id, recorded_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (record, event.event_id, event.type, _dumped(fields), actor, timestamp),
    )
    _insert(connection, event, timestamp)
    _keep_newest(connection, event.source, None, CAPS[event.source])
    return int(cursor.lastrowid or 0)


class OffboardingMixin:
    def device_human_name(self, device_id: str) -> str | None:
        """The name of the human a mobile device belongs to."""
        with self._transaction() as connection:
            row = connection.execute(
                """
                SELECT humans.name FROM mobile_devices
                JOIN humans ON humans.id = mobile_devices.human_id
                WHERE mobile_devices.id = ?
                """,
                (device_id,),
            ).fetchone()
        return None if row is None else row["name"]

    def start_offboarding(
        self, record: str, host_name: str, mode: str, fields: dict[str, Any], event: Event, *,
        actor: str, at: datetime,
    ) -> None:
        """Starts a removal's record with its ``offboarding-started`` entry."""
        timestamp = _format_utc(at)
        with self._transaction() as connection:
            connection.execute(
                """
                INSERT INTO offboarding_records (record_id, host_name, mode, started_at)
                VALUES (?, ?, ?, ?)
                """,
                (record, host_name, mode, timestamp),
            )
            _append(connection, record, event, fields, actor, timestamp)

    def add_offboarding_entry(
        self, record: str, type_name: str, fields: dict[str, Any], *,
        make_event: Callable[[str], Event], actor: str, at: datetime, max_unsaved: int,
    ) -> int:
        """
        Adds a step, or the end, to an open record and returns its place in the trail. A
        finished record takes nothing more. Past ``max_unsaved`` discarded-folder summaries, the
        record is marked ``truncated`` and the summary refused.
        """
        timestamp = _format_utc(at)
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT host_name, finished_at, unsaved_count FROM offboarding_records WHERE record_id = ?",
                (record,),
            ).fetchone()
            if row is None:
                raise OffboardingRecordNotFoundError("no such offboarding record")
            if row["finished_at"] is not None:
                raise OffboardingRecordClosedError("the record is finished")
            if fields.get("step") == "unsaved-work":
                if row["unsaved_count"] >= max_unsaved:
                    connection.execute(
                        "UPDATE offboarding_records SET truncated = 1 WHERE record_id = ?", (record,),
                    )
                    return 0
                connection.execute(
                    "UPDATE offboarding_records SET unsaved_count = unsaved_count + 1 WHERE record_id = ?",
                    (record,),
                )
            if type_name == "offboarding-finished":
                connection.execute(
                    "UPDATE offboarding_records SET finished_at = ? WHERE record_id = ?",
                    (timestamp, record),
                )
            return _append(connection, record, make_event(row["host_name"]), fields, actor, timestamp)

    def offboarding_trail(self, record: str) -> tuple[OffboardingRecord, list[TrailEntry]] | None:
        """A record and its whole trail, in the order it was recorded."""
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM offboarding_records WHERE record_id = ?", (record,),
            ).fetchone()
            if row is None:
                return None
            entries = connection.execute(
                "SELECT * FROM offboarding_trail WHERE record_id = ? ORDER BY seq", (record,),
            ).fetchall()
        return _record(row), [
            TrailEntry(
                seq=entry["seq"], type=entry["type"], recorded_at=_time(entry["recorded_at"]),
                actor=entry["actor_id"], fields=json.loads(entry["fields"]),
            )
            for entry in entries
        ]

    def offboarding_records(self, host_name: str, limit: int) -> list[OffboardingRecord]:
        """A host's removal records, newest first."""
        with self._transaction() as connection:
            rows = connection.execute(
                """
                SELECT * FROM offboarding_records WHERE host_name = ?
                ORDER BY started_at DESC, rowid DESC LIMIT ?
                """,
                (host_name, limit),
            ).fetchall()
        return [_record(row) for row in rows]
