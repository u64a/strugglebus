"""The reference verifier for signers documents (B-121 phase 3; design/B-121-phase3-keys-per-human.md section 4,
with the formats bus-dev fixed in strugglebus-work 37924). Test-only: it decides each case in contracts/signers/, so
the host's SYSTEM updater, the bus and the App build against the same answers. It changes nothing; it says what a PC
in `state` does with one document.

The order of the checks (contracts/signers/README.md):
1. size, then the count of `[[signer]]` tables, before anything is parsed (64 KB, 32 signers);
2. the signatures: at most 4 armoured blocks, nothing but whitespace between them; each block on its own,
   `ssh-keygen -Y verify` in `strugglebus-signers` against the state's applied lines at the state's `now` (so a
   cooling key's `valid-after` refuses it), then the hardware-key rule (sk-ssh-ed25519, touch and PIN). A block that
   doesn't verify counts for nothing; if none verifies, the document is refused. A block that verifies without touch
   and PIN refuses the document;
3. strict TOML (a duplicate key refuses the whole document), then its `kind`, required: `signers` or `cancel`;
4. a cancellation: it must name the pending change by serial and sha256; signed by a key the change would remove,
   the PC is contested;
5. a signers document: its shape (rule 4), its serial, the floor, then who signed it: two humans, counted from the
   applied list, apply now; otherwise it waits 24 hours from first seen, and a contested PC refuses it.

Each refusal also carries `reason`, the host's `signers-refused` code for it (sbworkerhost-project, 37920).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
import subprocess
import tomllib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from workerhost import signing

NS_SIGNERS = "strugglebus-signers"
FLOOR = ("strugglebus-fleet", "strugglebus-host-command", "strugglebus-signers")
NAMESPACES = frozenset(FLOOR + ("strugglebus-tools",))
RELEASE_PRINCIPAL, NS_RELEASE = "release", "strugglebus-release"
SK_ED25519 = "sk-ssh-ed25519@openssh.com"
MAX_DOC_BYTES, MAX_SIGNERS = 64 * 1024, 32
MAX_SIG_BYTES, MAX_SIG_BLOCKS = 4096, 4  # the bus's one signature field per document (37924)
WAIT = timedelta(hours=24)
HUMAN_RE = re.compile(r"[0-9a-z]+(?:-[0-9a-z]+)*")  # the bus's name rule (bus/src/strugglebus/store/_humans.py)
MAX_HUMAN = 64
SIGNER_TABLE = re.compile(rb"^[ \t]*\[\[[ \t]*signer[ \t]*\]\]", re.M)
SIG_BLOCK = re.compile(rb"-----BEGIN SSH SIGNATURE-----\r?\n[A-Za-z0-9+/=\r\n]+?-----END SSH SIGNATURE-----\r?\n?")
SHA256_HEX = re.compile(r"[0-9a-f]{64}")
VALID_AFTER = re.compile(r'(?:^|,)valid-after="(\d{14})Z"')
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# Each refusal's `signers-refused` reason on the host (37920's fixed list).
REASONS = {
    "too-large": "too-large", "too-many-signers": "too-many-signers", "toml-invalid": "toml-invalid",
    "duplicate-key": "duplicate-key", "serial-not-rising": "serial-not-rising",
    "bad-signature": "signature-invalid", "sk-no-pin": "signature-invalid",
    "not-sk-ed25519": "key-type", "bad-namespace": "namespace", "release-forbidden": "release-key",
    "key-listed-twice": "key-twice", "key-two-humans": "key-twice", "bad-human-name": "human-name",
    "below-floor": "floor", "bad-cancel": "cancel-mismatch", "contested": "contested",
}


@dataclass(frozen=True)
class Decision:
    outcome: str
    reason: str | None = None         # a refusal: the host's signers-refused code
    apply_at: str | None = None       # pending: first seen + 24 hours
    namespace: str | None = None      # below-floor: the namespace left without a key valid now
    valid_after: dict[str, str] = field(default_factory=dict)  # apply: each added key's fingerprint -> when it may sign

    def as_expected(self) -> dict:
        """The shape expected.json gives each case."""
        out: dict = {"outcome": self.outcome}
        for name in ("reason", "apply_at", "namespace", "valid_after"):
            if getattr(self, name):
                out[name] = getattr(self, name)
        return out


def refuse(outcome: str, namespace: str | None = None) -> Decision:
    return Decision(outcome, reason=REASONS[outcome], namespace=namespace)


def parse_time(text: str) -> datetime:
    return datetime.strptime(text, TIME_FORMAT).replace(tzinfo=UTC)


def show_time(t: datetime) -> str:
    return t.strftime(TIME_FORMAT)


def sk_blob(key: object) -> bytes | None:
    """The key's blob if `key` is exactly "sk-ssh-ed25519@openssh.com <base64>" and the blob is one, else None."""
    if not isinstance(key, str):
        return None
    parts = key.split(" ")
    if len(parts) != 2 or parts[0] != SK_ED25519:
        return None
    try:
        blob = base64.b64decode(parts[1], validate=True)
    except (ValueError, binascii.Error):
        return None
    fields, rest = [], blob
    for _ in range(3):
        if len(rest) < 4 or len(rest) < 4 + int.from_bytes(rest[:4], "big"):
            return None
        n = int.from_bytes(rest[:4], "big")
        fields.append(rest[4:4 + n])
        rest = rest[4 + n:]
    if rest or fields[0] != SK_ED25519.encode("ascii") or len(fields[1]) != 32 or not fields[2]:
        return None
    return blob


def fingerprint(blob: bytes) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")


def applied_keys(allowed_signers: str) -> dict[bytes, datetime | None]:
    """Each applied key's blob, with its valid-after (None: valid since it was applied)."""
    out: dict[bytes, datetime | None] = {}
    for line in allowed_signers.splitlines():
        tokens = line.split()
        if len(tokens) < 4 or tokens[0].startswith("#"):
            continue
        found = VALID_AFTER.search(tokens[1])
        after = datetime.strptime(found.group(1), "%Y%m%d%H%M%S").replace(tzinfo=UTC) if found else None
        out[base64.b64decode(tokens[3], validate=True)] = after
    return out


def sig_blocks(sig: bytes) -> list[bytes] | None:
    """The armoured blocks, if the file is 1 to 4 of them with nothing but whitespace around them, else None."""
    blocks = SIG_BLOCK.findall(sig)
    if len(sig) > MAX_SIG_BYTES or not 1 <= len(blocks) <= MAX_SIG_BLOCKS or SIG_BLOCK.sub(b"", sig).strip():
        return None
    return blocks


def decide(doc: bytes, sig: bytes, state: dict, ssh_keygen: str, workdir: Path) -> Decision:
    """What the PC in `state` does with `doc` and its `.sig`."""
    if len(doc) > MAX_DOC_BYTES:
        return refuse("too-large")
    if len(SIGNER_TABLE.findall(doc)) > MAX_SIGNERS:
        return refuse("too-many-signers")
    now = parse_time(state["now"])
    signed = _signed_by(doc, sig, state, now, ssh_keygen, workdir)
    if isinstance(signed, str):
        return refuse(signed)
    try:
        parsed = tomllib.loads(doc.decode("utf-8"))
    except UnicodeDecodeError:
        return refuse("toml-invalid")
    except tomllib.TOMLDecodeError as e:
        duplicate = str(e).startswith(("Cannot overwrite a value", "Cannot declare"))
        return refuse("duplicate-key" if duplicate else "toml-invalid")
    if parsed.get("kind") == "cancel":
        return _cancel(parsed, signed, state)
    if parsed.get("kind") == "signers":
        return _signers(doc, parsed, signed, state, now)
    return refuse("toml-invalid")  # no kind, or another: a cancel is never read as a signers document, nor the reverse


def _signed_by(doc: bytes, sig: bytes, state: dict, now: datetime, ssh_keygen: str,
               workdir: Path) -> dict[str, str] | str:
    """The keys whose signatures count (fingerprint -> the applied list's human), or the refusal."""
    blocks = sig_blocks(sig)
    if blocks is None:
        return "bad-signature"
    workdir.mkdir(parents=True, exist_ok=True)
    stem = workdir / f"signers-{uuid.uuid4().hex}"
    allowed, data = stem.with_suffix(".allowed"), stem.with_suffix(".data")
    allowed.write_bytes(state["allowed_signers"].encode("ascii"))
    data.write_bytes(doc)
    counted: dict[str, str] = {}
    try:
        principals = signing.principals_for(allowed, NS_SIGNERS)
        for i, block in enumerate(blocks):
            fp = _verify_block(block, allowed, data, principals, now, ssh_keygen, stem.with_suffix(f".{i}.sig"))
            if fp is None:
                continue
            if not signing.touch_and_pin(block):
                return "sk-no-pin"
            counted[fp] = state["humans"][fp]
    finally:
        for f in workdir.glob(f"{stem.name}.*"):
            f.unlink()
    return counted or "bad-signature"


def _verify_block(block: bytes, allowed: Path, data: Path, principals: list[str], now: datetime, ssh_keygen: str,
                  sig_file: Path) -> str | None:
    """The fingerprint of the applied key that made this block, as ssh-keygen says, or None. `-Overify-time` is the
    state's `now`, so `valid-after` is judged at that time, as the PC's own clock would at its `now`."""
    sig_file.write_bytes(block)
    for principal in principals:
        with open(data, "rb") as stdin:
            r = subprocess.run([ssh_keygen, "-Y", "verify", "-f", str(allowed), "-I", principal, "-n", NS_SIGNERS,
                                "-s", str(sig_file), f"-Overify-time={now.strftime('%Y%m%d%H%M%S')}Z"],
                               stdin=stdin, capture_output=True, timeout=60)
        out = r.stdout.decode("utf-8", "replace").strip()
        if r.returncode == 0 and out.startswith(f'Good "{NS_SIGNERS}" signature for {principal} with '):
            return next(t for t in out.split() if t.startswith("SHA256:"))
    return None


def _is_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


def _cancel(parsed: dict, signed: dict[str, str], state: dict) -> Decision:
    """Rule 3: a cancellation names the pending change exactly, with its own serial above it; signed by a key that
    change would remove, the PC can't tell the owner from the thief, so it's contested."""
    pending = state.get("pending")
    if (set(parsed) != {"kind", "serial", "cancels_serial", "cancels_sha256"} or not _is_int(parsed["serial"])
            or not _is_int(parsed["cancels_serial"]) or not isinstance(parsed["cancels_sha256"], str)
            or not SHA256_HEX.fullmatch(parsed["cancels_sha256"]) or parsed["serial"] <= parsed["cancels_serial"]
            or not pending or parsed["cancels_serial"] != pending["serial"]
            or parsed["cancels_sha256"] != pending["sha256"]):
        return refuse("bad-cancel")
    kept = {fingerprint(sk_blob(s["key"])) for s in pending["signers"]}
    return Decision("contested" if any(fp not in kept for fp in signed) else "cancelled")


def _shape(parsed: dict) -> str | None:
    """Rule 4's shape, or the refusal."""
    signers = parsed.get("signer")
    if (set(parsed) != {"kind", "serial", "signer"} or not _is_int(parsed["serial"]) or not isinstance(signers, list)
            or not all(isinstance(s, dict) and set(s) == {"human", "key", "namespaces"} and isinstance(s["human"], str)
                       and isinstance(s["namespaces"], list) and all(isinstance(n, str) for n in s["namespaces"])
                       for s in signers)):
        return "toml-invalid"
    if any(s["human"] == RELEASE_PRINCIPAL or NS_RELEASE in s["namespaces"] for s in signers):
        return "release-forbidden"
    if not all(1 <= len(s["human"]) <= MAX_HUMAN and HUMAN_RE.fullmatch(s["human"]) for s in signers):
        return "bad-human-name"
    if not all(s["namespaces"] and set(s["namespaces"]) <= NAMESPACES
               and len(set(s["namespaces"])) == len(s["namespaces"]) for s in signers):
        return "bad-namespace"
    if not all(sk_blob(s["key"]) for s in signers):
        return "not-sk-ed25519"
    owner: dict[bytes, str] = {}
    for s in signers:
        blob = sk_blob(s["key"])
        if blob in owner:
            return "key-listed-twice" if owner[blob] == s["human"] else "key-two-humans"
        owner[blob] = s["human"]
    return None


def _signers(doc: bytes, parsed: dict, signed: dict[str, str], state: dict, now: datetime) -> Decision:
    refused = _shape(parsed)
    if refused:
        return refuse(refused)
    pending = state.get("pending")
    same = bool(pending) and hashlib.sha256(doc).hexdigest() == pending["sha256"]
    if not same and (parsed["serial"] <= state["serial"] or (pending and parsed["serial"] <= pending["serial"])):
        return refuse("serial-not-rising")
    applied = applied_keys(state["allowed_signers"])
    for ns in FLOOR:  # rule 4: a key valid now (applied, not cooling) left in each
        if not any(ns in s["namespaces"] and sk_blob(s["key"]) in applied
                   and (applied[sk_blob(s["key"])] or now) <= now for s in parsed["signer"]):
            return refuse("below-floor", namespace=ns)
    if len(set(signed.values())) >= 2:  # rule 2: humans from the applied list, never the document's labels
        return _apply(parsed, applied, now)
    if state.get("contested"):  # rule 3: only two applied humans (or an admin re-pin) clear it
        return refuse("contested")
    first_seen = parse_time(pending["first_seen"]) if same else now
    if now >= first_seen + WAIT:
        return _apply(parsed, applied, now)
    return Decision("pending", apply_at=show_time(first_seen + WAIT))


def _apply(parsed: dict, applied: dict[bytes, datetime | None], now: datetime) -> Decision:
    """Rule 5: each key the document adds may sign only 24 hours after this PC applies it."""
    added = [sk_blob(s["key"]) for s in parsed["signer"] if sk_blob(s["key"]) not in applied]
    return Decision("apply", valid_after={fingerprint(b): show_time(now + WAIT) for b in added})
