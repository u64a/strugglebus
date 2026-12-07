"""Host events for the bus's event log (docs/app-host-integration.md section 1b).

A few of the host's own log lines also become an EVENT from a fixed list, queued on disk and sent to the bus
(`POST /api/hosts/events`) so the App's admin log can show what happened on a host. The local log files are
unchanged and stay the full record (Chris, 27 Nov 2026).

An event is never a log line: only a type from TYPES and a few fields of fixed kinds (a version, a code, a type name,
a small number). Never a message, path, repository or clone name, task id, task text or token. validate_batch() is
the check the bus makes, written here as the reference the contract vectors (contracts/host-events/) are made from.

Writing an event never raises: it runs inside the logger, which runs inside error handlers.
"""
from __future__ import annotations

import calendar
import json
import os
import re
import time
import uuid
from pathlib import Path

from .logs import HostLog

V = 1
MAX_EVENTS = 20         # per call (bus-dev, #humans 28850)
MAX_BYTES = 16 * 1024   # per call
QUEUE_MAX = 200         # kept on disk while the bus can't take them
QUEUE_FILE = "host-events.json"

# What each field may hold. A value that fits none is refused by the bus (400): it stores no free text from a host.
KINDS = {
    "version": re.compile(r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}(?:\.[0-9]{1,3})?|manual"),
    "code": re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*"),
    "type-name": re.compile(r"[A-Za-z_][A-Za-z0-9_.]*"),
    "tool-version": re.compile(r"[0-9]+(?:\.[0-9]+){1,3}(?:-[0-9A-Za-z.]+)?"),  # an agent program's own version
    "worker": re.compile(r"[A-Za-z0-9_-]+"),  # a worker name, as the bus's own kind of that name (B-100)
    "uuid": re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),   # the bus's own (B-30 part 2b)
}
SHORT = 64
SEQ_MAX = 2 ** 53 - 1   # command_seq's bound, the same on the bus
FIELDS = {"version": "version", "previous": "version", "reason": "code", "code": "code", "step": "code",
          "error": "type-name", "exit_code": "int", "attempt": "int", "tool_version": "tool-version",
          "command_seq": "seq", "worker": "worker",
          # host-offboarded (B-30 part 2b): the offboarding record it belongs to, counts, the first sign-out that failed
          "record": "uuid", "unsaved_folders": "int", "unchecked_folders": "int", "agents_retired": "int",
          "agents_unconfirmed": "int", "kv_deleted": "int", "signed_out": "int", "sign_outs": "int",
          "sign_out_failed": "code",
          # B-121 phase 3a (37920): a signers document's serial (the bus's int, as bus 3b declares it: 0 when SYSTEM
          # refused it before reading one; one above 1,000,000 would lose the field, never the event: bus-dev 38028),
          # an applied human's name, the minutes of its 24 hours left
          "serial": "int", "human": "code", "wait_minutes": "int"}

# type -> the fields it may carry (all optional). The order here is the contract's.
TYPES = {
    "update-found": ("version",),
    "update-applied": ("version", "previous"),
    "update-failed": ("version", "reason"),
    "update-rolled-back": ("version",),
    "update-missed": ("version",),
    "release-source-unreachable": (),
    "release-redirect-refused": (),
    "started": (),
    "stopped": ("reason",),
    "restarted-after-crash": ("exit_code", "attempt"),
    "fatal": ("error",),
    "bus-lost": (),
    "bus-back": (),
    "openbao-lost": (),
    "openbao-back": (),
    "leaf-renew-failed": (),
    "task-refused": ("reason",),
    "wip-save-failed": ("step",),
    "copilot-update-failed": (),
    "pressure": (),
    "problem-raised": ("code",),
    "problem-cleared": ("code",),
    # Signing in again (section 4a): the tool in `code`; never the one-time code itself. The bus must know these types
    # before an App sends a sign-in command (an unknown type makes it refuse the whole batch).
    "sign-in-requested": ("code",),
    "sign-in-code-issued": ("code",),
    "sign-in-done": ("code",),
    "sign-in-failed": ("reason",),
    "claude-token-stored": (),  # a sealed Claude token was opened and kept (never the token)
    "github-token-stored": (),  # a sealed GitHub token was opened and kept (never the token; B-94)
    # Copilot uses its own sign-in here from now on, and the GitHub token is no longer exported (B-93, B-94): `code`
    # is "device". A work-account sign-in reaches every repository the account can (u64-security 30768).
    "copilot-auth": ("code",),
    # The machine's engine updater, on a dedicated host (engineupdate, setup\Update-Engines.ps1): the tool in `code`.
    # A tool-update-failed reason of publisher-mismatch means the new program wasn't the pinned publisher's and the
    # old one was put back (u64-security alerts on it, #humans 29444).
    "tool-updated": ("code", "tool_version"),
    "tool-update-failed": ("code", "reason"),
    # A signed command this host refused (u64-security 30190): one event per refusal, so none is lost between two
    # status pushes. command_seq is the bus seq of the message that carried it, set by the bus, never by the sender.
    "command-refused": ("command_seq", "reason"),
    # This host's limits could never admit a first worker here (capacity.cannot_admit; bus-dev 30385): `ram` or
    # `commit` in `reason`. Reported, never fixed: the owner opts in. Bus first (0.2.78), like command-refused.
    "limits-cannot-admit": ("reason",),
    # The host's installed code failed its check at start (B-104, selfcheck.py): reason tree-mismatch,
    # signature-invalid, release-missing or not-isolated. Bus first (B-104a); u64-security alerts at level 12.
    "self-check-failed": ("reason",),
    # A worker's clone whose git config the host refused to run git under (B-98, safegit): an attack indicator, or a
    # prompt-injected agent (u64-security alerts on it). `reason` is a fixed category the host chooses
    # (safegit.CATEGORIES), never a key, section, subsection, value or path: all of those are the worker's own text
    # (prox-manager 31240, bus-dev 31243, u64-security 31244). The exact key stays in the host's own log. Bus first.
    "clone-unsafe-config": ("worker", "reason"),
    # One running task stopped on purpose (B-101): `reason` operator (a signed command; command_seq is its bus seq) or
    # coordinator (the task's own coordinator; command_seq is the seq of its cancel message: the audit link). Sent only once that task's Job is seen ended (prox-manager
    # 31469). Bus first (B-101a, bus-dev 31478).
    "worker-stopped": ("worker", "command_seq", "reason"),
    # The host carried out its signed `offboard` command (B-30 part 2b): its unsaved-work report written, its agents
    # retired (unconfirmed never counted as retired), its own KV deleted, and `signed_out` of its 4 sign-ins, the first
    # failure in `sign_out_failed`. Counts and codes only. Bus first (PR 293, bus-dev 35691).
    # `sign_outs` (bus PR 310): how many it tried, so clean is signed_out == sign_outs, whatever its engines.
    # A worker started a web browser, which its preamble forbids (u64-security 37527/37538): `code` is the browser
    # (browsers.CODES), other-chromium for a renamed Chromium found by its *_elf.dll. Once per task per browser; never
    # a URL, command line or profile path. Warn only. Bus first.
    "browser-started": ("worker", "code"),
    # B-121 phase 3a (37920; bus first, bus 3b): what the machine's SYSTEM updater did with the site's signers
    # document, read from its admin-only record (signerdocs.outcomes_after). `human` is an APPLIED human (the signer, or
    # who cancelled), never a document's own label; `serial` is 0 when it was refused before a serial was read.
    "signers-pending": ("serial", "human", "wait_minutes"),
    "signers-applied": ("serial",),
    "signers-cancelled": ("serial", "human"),
    "signers-contested": ("serial", "human"),
    "signers-refused": ("serial", "reason"),
    "host-offboarded": ("record", "unsaved_folders", "unchecked_folders", "agents_retired", "agents_unconfirmed",
                        "kv_deleted", "signed_out", "sign_outs", "sign_out_failed"),
}
# Dropped last when the queue is full: what an operator most needs to see afterwards.
KEEP_LONGEST = frozenset({"update-failed", "update-rolled-back", "fatal", "restarted-after-crash",
                          "release-redirect-refused"})
EVENT_KEYS = {"id", "type", "at"}
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
AT_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def value_ok(name: str, value) -> bool:
    kind = FIELDS.get(name)
    if kind == "int":
        return type(value) is int and -1_000_000 <= value <= 1_000_000
    if kind == "seq":  # a bus seq: no small cap. The largest integer every JSON reader holds exactly (2^53 - 1), the
        # bound the bus shares (prox-manager 30200). Beyond it the event is still sent, without command_seq: never dropped.
        return type(value) is int and 1 <= value <= SEQ_MAX
    pattern = KINDS.get(kind or "")
    return isinstance(value, str) and len(value) <= SHORT and pattern is not None and bool(pattern.fullmatch(value))


def make(etype: str, at: float | None = None, **fields) -> dict | None:
    """One event, or None when it doesn't fit the contract (an unknown type, or a value of the wrong kind is left out
    rather than sent: the bus would refuse the whole batch)."""
    if etype not in TYPES:
        return None
    event = {"id": str(uuid.uuid4()), "type": etype, "at": iso(time.time() if at is None else at)}
    for name in TYPES[etype]:
        if name in fields and fields[name] is not None and value_ok(name, fields[name]):
            event[name] = fields[name]
    return event


def event_problem(e) -> str | None:
    """Why one event is refused, or None."""
    if not isinstance(e, dict):
        return "not-an-object"
    if e.get("type") not in TYPES:
        return "unknown-type"
    allowed = EVENT_KEYS | set(TYPES[e["type"]])
    if set(e) - allowed:
        return "unknown-field"
    if not (isinstance(e.get("id"), str) and UUID_RE.fullmatch(e["id"])):
        return "bad-id"
    if not (isinstance(e.get("at"), str) and AT_RE.fullmatch(e["at"])):
        return "bad-at"
    if any(not value_ok(k, v) for k, v in e.items() if k not in EVENT_KEYS):
        return "bad-value"
    return None


def validate_batch(batch, caller_agent: str) -> str | None:
    """The bus's check of one POST body (the reference for contracts/host-events/): None to store it, else the
    reason it is refused whole (400)."""
    if not isinstance(batch, dict) or set(batch) != {"v", "agent", "events"} or batch.get("v") != V:
        return "bad-batch"
    if batch["agent"] != caller_agent:
        return "wrong-agent"
    events = batch["events"]
    if not isinstance(events, list) or not 1 <= len(events) <= MAX_EVENTS:
        return "too-many-events" if isinstance(events, list) and events else "bad-batch"
    if len(json.dumps(batch, separators=(",", ":")).encode()) > MAX_BYTES:
        return "too-large"
    if len({e.get("id") for e in events if isinstance(e, dict)}) != len(events):
        return "duplicate-id"
    for e in events:
        problem = event_problem(e)
        if problem:
            return problem
    return None


def body(agent: str, events: list[dict]) -> dict:
    return {"v": V, "agent": agent, "events": events}


def _write_atomic(path: Path, text: str) -> None:
    """Write through a temp file and a rename. On Windows the rename can fail for a moment while another process
    (an antivirus scan, the search indexer) has the new file open: try again briefly rather than lose the events (a
    caller swallows errors, so a lost write was silent)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    for attempt in range(6):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


# --- the queue on disk -----------------------------------------------------------------------------------------

class Queue:
    """Events waiting for the bus, in state/host-events.json. The host process and its supervisor both add to it,
    never at once (the supervisor only between host runs). Bounded: when full, the oldest event not in KEEP_LONGEST
    goes first."""

    def __init__(self, state_dir: Path):
        self.path = Path(state_dir) / QUEUE_FILE

    def load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, events: list[dict]) -> None:
        _write_atomic(self.path, json.dumps(events, separators=(",", ":")))

    def add(self, event: dict | None) -> None:
        if event is None:
            return
        try:
            events = self.load() + [event]
            while len(events) > QUEUE_MAX:
                drop = next((i for i, e in enumerate(events) if e.get("type") not in KEEP_LONGEST), 0)
                events.pop(drop)
            self._save(events)
        except Exception:  # noqa: BLE001 - an event must never turn into a host crash
            pass

    def first(self, agent: str, limit: int = MAX_EVENTS) -> list[dict]:
        """The oldest events that fit one call (at most `limit`, MAX_EVENTS, MAX_BYTES)."""
        out = []
        for e in self.load()[:min(limit, MAX_EVENTS)]:
            if len(json.dumps(body(agent, out + [e]), separators=(",", ":")).encode()) > MAX_BYTES:
                break
            out.append(e)
        return out

    def remove(self, ids: set[str]) -> None:
        try:
            self._save([e for e in self.load() if e.get("id") not in ids])
        except Exception:  # noqa: BLE001
            pass

    def prepend(self, events: list[dict]) -> None:
        """Put events back at the front (parked ones, offered again), oldest first, without duplicates."""
        try:
            have = self.load()
            ids = {e.get("id") for e in have}
            self._save([e for e in events if e.get("id") not in ids] + have)
        except Exception:  # noqa: BLE001
            pass


# --- events the bus refused ------------------------------------------------------------------------------------

PARK_FILE = "host-events-parked.json"
PARK_MAX = 100                 # events kept
PARK_MAX_AGE = 30 * 86400      # seconds an event is kept
PARK_RETRY = 86400             # offered again at least this often, and whenever the bus comes back
# Kept longest when the park is full: what security most needs to see (u64-security, #humans 29589).
# sign-in-failed: its reason unexpected-prompt is a device-code phishing signal (u64-security 29648).
# command-refused: a refused signed command is the clearest attack signal the host has (u64-security 30287).
# clone-unsafe-config: a worker planted a command-bearing git setting in its clone (B-98, u64-security 31231).
SECURITY = frozenset({"tool-update-failed", "update-failed", "update-rolled-back", "release-redirect-refused", "fatal",
                      "sign-in-failed", "command-refused", "clone-unsafe-config", "worker-stopped",
                      "self-check-failed", "host-offboarded", "browser-started", "signers-pending",
                      "signers-contested", "signers-refused", "signers-applied", "signers-cancelled"})


class Park:
    """Events the bus refused one at a time (400 or 413): an older bus that doesn't know the type yet, most often. They
    are kept, not deleted (u64-security, #humans 29584/29589): bounded by count and age, offered again when the bus
    comes back (an upgrade restarts it) and at least daily, and counted in the status (the warning events-refused).
    When full, the oldest event that isn't a SECURITY type goes first, so a publisher-mismatch is the last to go."""

    def __init__(self, state_dir: Path):
        self.path = Path(state_dir) / PARK_FILE

    def load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [p for p in data if isinstance(p, dict) and isinstance(p.get("event"), dict)
                and isinstance(p.get("parked_at"), (int, float))] if isinstance(data, list) else []

    def _save(self, parked: list[dict]) -> None:
        _write_atomic(self.path, json.dumps(parked, separators=(",", ":")))

    def count(self) -> int:
        return len(self.load())

    def add(self, event: dict, now: float) -> list[str]:
        """Park one event. Returns the types of any events dropped to make room, or for age, for the host to log."""
        try:
            parked, dropped = self._pruned(self.load(), now)
            parked.append({"event": event, "parked_at": now})
            while len(parked) > PARK_MAX:
                i = next((i for i, p in enumerate(parked) if p["event"].get("type") not in SECURITY), 0)
                dropped.append(str(parked.pop(i)["event"].get("type")))
            self._save(parked)
            return dropped
        except Exception:  # noqa: BLE001 - an event must never turn into a host crash
            return []

    def take_all(self, now: float) -> tuple[list[dict], list[str]]:
        """Every parked event still in date, to offer again (oldest first), and the types of those too old to keep."""
        try:
            parked, dropped = self._pruned(self.load(), now)
            self._save([])
            return [p["event"] for p in parked], dropped
        except Exception:  # noqa: BLE001
            return [], []

    @staticmethod
    def _pruned(parked: list[dict], now: float) -> tuple[list[dict], list[str]]:
        # Age from the event's own time, so one offered again and refused again doesn't start over.
        old = [now - _event_time(p) > PARK_MAX_AGE for p in parked]
        return ([p for p, o in zip(parked, old) if not o],
                [str(p["event"].get("type")) for p, o in zip(parked, old) if o])


def _event_time(p: dict) -> float:
    try:
        return float(calendar.timegm(time.strptime(p["event"]["at"], "%Y-%m-%dT%H:%M:%SZ")))
    except (KeyError, TypeError, ValueError):
        return float(p["parked_at"])


# --- log lines -> events ---------------------------------------------------------------------------------------

class Tap:
    """Turns the host's and the supervisor's log lines into events (one table, below). Lines that repeat while a
    condition lasts (bus unreachable, a renewal failing, an update found) become ONE event per change."""

    def __init__(self, queue: Queue):
        self.queue = queue
        self.bus_lost = False
        self.leaf_failing = False
        self.found: set[str] = set()

    def on_log(self, name: str, fields: dict) -> None:
        try:
            event = self._event(name, fields)
        except Exception:  # noqa: BLE001 - never let an event break a log line
            event = None
        self.queue.add(event)

    def _event(self, name: str, f: dict) -> dict | None:
        simple = SIMPLE.get(name)
        if simple is not None:
            etype, keys = simple
            return make(etype, **{new: f.get(old) for new, old in keys.items()})
        handler = getattr(self, "_" + name.replace("-", "_"), None)
        return handler(f) if handler else None

    def _command_refused(self, f):
        # A command for another host on a shared channel is routine and only logged; it isn't this host's refusal.
        if f.get("reason") == "not-this-host":
            return None
        return make("command-refused", command_seq=f.get("seq"), reason=f.get("reason"))

    def _bus_unreachable(self, f):
        if self.bus_lost:
            return None
        self.bus_lost = True
        return make("bus-lost")

    _bus_error = _bus_unreachable

    def _bus_back(self, f):
        self.bus_lost = False
        return make("bus-back")

    def _leaf_renew_failed(self, f):
        if self.leaf_failing:
            return None
        self.leaf_failing = True
        return make("leaf-renew-failed")

    def _leaf_renewed(self, f):
        self.leaf_failing = False
        return None

    def _update_check(self, f):
        version = f.get("release")
        if str(f.get("newer")) != "True" or not version or version in self.found:
            return None
        self.found.add(version)
        return make("update-found", version=version)

    def _ghcp_update(self, f):
        return None if f.get("ok") else make("copilot-update-failed")

    def _supervisor_restart(self, f):
        if f.get("reason"):  # "updated" or "rolled-back": a planned restart, not a crash
            return None
        return make("restarted-after-crash", exit_code=f.get("exit_code"), attempt=f.get("attempt"))


# log line -> (event type, {event field: log field})
SIMPLE = {
    "update-applied": ("update-applied", {"version": "version", "previous": "previous"}),
    "update-failed": ("update-failed", {"version": "version", "reason": "reason"}),
    "update-missed": ("update-missed", {"version": "version"}),
    "supervisor-rollback": ("update-rolled-back", {"version": "version"}),
    "release-source-unreachable": ("release-source-unreachable", {}),
    "release-redirect-refused": ("release-redirect-refused", {}),
    "host-start": ("started", {}),
    "stopped": ("stopped", {"reason": "why"}),
    "fatal": ("fatal", {"error": "error"}),
    "openbao-unreachable": ("openbao-lost", {}),
    "openbao-reachable": ("openbao-back", {}),
    "task-refused": ("task-refused", {"reason": "reason"}),
    "self-check-failed": ("self-check-failed", {"reason": "reason"}),
    "wip-failed": ("wip-save-failed", {"step": "step"}),
    "wip-push-failed": ("wip-save-failed", {}),
    "pressure": ("pressure", {}),
    "problem-raised": ("problem-raised", {"code": "code"}),
    "problem-cleared": ("problem-cleared", {"code": "code"}),
    "tool-updated": ("tool-updated", {"code": "tool", "tool_version": "version"}),
    "tool-update-failed": ("tool-update-failed", {"code": "tool", "reason": "reason"}),
    "sign-in-requested": ("sign-in-requested", {"code": "tool"}),
    "sign-in-code-issued": ("sign-in-code-issued", {"code": "tool"}),
    "sign-in-done": ("sign-in-done", {"code": "tool"}),
    "sign-in-failed": ("sign-in-failed", {"reason": "reason"}),
    "claude-token-stored": ("claude-token-stored", {}),
    "github-token-stored": ("github-token-stored", {}),
    "copilot-auth": ("copilot-auth", {"code": "auth"}),
    "limits-cannot-admit": ("limits-cannot-admit", {"reason": "reason"}),
    "clone-unsafe-config": ("clone-unsafe-config", {"worker": "worker", "reason": "reason"}),
    "worker-stopped": ("worker-stopped", {"worker": "worker", "command_seq": "seq", "reason": "reason"}),
    "browser-started": ("browser-started", {"worker": "worker", "code": "code"}),
    "signers-pending": ("signers-pending", {"serial": "serial", "human": "human", "wait_minutes": "wait_minutes"}),
    "signers-applied": ("signers-applied", {"serial": "serial"}),
    "signers-cancelled": ("signers-cancelled", {"serial": "serial", "human": "human"}),
    "signers-contested": ("signers-contested", {"serial": "serial", "human": "human"}),
    "signers-refused": ("signers-refused", {"serial": "serial", "reason": "reason"}),
    "host-offboarded": ("host-offboarded", {k: k for k in ("record", "unsaved_folders", "unchecked_folders",
                                                           "agents_retired", "agents_unconfirmed", "kv_deleted",
                                                           "signed_out", "sign_outs", "sign_out_failed")}),
}


class EventLog(HostLog):
    """The host log, plus events for the lines in the table above. The line is always written first."""

    def __init__(self, folder: Path, state_dir: Path, echo: bool = False):
        super().__init__(folder, echo=echo)
        self.events = Queue(state_dir)
        self.tap = Tap(self.events)

    def __call__(self, event: str, **fields) -> None:
        super().__call__(event, **fields)
        self.tap.on_log(event, fields)
