"""The site's signed tool list (B-106, docs/host-tools.md): tools.toml and its signature, from the bus.

The owner edits the list in the App and signs it (namespace strugglebus-tools); the bus stores it as a site document,
like the fleet, and never parses it. The host only CARRIES it: it fetches the document, checks it the same way the
machine's SYSTEM updater will (signature, strict parse, serial), and keeps the last good copy in <state>\\tools\\ for
the updater to collect. The updater verifies it again itself, against the admin-only allowed_signers, before it
installs anything: a host that lies can only withhold the list, never change it.

The parse is as strict as the App's composer (app/windows ToolsDocument): every value is one of a few plain forms, so
a list can never carry an address, a path or a command. The updater builds every download address itself.
"""
from __future__ import annotations

import base64
import hashlib

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import signing
from .state import atomic_write_json

FILE, SIG = "tools.toml", "tools.toml.sig"
BUS_PATH = "/api/site-documents/tools"
MAX_BYTES = 64 * 1024  # the bus's site-document cap
GALLERY, WHEEL = "psgallery", "wheel"
PYTHON = "3.12"        # the only Python a list may name in this cut; the host's own Python is never touched
GALLERY_KEYS = ("kind", "name", "version", "sha256", "publisher", "hosts")
WHEEL_KEYS = ("kind", "python", "name", "version", "file", "sha256", "hosts")
REQUIRED = {GALLERY: ("kind", "name", "version", "sha256"),
            WHEEL: ("kind", "python", "name", "version", "file", "sha256")}

# The App's forms (ToolsDocument.cs), the same characters and lengths.
NAME_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?")
VERSION_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.+!_-]{0,62}[A-Za-z0-9])?")
HASH_RE = re.compile(r"[0-9a-f]{64}")
WHEEL_FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+!-]{0,194}\.whl")
PUBLISHER_RE = re.compile(r"[^\W_](?:[\w .,&()'-]{0,198}(?:[^\W_]|[.)]))?")
HOST_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class ToolsError(ValueError):
    pass


def normalised(name: str) -> str:
    """A package's name as PyPI compares names (PEP 503); the Gallery ignores case."""
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass(frozen=True)
class Tool:
    kind: str
    name: str
    version: str
    sha256: str
    publisher: str | None = None
    python: str | None = None
    file: str | None = None
    hosts: tuple[str, ...] | None = None  # None: every host

    @property
    def key(self) -> str:
        return f"{self.kind}:{normalised(self.name)}"

    def for_host(self, host: str) -> bool:
        return self.hosts is None or host.lower() in self.hosts


@dataclass(frozen=True)
class Tools:
    serial: int
    tools: tuple[Tool, ...] = field(default_factory=tuple)
    sha256: str = ""  # of the exact bytes


def _text(entry: dict, key: str, form: re.Pattern, where: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not form.fullmatch(value):
        raise ToolsError(f"{where}: {key}")
    return value


def _tool(entry, n: int) -> Tool:
    where = f"tool {n}"
    if not isinstance(entry, dict):
        raise ToolsError(where)
    kind = entry.get("kind")
    if kind not in REQUIRED:
        raise ToolsError(f"{where}: kind")
    allowed = GALLERY_KEYS if kind == GALLERY else WHEEL_KEYS
    unknown = sorted(set(entry) - set(allowed))
    missing = [k for k in REQUIRED[kind] if k not in entry]
    if unknown or missing:
        raise ToolsError(f"{where}: {'unknown ' + ','.join(unknown) if unknown else 'missing ' + ','.join(missing)}")
    name = _text(entry, "name", NAME_RE, where)
    version = _text(entry, "version", VERSION_RE, where)
    sha = _text(entry, "sha256", HASH_RE, where)
    publisher = _text(entry, "publisher", PUBLISHER_RE, where) if "publisher" in entry else None
    python = file = None
    if kind == WHEEL:
        python = entry.get("python")
        if python != PYTHON:
            raise ToolsError(f"{where}: python")
        file = _text(entry, "file", WHEEL_FILE_RE, where)
        # the wheel's own name and version, as its file name states them (PEP 427: the name with _ for -)
        stem = f"{normalised(name).replace('-', '_')}-{version}-".lower()
        if not file.lower().startswith(stem):
            raise ToolsError(f"{where}: file is not {name} {version}")
    hosts = None
    if "hosts" in entry:
        raw = entry["hosts"]
        if (not isinstance(raw, list) or not raw or len(raw) > 64
                or not all(isinstance(h, str) and HOST_RE.fullmatch(h) for h in raw) or len(set(raw)) != len(raw)):
            raise ToolsError(f"{where}: hosts")
        hosts = tuple(raw)
    return Tool(kind, name, version, sha, publisher, python, file, hosts)


def parse(data: bytes) -> Tools:
    """The list, strictly: exactly `serial` and `[[tool]]`, every value in its form, no tool twice. Raises ToolsError
    naming the first problem."""
    if len(data) > MAX_BYTES:
        raise ToolsError("too large")
    try:
        raw = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ToolsError(f"not TOML ({type(e).__name__})") from None
    unknown = sorted(set(raw) - {"serial", "tool"})
    if unknown:
        raise ToolsError("unknown " + ",".join(unknown))
    serial = raw.get("serial")
    if type(serial) is not int or not 1 <= serial < 2 ** 53:
        raise ToolsError("serial")
    entries = raw.get("tool", [])
    if not isinstance(entries, list) or len(entries) > 200:
        raise ToolsError("tool")
    tools = tuple(_tool(e, i + 1) for i, e in enumerate(entries))
    keys = [t.key for t in tools]
    if len(set(keys)) != len(keys):
        raise ToolsError("a tool is listed twice")
    return Tools(serial, tools, hashlib.sha256(data).hexdigest())


def fetch_from_bus(bus) -> tuple[bytes, bytes] | str:
    """The list's exact bytes and signature from the bus (GET with the host's own credential), or a reason:
    tools-missing (404: nothing published), fetch-failed, tools-invalid (over the caps)."""
    try:
        status, doc = bus.call("GET", BUS_PATH)
    except (OSError, ValueError):
        return "fetch-failed"
    if status == 404:
        return "tools-missing"
    if status != 200 or not isinstance(doc, dict) or doc.get("name") != "tools":
        return "fetch-failed"
    body, sig = doc.get("body"), doc.get("signature")
    if not isinstance(body, str) or not isinstance(sig, str):
        return "fetch-failed"
    if len(body) > MAX_BYTES * 4 // 3 + 4 or len(sig) > signing.MAX_SIG_BYTES:
        return "tools-invalid"
    try:
        return base64.b64decode(body, validate=True), sig.encode("ascii")
    except (ValueError, UnicodeEncodeError):
        return "fetch-failed"


@dataclass(frozen=True)
class Outcome:
    status: str  # tools-accepted | unchanged | tools-missing | fetch-failed | tools-unsigned | tools-bad-signature |
    #              tools-cannot-verify | tools-invalid | tools-old
    tools: Tools | None = None
    detail: str = ""


class ToolsSync:
    """The last good list, for the machine's updater to collect: <state>\\tools\\tools.toml, .sig, accepted.json."""

    def __init__(self, store: Path, ssh_keygen: str | None, signers: Path):
        self.store, self.ssh_keygen, self.signers = Path(store), ssh_keygen, Path(signers)

    def verify(self, data: bytes, sig: bytes) -> signing.Verified:
        return signing.verify(data, sig, signing.NS_TOOLS, self.signers, self.ssh_keygen, self.store / "tmp")

    def kept(self) -> Tools | None:
        """The kept list, checked again (it sits in a folder the host's account can write)."""
        try:
            data, sig = (self.store / FILE).read_bytes(), (self.store / SIG).read_bytes()
        except OSError:
            return None
        if not self.verify(data, sig).ok:
            return None
        try:
            return parse(data)
        except ToolsError:
            return None

    def refresh(self, bus) -> Outcome:
        if bus is None:
            return Outcome("fetch-failed", detail="no bus connection")
        got = fetch_from_bus(bus)
        if isinstance(got, str):
            return Outcome(got)
        data, sig = got
        v = self.verify(data, sig)
        if not v.ok:
            return Outcome({"no-signers": "tools-cannot-verify", "no-ssh-keygen": "tools-cannot-verify",
                            "sig-shape": "tools-unsigned"}.get(v.reason, "tools-bad-signature"), detail=v.reason)
        try:
            tools = parse(data)
        except ToolsError as e:
            return Outcome("tools-invalid", detail=str(e))
        current = self.kept()
        if current is not None:
            if tools.sha256 == current.sha256:
                return Outcome("unchanged", current)
            if tools.serial <= current.serial:
                return Outcome("tools-old", detail=f"{tools.serial} <= {current.serial}")
        self.store.mkdir(parents=True, exist_ok=True)
        (self.store / (FILE + ".new")).write_bytes(data)
        (self.store / (SIG + ".new")).write_bytes(sig)
        (self.store / (FILE + ".new")).replace(self.store / FILE)
        (self.store / (SIG + ".new")).replace(self.store / SIG)
        atomic_write_json(self.store / "accepted.json", {"serial": tools.serial, "sha256": tools.sha256})
        return Outcome("tools-accepted", tools, detail=v.fingerprint)


def summary(tools: Tools | None) -> str:
    return "-" if tools is None else f"{tools.serial}:{tools.sha256[:7]} tools={len(tools.tools)}"
