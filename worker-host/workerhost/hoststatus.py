"""The host's status for the StruggleBus App (docs/app-host-integration.md sections 1 and 1a).

v1 (build): one JSON object sent in the heartbeat's metadata as `sb_host_status`, with the readable heartbeat line
kept as the message body. The heartbeat stays exactly as it is: coordinators read it.

v2 (build_v2): the same object plus what the desktop panel shows, POSTed to the bus's own status API for the App's
Hosts dashboard (section 1a). for_device() and sample() are what the BUS does with it, written here as the reference the
contract vectors (contracts/host-status/) are made from.

All pure: Host gathers the facts (Host.status_facts) and this turns them into the contract. Nothing here is a token,
credential, path or message text: the App shows it as untrusted plain text.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

V = 1
METADATA_KEY = "sb_host_status"
MAX_BYTES = 16 * 1024  # the bus's metadata cap

STATES = ("online", "paused", "draining", "needs-sign-in", "needs-fleet", "updating", "error")
PROBLEMS = {  # code -> the one plain sentence the App shows
    "self-check-failed": "The host's installed code doesn't match the signed release it came from, or Python wasn't "
                         "started isolated: an operator should check this host.",
    "channel-missing": "The host's channel is missing on the bus, so no tasks can arrive.",
    "fleet-unavailable": "The kept signed fleet list failed its check: no coordinator is trusted until it refreshes.",
    "bus-unreachable": "The host cannot reach StruggleBus; running workers carry on.",
    "engine-missing": "No agent engine (Copilot CLI or Claude Code) is installed and usable on this host.",
    "engine-update-interrupted": "The machine's update of the agent programs stopped part-way; the host takes no new "
                                 "tasks until the updater runs again and checks them.",
    "sign-in-needed": "An agent engine needs signing in as the host's account.",
    "identity-retire-failed": "A finished worker's bus identity could not be retired; the host tries again.",
    "identity-retire-unconfirmed": "The bus did not confirm a finished worker's identity was retired (unknown, or another "
                                   "service principal's): an operator should check it.",
    "rolled-back": "The last update failed its checks and was rolled back; the previous version is running.",
    "update-failed": "The last update could not be applied.",
    "release-source-unreachable": "The host cannot reach its release source, so it stays on its current version.",
    "release-redirect-refused": "The installed release names a release source outside this host's allowed remotes; "
                                "the host ignores it and updates from its fleet repository.",
    "openbao-unreachable": "The host cannot reach OpenBao for its secrets; it takes no new tasks until it can.",
    "leaf-expiring": "The host's leaf certificate is close to expiring and its renewal is failing.",
    "disk-low": "Disk space on the workers' drive is below the safe limit.",
    "memory-high": "Not enough memory free for another worker; no new tasks until more is free.",
    "limits-cannot-admit": "By estimate, this machine cannot run a worker at its memory settings; they need changing.",
    "github-token-expired": "The GitHub token this host uses has expired; send it a new one from the App.",
}
WARNINGS = ("not-dedicated", "isolation-weak", "claude-token-old",  # claude-token-old: rotate it (section 4a, 335 days)
            "events-refused",  # events the bus refused are kept (hostevents.Park) until a bus takes them
            "github-token-expiring")  # the sealed GitHub token expires within 14 days: send a new one (B-01 piece 2)
# v2: how each task this host process has ended so far ended (state.TERMINAL), always all seven, in this order.
COPILOT_AUTHS = ("device", "token", "none")
TASK_OUTCOMES = ("finished", "failed", "timed-out", "interrupted", "refused", "yielded", "cancelled")
# v2 fields the bus returns to an admin (operator grant) only (u64-security, #humans 28828; bus-dev 28832): the
# Windows account and its weaknesses map the weakest machine, and a host's channel may be private.
ADMIN_ONLY = (("account",), ("dedicated",), ("warnings",), ("bus", "channel"), ("bus", "channel_state"),
              ("sign_in",), ("sign_in_key",), ("claude_token_since",),  # section 4a
              ("github_token_since",), ("github_token_expires",),  # the sealed GitHub token (B-01 piece 2)
              ("copilot_auth",),  # which sign-in Copilot uses here (B-93): device, token or none
              ("signers",), ("signers_total",),
              ("limits",), ("problem_detail",), ("tools",))  # operator-only (prox-manager #humans-work 30397/30405)  # the keys this host pins, so the App can warn on a difference


@dataclass
class Facts:
    """What the host knows about itself right now, gathered by Host.status_facts()."""
    host: str
    agent: str
    version: str
    serial: int
    started_at: float
    interval_s: int
    reported_state: str            # Host.reported_state(): idle, running, claimed, paused(...), draining, maintenance, stopped
    account: str
    dedicated: bool
    engines: list[dict]            # name, version, signed_in (bool or None), default (bool)
    busy: int
    max_workers: int
    claiming: int
    held_clones: int
    outbox: int
    fleet: dict                    # source, serial, coordinators, state
    listed_in_fleet: bool          # False only when a signed fleet is in use and does not list this host
    update: dict | None = None     # version, when
    last_command: dict | None = None
    bus_ok: bool = True
    channel_ok: bool = True
    openbao_ok: bool | None = None  # None: OpenBao not used
    leaf_expiring: bool = False
    rolled_back: bool = False
    resource_problem: str | None = None  # "disk-low", "memory-high", or None
    resource_detail: dict | None = None  # the figures behind memory-high (memory_text), from this host's own sample
    limits: dict | None = None           # the limits in use, for the App (capacity; bus first, NEWER_FIELDS)
    tools: dict | None = None            # B-106: what the machine's updater installed from the signed tool list
    limits_cannot_admit: dict | None = None  # these limits could never admit a first worker here (capacity)
    isolation_weak: bool = False
    engine_update_interrupted: bool = False  # the machine's engine updater died part-way (engineupdate)
    self_check_failed: bool = False          # B-104: wh.py's check of the installed code failed (selfcheck)
    self_check_refuses: bool = False         # ... and it is enforced: the host takes no work
    identity_retire_failed: bool = False     # a finished worker's identity could not be retired (host.identity_idle_tick)
    identity_retire_unconfirmed: bool = False  # the bus answered 404: no proof the credential is revoked
    extra_warnings: list[str] = field(default_factory=list)
    release_source: str = "fleet"      # update.Where.label(): "fleet", or the release repository#folder
    release_unreachable: bool = False
    release_redirect_refused: bool = False
    # v2 only (the Hosts dashboard): what the desktop panel shows.
    running: list[dict] = field(default_factory=list)  # per worker: slot, engine, model, minutes (never a task id)
    machine: dict = field(default_factory=dict)        # cpu_pct, ram_free_gb, disk_free_gb, commit_pct (None: unmeasured)
    bus_state: str = "unknown"                         # ok, down, unknown
    channel: str = ""
    channel_state: str = "unknown"                     # ok, missing, unknown
    model: str = ""                                    # the default model
    ghcp_ok: bool | None = None                        # the last Copilot CLI update worked (None: not tried)
    tasks: dict = field(default_factory=dict)          # outcome -> count since started_at (TASK_OUTCOMES)
    pwsh: str | None = None                            # PowerShell 7's version (a zip install Wazuh can't see)
    sign_in: dict | None = None                        # section 4a: the sign-in in progress or just ended (signin.py)
    sign_in_key: dict | None = None                    # section 4a: this host's X25519 public key and its fingerprint
    claude_token_since: str | None = None              # section 4a: the date the sealed Claude token arrived
    claude_token_old: bool = False                     # ... 335 days or more ago: rotate it
    github_token_since: str | None = None              # the date the sealed GitHub token arrived (B-01 piece 2)
    github_token_expires: str | None = None            # ... and the date it expires, as GitHub says
    github_token_state: str | None = None              # "expired", "expiring" (14 days) or None
    copilot_auth: str | None = None                    # B-93: "device", "token" or "none"
    signers_serial: int | None = None                  # B-121 3a: the signers document SYSTEM applied on this PC
    signers: list[dict] | None = None                  # the pinned allowed_signers: fingerprint, key type, namespaces
    signers_total: int | None = None                   # every non-comment line in that file, parsed or not


def state_of(f: Facts) -> str:
    """The App's one-word state; the first that applies wins."""
    if f.reported_state == "maintenance" or (f.update or {}).get("applying"):
        return "updating"
    if f.fleet.get("state") == "unavailable" or not f.channel_ok or f.self_check_refuses:
        return "error"
    if not any(e.get("usable", True) for e in f.engines) or not f.engines:
        return "needs-sign-in"
    if not f.listed_in_fleet:
        return "needs-fleet"
    if f.reported_state == "draining":
        return "draining"
    if f.reported_state.startswith("paused"):
        return "paused"
    return "online"


def problem_of(f: Facts) -> str | None:
    """The most important current problem's code, or None."""
    if f.self_check_failed:
        return "self-check-failed"
    if not f.channel_ok:
        return "channel-missing"
    if f.fleet.get("state") == "unavailable":
        return "fleet-unavailable"
    if f.engine_update_interrupted:
        return "engine-update-interrupted"
    if not f.bus_ok:
        return "bus-unreachable"
    if not f.engines:
        return "engine-missing"
    if not any(e.get("usable", True) for e in f.engines):
        return "sign-in-needed"
    if f.rolled_back:
        return "rolled-back"
    if f.release_redirect_refused:
        return "release-redirect-refused"
    if f.release_unreachable:
        return "release-source-unreachable"
    if f.openbao_ok is False:
        return "openbao-unreachable"
    if f.leaf_expiring:
        return "leaf-expiring"
    if f.identity_retire_unconfirmed:
        return "identity-retire-unconfirmed"
    if f.identity_retire_failed:
        return "identity-retire-failed"
    if f.github_token_state == "expired":
        return "github-token-expired"
    if f.limits_cannot_admit:
        return "limits-cannot-admit"
    return f.resource_problem


def warnings_of(f: Facts) -> list[str]:
    out = []
    if not f.dedicated:
        out.append("not-dedicated")
    if f.isolation_weak:
        out.append("isolation-weak")
    if f.claude_token_old:
        out.append("claude-token-old")
    if f.github_token_state == "expiring":
        out.append("github-token-expiring")
    return out + [w for w in f.extra_warnings if w in WARNINGS and w not in out]


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def build(f: Facts) -> dict:
    """The v1 status object (docs/app-host-integration.md section 1)."""
    problem = problem_of(f)
    return {
        "v": V,
        "host": f.host,
        "agent": f.agent,
        "version": f.version,
        "serial": f.serial,
        "started_at": iso(f.started_at),
        "interval_s": int(f.interval_s),
        "state": state_of(f),
        "account": f.account,
        "dedicated": bool(f.dedicated),
        "engines": [{k: e.get(k) for k in ("name", "version", "signed_in", "default")} for e in f.engines],
        "workers": {"busy": f.busy, "max": f.max_workers, "claiming": f.claiming},
        "held_clones": f.held_clones,
        "outbox": f.outbox,
        "fleet": {k: f.fleet.get(k) for k in ("source", "serial", "coordinators", "state")},
        "update": f.update and {k: f.update.get(k) for k in ("version", "when")},
        "release": {"source": f.release_source, "serial": f.serial},  # security review rule (e): a source change is alerted
        "last_command": f.last_command,
        "problem": None if problem is None else {"code": problem, "text": PROBLEMS[problem]},
        "warnings": warnings_of(f),
    }


MACHINE = ("cpu_pct", "ram_free_gb", "disk_free_gb", "commit_pct")
PWSH_RE = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,5}(?:[-.][0-9A-Za-z.]{1,16})?")  # at most 32


# Per running row (B-101, bus B-101a): the exact task, so the App's Stop names it and the host can match it. Each present
# only when well-formed; a bus that doesn't know them yet gets the rows without them (without_newer). for_device takes
# out the task id and start time (ROW_DEVICE_HIDDEN): with the worker's name, already public on the bus, they are a stop
# command's target (bus B-149a).
ROW_ADMIN_ONLY = ("task_id", "worker", "launched_at")
ROW_DEVICE_HIDDEN = ("task_id", "launched_at")
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_WORKER_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _running_row(r: dict) -> dict:
    row = {"slot": str(r.get("slot", "?")), "engine": str(r.get("engine", "?")), "model": str(r.get("model", "?")),
           "minutes": int(r.get("minutes", 0))}
    if isinstance(r.get("task_id"), str) and _UUID_RE.fullmatch(r["task_id"]):
        row["task_id"] = r["task_id"]
    if isinstance(r.get("worker"), str) and _WORKER_RE.fullmatch(r["worker"]):
        row["worker"] = r["worker"]
    if type(r.get("launched_at")) is int and 1 <= r["launched_at"] <= 9_999_999_999:
        row["launched_at"] = r["launched_at"]
    return row


def _rows(snapshot: dict) -> list:
    rows = (snapshot.get("workers") or {}).get("running")
    return rows if isinstance(rows, list) else []


def build_v2(f: Facts) -> dict:
    """The v2 snapshot for the bus's status API (section 1a): v1, plus worker rows, machine, bus and task totals."""
    s = build(f)
    s["v"] = 2
    s["workers"]["running"] = [_running_row(r) for r in f.running]
    s["machine"] = {k: (None if f.machine.get(k) is None else round(float(f.machine[k]), 1)) for k in MACHINE}
    s["bus"] = {"state": f.bus_state, "channel": f.channel, "channel_state": f.channel_state}
    s["model"] = f.model
    s["ghcp_ok"] = f.ghcp_ok
    s["tasks"] = {k: int(f.tasks.get(k, 0)) for k in TASK_OUTCOMES}
    # pwsh: added after v2 was agreed (u64-security, #humans 28927; bus-dev 28936): the bus accepts it with or
    # without, so hosts and buses can be updated in either order. Not in the history sample.
    s["pwsh"] = f.pwsh if f.pwsh and PWSH_RE.fullmatch(f.pwsh) else None
    # sign_in (section 4a): admin-only, and ABSENT unless a sign-in was asked for, so a bus that doesn't know it yet
    # sees nothing new until an App sends a sign-in command. Never in the v1 status, the heartbeat or a history sample.
    if f.sign_in:
        s["sign_in"] = sign_in_field(f.sign_in)
    # sign_in_key and claude_token_since (section 4a): admin-only, present once there is a key / a token. Unlike
    # sign_in they are sent routinely, so a host release carrying them waits for a bus that accepts them.
    key = f.sign_in_key or {}
    if B64_KEY_RE.fullmatch(str(key.get("x25519", ""))) and FINGERPRINT_RE.fullmatch(str(key.get("fingerprint", ""))):
        s["sign_in_key"] = {"x25519": key["x25519"], "fingerprint": key["fingerprint"]}
    if f.claude_token_since and DATE_RE.fullmatch(f.claude_token_since):
        s["claude_token_since"] = f.claude_token_since
    # The sealed GitHub token's dates (B-01 piece 2): admin-only, present once there is one. The bus has taken them
    # since 0.2.77 (PR 139); never the token itself.
    for key in ("github_token_since", "github_token_expires"):
        value = getattr(f, key)
        if value and DATE_RE.fullmatch(value):
            s[key] = value
    # Which sign-in Copilot uses here (B-93, u64-security 30751/30758): its own device sign-in, the sealed token, or
    # none. Admin-only, and bus first (NEWER_FIELDS).
    if f.copilot_auth in COPILOT_AUTHS:
        s["copilot_auth"] = f.copilot_auth
    # signers_serial (B-121 phase 3a, 37920): the serial of the site's signers document that this PC's SYSTEM updater
    # has applied, so the App counts "PCs on signers N". Absent until one is (January). Bus first (NEWER_FIELDS).
    if type(f.signers_serial) is int and 1 <= f.signers_serial <= 2 ** 53 - 1:
        s["signers_serial"] = f.signers_serial
    # signers (u64-security, #humans 29197 item 4): what THIS host trusts, so the App can warn when its own signer set
    # and a host's differ (a backup key registered after the host was installed reaches it only by a re-pin). Only
    # the fingerprint, key type and namespaces of each pinned line; never the key or its name. Admin-only.
    if f.signers is not None:
        s["signers"] = [{"fingerprint": x["fingerprint"], "key_type": x["key_type"], "namespaces": x["namespaces"]}
                        for x in f.signers[:MAX_SIGNERS]
                        if FINGERPRINT_RE.fullmatch(str(x.get("fingerprint", "")))
                        and KEY_TYPE_RE.fullmatch(str(x.get("key_type", "")))
                        and NAMESPACES_RE.fullmatch(str(x.get("namespaces", "")))]
        # The list is capped and an unparseable line is left out, so the count of every line the file holds goes
        # beside it: the App warns when it differs from the list (an extra trusted key must never look identical;
        # u64-security, #humans 29227).
        if isinstance(f.signers_total, int) and f.signers_total >= 0:
            s["signers_total"] = min(f.signers_total, 1000)
    # limits (bus-dev 30371): the limits this host is using and where each came from, so the App shows them. In
    # NEWER_FIELDS: a bus older than 0.2.78 refuses it, and the host then sends the snapshot without it.
    lim = limits_field(f.limits)
    if lim:
        s["limits"] = lim
    # tools (B-106, bus 0.2.83): what the machine's updater installed from the site's signed tool list, and what it
    # couldn't. Operator-only, in NEWER_FIELDS like limits.
    tl = tools_field(f.tools)
    if tl is not None:
        s["tools"] = tl
    # problem_detail: the problem in a person's words WITH this host's figures (its memory and settings). Operator-only,
    # so the figures never reach a non-admin reader through problem.text, which stays the fixed sentence (prox-manager
    # 30405). Present only when there is something more to say than the fixed sentence.
    if s.get("problem"):
        detail = problem_text(s["problem"]["code"], f)
        if detail != PROBLEMS[s["problem"]["code"]]:
            s["problem_detail"] = detail
    return s


LIMIT_PROFILES = ("under-12gb", "12-24gb", "24-60gb", "60-96gb", "96gb-up")
LIMIT_KEYS = ("max_workers", "worker_commit_gb", "min_free_ram_gb", "guard_free_gb")


TOOL_KINDS = ("psgallery", "wheel")
MAX_TOOL_ROWS = 200
_TOOL_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")
_TOOL_VERSION_RE = re.compile(r"[A-Za-z0-9.+_-]{1,64}")
_TOOL_SHA_RE = re.compile(r"[0-9a-f]{16}")
_TOOL_REASON_RE = re.compile(r"(?=.{1,64}\Z)[a-z0-9]+(?:-[a-z0-9]+)*")


def tools_field(raw: dict | None) -> dict | None:
    """Pure: the status's tools (B-106) in the bus's exact forms (bus host_status.py "tools"): serial, installed rows
    of kind, name, version and the artifact hash's first 16 hex, failed rows of name and a reason code. A row that
    doesn't fit is left out rather than sent, so one odd name never costs the whole snapshot (a version with "!" is
    allowed on the list but not in the status). None when the updater reported no tools section."""
    if not isinstance(raw, dict):
        return None
    serial = raw.get("serial")
    installed, failed = [], []
    for r in raw.get("installed") or []:
        if (isinstance(r, dict) and r.get("kind") in TOOL_KINDS and isinstance(r.get("name"), str)
                and _TOOL_NAME_RE.fullmatch(r["name"]) and isinstance(r.get("version"), str)
                and _TOOL_VERSION_RE.fullmatch(r["version"]) and isinstance(r.get("sha256"), str)
                and _TOOL_SHA_RE.fullmatch(r["sha256"][:16])):
            installed.append({"kind": r["kind"], "name": r["name"], "version": r["version"], "sha256": r["sha256"][:16]})
    for r in raw.get("failed") or []:
        if (isinstance(r, dict) and isinstance(r.get("name"), str) and _TOOL_NAME_RE.fullmatch(r["name"])
                and isinstance(r.get("reason"), str) and _TOOL_REASON_RE.fullmatch(r["reason"])):
            failed.append({"name": r["name"], "reason": r["reason"]})
    return {"serial": serial if type(serial) is int and 0 <= serial < 2 ** 53 else 0,
            "installed": installed[:MAX_TOOL_ROWS], "failed": failed[:MAX_TOOL_ROWS]}


def limits_field(lim: dict | None) -> dict | None:
    """Pure: the status's limits, within the bounds the bus accepts (bus-dev 30371); a value out of bounds is left out
    rather than sent, so one bad figure never costs the whole snapshot."""
    if not lim:
        return None

    def num(v, lo, hi):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi

    out: dict = {}
    if isinstance(lim.get("max_workers"), int) and not isinstance(lim["max_workers"], bool) \
            and 1 <= lim["max_workers"] <= 256:
        out["max_workers"] = lim["max_workers"]
    for k in ("worker_commit_gb", "min_free_ram_gb", "guard_free_gb"):
        if num(lim.get(k), 0, 1024):
            out[k] = round(float(lim[k]), 1)
    for k in ("max_commit_pct", "guard_commit_pct"):
        if num(lim.get(k), 1, 100):
            out[k] = round(float(lim[k]), 1)
    if num(lim.get("installed_gb"), 0, 65536):
        out["installed_gb"] = round(float(lim["installed_gb"]), 1)
    if lim.get("profile") in LIMIT_PROFILES:
        out["profile"] = lim["profile"]
    chosen = {k: v for k, v in (lim.get("chosen") or {}).items() if k in LIMIT_KEYS and v in ("table", "config", "migrated")}
    if chosen:
        out["chosen"] = chosen
    return out or None


def memory_text(d: dict) -> str | None:
    """Pure: why this host takes no task for memory, in a person's words and with its own figures (bus-dev 30365:
    "Committed memory is above the safe limit" sent everyone the wrong way for an hour). None if a figure is missing."""
    try:
        reserve = float(d["reserve_gb"])
        if d.get("rule") == "ram":
            free, floor = float(d["free_gb"]), float(d["floor_gb"])
            return (f"Not enough free memory for another worker: {free:.1f} GB free, {reserve:g} GB reserved per worker, "
                    f"and {floor:g} GB must stay free ({free - reserve:.1f} GB would be left).")
        if d.get("rule") == "commit":
            pct, limit = float(d["commit_pct"]), float(d["limit_pct"])
            used, total = float(d["committed_gb"]), float(d["commit_limit_gb"])
            return (f"Another worker would take committed memory to {pct:.0f}% ({limit:g}% allowed): {used:.1f} of "
                    f"{total:.1f} GB committed, {reserve:g} GB reserved per worker.")
    except (KeyError, TypeError, ValueError):
        return None
    return None


def cannot_admit_text(d: dict) -> str | None:
    """Pure: the limits-cannot-admit sentence with its figures and the settings that would fit (bus-dev 30385)."""
    try:
        return (f"By estimate, this machine cannot run a worker at its settings: {float(d['installed_gb']):g} GB "
                f"installed, about {float(d.get('idle_gb', 3)):g} GB used by Windows at idle, "
                f"{float(d['reserve_gb']):g} GB reserved per worker, {float(d['floor_gb']):g} GB to stay free. "
                f"Settings that fit: {float(d['fits_reserve_gb']):g} GB per worker, {float(d['fits_floor_gb']):g} GB free.")
    except (KeyError, TypeError, ValueError):
        return None


def problem_text(problem: str, f: Facts) -> str:
    """The problem's sentence: its fixed text, or for memory-high the figures behind it when the host has them."""
    if problem == "limits-cannot-admit" and f.limits_cannot_admit:
        text = cannot_admit_text(f.limits_cannot_admit)
        if text and len(text) <= 256:
            return text
    if problem == "memory-high" and f.resource_detail:
        text = memory_text(f.resource_detail)
        if text and len(text) <= 256:
            return text
    return PROBLEMS[problem]


MAX_SIGNERS = 16
KEY_TYPE_RE = re.compile(r"[a-z0-9@.-]{1,48}")
NAMESPACES_RE = re.compile(r"[a-z0-9-]{0,64}(?:,[a-z0-9-]{1,64}){0,7}")


B64_KEY_RE = re.compile(r"[A-Za-z0-9+/]{43}=")             # base64 of 32 bytes
FINGERPRINT_RE = re.compile(r"SHA256:[A-Za-z0-9+/]{43}")   # unpadded base64 of SHA-256
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


SIGN_IN_STATES = ("starting", "code", "done", "failed")
SIGN_IN_CODE_RE = re.compile(r"[A-Z0-9]{4}-[A-Z0-9]{4}")


def sign_in_field(raw: dict) -> dict:
    """The status's sign_in, built from known keys only: a code only in state "code" and only in GitHub's form."""
    out = {"nonce": str(raw.get("nonce", "")), "tool": str(raw.get("tool", "")), "state": raw.get("state")}
    if out["state"] not in SIGN_IN_STATES:
        out["state"] = "failed"
    if out["state"] == "code" and SIGN_IN_CODE_RE.fullmatch(str(raw.get("code", ""))):
        out["code"], out["expires_at"] = raw["code"], str(raw.get("expires_at", ""))
    if out["state"] == "failed":
        out["reason"] = raw.get("reason")
    return out


# Admin-only fields added after the v2 schema the bus first shipped (section 4a, and the pinned signers). A bus that
# doesn't know one refuses the whole snapshot (400), so the host leaves them out for an hour and offers them again.
NEWER_FIELDS = ("sign_in", "sign_in_key", "claude_token_since", "signers", "signers_total", "limits",
                "problem_detail", "copilot_auth", "tools", "signers_serial")


def has_newer(snapshot: dict) -> bool:
    return any(k in snapshot for k in NEWER_FIELDS) or any(
        k in row for row in _rows(snapshot) if isinstance(row, dict) for k in ROW_ADMIN_ONLY)


def without_newer(snapshot: dict) -> dict:
    out = {k: v for k, v in snapshot.items() if k not in NEWER_FIELDS}
    if _rows(out):
        out = json.loads(json.dumps(out))
        out["workers"]["running"] = [{k: v for k, v in row.items() if k not in ROW_ADMIN_ONLY}
                                     for row in _rows(out) if isinstance(row, dict)]
    return out


def for_device(snapshot: dict) -> dict:
    """What the bus returns to a signed-in App device without the operator grant: the snapshot less ADMIN_ONLY."""
    out = json.loads(json.dumps(snapshot))
    for path in ADMIN_ONLY:
        parent = out
        for key in path[:-1]:
            parent = parent.get(key) or {}
        parent.pop(path[-1], None)
    for row in _rows(out):
        for key in ROW_DEVICE_HIDDEN:
            if isinstance(row, dict):
                row.pop(key, None)
    return out


def sample(snapshot: dict, received_at: str) -> dict:
    """One point of the bus's 12-hour history (bus-dev, 28832): only the figures a chart needs, about 200 bytes.
    received_at is the bus's own clock, never the host's."""
    return {"received_at": received_at, "state": snapshot["state"],
            "workers": {"busy": snapshot["workers"]["busy"], "max": snapshot["workers"]["max"]},
            "machine": dict(snapshot["machine"]), "outbox": snapshot["outbox"],
            "held_clones": snapshot["held_clones"], "tasks": dict(snapshot["tasks"])}


def body(snapshot: dict) -> dict:
    """The POST body, refused (ValueError) past 16 KB, the bus's cap."""
    if len(json.dumps(snapshot, separators=(",", ":")).encode()) > MAX_BYTES:
        raise ValueError("status snapshot over 16 KB")
    return snapshot


def metadata(status: dict) -> dict:
    """The message metadata: {"sb_host_status": status}, refused (ValueError) past the bus's 16 KB cap."""
    meta = {METADATA_KEY: status}
    if len(json.dumps(meta, separators=(",", ":")).encode()) > MAX_BYTES:
        raise ValueError("status metadata over 16 KB")
    return meta


def change_key(status: dict) -> tuple:
    """What, when it changes, is posted at once rather than at the next heartbeat."""
    return (status["state"], tuple(status["warnings"]), (status["problem"] or {}).get("code"),
            (status["update"] or {}).get("version"), json.dumps(status["last_command"], sort_keys=True),
            tuple((e["name"], e["signed_in"]) for e in status["engines"]), status["fleet"].get("serial"),
            status["release"]["source"], json.dumps(status.get("sign_in"), sort_keys=True))
