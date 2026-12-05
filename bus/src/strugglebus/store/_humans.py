"""The bus's humans (schema 26).

A password verifier can be cracked offline, so it is a secret and never leaves the server.
Every read here names its columns. Only ``human_password_verifier`` reads ``verifier``, and
what it returns is for checking a password in this process, never for an answer, an export
or a log line.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from strugglebus.bus_events import CAPS, HUMAN_VIAS, bus_event
from strugglebus.errors import StorageError
from strugglebus.store._bus_events import _insert, _keep_newest
from strugglebus.store._common import _format_utc

#: Human 1: today's single operator, named ``operator``, made by migration 26.
HUMAN_ONE_ID = "00000000-0000-4000-8000-000000000026"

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

    # The three reads below are how the operator's session is checked, so they run outside
    # the operator-guarded transaction, which would otherwise call back into that check.

    def human_password_verifier(self, human_id: str = HUMAN_ONE_ID) -> tuple[int, str | None]:
        """
        The human's record version and verifier text, for checking a password in this process.
        The one read of ``verifier``.
        """
        with self._connection() as connection:
            row = connection.execute(
                "SELECT version, verifier FROM humans WHERE id = ?", (human_id,),
            ).fetchone()
        if row is None:
            raise StorageError("human is missing")
        return int(row[0]), row[1]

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
