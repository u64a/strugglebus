"""The bus's humans (schema 26).

A password verifier can be cracked offline, so it is a secret and never leaves the server.
Every read here names its columns. Only ``human_password_verifier`` reads ``verifier``, and
what it returns is for checking a password in this process, never for an answer, an export
or a log line.
"""

from __future__ import annotations

import hmac
import re
import sqlite3
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NamedTuple

from strugglebus.bus_events import CAPS, HUMAN_VIAS, bus_event
from strugglebus.errors import (
    CredentialLimitError,
    DomainValidationError,
    DuplicateAgentNameError,
    StorageError,
)
from strugglebus.store._bus_events import _insert, _keep_newest
from strugglebus.store._common import _DUMMY_KEY_HASH, _format_utc, _require_agent_access

#: Human 1: today's single operator, named ``operator``, made by migration 26.
HUMAN_ONE_ID = "00000000-0000-4000-8000-000000000026"
MAX_DISPLAY_NAME = 128
#: An invite lives an hour unless its creator asks for less, or for up to a day.
INVITE_DEFAULT_SECONDS = 3_600
INVITE_MAX_SECONDS = 86_400
#: Each pending invite is an unredeemed admin account waiting to happen.
MAX_PENDING_INVITES = 3
#: A second removal by the same human inside this window needs confirming, and a
#: confirmation lasts as long.
REMOVAL_CONFIRM_WINDOW = timedelta(minutes=10)
MAX_REMOVAL_REASON = 256
# A human's name follows the agent naming rules, without needing a hyphen.
_HUMAN_NAME = re.compile(r"[0-9a-z]+(?:-[0-9a-z]+)*")
_MAX_HUMAN_NAME = 64
RESERVED_HUMAN_NAMES = frozenset({"root", "system"})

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


def _record(
    connection: sqlite3.Connection, type_name: str, subject: str, *, by: str, via: str, at: str,
) -> None:
    _insert(connection, bus_event("security", type_name, subject, by=by, via=via), at)
    _keep_newest(connection, "security", None, CAPS["security"])


def human_name_text(value: object) -> str:
    """A new human's name, under the agent naming rules (a hyphen not needed)."""
    if (
        not isinstance(value, str) or not 1 <= len(value) <= _MAX_HUMAN_NAME
        or _HUMAN_NAME.fullmatch(value) is None
    ):
        raise DomainValidationError(
            "a name is 1 to 64 lower-case letters and digits, in words joined by single hyphens"
        )
    return value


def removal_reason_text(value: object) -> str:
    """Why a person is removed: 1 to 256 characters of plain text, no control characters."""
    if not isinstance(value, str):
        raise DomainValidationError("a reason is text")
    text = value.strip()
    if not 1 <= len(text) <= MAX_REMOVAL_REASON or any(
        unicodedata.category(char).startswith("C") for char in text
    ):
        raise DomainValidationError(
            "a reason is 1 to 256 characters of plain text, with no control characters"
        )
    return text


def _name_is_taken(connection: sqlite3.Connection, name: str) -> bool:
    """Whether the name is reserved, or an agent or a human, active or removed, has or had it."""
    # Events and created_by use these for the root menu and the bus itself.
    if name in RESERVED_HUMAN_NAMES:
        return True
    return connection.execute(
        """
        SELECT 1 FROM agents WHERE name IN (?, ?)
        UNION ALL SELECT 1 FROM humans WHERE name = ?
        LIMIT 1
        """,
        (name, f"human:{name}", name),
    ).fetchone() is not None


def _active_name(connection: sqlite3.Connection, human_id: str) -> str | None:
    row = connection.execute(
        "SELECT name FROM humans WHERE id = ? AND status = 'active'", (human_id,),
    ).fetchone()
    return None if row is None else row[0]


def _revoke_invites_of(
    connection: sqlite3.Connection, human_id: str, *, by: str, at: str,
) -> None:
    """Revoke every invite a human has waiting, each with its event."""
    names = connection.execute(
        "SELECT name FROM human_invites WHERE created_by = ? AND status = 'pending' "
        "AND expires_at > ? ORDER BY created_at",
        (human_id, at),
    ).fetchall()
    connection.execute(
        "UPDATE human_invites SET status = 'revoked', revoked_at = ? "
        "WHERE created_by = ? AND status = 'pending' AND expires_at > ?",
        (at, human_id, at),
    )
    for (name,) in names:
        _record(connection, "human-invite-revoked", name, by=by, via="app", at=at)


def _expire_invites(connection: sqlite3.Connection, at: str) -> None:
    connection.execute(
        "UPDATE human_invites SET status = 'expired' WHERE status = 'pending' AND expires_at <= ?",
        (at,),
    )


def _invite_to_redeem(
    connection: sqlite3.Connection, invite_id: str | None, digest: str, at: str,
) -> sqlite3.Row | None:
    """The invite, if it is pending, unexpired, its secret matches and its name is free."""
    _expire_invites(connection, at)
    row = connection.execute(
        "SELECT id, name, secret_hash, status, expires_at, created_by "
        "FROM human_invites WHERE id = ?",
        (invite_id,),
    ).fetchone()
    # A miss still costs one constant-time compare, as the credential paths do.
    stored = _DUMMY_KEY_HASH if row is None else row["secret_hash"]
    matched = hmac.compare_digest(stored, digest)
    if row is None or not matched or row["status"] != "pending" or at >= row["expires_at"]:
        return None
    if _name_is_taken(connection, row["name"]):
        return None
    return row


class _RedemptionRefused(Exception):
    """The schema refused a redemption's writes; raised inside the transaction so it rolls back."""


def _insert_human(
    connection: sqlite3.Connection, *, name: str, display_name: str, verifier: str,
    human_id: str, author_agent_id: str, created_by: str, timestamp: str,
) -> None:
    """Makes the author row ``human:<name>``, with no credential, and the active human."""
    connection.execute(
        "INSERT INTO agents (id, name, created_at) VALUES (?, ?, ?)",
        (author_agent_id, f"human:{name}", timestamp),
    )
    connection.execute(
        """
        INSERT INTO humans (
            id, name, display_name, status, author_agent_id, verifier,
            created_at, created_by
        )
        VALUES (?, ?, ?, 'active', ?, ?, ?, ?)
        """,
        (human_id, name, display_name, author_agent_id, verifier, timestamp, created_by),
    )


def _make_invited_human(
    connection: sqlite3.Connection, row: sqlite3.Row, *, creator: str, verifier: str,
    human_id: str, author_agent_id: str, timestamp: str,
) -> None:
    """Makes the author row and the human, marks the invite redeemed and records both events."""
    name = row["name"]
    _insert_human(
        connection, name=name, display_name=name, verifier=verifier, human_id=human_id,
        author_agent_id=author_agent_id, created_by=creator, timestamp=timestamp,
    )
    connection.execute(
        "UPDATE human_invites SET status = 'redeemed', redeemed_at = ? "
        "WHERE id = ? AND status = 'pending'",
        (timestamp, row["id"]),
    )
    _record(connection, "human-invite-redeemed", name, by=name, via="console", at=timestamp)
    _record(connection, "human-added", name, by=creator, via="console", at=timestamp)


@dataclass(frozen=True, slots=True)
class HumanInvite:
    """An invite as its creator may see it: never its secret, nor its hash."""

    id: str
    name: str
    created_at: str
    expires_at: str
    status: str


_INVITE_COLUMNS = "SELECT id, name, created_at, expires_at, status FROM human_invites"


def _invite_from_row(row: sqlite3.Row) -> HumanInvite:
    return HumanInvite(
        id=row["id"], name=row["name"], created_at=row["created_at"],
        expires_at=row["expires_at"], status=row["status"],
    )


class Removal(NamedTuple):
    """How a removal went: ``removed``, ``confirm-needed``, ``last-human`` or ``not-found``."""

    outcome: str
    human: Human | None = None
    confirmation_id: str | None = None
    devices_revoked: int = 0


def _consume_confirmation(
    connection: sqlite3.Connection, confirmation_id: str | None,
    remover_id: str, target_id: str, at: str,
) -> bool:
    if confirmation_id is None:
        return False
    return connection.execute(
        """
        UPDATE human_removal_confirmations SET status = 'consumed', consumed_at = ?
        WHERE id = ? AND human_id = ? AND target_id = ? AND status = 'pending'
          AND expires_at > ?
        """,
        (at, confirmation_id, remover_id, target_id, at),
    ).rowcount == 1


def _hold_for_confirmation(
    connection: sqlite3.Connection, remover_id: str, remover: str,
    target: sqlite3.Row, moment: datetime,
) -> Removal:
    confirmation_id = str(uuid.uuid4())
    at = _format_utc(moment)
    connection.execute(
        """
        INSERT INTO human_removal_confirmations (
            id, human_id, target_id, status, created_at, expires_at
        )
        VALUES (?, ?, ?, 'pending', ?, ?)
        """,
        (confirmation_id, remover_id, target["id"], at,
         _format_utc(moment + REMOVAL_CONFIRM_WINDOW)),
    )
    _record(
        connection, "human-removal-confirm-needed", target["name"], by=remover, via="app", at=at,
    )
    return Removal("confirm-needed", confirmation_id=confirmation_id)


def _removed_recently(connection: sqlite3.Connection, remover: str, moment: datetime) -> bool:
    return connection.execute(
        "SELECT 1 FROM humans WHERE removed_by = ? AND removed_at > ? LIMIT 1",
        (remover, _format_utc(moment - REMOVAL_CONFIRM_WINDOW)),
    ).fetchone() is not None


def _remove(
    connection: sqlite3.Connection, target: sqlite3.Row, *, remover: str, reason: str,
    actor_type: str, actor_id: str, at: str,
) -> int:
    """Remove one human, their devices and their waiting invites, in the open transaction."""
    from strugglebus.store._mobile import revoke_devices_of

    connection.execute(
        """
        UPDATE humans
        SET status = 'removed', removed_at = ?, removed_by = ?, removal_reason = ?,
            version = version + 1
        WHERE id = ? AND status = 'active'
        """,
        (at, remover, reason, target["id"]),
    )
    revoked = revoke_devices_of(
        connection, target["id"], reason="person removed", actor_type=actor_type,
        actor_id=actor_id, timestamp=at,
    )
    _revoke_invites_of(connection, target["id"], by=remover, at=at)
    _record(connection, "human-removed", target["name"], by=remover, via="app", at=at)
    # human-removed-key-still-trusted goes here once keys are linked to people
    # (B-121 phase 3): one event for each key the removed human held that a host
    # still trusts.
    return revoked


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

    # ---- invites and removal (B-121c) --------------------------------------------------------

    def create_human_invite(
        self, *, creator_id: str, name: str, invite_id: str, secret_hash: str,
        lifetime_seconds: int, at: datetime,
    ) -> HumanInvite:
        """
        Keeps a new invite for ``name``, which must be free among agents and humans, and
        records ``human-invited``. Only the secret's hash is kept. A creator may have at most
        three invites waiting. Refused while agent access is frozen: it creates authority.
        """
        name = human_name_text(name)
        if not 1 <= lifetime_seconds <= INVITE_MAX_SECONDS:
            raise DomainValidationError("an invite lasts from 1 second to 24 hours")
        created, expires = _format_utc(at), _format_utc(at + timedelta(seconds=lifetime_seconds))
        with self._transaction() as connection:
            _require_agent_access(connection)
            _expire_invites(connection, created)
            creator = _active_name(connection, creator_id)
            if creator is None:
                raise DomainValidationError("that person can no longer invite anyone")
            if connection.execute(
                "SELECT COUNT(*) FROM human_invites "
                "WHERE created_by = ? AND status = 'pending' AND expires_at > ?",
                (creator_id, created),
            ).fetchone()[0] >= MAX_PENDING_INVITES:
                raise CredentialLimitError("a person may have at most 3 invites waiting")
            if _name_is_taken(connection, name):
                raise DuplicateAgentNameError("that name is taken")
            connection.execute(
                """
                INSERT INTO human_invites (
                    id, name, secret_hash, created_by, created_at, expires_at, status
                )
                VALUES (?, ?, ?, ?, ?, ?, 'pending')
                """,
                (invite_id, name, secret_hash, creator_id, created, expires),
            )
            _record(connection, "human-invited", name, by=creator, via="app", at=created)
        return HumanInvite(invite_id, name, created, expires, "pending")

    def pending_human_invites(self, creator_id: str, *, at: datetime) -> list[HumanInvite]:
        """A human's invites still waiting, oldest first. Never a secret or its hash."""
        with self._read_transaction() as connection:
            rows = connection.execute(
                _INVITE_COLUMNS + " WHERE created_by = ? AND status = 'pending' "
                "AND expires_at > ? ORDER BY created_at, id",
                (creator_id, _format_utc(at)),
            ).fetchall()
        return [_invite_from_row(row) for row in rows]

    def revoke_human_invite(self, creator_id: str, invite_id: str, *, at: datetime) -> bool:
        """Revokes an unused invite, by its creator only, and records ``human-invite-revoked``."""
        timestamp = _format_utc(at)
        with self._transaction() as connection:
            creator = _active_name(connection, creator_id)
            row = connection.execute(
                "SELECT name FROM human_invites WHERE id = ? AND created_by = ? "
                "AND status = 'pending' AND expires_at > ?",
                (invite_id, creator_id, timestamp),
            ).fetchone()
            if creator is None or row is None:
                return False
            connection.execute(
                "UPDATE human_invites SET status = 'revoked', revoked_at = ? WHERE id = ?",
                (timestamp, invite_id),
            )
            _record(connection, "human-invite-revoked", row["name"], by=creator, via="app", at=timestamp)
        return True

    def redeem_human_invite(
        self, *, invite_id: str | None, candidate_digest: str, verifier: str,
        human_id: str, author_agent_id: str, at: datetime,
    ) -> bool:
        """
        In one transaction: checks the invite (pending, unexpired, its hash matching in
        constant time), checks its name is still free, makes the author row
        ``human:<name>`` and the human with this password verifier, and marks the invite
        redeemed. Records ``human-invite-redeemed`` and ``human-added``. False, and nothing
        changed, for every kind of refusal alike. A name the schema's triggers or UNIQUE
        constraints refuse is one more such refusal, after the transaction rolls back.
        """
        timestamp = _format_utc(at)
        try:
            with self._transaction() as connection:
                row = _invite_to_redeem(connection, invite_id, candidate_digest, timestamp)
                creator = None if row is None else _active_name(connection, row["created_by"])
                if row is None or creator is None:
                    return False
                try:
                    _make_invited_human(
                        connection, row, creator=creator, verifier=verifier, human_id=human_id,
                        author_agent_id=author_agent_id, timestamp=timestamp,
                    )
                except sqlite3.IntegrityError:
                    raise _RedemptionRefused from None
        except _RedemptionRefused:
            return False
        return True

    # ---- root on the server (B-121d) ---------------------------------------------------------

    def human_name_taken(self, name: str) -> bool:
        """Whether a valid name is taken by an agent or a human, now or ever."""
        name = human_name_text(name)
        with self._read_transaction() as connection:
            return _name_is_taken(connection, name)

    def add_human(
        self, *, name: str, display_name: str, verifier: str, human_id: str,
        author_agent_id: str, by: str, via: str, at: datetime,
    ) -> Human:
        """
        Adds a person without an invite, for root's emergency menu on the server. In one
        transaction, as a redemption does: the same name checks across agents and humans,
        the author row ``human:<name>`` with no credential, and the human with this
        verifier, created by ``by``. Records ``human-added``. Makes no device and no invite.
        """
        if via not in HUMAN_VIAS:
            raise ValueError("unknown via")
        name = human_name_text(name)
        text = display_name_text(display_name)
        timestamp = _format_utc(at)
        with self._transaction() as connection:
            if _name_is_taken(connection, name):
                raise DuplicateAgentNameError("that name is taken")
            try:
                _insert_human(
                    connection, name=name, display_name=text, verifier=verifier,
                    human_id=human_id, author_agent_id=author_agent_id, created_by=by,
                    timestamp=timestamp,
                )
            except sqlite3.IntegrityError:
                raise DuplicateAgentNameError("that name is taken") from None
            _record(connection, "human-added", name, by=by, via=via, at=timestamp)
            row = connection.execute(_HUMAN_COLUMNS + " WHERE id = ?", (human_id,)).fetchone()
        return _human_from_row(row)

    def remove_human(
        self, *, remover_id: str, target_id: str, reason: str,
        confirmation_id: str | None, actor_type: str, actor_id: str, at: datetime,
    ) -> Removal:
        """
        Removes a human, revokes their devices and their waiting invites, and records
        ``human-removed``, all in one transaction. Refuses, with ``last-human-refused``, to
        leave no active human. A second removal by the same human within ten minutes is held
        until confirmed, with ``human-removal-confirm-needed``.
        """
        reason = removal_reason_text(reason)
        timestamp = _format_utc(at)
        with self._transaction() as connection:
            remover = _active_name(connection, remover_id)
            if remover is None:
                raise DomainValidationError("that person can no longer remove anyone")
            target = connection.execute(
                "SELECT id, name FROM humans WHERE id = ? AND status = 'active'", (target_id,),
            ).fetchone()
            if target is None:
                return Removal("not-found")
            if connection.execute(
                "SELECT COUNT(*) FROM humans WHERE status = 'active'",
            ).fetchone()[0] <= 1:
                _record(connection, "last-human-refused", target["name"], by=remover, via="app", at=timestamp)
                return Removal("last-human")
            if _removed_recently(connection, remover, at) and not _consume_confirmation(
                connection, confirmation_id, remover_id, target_id, timestamp,
            ):
                return _hold_for_confirmation(connection, remover_id, remover, target, at)
            revoked = _remove(
                connection, target, remover=remover, reason=reason,
                actor_type=actor_type, actor_id=actor_id, at=timestamp,
            )
            row = connection.execute(_HUMAN_COLUMNS + " WHERE id = ?", (target_id,)).fetchone()
        return Removal("removed", human=_human_from_row(row), devices_revoked=revoked)
