r"""The machine's engine updater, as a dedicated host sees it (setup\Update-Engines.ps1; #humans 29443-29445).

On a host with its own standard account, the agent programs (Copilot CLI, Claude Code) are machine-wide and the
account can't update them, by design. A SYSTEM scheduled task does it in the window, from an admin-only folder:
C:\ProgramData\strugglebus\engine-update. The host only READS two files there:

- updating.json: present while the task works, and kept fresh as a heartbeat. Admission is CLOSED while it EXISTS,
  however old: only a run that finishes safely removes it (fail closed; prox-manager #humans 29453, u64-security
  29455). A stale heartbeat means the run that wrote it died mid-update: the host reports the problem
  engine-update-interrupted and stays closed until the updater runs again and recovers (no installer left running,
  every tool checked or restored from its backup).
- result.json: what the last run did, per tool. The host logs each new outcome once (tool-updated, or
  tool-update-failed with a reason), which become host events, and reports Copilot's state as ghcp_ok.

Both files are written only by administrators and SYSTEM, so a host can't fake its own update.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from . import selfcheck

STALE_SECONDS = 300  # the script beats every 30 s (setup\Update-Engines.ps1 $BeatSeconds); 10 missed beats = died
TOOLS = ("ghcp", "claude")
OUTCOMES = ("updated", "current", "failed", "not-installed")
TOOL_VERSION_RE = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}(?:-[0-9A-Za-z.]+)?")
REASON_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def folder() -> Path:
    return Path(selfcheck.program_data()) / "strugglebus" / "engine-update"  # never %ProgramData% (32593)


def marker_present(path: Path | None = None) -> bool:
    """Is the machine updating the engines, or did a run stop part-way? Either way admission is closed."""
    return (path or folder() / "updating.json").exists()


def marker_interrupted(path: Path | None = None, now: float | None = None) -> bool:
    """A marker whose heartbeat has stopped: the run that wrote it died before every tool was checked."""
    p = path or folder() / "updating.json"
    try:
        age = (time.time() if now is None else now) - p.stat().st_mtime
    except OSError:
        return False
    return age > STALE_SECONDS


def _version(value) -> str | None:
    return value if isinstance(value, str) and len(value) <= 32 and TOOL_VERSION_RE.fullmatch(value) else None


APP_CHECK_STATES = ("ok", "failed", "none")
APP_CHECK_REASONS = ("release-missing", "signature-invalid", "rolled-back", "reparse-point", "unreadable",
                     "tree-mismatch", "check-error")
APP_CHECK_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def read_app_check(path: Path | None = None) -> dict | None:
    """The machine's SYSTEM check of each dedicated host's code (B-104 part 2, P1; host-code-integrity.md 4.4):
    {"written_at": int, "hosts": {<home folder name>: {"state", "reason", "serial"}}}, keeping only what fits, or None.
    app-check.json is admin-only, written by the SYSTEM task from admin-only code, so the host's account can't change
    what it says; the host only reports it."""
    p = path or folder() / "app-check.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or type(raw.get("written_at")) is not int or not isinstance(raw.get("hosts"), dict):
        return None
    hosts = {}
    for name, h in raw["hosts"].items():
        if not isinstance(name, str) or not APP_CHECK_NAME_RE.fullmatch(name) or not isinstance(h, dict):
            continue
        state, reason, serial = h.get("state"), h.get("reason"), h.get("serial")
        if state not in APP_CHECK_STATES:
            continue
        hosts[name] = {"state": state, "reason": reason if reason in APP_CHECK_REASONS else None,
                       "serial": serial if type(serial) is int and 0 <= serial < 2 ** 31 else 0}
    return {"written_at": raw["written_at"], "hosts": hosts}


APPLY_OUTCOMES = ("applied", "apply-refused", "update-rolled-back", "update-failed", "restore-failed", "held-by-self")


def read_apply_record(path: Path | None = None) -> dict | None:
    """The machine's SYSTEM task's record of applying each dedicated host's release (B-104 part 2, P3a):
    {"written_at": int, "hosts": {<home folder name>: {"serial", "outcome", "reason", "at"}}}, keeping only what fits,
    or None. apply-record.json is admin-only; the host only reports it."""
    p = path or folder() / "apply-record.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("hosts"), dict):
        return None
    hosts = {}
    for name, h in raw["hosts"].items():
        if not isinstance(name, str) or not APP_CHECK_NAME_RE.fullmatch(name) or not isinstance(h, dict):
            continue
        serial, outcome, reason, at = h.get("serial"), h.get("outcome"), h.get("reason"), h.get("at")
        if type(serial) is not int or not 0 < serial < 2 ** 31 or outcome not in APPLY_OUTCOMES:
            continue
        hosts[name] = {"serial": serial, "outcome": outcome,
                       "reason": reason if isinstance(reason, str) and len(reason) <= 64 and REASON_RE.fullmatch(reason) else None,
                       "at": at if type(at) is int else 0}
    return {"written_at": raw.get("written_at") if type(raw.get("written_at")) is int else 0, "hosts": hosts}


def read_tools(path: Path | None = None) -> dict | None:
    """The `tools` section of the updater's last run (B-106): {"serial": int, "installed": [...], "failed": [...]} as
    the updater wrote it, or None. hoststatus.tools_field keeps only what fits the bus's forms. result.json is
    admin-only, written by the SYSTEM task; nothing here trusts it further than a status report."""
    p = path or folder() / "result.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    tools = raw.get("tools") if isinstance(raw, dict) else None
    return tools if isinstance(tools, dict) else None


def read_result(path: Path | None = None) -> dict | None:
    """The last run, as {"written_at": int, "results": [{tool, outcome, before, after, reason}]}, keeping only what
    fits the contract; None when there is no finished run to read."""
    p = path or folder() / "result.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("state") != "done" or type(raw.get("written_at")) is not int:
        return None
    results = []
    for r in raw.get("results") or []:
        if not isinstance(r, dict) or r.get("tool") not in TOOLS or r.get("outcome") not in OUTCOMES:
            continue
        reason = r.get("reason")
        results.append({"tool": r["tool"], "outcome": r["outcome"], "before": _version(r.get("before")),
                        "after": _version(r.get("after")),
                        "reason": reason if isinstance(reason, str) and len(reason) <= 64 and REASON_RE.fullmatch(reason)
                        else ("unknown" if r["outcome"] == "failed" else None)})
    return {"written_at": raw["written_at"], "results": results, "tool_events": tool_events(raw.get("tool_events")),
            "tools_dry_run": raw.get("tools_dry_run") is True}


TOOL_OUTCOMES = ("installed", "failed", "would-install")
TOOL_NAME_RE = re.compile(r"(?=.{1,64}\Z)[a-z0-9]+(?:-[a-z0-9]+)*")  # a PEP 503 name: the bus's `code` kind


def tool_events(raw) -> list[dict]:
    """The tool list's per-tool outcomes from the updater's run (B-106), each kept only in the forms the host's events
    carry: `tool` a normalised name, `outcome` installed | failed | would-install, `version` when it is an agent
    tool-version form, `reason` a code (unknown otherwise)."""
    out = []
    for e in raw if isinstance(raw, list) else []:
        if not isinstance(e, dict) or e.get("outcome") not in TOOL_OUTCOMES:
            continue
        tool = e.get("tool")
        if not isinstance(tool, str) or not TOOL_NAME_RE.fullmatch(tool):
            continue
        reason = e.get("reason")
        out.append({"tool": tool, "outcome": e["outcome"], "version": _version(e.get("version")),
                    "reason": reason if isinstance(reason, str) and len(reason) <= 64 and REASON_RE.fullmatch(reason)
                    else ("unknown" if e["outcome"] == "failed" else None)})
    return out
