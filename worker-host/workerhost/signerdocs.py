"""B-121 phase 3a: the site's signers document, CARRIED by the host for the machine's SYSTEM updater.

The host is never trusted with the verify, the write or the 24-hour timer (design B-121-phase3, section 3). It only:
- fetches the latest document the bus serves under the name `signers`, of either kind (bus-dev 37932), and drops its
  exact bytes as a request, <state>\\requests\\signers.toml and .sig, for Update-Engines.ps1 (step 1d), which decides
  everything itself against the admin-only allowed_signers;
- reads SYSTEM's record back: the applied serial (host status `signers_serial`) and its numbered outcomes, which it
  logs once each as host events (signers-pending, -applied, -cancelled, -contested, -refused; 37920).

With no document published (404), it drops nothing, and with no record there are no events: dormant until January.
"""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

BUS_PATH = "/api/site-documents/signers"
REQUEST, REQUEST_SIG = "signers.toml", "signers.toml.sig"
MAX_BYTES = 64 * 1024        # the bus's site-document cap, and SYSTEM's
MAX_SIG = 4096               # the bus's one signature field: 1 to 4 blocks (37924)
RECORD_MAX = 256 * 1024      # SYSTEM keeps at most 50 outcomes
SERIAL_MAX = 2 ** 53 - 1
CODE_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# The outcomes SYSTEM records, each with exactly these fields (the host event table, 37920).
OUTCOMES = {
    "signers-pending": ("serial", "human", "wait_minutes"),
    "signers-applied": ("serial",),
    "signers-cancelled": ("serial", "human"),
    "signers-contested": ("serial", "human"),
    "signers-refused": ("serial", "reason"),
}


def fetch(bus) -> tuple[bytes, bytes] | str:
    """The document's exact bytes and its signature file from the bus, or a reason: signers-missing (404: nothing
    published, the dormant case), fetch-failed, signers-invalid (over the caps). Nothing here is checked further:
    SYSTEM checks it."""
    try:
        status, doc = bus.call("GET", BUS_PATH)
    except (OSError, ValueError):
        return "fetch-failed"
    if status == 404:
        return "signers-missing"
    if status != 200 or not isinstance(doc, dict) or doc.get("name") != "signers":
        return "fetch-failed"
    body, sig = doc.get("body"), doc.get("signature")
    if not isinstance(body, str) or not isinstance(sig, str):
        return "fetch-failed"
    if len(body) > MAX_BYTES * 4 // 3 + 4 or len(sig) > MAX_SIG:
        return "signers-invalid"
    try:
        return base64.b64decode(body, validate=True), sig.encode("ascii")
    except (ValueError, UnicodeEncodeError):
        return "fetch-failed"


def drop(requests: Path, data: bytes, sig: bytes) -> bool:
    """Put the document where SYSTEM looks, if it isn't there already: each file written whole, then renamed. True
    when something changed."""
    doc, signature = requests / REQUEST, requests / REQUEST_SIG
    try:
        if doc.read_bytes() == data and signature.read_bytes() == sig:
            return False
    except OSError:
        pass
    requests.mkdir(parents=True, exist_ok=True)
    for path, content in ((signature, sig), (doc, data)):
        tmp = path.with_name(path.name + ".new")
        tmp.write_bytes(content)
        os.replace(tmp, path)
    return True


def _read_json(path: Path, cap: int):
    try:
        with open(path, "rb") as f:
            raw = f.read(cap + 1)
    except OSError:
        return None
    if len(raw) > cap:
        return None
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return None


def applied_serial(folder: Path) -> int | None:
    """The serial of the signers document SYSTEM has applied on this PC, or None (none yet: the dormant case)."""
    rec = _read_json(folder / "accepted-signers.json", 64 * 1024)
    serial = rec.get("serial") if isinstance(rec, dict) else None
    return serial if type(serial) is int and 1 <= serial <= SERIAL_MAX else None


def _valid(e) -> dict | None:
    """One recorded outcome as an event's fields, or None if it isn't one SYSTEM would write. SYSTEM's folder is
    admin-only, but nothing free-form leaves the host either way."""
    if not isinstance(e, dict) or e.get("type") not in OUTCOMES:
        return None
    out = {}
    for name in OUTCOMES[e["type"]]:
        v = e.get(name)
        if name == "serial" and not (type(v) is int and 0 <= v <= SERIAL_MAX):
            return None
        if name == "wait_minutes" and not (type(v) is int and 0 <= v <= 1440):
            return None
        if name in ("human", "reason") and not (isinstance(v, str) and len(v) <= 64 and CODE_RE.fullmatch(v)):
            return None
        out[name] = v
    return out


def outcomes_after(folder: Path, after: int) -> tuple[list[tuple[str, dict]], int]:
    """SYSTEM's outcomes numbered above `after`, oldest first, as (event type, fields), and the highest number seen.
    A record that can't be read gives none, and leaves `after` as it was."""
    rec = _read_json(folder / "record.json", RECORD_MAX)
    events = rec.get("events") if isinstance(rec, dict) else None
    if not isinstance(events, list):
        return [], after
    out, high = [], after
    for e in sorted((e for e in events if isinstance(e, dict) and type(e.get("n")) is int), key=lambda e: e["n"]):
        if e["n"] <= after:
            continue
        high = max(high, e["n"])
        fields = _valid(e)
        if fields is not None:
            out.append((e["type"], fields))
    return out, high
