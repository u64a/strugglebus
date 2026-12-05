"""The bus's humans (schema 26).

A password verifier can be cracked offline, so it is a secret and never leaves the server.
Every read here names its columns. Only ``human_password_verifier`` reads ``verifier``, and
what it returns is for checking a password in this process, never for an answer, an export
or a log line.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple

from strugglebus.bus_events import CAPS, HUMAN_VIAS, bus_event
from strugglebus.errors import DomainValidationError, StorageError
from strugglebus.store._bus_events import _insert, _keep_newest
from strugglebus.store._common import _format_utc

#: Human 1: today's single operator, named ``operator``, made by migration 26.
HUMAN_ONE_ID = "00000000-0000-4000-8000-000000000026"
MAX_DISPLAY_NAME = 128

# The one read of ``verifier``, by id or by name. The column is chosen from these two
# fixed texts, never built from input.
_VERIFIER_READS = {
    "id": "SELECT id, name, version, verifier FROM humans WHERE id = ? AND status = 'active'",
    "name": "SELECT id, name, version, verifier FROM humans WHERE name = ? AND status = 'active'",
}


class StoredVerifier(NamedTuple):
    """An active human's verifier, for checking a password in this process only."""

    version: int
    verifier: str | None
    id: str
    name: str


def display_name_text(value: object) -> str:
    """A display name as stored: 1 to 128 characters of plain text, no control characters."""
    if not isinstance(value, str):
        raise DomainValidationError("a display name is text")
    text = value.strip()
    if not 1 <= len(text) <= MAX_DISPLAY_NAME or any(
        unicodedata.category(char).startswith("C") for char in text
    ):
        raise DomainValidationError(
            "a display name is 1 to 128 characters of plain text, with no control characters"
        )
    return text


def human_author_agent_id(connection: sqlite3.Connection, human_id: str) -> str:
    """The author row an active human posts through. The server picks it, never a client."""
    row = connection.execute(
        "SELECT author_agent_id FROM humans WHERE id = ? AND status = 'active'", (human_id,),
    ).fetchone()
    if row is None:
        raise DomainValidationError("that person can no longer post")
    return row[0]

_HUMAN_COLUMNS = """
    SELECT id, name, display_name, status, created_at, created_by,
           removed_at, removed_by, version
    FROM humans
"""


@dataclass(frozen=True, slots=True)
class Human:
    """A human as anything outside the password check may see it: never the verifier."""

    id: str
    name: str
    display_name: str
    status: str
    created_at: str
    created_by: str
    removed_at: str | None
    removed_by: str | None
    version: int

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "display_name": self.display_name,
            "status": self.status,
            "created_at": self.created_at,
            "created_by": self.created_by,
            "removed_at": self.removed_at,
            "removed_by": self.removed_by,
        }


def _human_from_row(row: sqlite3.Row) -> Human:
    return Human(
        id=row["id"], name=row["name"], display_name=row["display_name"],
        status=row["status"], created_at=row["created_at"], created_by=row["created_by"],
        removed_at=row["removed_at"], removed_by=row["removed_by"], version=int(row["version"]),
    )


def write_human_password(
    connection: sqlite3.Connection,
    human_id: str,
    verifier: str,
    *,
    by: str,
    via: str,
    at: datetime,
    only_if_unset: bool,
) -> bool:
    """
    Sets a human's verifier inside an open transaction and records ``human-password-set``.
    With ``only_if_unset`` it changes nothing when one is already set, and returns False.
    """
    if via not in HUMAN_VIAS:
        raise ValueError("unknown via")
    cursor = connection.execute(
        """
        UPDATE humans SET verifier = ?, version = version + 1
        WHERE id = ? AND status = 'active' AND (? = 0 OR verifier IS NULL)
        """,
        (verifier, human_id, int(only_if_unset)),
    )
    if cursor.rowcount != 1:
        return False
    name = connection.execute(
        "SELECT name FROM humans WHERE id = ?", (human_id,),
    ).fetchone()[0]
    _insert(
        connection, bus_event("security", "human-password-set", name, by=by, via=via),
        _format_utc(at),
    )
    _keep_newest(connection, "security", None, CAPS["security"])
    return True


class HumansMixin:
    def list_humans(self) -> list[Human]:
        """Every human, active and removed, oldest first. Never a verifier."""
        with self._read_transaction() as connection:
            rows = connection.execute(_HUMAN_COLUMNS + " ORDER BY created_at, id").fetchall()
        return [_human_from_row(row) for row in rows]

    def human(self, human_id: str) -> Human | None:
        """One human, active or removed. Never a verifier."""
        with self._read_transaction() as connection:
            row = connection.execute(_HUMAN_COLUMNS + " WHERE id = ?", (human_id,)).fetchone()
        return None if row is None else _human_from_row(row)

    # The reads below are how the operator's session is checked, so they run outside
    # the operator-guarded transaction, which would otherwise call back into that check.

    def human_password_verifier(
        self, human_id: str | None = None, *, name: str | None = None,
    ) -> StoredVerifier | None:
        """
        An active human's verifier, by id (human 1 when neither is given) or by name, for
        checking a password in this process. The one read of ``verifier``. A removed human
        is not found, the same as a name nobody has.
        """
        key, value = ("name", name) if name is not None else ("id", human_id or HUMAN_ONE_ID)
        with self._connection() as connection:
            row = connection.execute(_VERIFIER_READS[key], (value,)).fetchone()
        if row is None:
            return None
        return StoredVerifier(int(row[2]), row[3], row[0], row[1])

    def human_states(self) -> dict[str, tuple[int, bool]]:
        """Each active human's record version and whether it has a password, by id."""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, version, verifier IS NOT NULL FROM humans WHERE status = 'active'",
            ).fetchall()
        return {row[0]: (int(row[1]), bool(row[2])) for row in rows}

    def human_version(self, human_id: str = HUMAN_ONE_ID) -> int:
        """The human's record version: it rises whenever the record, its password included, changes."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT version FROM humans WHERE id = ?", (human_id,),
            ).fetchone()
        if row is None:
            raise StorageError("human is missing")
        return int(row[0])

    def human_has_password(self, human_id: str = HUMAN_ONE_ID) -> bool:
        """Whether the human has a password set, without reading it."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT verifier IS NOT NULL FROM humans WHERE id = ?", (human_id,),
            ).fetchone()
        if row is None:
            raise StorageError("human is missing")
        return bool(row[0])

    def set_human_password(
        self,
        verifier: str,
        *,
        by: str,
        via: str,
        at: datetime,
        only_if_unset: bool,
        human_id: str = HUMAN_ONE_ID,
    ) -> bool:
        """Sets a human's password verifier and records the event in one transaction."""
        with self._transaction() as connection:
            return write_human_password(
                connection, human_id, verifier, by=by, via=via, at=at,
                only_if_unset=only_if_unset,
            )

    def set_human_display_name(
        self, human_id: str, display_name: str, *, by: str, via: str, at: datetime,
    ) -> Human:
        """
        Changes an active human's display name and records ``human-updated``. The record's
        version is left alone: a new display name ends nobody's session.
        """
        if via not in HUMAN_VIAS:
            raise ValueError("unknown via")
        text = display_name_text(display_name)
        with self._transaction() as connection:
            if connection.execute(
                "UPDATE humans SET display_name = ? WHERE id = ? AND status = 'active'",
                (text, human_id),
            ).rowcount != 1:
                raise DomainValidationError("that person can no longer change their name")
            row = connection.execute(_HUMAN_COLUMNS + " WHERE id = ?", (human_id,)).fetchone()
            _insert(
                connection, bus_event("security", "human-updated", row["name"], by=by, via=via),
                _format_utc(at),
            )
            _keep_newest(connection, "security", None, CAPS["security"])
        return _human_from_row(row)
