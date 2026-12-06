"""Dedicated human authority; no agent or root-admin credential fallback."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import secrets
import stat
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, TypeVar
from urllib.parse import unquote_to_bytes, urlsplit
from uuid import uuid4

from strugglebus.config import (
    AppConfig,
    _systemd_credential_context,
    _validate_credential_metadata,
)
from strugglebus.errors import ConfigurationError, StrugglebusError
from strugglebus.rate_limit import SlidingWindowRateLimiter
from strugglebus.store._humans import HUMAN_ONE_ID

if TYPE_CHECKING:
    import sqlite3
    from datetime import datetime

    from strugglebus.store._humans import StoredVerifier

SESSION_COOKIE = "__Host-strugglebus-operator"
CHALLENGE_COOKIE = "__Host-strugglebus-login"
PASSWORD_ITERATIONS = 600_000
MAX_PASSWORD_BYTES = 1_024
_VERIFIER = re.compile(rb"sbop1\$600000\$([0-9a-f]{32})\$([0-9a-f]{64})\n?")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
T = TypeVar("T")


class OperatorAuthError(StrugglebusError):
    """The browser authority is unavailable or no longer valid."""


class OperatorCapacityError(OperatorAuthError):
    """A bounded operator resource cannot admit more work."""


class OperatorFormError(OperatorAuthError):
    """A human form is malformed; its contents are never reflected."""


def password_bytes(password: str) -> bytes:
    try:
        encoded = password.encode("utf-8", errors="strict")
    except UnicodeError:
        raise OperatorFormError("invalid operator password") from None
    if len(password) < 15 or len(encoded) > MAX_PASSWORD_BYTES:
        raise OperatorFormError("invalid operator password")
    return encoded


@dataclass(frozen=True, slots=True, repr=False)
class PasswordVerifier:
    salt: bytes
    digest: bytes

    @classmethod
    def parse(cls, value: bytes) -> PasswordVerifier:
        match = _VERIFIER.fullmatch(value)
        if match is None:
            raise ConfigurationError("invalid operator credential format")
        return cls(
            bytes.fromhex(match[1].decode("ascii")),
            bytes.fromhex(match[2].decode("ascii")),
        )

    def text(self) -> str:
        """The stored form, as the database keeps it. A secret: never answer or log it."""
        return f"sbop1${PASSWORD_ITERATIONS}${self.salt.hex()}${self.digest.hex()}"

    def verify(self, password: str) -> bool:
        encoded = password_bytes(password)
        candidate = hashlib.pbkdf2_hmac(
            "sha256", encoded, self.salt, PASSWORD_ITERATIONS, dklen=32,
        )
        return hmac.compare_digest(candidate, self.digest)


def create_password_verifier(password: str) -> bytes:
    encoded = password_bytes(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", encoded, salt, PASSWORD_ITERATIONS, dklen=32,
    )
    return f"sbop1${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}\n".encode("ascii")


def _open_verifier_source(path: Path) -> tuple[os.stat_result, int]:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        before = path.lstat()
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or path.resolve(strict=True) != path.absolute()
            or getattr(before, "st_file_attributes", 0) & 0x400
        ):
            raise ConfigurationError("unsafe operator credential file")
        return before, os.open(path, flags)
    except (OSError, RuntimeError):
        raise ConfigurationError("operator credential file is unavailable") from None


def _require_protected_verifier(path: Path, metadata: os.stat_result) -> None:
    if os.name == "posix":
        runtime_uid, projection = _systemd_credential_context(
            path, os.environ.get("CREDENTIALS_DIRECTORY"),
            runtime_uid=os.geteuid(),
        )
        _validate_credential_metadata(
            metadata, require_root_owner=True, runtime_uid=runtime_uid,
            protected_systemd_projection=projection,
        )
    else:
        from strugglebus.private_files import require_private_path

        require_private_path(path, directory=False)


def _read_unchanged_verifier(descriptor: int, path: Path, before: os.stat_result) -> bytes:
    metadata = os.fstat(descriptor)
    if (
        (before.st_dev, before.st_ino) != (metadata.st_dev, metadata.st_ino)
        or metadata.st_nlink != 1
        or not stat.S_ISREG(metadata.st_mode)
    ):
        raise ConfigurationError("operator credential file changed")
    _require_protected_verifier(path, metadata)
    value = os.read(descriptor, 257)
    after = os.fstat(descriptor)
    if (
        (metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns)
        != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
    ):
        raise ConfigurationError("operator credential file changed")
    return value


def load_password_verifier(path: Path | None) -> PasswordVerifier | None:
    """Load at app startup only, never during common/local CLI configuration."""
    if path is None:
        return None
    before, descriptor = _open_verifier_source(path)
    try:
        value = _read_unchanged_verifier(descriptor, path, before)
    except OSError:
        raise ConfigurationError("operator credential file is unreadable") from None
    finally:
        os.close(descriptor)
    return PasswordVerifier.parse(value)


# First-use setup. With no root-provisioned credential, the service keeps its
# own verifier in a private directory under its data directory. Until one
# exists it writes a one-time setup code there for the person who installed it.
SETUP_DIRECTORY = "operator"
MANAGED_VERIFIER = "password"
SETUP_CODE_FILE = "setup-code"
SETUP_CODE_SECONDS = 86_400
_SETUP_CODE = re.compile(r"[0-9a-f]{24}")


def load_managed_verifier(directory: Path) -> PasswordVerifier | None:
    from strugglebus.private_files import read_private_file, require_private_path

    path = directory / MANAGED_VERIFIER
    if not path.exists() and not path.is_symlink():
        return None
    require_private_path(directory, directory=True)
    return PasswordVerifier.parse(read_private_file(path, maximum=256))


def prepare_setup_code(directory: Path) -> bytes:
    """Write a fresh setup code for the installer; return only its digest."""
    from strugglebus.private_files import open_private_output, require_private_path

    try:
        directory.mkdir(mode=0o700, exist_ok=True)
    except OSError:
        raise ConfigurationError("operator setup directory is unavailable") from None
    require_private_path(directory, directory=True)
    path = directory / SETUP_CODE_FILE
    if path.exists() or path.is_symlink():
        require_private_path(path, directory=False)
        path.unlink()
    code = secrets.token_hex(12)
    _write_private(open_private_output(path, outside_repository=False), f"{code}\n".encode("ascii"))
    return hashlib.sha256(code.encode("ascii")).digest()


def _write_private(descriptor: int, value: bytes) -> None:
    try:
        view = memoryview(value)
        while view:
            view = view[os.write(descriptor, view):]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _discard_setup_code(directory: Path) -> None:
    try:
        (directory / SETUP_CODE_FILE).unlink()
    except FileNotFoundError:
        pass


def verifier_in_effect(config: AppConfig) -> PasswordVerifier | None:
    """
    The operator password verifier in effect on a schema 25 bus, found as the service found it
    at start: the root-provisioned credential, then the managed first-use verifier. A source
    that is configured but cannot be read or parsed raises. None only when no operator is
    configured yet: no credential, and no managed verifier (first-use setup pending, or never
    issued).
    """
    verifier = load_password_verifier(config.operator_credential_path)
    if verifier is not None:
        return verifier
    directory = config.data_dir / SETUP_DIRECTORY
    if directory.exists() or directory.is_symlink():
        return load_managed_verifier(directory)
    return None


def operator_password_import(config: AppConfig) -> Callable[[sqlite3.Connection], None]:
    """
    The schema 26 step: copies the verifier in effect into human 1, inside the migration's
    transaction. Only the service runs it; any failure leaves the database at schema 25.
    """
    from strugglebus.store import HUMAN_ONE_ID

    def step(connection: sqlite3.Connection) -> None:
        verifier = verifier_in_effect(config)
        if verifier is None:
            return
        updated = connection.execute(
            "UPDATE humans SET verifier = ? WHERE id = ? AND verifier IS NULL",
            (verifier.text(), HUMAN_ONE_ID),
        ).rowcount
        if updated != 1:
            raise ConfigurationError("human 1 could not take the operator password")

    return step


def retired_password_files(config: AppConfig) -> list[Path]:
    """Password files left from before schema 26. They are never read again."""
    found = []
    if config.operator_credential_path is not None:
        found.append(config.operator_credential_path)
    found.append(config.data_dir / SETUP_DIRECTORY / MANAGED_VERIFIER)
    return [path for path in found if path.exists() or path.is_symlink()]


class HumanPasswords(Protocol):
    """Where each human's password lives after schema 26: the store."""

    def human_states(self) -> dict[str, tuple[int, bool]]: ...

    def human_password_verifier(
        self, human_id: str | None = None, *, name: str | None = None,
    ) -> StoredVerifier | None: ...

    def set_human_password(
        self, verifier: str, *, by: str, via: str, at: datetime, only_if_unset: bool,
    ) -> bool: ...


@dataclass(frozen=True, slots=True, repr=False)
class _Credential:
    """One active human's password check, as read for one sign-in."""

    human_id: str
    name: str
    version: int
    verifier: PasswordVerifier | None


def _credential(stored: StoredVerifier | None) -> _Credential | None:
    if stored is None:
        return None
    verifier = None if stored.verifier is None else PasswordVerifier.parse(
        stored.verifier.encode("ascii"),
    )
    return _Credential(stored.id, stored.name, stored.version, verifier)


#: Sign-in lockout, per (human, client address), on top of the global and per-address
#: login limits. After LOCK_FAILURES wrong passwords for one pair within
#: LOCK_WINDOW_SECONDS, that pair is refused for LOCK_SECONDS. The address is part of the
#: key so that nobody can lock a human out from somewhere else: an attacker who guesses at
#: ``operator`` locks only their own address. Spraying from many addresses still shows,
#: because every failure records ``human-login-failed`` with the name. The key also holds the
#: human's record version, so a new password (set by root on the server, say) ends a lockout.
LOCK_FAILURES = 5
LOCK_WINDOW_SECONDS = 10 * 60
LOCK_SECONDS = 15 * 60
#: A name nobody has is recorded too, so guessing shows, but never more than once a
#: minute for one typed name, and never more than this many a minute from one address,
#: so a script trying names cannot push real security events out of the log.
UNKNOWN_NAME_EVENTS_PER_ADDRESS = 5
_NAME_RULES = re.compile(r"[0-9a-z]+(?:-[0-9a-z]+)*")
_MAX_NAME = 64


def typed_name_subject(typed: str) -> str:
    """A typed name as an event may carry it: cut to the name rules' length, and escaped
    unless it already fits the rules."""
    cut = typed[:_MAX_NAME]
    if _NAME_RULES.fullmatch(cut):
        return cut
    escaped = "".join(
        char if char.isascii() and (char.isalnum() or char == "-") else f"%{ord(char):02X}"
        for char in cut
    )
    return escaped[:_MAX_NAME]


def _address_field(source: str) -> str:
    """The client address as an event field, cut to the field's length. A value that does not
    fit the address kind is left out of the event by ``bus_event``."""
    return source[:64]


def _lock_key(credential: _Credential, source: str) -> tuple[str, str, int]:
    return credential.human_id, source, credential.version


class _Lockout:
    """Failed passwords per (human id, address, record version), and the keys locked for now."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._failures: dict[tuple[str, str, int], list[float]] = {}
        self._until: dict[tuple[str, str, int], float] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        self._until = {key: until for key, until in self._until.items() if until > now}
        cutoff = now - LOCK_WINDOW_SECONDS
        self._failures = {
            key: kept for key, times in self._failures.items()
            if (kept := [at for at in times if at > cutoff])
        }

    def locked(self, key: tuple[str, str, int]) -> bool:
        with self._lock:
            self._prune(self._clock())
            return key in self._until

    def fail(self, key: tuple[str, str, int]) -> bool:
        """Counts a failure. True when it locks the pair."""
        with self._lock:
            now = self._clock()
            self._prune(now)
            if key in self._until:
                return False
            times = self._failures.setdefault(key, [])
            times.append(now)
            if len(times) < LOCK_FAILURES:
                return False
            del self._failures[key]
            self._until[key] = now + LOCK_SECONDS
            return True


def _https_origin(config: AppConfig) -> bool:
    try:
        origin = config.public_base_url.rstrip("/")
        origin.encode("ascii")
        parsed = urlsplit(origin)
    except (UnicodeError, ValueError):
        return False
    return (
        parsed.scheme == "https"
        and parsed.username is None
        and parsed.password is None
    )


@dataclass(frozen=True, slots=True)
class OperatorContext:
    actor_id: str
    expires_at: float
    session_id: str = field(repr=False)
    csrf_token: str = field(repr=False)
    #: The human who signed in. Their name never changes; their display name may.
    human_id: str = HUMAN_ONE_ID
    human_name: str = "operator"

    @property
    def principal(self) -> str:
        return "owner"


@dataclass(frozen=True, slots=True, repr=False)
class LoginChallenge:
    expires_at: float
    csrf_token: str


def _decode_form_component(component: str) -> str:
    if re.search(r"%(?![0-9a-fA-F]{2})", component):
        raise OperatorFormError("invalid operator form")
    return unquote_to_bytes(component.replace("+", " ")).decode("utf-8")


def _form_field(part: str) -> tuple[str, str]:
    if "=" not in part:
        raise OperatorFormError("invalid operator form")
    key, value = part.split("=", 1)
    return _decode_form_component(key), _decode_form_component(value)


def parse_form(
    body: bytes, *, allowed: set[str], required: set[str], maximum: int,
) -> dict[str, str]:
    if len(body) > maximum:
        raise OperatorFormError("operator form is too large")
    try:
        text = body.decode("ascii")
        parts = text.split("&")
        if len(parts) > len(allowed):
            raise OperatorFormError("invalid operator form")
        result: dict[str, str] = {}
        for part in parts:
            key, value = _form_field(part)
            if key not in allowed or key in result:
                raise OperatorFormError("invalid operator form")
            result[key] = value
        if not required <= result.keys():
            raise OperatorFormError("invalid operator form")
        return result
    except UnicodeError:
        raise OperatorFormError("invalid operator form") from None


def _named_cookie_values(header: str, name: str) -> list[str] | None:
    """Every value the header gives the cookie; None when one has no separator."""
    found = []
    for part in header.split(";"):
        key, separator, value = part.strip().partition("=")
        if key == name:
            if not separator:
                return None
            found.append(value)
    return found


def operator_cookie(headers: list[tuple[bytes, bytes]], name: str) -> str | None:
    values = [value for key, value in headers if key.lower() == b"cookie"]
    if len(values) != 1:
        return None
    try:
        found = _named_cookie_values(values[0].decode("ascii"), name)
    except UnicodeError:
        return None
    if found is None or len(found) != 1 or _TOKEN.fullmatch(found[0]) is None:
        return None
    return found[0]


class OperatorAuth:
    """Absolute-lifetime in-memory sessions and fail-fast dedicated KDF workers."""

    def __init__(
        self, config: AppConfig, verifier: PasswordVerifier | None,
        *, clock: Callable[[], float] = time.monotonic,
        setup_directory: Path | None = None,
        humans: HumanPasswords | None = None,
        events: Callable[..., object] | None = None,
    ) -> None:
        # After schema 26 each human's verifier in the database is the only authority; the
        # verifier argument is then unused. Without a store (the local tools and some
        # tests) the verifier given is human 1's, named ``operator``.
        self._humans = humans
        self._legacy = verifier if humans is None else None
        self._states = self._read_states()
        if not _https_origin(config):
            if self._any_password():
                raise ConfigurationError("operator origin must be HTTPS without user information")
            # The console needs HTTPS; without it, first-use setup stays off.
            setup_directory = None
        self.config = config
        self._clock = clock
        self._events = events
        self._sessions: dict[str, OperatorContext] = {}
        self._idle_deadlines: dict[str, float] = {}
        self._challenges: dict[str, LoginChallenge] = {}
        self._lock = threading.Lock()
        self._limiter = SlidingWindowRateLimiter(clock=clock)
        self._lockout = _Lockout(clock)
        self._unknown_names = SlidingWindowRateLimiter(clock=clock)
        # Checked when the name is unknown, removed or locked, so every refusal costs one
        # KDF run, the same as a wrong password. Random: no password matches it.
        self._dummy = PasswordVerifier(secrets.token_bytes(16), secrets.token_bytes(32))
        self._slots = threading.BoundedSemaphore(config.operator_password_workers)
        self._executor = ThreadPoolExecutor(
            max_workers=config.operator_password_workers,
            thread_name_prefix="operator-password",
        )
        self._closed = False
        self._setup_directory = None if self._any_password() else setup_directory
        self._setup_digest: bytes | None = None
        self._setup_deadline = 0.0

    def _read_states(self) -> dict[str, tuple[int, bool]]:
        if self._humans is None:
            return {HUMAN_ONE_ID: (0, self._legacy is not None)}
        return self._humans.human_states()

    def _any_password(self) -> bool:
        return any(has_password for _version, has_password in self._states.values())

    @property
    def configured(self) -> bool:
        return self._any_password() and not self._closed

    def refresh(self) -> None:
        """
        Follows a change to a human's record made elsewhere (a password set by root on the
        server, a person removed) without a restart. Only the sessions of a human whose
        record changed, or who is no longer active, end; everyone else stays signed in.
        """
        if self._humans is None or self._closed:
            return
        states = self._humans.human_states()
        if states == self._states:
            return
        with self._lock:
            changed = {
                human_id for human_id, state in self._states.items()
                if states.get(human_id) != state
            }
            self._states = states
            self._end_sessions_of(changed)
            if self._any_password():
                self._setup_digest = None
                self._setup_directory = None

    def _end_sessions_of(self, human_ids: set[str]) -> None:
        for key in [k for k, v in self._sessions.items() if v.human_id in human_ids]:
            del self._sessions[key]
            self._idle_deadlines.pop(key, None)

    @property
    def setup_pending(self) -> bool:
        return (
            not self._any_password() and self._setup_digest is not None
            and not self._closed
        )

    def prepare_setup(self) -> None:
        """Issue the one-time setup code; called once at startup, off the loop."""
        if self._setup_directory is None or self._any_password():
            return
        digest = prepare_setup_code(self._setup_directory)
        with self._lock:
            self._setup_digest = digest
            self._setup_deadline = self._clock() + SETUP_CODE_SECONDS

    async def complete_setup(
        self, *, source: str, code: str, password: str, confirmation: str,
    ) -> None:
        """Set the first operator password, once, with the installer's code."""
        self.admit("login", source)
        with self._lock:
            digest = self._setup_digest
            if not self.setup_pending or digest is None or self._clock() >= self._setup_deadline:
                raise OperatorAuthError("operator setup is unavailable")
        code = code.strip().lower()
        supplied = hashlib.sha256(code.encode("ascii", errors="replace")).digest()
        if _SETUP_CODE.fullmatch(code) is None or not hmac.compare_digest(supplied, digest):
            raise OperatorAuthError("invalid operator setup")
        if not hmac.compare_digest(password_bytes(password), password_bytes(confirmation)):
            raise OperatorFormError("operator passwords did not match")
        verifier = await self._password_work(create_password_verifier, password)
        with self._lock:
            # Consume the code before publishing, so a racing request cannot
            # also succeed. A failed publication needs a restart for a new code.
            if self._setup_digest is not digest or self._setup_directory is None:
                raise OperatorAuthError("operator setup is unavailable")
            self._setup_digest = None
            directory = self._setup_directory
        await asyncio.to_thread(self._publish_first_verifier, directory, verifier)

    def _publish_first_verifier(self, directory: Path, verifier: bytes) -> None:
        """Create-only: an existing password is never replaced from the web."""
        from strugglebus.store import utc_now

        parsed = PasswordVerifier.parse(verifier)
        if self._humans is None:
            raise OperatorAuthError("operator setup is unavailable")
        if not self._humans.set_human_password(
            parsed.text(), by="operator", via="console", at=utc_now(), only_if_unset=True,
        ):
            raise OperatorAuthError("operator setup is unavailable")
        _discard_setup_code(directory)
        with self._lock:
            self._setup_directory = None
        self.refresh()

    @staticmethod
    def _lookup(token: str | None) -> str | None:
        if token is None or _TOKEN.fullmatch(token) is None:
            return None
        return hashlib.sha256(token.encode("ascii")).hexdigest()

    def _prune(self) -> None:
        now = self._clock()
        # A session ends at its absolute deadline or after an idle gap,
        # whichever comes first.
        self._sessions = {
            key: value for key, value in self._sessions.items()
            if value.expires_at > now
            and self._idle_deadlines.get(key, 0.0) > now
        }
        self._idle_deadlines = {
            key: value for key, value in self._idle_deadlines.items()
            if key in self._sessions
        }
        self._challenges = {
            key: value for key, value in self._challenges.items()
            if value.expires_at > now
        }

    def admit(
        self, kind: Literal[
            "login", "login-body", "challenge", "invite", "invite-body", "reconnect-issue",
            "reconnect-redeem", "device-enroll", "device-write-grant",
        ],
        source: str,
    ) -> None:
        # Redeeming an invite is limited as signing in is, in buckets of its own.
        if kind in {"login", "login-body", "challenge", "invite", "invite-body"}:
            global_limit = self.config.operator_login_global_per_minute
            source_limit = self.config.operator_login_source_per_minute
        elif kind == "reconnect-issue":
            global_limit = self.config.reconnect_issue_global_per_minute
            source_limit = self.config.reconnect_issue_session_per_minute
        elif kind == "reconnect-redeem":
            global_limit = self.config.reconnect_redeem_global_per_minute
            source_limit = self.config.reconnect_redeem_source_per_minute
        elif kind == "device-enroll":
            global_limit = self.config.mobile_enroll_global_per_minute
            source_limit = self.config.mobile_enroll_session_per_minute
        elif kind == "device-write-grant":
            # Its own family, and deliberately small. Establishing a grant is
            # the one mobile call that runs a password verification, and that
            # verification shares a bounded worker pool with console login. A
            # burst here must not be able to lock the owner out of the console
            # they would use to revoke the device causing it.
            global_limit = self.config.mobile_grant_global_per_minute
            source_limit = self.config.mobile_grant_device_per_minute
        else:
            raise ValueError("unsupported operator admission kind")
        # Global admission comes first, bounding the number of source keys.
        if not self._limiter.allow(f"{kind}:global", global_limit)[0]:
            raise OperatorCapacityError("operator request limit reached")
        if not self._limiter.allow(f"{kind}:source:{source}", source_limit)[0]:
            raise OperatorCapacityError("operator request limit reached")

    async def verify_device_password(
        self, password: str, *, source: str, human_id: str = HUMAN_ONE_ID,
    ) -> bool:
        """Prove the password of the device's human, minting no session.

        Used once per device, to trade the password for a revocable per-device
        grant. There is no session and no remembered window: this proves
        presence for exactly this request and nothing later counts as
        recently authenticated.
        """

        if not self.configured:
            raise OperatorAuthError("operator access is unavailable")
        self.admit("device-write-grant", source)
        return await self._verify_password(password, human_id)

    def challenge(self, source: str) -> tuple[str, str]:
        self.refresh()
        if not self.configured:
            raise OperatorAuthError("operator access is unavailable")
        self.admit("challenge", source)
        with self._lock:
            self._prune()
            if len(self._challenges) >= 64:
                raise OperatorCapacityError("operator challenge capacity reached")
            token = secrets.token_urlsafe(32)
            csrf = secrets.token_urlsafe(32)
            lookup = self._lookup(token)
            if lookup is None or _TOKEN.fullmatch(csrf) is None:
                raise OperatorAuthError("operator access is unavailable")
            self._challenges[lookup] = LoginChallenge(self._clock() + 300, csrf)
            return token, csrf

    def consume_challenge(self, token: str | None, csrf: str) -> None:
        lookup = self._lookup(token)
        with self._lock:
            self._prune()
            challenge = self._challenges.get(lookup) if lookup is not None else None
            if challenge is None or not self._csrf_matches(csrf, challenge.csrf_token):
                raise OperatorAuthError("invalid operator login")
            del self._challenges[lookup]

    def require_challenge(self, token: str | None) -> None:
        lookup = self._lookup(token)
        with self._lock:
            self._prune()
            if not self.configured or lookup not in self._challenges:
                raise OperatorAuthError("invalid operator login")

    @staticmethod
    def _csrf_matches(supplied: str, expected: str) -> bool:
        return (
            _TOKEN.fullmatch(supplied) is not None
            and hmac.compare_digest(supplied, expected)
        )

    def _credential_for(
        self, *, name: str | None = None, human_id: str | None = None,
    ) -> _Credential | None:
        """An active human's password check, by name or id; None for anyone else."""
        if self._humans is not None:
            return _credential(self._humans.human_password_verifier(human_id, name=name))
        if name == "operator" or (name is None and human_id == HUMAN_ONE_ID):
            return _Credential(HUMAN_ONE_ID, "operator", 0, self._legacy)
        return None

    async def _check_password(
        self, credential: _Credential | None, password: str, *, locked: bool = False,
    ) -> bool:
        """Exactly one KDF run whoever is asked about, so the time tells nothing."""
        real = credential is not None and credential.verifier is not None and not locked
        verifier = credential.verifier if real else self._dummy  # type: ignore[union-attr]
        valid = await self._password_work(verifier.verify, password)
        return real and valid

    async def _verify_password(self, password: str, human_id: str) -> bool:
        await asyncio.to_thread(self.refresh)
        if not self.configured:
            raise OperatorAuthError("operator access is unavailable")
        credential = await asyncio.to_thread(self._credential_for, human_id=human_id)
        return await self._check_password(credential, password)

    async def _password_work(self, function: Callable[[str], T], password: str) -> T:
        password_bytes(password)
        if not self._slots.acquire(blocking=False):
            raise OperatorCapacityError("operator password capacity reached")
        try:
            future = self._executor.submit(function, password)
        except RuntimeError:
            self._slots.release()
            raise OperatorAuthError("operator access is unavailable") from None
        # Cancellation of the HTTP waiter must not release a running KDF's slot.
        future.add_done_callback(lambda completed: self._slots.release())
        return await asyncio.wrap_future(future)

    async def reauthenticate(
        self, context: OperatorContext, password: str, *, source: str,
        family: Literal["device-enroll", "updater-confirm"] = "device-enroll",
    ) -> None:
        """Prove the session's human's password again without minting a session.

        Nothing is remembered: there is no window during which a later request
        counts as recently reauthenticated. Update confirmation has a budget
        separate from device enrollment.
        """

        self.require_active(context)
        if family == "device-enroll":
            self.admit("device-enroll", context.session_id)
            self.admit("device-enroll", source)
        elif family == "updater-confirm":
            self._admit_confirmation(context.session_id, source, family)
        else:
            raise ValueError("unsupported operator reauthentication family")
        if not await self._verify_password(password, context.human_id):
            raise OperatorAuthError("operator reauthentication failed")
        self.require_active(context)

    def _admit_confirmation(
        self, session_id: str, source: str,
        family: Literal["updater-confirm"],
    ) -> None:
        per_caller = self.config.updater_confirm_session_per_minute
        global_limit = self.config.updater_confirm_global_per_minute
        for key, limit in (
            ("global", global_limit),
            (f"session:{session_id}", per_caller),
            (f"source:{source}", per_caller),
        ):
            if not self._limiter.allow(f"{family}:{key}", limit)[0]:
                raise OperatorCapacityError("operator request limit reached")

    async def login(
        self, *, source: str, challenge: str | None, csrf: str,
        name: str, password: str, guard: Callable[[], None],
    ) -> tuple[str, OperatorContext]:
        """Sign a human in by name and password.

        An unknown name, a removed human, a locked (name, address) pair and a wrong
        password all give the same error after the same single KDF run.
        """
        if not self.configured:
            raise OperatorAuthError("operator access is unavailable")
        self.admit("login", source)
        self.consume_challenge(challenge, csrf)
        typed = name.strip().lower()
        credential = await asyncio.to_thread(self._credential_named, typed)
        locked = credential is not None and self._lockout.locked(_lock_key(credential, source))
        if not await self._check_password(credential, password, locked=locked):
            await asyncio.to_thread(self._record_failure, typed, credential, source, locked)
            raise OperatorAuthError("invalid operator login")
        await asyncio.to_thread(guard)
        await asyncio.to_thread(self.refresh)
        return self._open_session(credential)  # type: ignore[arg-type]

    async def redeem_invite(
        self, *, source: str, challenge: str | None, csrf: str, password: str,
        confirmation: str, redeem: Callable[[str], bool],
    ) -> None:
        """Set a new person's password from an invite, through ``redeem``.

        That is all an invite grants: no session, no API, no device. The person signs
        in by name next. Every invite refusal is the same error, after the same KDF run.
        """
        if not self.configured:
            raise OperatorAuthError("operator access is unavailable")
        self.admit("invite", source)
        self.consume_challenge(challenge, csrf)
        if not hmac.compare_digest(password_bytes(password), password_bytes(confirmation)):
            raise OperatorFormError("operator passwords did not match")
        verifier = await self._password_work(create_password_verifier, password)
        if not await asyncio.to_thread(redeem, PasswordVerifier.parse(verifier).text()):
            raise OperatorAuthError("invalid invite")
        await asyncio.to_thread(self.refresh)

    def _credential_named(self, typed: str) -> _Credential | None:
        if not typed or len(typed) > _MAX_NAME or _NAME_RULES.fullmatch(typed) is None:
            return None
        return self._credential_for(name=typed)

    def _record_failure(
        self, typed: str, credential: _Credential | None, source: str, locked: bool,
    ) -> None:
        """Every failed sign-in is a ``human-login-failed`` event; locks the pair at the limit."""
        if credential is None:
            self._record_unknown_name(typed, source)
            return
        self._event("human-login-failed", credential.name, source, "locked" if locked else "password")
        if not locked and self._lockout.fail(_lock_key(credential, source)):
            self._event("human-locked", credential.name, source, "password")

    def _record_unknown_name(self, typed: str, source: str) -> None:
        # Never a lock entry for a name nobody has, so the lock table stays bounded.
        subject = typed_name_subject(typed) or "-"
        if not self._unknown_names.allow(f"name:{subject}", 1)[0]:
            return
        if not self._unknown_names.allow(f"address:{source}", UNKNOWN_NAME_EVENTS_PER_ADDRESS)[0]:
            return
        self._event("human-login-failed", subject, source, "unknown-name")

    def _event(self, kind: str, subject: str, source: str, reason: str) -> None:
        if self._events is None:
            return
        self._events(
            "security", kind, subject,
            via="console", address=_address_field(source), reason=reason,
        )

    def _open_session(self, credential: _Credential) -> tuple[str, OperatorContext]:
        with self._lock:
            self._prune()
            if not self.configured or credential.human_id not in self._states:
                raise OperatorAuthError("operator access is unavailable")
            if self._humans is not None and self._states[credential.human_id][0] != credential.version:
                # The password changed while it was being checked.
                raise OperatorAuthError("invalid operator login")
            if len(self._sessions) >= self.config.operator_max_sessions:
                raise OperatorCapacityError("operator session capacity reached")
            token = secrets.token_urlsafe(32)
            lookup = self._lookup(token)
            csrf = secrets.token_urlsafe(32)
            if lookup is None or _TOKEN.fullmatch(csrf) is None:
                raise OperatorAuthError("operator access is unavailable")
            context = OperatorContext(
                actor_id=f"operator:owner:{uuid4().hex}",
                expires_at=self._clock() + self.config.operator_session_seconds,
                session_id=lookup, csrf_token=csrf,
                human_id=credential.human_id, human_name=credential.name,
            )
            self._sessions[lookup] = context
            self._idle_deadlines[lookup] = min(
                self._clock() + self.config.operator_session_idle_seconds,
                context.expires_at,
            )
            return token, context

    def authenticate(self, token: str | None) -> OperatorContext | None:
        lookup = self._lookup(token)
        if lookup is not None:
            self.refresh()
        with self._lock:
            self._prune()
            if not self.configured or lookup is None:
                return None
            context = self._sessions.get(lookup)
            if context is None:
                return None
            # Activity slides the idle deadline forward, never past the
            # absolute deadline fixed at login.
            self._idle_deadlines[lookup] = min(
                self._clock() + self.config.operator_session_idle_seconds,
                context.expires_at,
            )
            return context

    def require_active(self, context: OperatorContext) -> None:
        self.refresh()
        with self._lock:
            self._prune()
            if (
                not self.configured
                or self._sessions.get(context.session_id) is not context
            ):
                raise OperatorAuthError("operator session is no longer valid")

    def require_csrf(self, context: OperatorContext, supplied: str) -> None:
        self.require_active(context)
        if not self._csrf_matches(supplied, context.csrf_token):
            raise OperatorAuthError("invalid operator form")

    def logout(self, context: OperatorContext) -> None:
        with self._lock:
            self._prune()
            if self._sessions.get(context.session_id) is not context:
                raise OperatorAuthError("operator session is no longer valid")
            del self._sessions[context.session_id]
            self._idle_deadlines.pop(context.session_id, None)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._sessions.clear()
            self._idle_deadlines.clear()
            self._challenges.clear()
        self._executor.shutdown(wait=True, cancel_futures=True)
