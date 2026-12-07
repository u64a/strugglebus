"""Writes contracts/signers/ (B-121 phase 3, design/B-121-phase3-keys-per-human.md section 4), by hand:

    cd worker-host && python tests/make_signers_vectors.py

Every key is a throwaway hardware-key-shaped one (sksigner.SkKey, sk-ssh-ed25519, flags 0x05) from a random seed held
only in memory, so nobody holds a private half and no run makes the same keys twice: a new run changes every byte,
so paste the pins it prints into tests/vectors.py and the fingerprints into contracts/README.md. The outcomes below
are written here by hand, from the design; tests/test_signers_vectors.py checks the reference verifier agrees.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sksigner import SkKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # workerhost, for signers_reference
from signers_reference import REASONS  # noqa: E402  (a table of codes, not a decision)

OUT = Path(__file__).resolve().parents[2] / "contracts" / "signers"
NS_SIGNERS = "strugglebus-signers"
ALL = ["strugglebus-fleet", "strugglebus-host-command", "strugglebus-tools", "strugglebus-signers"]
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
CAROL_VALID_AFTER = datetime(2026, 12, 11, 0, 0, tzinfo=UTC)  # carol's key was applied at 00:00 on the 10th
COOLED = datetime(2026, 12, 11, 6, 0, tzinfo=UTC)
DAY = timedelta(hours=24)


def t(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def new_key() -> SkKey:
    return SkKey(secrets.token_bytes(32))  # in memory only


A1, A2, B, C, D, M, X = (new_key() for _ in range(7))  # alice twice, bob, carol (cooling), dave (new), a thief's, release
FILLER = [new_key() for _ in range(29)]
NAMES = {A1: "alice-1", A2: "alice-2", B: "bob", C: "carol", D: "dave", M: "mallory", X: "release"}


def fp(k: SkKey) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(k.blob).digest()).decode("ascii").rstrip("=")


def plain_ed25519(k: SkKey) -> str:
    blob = len(b"ssh-ed25519").to_bytes(4, "big") + b"ssh-ed25519" + (32).to_bytes(4, "big") + k.public
    return "ssh-ed25519 " + base64.b64encode(blob).decode("ascii")


def mislabelled(k: SkKey) -> str:
    """Says sk-ssh-ed25519, but the blob inside is a plain ssh-ed25519 key."""
    return "sk-ssh-ed25519@openssh.com " + plain_ed25519(k).split(" ")[1]


# --- the PC's applied list --------------------------------------------------------------------------------------------
APPLIED = [(A1, "alice", None), (A2, "alice", None), (B, "bob", None), (C, "carol", CAROL_VALID_AFTER)]


def allowed_signers() -> str:
    lines = []
    for k, human, after in APPLIED:
        opts = f'namespaces="{",".join(ALL)}"'
        if after:
            opts += f',valid-after="{after.strftime("%Y%m%d%H%M%S")}Z"'
        lines.append(f"{human} {opts} {k.openssh()}")
    return "\n".join(lines) + "\n"


def state(now: datetime = NOW, pending: dict | None = None, contested: bool = False) -> bytes:
    s = {"allowed_signers": allowed_signers(), "serial": 6, "humans": {fp(k): h for k, h, _ in APPLIED},
         "pending": pending, "contested": contested, "now": t(now)}
    return (json.dumps(s, indent=2) + "\n").encode("ascii")


# --- documents --------------------------------------------------------------------------------------------------------
def signer(human: str, key: str, namespaces: list[str]) -> dict:
    return {"human": human, "key": key, "namespaces": namespaces}


def doc(signers: list[dict], serial: int = 7, extra: str = "") -> bytes:
    out = f'kind = "signers"\nserial = {serial}\n'
    for s in signers:
        out += (f'[[signer]]\nhuman = "{s["human"]}"\nkey = "{s["key"]}"\nnamespaces = '
                f'[{", ".join(json.dumps(n) for n in s["namespaces"])}]\n')
    return (out + extra).encode("ascii")


def base_list(dave: dict | None = None, ns: list[str] = ALL) -> list[dict]:
    """The applied list, then dave's new key."""
    return [signer("alice", A1.openssh(), ns), signer("alice", A2.openssh(), ns), signer("bob", B.openssh(), ns),
            signer("carol", C.openssh(), ALL), dave or signer("dave", D.openssh(), ALL)]


GOOD = doc(base_list())
THEFT = doc([signer("alice", A1.openssh(), ALL), signer("alice", A2.openssh(), ALL), signer("carol", C.openssh(), ALL),
             signer("alice", M.openssh(), ALL)])  # alice's stolen key adds the thief's key and removes bob's


def cancel(sha: str, serial: int = 8, cancels: int = 7) -> bytes:
    return f'kind = "cancel"\nserial = {serial}\ncancels_serial = {cancels}\ncancels_sha256 = "{sha}"\n'.encode("ascii")


def pending_of(d: bytes, first_seen: datetime) -> dict:
    import tomllib
    return {"serial": 7, "sha256": hashlib.sha256(d).hexdigest(), "first_seen": t(first_seen),
            "signers": tomllib.loads(d.decode("ascii"))["signer"]}


def sign(d: bytes, *keys: SkKey, namespace: str = NS_SIGNERS, flags: int = 0x05) -> bytes:
    return b"".join(k.sign(d, namespace, flags) for k in keys)


def padded(d: bytes, size: int) -> bytes:
    line = b"# " + b"x" * 97 + b"\n"
    while len(d) + len(line) <= size - 3:
        d += line
    return d + b"#" * (size - len(d) - 1) + b"\n"


def below_floor(ns: str) -> bytes:
    narrow = [n for n in ALL if n != ns]
    return doc(base_list(ns=narrow))


def many(n: int) -> bytes:
    return doc(base_list()[:4] + [signer(f"filler-{i + 1}", k.openssh(), ["strugglebus-tools"])
                                  for i, k in enumerate(FILLER[:n - 4])])


def apply(*added: SkKey, at: datetime = NOW) -> dict:
    return {"outcome": "apply", "valid_after": {fp(k): t(at + DAY) for k in added}}


def pending(apply_at: datetime) -> dict:
    return {"outcome": "pending", "apply_at": t(apply_at)}


def refuse(outcome: str, **more) -> dict:
    return {"outcome": outcome, "reason": REASONS[outcome], **more}


changed = bytearray(GOOD)
changed[GOOD.index(b"serial = 7") + 9] = ord("8")
CASES = [
    # case, rule (the design's section 4 item, or the hardware-key rule in contracts/README.md), document,
    # signature, state, expected
    ("one-human", "4.1", GOOD, sign(GOOD, A1), state(), pending(NOW + DAY)),
    ("two-humans", "4.1", GOOD, sign(GOOD, A1, B), state(), apply(D)),
    ("one-human-two-keys", "4.2", GOOD, sign(GOOD, A1, A2), state(), pending(NOW + DAY)),
    ("relabelled-key", "4.2", (r := doc([signer("alice", A1.openssh(), ALL), signer("erin", A2.openssh(), ALL),
                                         signer("bob", B.openssh(), ALL), signer("carol", C.openssh(), ALL),
                                         signer("dave", D.openssh(), ALL)])),
     sign(r, A1, A2), state(), pending(NOW + DAY)),
    ("cooling-key-signs", "4.5", GOOD, sign(GOOD, A1, C), state(), pending(NOW + DAY)),
    ("cooling-key-alone", "4.5", GOOD, sign(GOOD, C), state(), refuse("bad-signature")),
    ("cooled-key-signs", "4.5", GOOD, sign(GOOD, A1, C), state(now=COOLED), apply(D, at=COOLED)),
    ("pending-not-due", "4.1", GOOD, sign(GOOD, A1), state(pending=pending_of(GOOD, NOW - timedelta(hours=2))),
     pending(NOW - timedelta(hours=2) + DAY)),
    ("pending-due", "4.1", GOOD, sign(GOOD, A1), state(pending=pending_of(GOOD, NOW - timedelta(hours=25))), apply(D)),
    ("pending-second-human", "4.1", GOOD, sign(GOOD, A1, B),
     state(pending=pending_of(GOOD, NOW - timedelta(hours=2))), apply(D)),
    ("cancel-by-surviving-key", "4.3", (c1 := cancel(hashlib.sha256(GOOD).hexdigest())), sign(c1, B),
     state(pending=pending_of(GOOD, NOW - timedelta(hours=2))), {"outcome": "cancelled"}),
    ("cancel-by-removed-key", "4.3", (c2 := cancel(hashlib.sha256(THEFT).hexdigest())), sign(c2, B),
     state(pending=pending_of(THEFT, NOW - timedelta(hours=2))), {"outcome": "contested"}),
    ("cancel-nothing-pending", "4.3", c1, sign(c1, B), state(), refuse("bad-cancel")),
    ("cancel-wrong-sha256", "4.3", c2, sign(c2, B), state(pending=pending_of(GOOD, NOW - timedelta(hours=2))),
     refuse("bad-cancel")),
    ("contested-one-human", "4.3", GOOD, sign(GOOD, A1), state(contested=True), refuse("contested")),
    ("contested-two-humans", "4.3", GOOD, sign(GOOD, A1, B), state(contested=True), apply(D)),
    ("below-floor-fleet", "4.4", (f1 := below_floor("strugglebus-fleet")), sign(f1, A1, B), state(),
     refuse("below-floor", namespace="strugglebus-fleet")),
    ("below-floor-host-command", "4.4", (f2 := below_floor("strugglebus-host-command")), sign(f2, A1, B), state(),
     refuse("below-floor", namespace="strugglebus-host-command")),
    ("below-floor-signers", "4.4", (f3 := below_floor("strugglebus-signers")), sign(f3, A1, B), state(),
     refuse("below-floor", namespace="strugglebus-signers")),
    ("release-principal", "4.4", (d1 := doc(base_list() + [signer("release", X.openssh(), ["strugglebus-fleet"])])),
     sign(d1, A1, B), state(), refuse("release-forbidden")),
    ("release-namespace", "4.4", (d2 := doc(base_list(signer("dave", D.openssh(), ALL + ["strugglebus-release"])))),
     sign(d2, A1, B), state(), refuse("release-forbidden")),
    ("key-listed-twice", "4.4", (d3 := doc(base_list() + [signer("alice", A1.openssh(), ["strugglebus-tools"])])),
     sign(d3, A1, B), state(), refuse("key-listed-twice")),
    ("key-two-humans", "4.4", (d4 := doc(base_list() + [signer("erin", A1.openssh(), ALL)])),
     sign(d4, A1, B), state(), refuse("key-two-humans")),
    ("bad-human-name", "4.4", (d5 := doc(base_list(signer("Dave", D.openssh(), ALL)))),
     sign(d5, A1, B), state(), refuse("bad-human-name")),
    ("bad-namespace", "4.4", (d6 := doc(base_list(signer("dave", D.openssh(), ["strugglebus-baseline"])))),
     sign(d6, A1, B), state(), refuse("bad-namespace")),
    ("not-sk-ed25519", "4.4", (d7 := doc(base_list(signer("dave", plain_ed25519(D), ALL)))),
     sign(d7, A1, B), state(), refuse("not-sk-ed25519")),
    ("not-sk-ed25519-mislabelled", "4.4", (d8 := doc(base_list(signer("dave", mislabelled(D), ALL)))),
     sign(d8, A1, B), state(), refuse("not-sk-ed25519")),
    ("at-64kb", "4.4", (p1 := padded(GOOD, 64 * 1024)), sign(p1, A1), state(), pending(NOW + DAY)),
    ("too-large", "4.4", (p2 := padded(GOOD, 64 * 1024 + 1)), sign(p2, A1, B), state(), refuse("too-large")),
    ("32-signers", "4.4", (m1 := many(32)), sign(m1, A1), state(), pending(NOW + DAY)),
    ("too-many-signers", "4.4", (m2 := many(33)), sign(m2, A1, B), state(), refuse("too-many-signers")),
    ("duplicate-serial", "4.4", (u1 := GOOD.replace(b"serial = 7\n", b"serial = 7\nserial = 7\n")),
     sign(u1, A1, B), state(), refuse("duplicate-key")),
    ("duplicate-human", "4.4", (u2 := GOOD.replace(b'human = "dave"\n', b'human = "dave"\nhuman = "dave"\n')),
     sign(u2, A1, B), state(), refuse("duplicate-key")),
    ("serial-not-rising", "4.4", (s6 := doc(base_list(), serial=6)), sign(s6, A1, B), state(),
     refuse("serial-not-rising")),
    ("touch-only", "hardware-key", GOOD, sign(GOOD, A1, flags=0x01), state(), refuse("sk-no-pin")),
    ("changed-byte", "format", bytes(changed), sign(GOOD, A1, B), state(), refuse("bad-signature")),
    ("wrong-namespace", "format", GOOD, sign(GOOD, A1, B, namespace="strugglebus-fleet"), state(),
     refuse("bad-signature")),
    ("unknown-signer", "4.2", GOOD, sign(GOOD, D), state(), refuse("bad-signature")),
    # u64-security's 37895 and bus-dev's 37924
    ("relabel-key-twice", "4.2", (k2 := doc(base_list() + [signer("erin", A1.openssh(), ALL)])), sign(k2, A1),
     state(), refuse("key-two-humans")),
    ("relabel-added-key", "4.2", (k3 := doc(base_list() + [signer("mallory", M.openssh(), ALL)])), sign(k3, A1, M),
     state(), pending(NOW + DAY)),
    ("only-cooling-keys", "4.4", (oc := doc([signer("carol", C.openssh(), ALL), signer("dave", D.openssh(), ALL)])),
     sign(oc, A1, B), state(), refuse("below-floor", namespace="strugglebus-fleet")),
    ("cancel-replayed-as-signers", "4.3", c1, sign(c1, B), state(), refuse("bad-cancel")),
    ("cancel-without-kind", "format", (c3 := c1.replace(b'kind = "cancel"\n', b"")), sign(c3, B),
     state(pending=pending_of(GOOD, NOW - timedelta(hours=2))), refuse("toml-invalid")),
    ("no-kind", "format", (nk := GOOD.replace(b'kind = "signers"\n', b"")), sign(nk, A1, B), state(),
     refuse("toml-invalid")),
    ("four-blocks", "format", GOOD, sign(GOOD, A1, A2, B, C), state(), apply(D)),
    ("five-blocks", "format", GOOD, sign(GOOD, A1, A2, B, C, A1), state(), refuse("bad-signature")),
    ("whitespace-between-blocks", "format", GOOD, A1.sign(GOOD, NS_SIGNERS) + b"\r\n \n" + B.sign(GOOD, NS_SIGNERS),
     state(), apply(D)),
    ("garbage-between-blocks", "format", GOOD, A1.sign(GOOD, NS_SIGNERS) + b"x\n" + B.sign(GOOD, NS_SIGNERS),
     state(), refuse("bad-signature")),
]


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for p in OUT.iterdir():
        if p.name != "README.md":
            p.unlink()
    expected: dict = {}
    for name, rule, d, s, st, want in CASES:
        (OUT / f"{name}.toml").write_bytes(d)
        (OUT / f"{name}.toml.sig").write_bytes(s)
        (OUT / f"{name}.state.json").write_bytes(st)
        expected[name] = {"rule": rule, **want}
    (OUT / "expected.json").write_bytes((json.dumps(expected, indent=2) + "\n").encode("ascii"))
    for p in sorted(OUT.iterdir()):
        if p.name != "README.md":
            print(f'    "signers/{p.name}": "{hashlib.sha256(p.read_bytes()).hexdigest()}",  # gitleaks:allow')
    for k, label in NAMES.items():
        print(f"{label}: {fp(k)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
