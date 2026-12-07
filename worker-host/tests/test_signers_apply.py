"""B-121 phase 3a: SYSTEM verifies and applies the site's signers document (setup\\Update-Engines.ps1, design
B-121-phase3 sections 3 and 4). Real ssh-keygen, throwaway hardware-key-shaped keys (sksigner), both PowerShells.

Each of u64-security's required cases (37895) is a test here, named by the rule it pins."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from sksigner import SkKey

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "setup" / "Update-Engines.ps1"
PWSH, WINPS = shutil.which("pwsh"), shutil.which("powershell")
SHELLS = [s for s in (PWSH, WINPS) if s]
KEYGEN = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh-keygen.exe"
pytestmark = pytest.mark.skipif(not SHELLS or not KEYGEN.is_file(), reason="needs PowerShell and Windows' ssh-keygen")

NS = "strugglebus-signers"
SITE = ["strugglebus-fleet", "strugglebus-host-command", "strugglebus-signers", "strugglebus-tools"]
A, A2, B, C, R, NEW = (SkKey(n) for n in (b"op-a", b"op-a2", b"bob-b", b"carol-c", b"release-r", b"new-n"))
DAY = 24 * 3600


def blob(k: SkKey) -> str:
    return k.openssh().split(" ", 1)[1]


def pinned(*lines: tuple[str, SkKey], cooling: dict | None = None) -> str:
    """An allowed_signers as SYSTEM would have it, plus the release key's line, which no document may touch."""
    out = []
    for principal, k in lines:
        opt = 'namespaces="' + ",".join(SITE) + '"'
        if cooling and principal in cooling:
            opt += f',valid-after="{cooling[principal]}"'
        out.append(f"{principal} {opt} {k.openssh()}")
    out.append(f'release namespaces="strugglebus-release" {R.openssh()} the-release-key')
    return "\n".join(out) + "\n"


def doc(serial: int, signers, kind: str = "signers", extra: str = "") -> bytes:
    lines = [f'kind = "{kind}"', f"serial = {serial}"] + ([extra] if extra else [])
    for human, k, ns in signers:
        key = k if isinstance(k, str) else k.openssh()
        lines += ["", "[[signer]]", f'human = "{human}"', f'key = "{key}"',
                  "namespaces = [" + ", ".join(f'"{n}"' for n in ns) + "]"]
    return ("\n".join(lines) + "\n").encode("ascii")


def cancel(serial: int, of: bytes, of_serial: int) -> bytes:
    return (f'kind = "cancel"\nserial = {serial}\ncancels_serial = {of_serial}\n'
            f'cancels_sha256 = "{hashlib.sha256(of).hexdigest()}"\n').encode("ascii")


def sig(data: bytes, *keys: SkKey, ns: str = NS, flags: int = 0x05) -> bytes:
    return b"".join(k.sign(data, ns, flags=flags) for k in keys)


def applied(serial: int, *signers) -> dict:
    """A state with a signers document already applied: (human, key) pairs, every site namespace."""
    return {"applied": {"serial": serial, "sha256": "0" * 64,
                        "signers": [{"human": h, "blob": blob(k), "namespaces": SITE} for h, k in signers]},
            "pending": None, "contested": False, "high": serial, "seen": [], "n": 0}


class Site:
    """A PC in a temp folder: ProgramData\\strugglebus with the pinned file, engine-update and one host's home."""

    def __init__(self, tmp: Path, shell: str, pinned_text: str, state: dict | None = None):
        self.shell, self.sb = shell, tmp / "sb"
        self.req = self.sb / "host" / "sbworker" / "state" / "requests"
        self.req.mkdir(parents=True)
        (self.sb / "engine-update").mkdir()
        self.pinned = self.sb / "allowed_signers"
        self.pinned.write_bytes(pinned_text.encode("ascii"))
        self.dir = self.sb / "engine-update" / "signers"
        if state is not None:
            self.dir.mkdir()
            (self.dir / "signers-now.json").write_text(json.dumps(state), encoding="utf-8")

    def drop(self, data: bytes, signature: bytes) -> None:
        (self.req / "signers.toml").write_bytes(data)
        (self.req / "signers.toml.sig").write_bytes(signature)

    clock = int(time.time())

    def cycle(self, now: int | None = None, folder_safe: bool = True) -> list[dict]:
        # Each cycle without a time of its own is an hour and a second after the last, so the cap of one refusal
        # event per host per hour (u64-security 38015.3) never hides an outcome a test expects.
        if now is None:
            Site.clock += 3601
            now = Site.clock
        body = (f"$SbRoot = '{self.sb}'\n$Here = Join-Path $SbRoot 'engine-update'\n"
                "$PinnedSigners = Join-Path $SbRoot 'allowed_signers'\n$SignersDir = Join-Path $Here 'signers'\n"
                "$SignersStateFile = Join-Path $SignersDir 'signers-now.json'\n"
                "$SignersAcceptedFile = Join-Path $SignersDir 'accepted-signers.json'\n"
                "$SignersRecordFile = Join-Path $SignersDir 'record.json'\n"
                "$ToolsSettingsFile = Join-Path $Here 'settings.json'\n"
                "function Write-AppCheckEvent($entry) { }\n"
                # the test's temp folders are the test account's own; production refuses to write unless they're
                # admin-only (Test-PinnedFolderSafe, tested on its own below)
                + ("function Test-PinnedFolderSafe([string]$dir) { $true }\n" if folder_safe else "")
                + f"$ev = @(Invoke-SignersRequests (Join-Path $SbRoot 'host') {now})\n"
                "ConvertTo-Json -Depth 6 -InputObject @{ events = $ev }")
        out = run(body, self.shell)
        ev = out["events"]
        return [ev] if isinstance(ev, dict) else list(ev or [])

    def state(self) -> dict:
        return json.loads((self.dir / "signers-now.json").read_text(encoding="utf-8-sig"))


def run(body: str, shell: str):
    env = dict(os.environ)
    head = ""
    if shell == WINPS:
        env.pop("PSModulePath", None)
        head = "Import-Module (Join-Path $PSHOME 'Modules\\Microsoft.PowerShell.Security\\Microsoft.PowerShell.Security.psd1')\n"
    driver = f"$ErrorActionPreference = 'Stop'\n{head}. '{SCRIPT}'\n{body}"
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", driver], capture_output=True, text=True,
                       timeout=180, stdin=subprocess.DEVNULL, env=env)
    assert r.returncode == 0, r.stderr + r.stdout
    return json.loads(r.stdout)


def kinds(events) -> list[tuple]:
    return [(e["type"], e.get("serial"), e.get("reason") or e.get("human")) for e in events]


TWO_HUMANS = pinned(("operator", A), ("operator", A2), ("bob", B))
TWO_STATE = applied(5, ("operator", A), ("operator", A2), ("bob", B))
EVERYONE = [("operator", A, SITE), ("operator", A2, SITE), ("bob", B, SITE)]


# --- the guardrail (bus-dev 37910) -----------------------------------------------------------------------------------

@pytest.mark.parametrize("shell", SHELLS)
def test_with_no_request_nothing_is_written_and_no_namespace_is_touched(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS)
    before = site.pinned.read_bytes()
    assert site.cycle() == []
    assert site.pinned.read_bytes() == before
    assert not site.dir.exists()                       # not even the folder
    assert sorted(p.name for p in (site.sb / "engine-update").iterdir()) == []


@pytest.mark.parametrize("shell", SHELLS)
def test_before_the_namespace_is_added_no_key_may_sign_so_every_document_is_refused(shell, tmp_path):
    """Until an administrator's -EngineUpdater adds strugglebus-signers, the PC is inert (37917)."""
    no_ns = TWO_HUMANS.replace("strugglebus-signers,", "")
    site = Site(tmp_path, shell, no_ns)
    d = doc(6, EVERYONE)
    site.drop(d, sig(d, A, B))
    assert kinds(site.cycle()) == [("signers-refused", 0, "signature-invalid")]   # 0: refused before it was parsed
    assert site.pinned.read_text() == no_ns


# --- rule 1 and 2: who signed, and the 24 hours ------------------------------------------------------------------------

@pytest.mark.parametrize("shell", SHELLS)
def test_case_3_two_applied_humans_apply_at_once(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, EVERYONE + [("carol", C, ["strugglebus-fleet"])])
    site.drop(d, sig(d, A, B))
    now = int(time.time())
    assert kinds(site.cycle(now)) == [("signers-applied", 6, None)]
    text = site.pinned.read_text()
    va = time.strftime("%Y%m%d%H%M%S", time.gmtime(now + DAY)) + "Z"
    assert f'carol namespaces="strugglebus-fleet",valid-after="{va}" {C.openssh()}' in text   # rule 5: cooling
    assert f'bob namespaces="{",".join(SITE)}" {B.openssh()}' in text                          # kept, not cooling
    assert text.endswith(f'release namespaces="strugglebus-release" {R.openssh()} the-release-key\n')
    assert (site.dir / "allowed_signers.before-6").read_text() == TWO_HUMANS
    acc = json.loads((site.dir / "accepted-signers.json").read_text(encoding="utf-8-sig"))
    assert acc["serial"] == 6 and "AAAA" not in json.dumps(acc)                                  # fingerprints only


@pytest.mark.parametrize("shell", SHELLS)
def test_case_2_two_keys_of_the_same_human_count_as_one(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, EVERYONE)
    site.drop(d, sig(d, A, A2))
    assert kinds(site.cycle()) == [("signers-pending", 6, "operator")]
    assert site.pinned.read_text() == TWO_HUMANS


@pytest.mark.parametrize("shell", SHELLS)
def test_case_1_the_relabel_attack_waits_24_hours(shell, tmp_path):
    """One key signs a document that relabels it, or adds a new key under a new name: still one applied human."""
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, [("operator", A, SITE), ("mallory", NEW, SITE)])
    site.drop(d, sig(d, A))
    assert kinds(site.cycle()) == [("signers-pending", 6, "operator")]
    twice = doc(7, [("operator", A, SITE), ("alice", A, SITE)])
    site.drop(twice, sig(twice, A))
    assert kinds(site.cycle()) == [("signers-refused", 7, "key-twice")]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_first_document_waits_however_the_install_named_the_owners_keys(shell, tmp_path):
    """Design section 8: before any document, every pinned key is the owner's, so two principals are one human."""
    site = Site(tmp_path, shell, pinned(("owner", A), ("chris", A2)))
    d = doc(1, [("operator", A, SITE), ("operator", A2, SITE)])
    site.drop(d, sig(d, A, A2))
    assert kinds(site.cycle()) == [("signers-pending", 1, "owner")]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_pending_change_applies_only_after_24_hours_of_this_pcs_own_clock(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, [("operator", A, SITE), ("operator", A2, SITE)])            # bob removed, by operator alone
    site.drop(d, sig(d, A))
    t0 = int(time.time())
    assert kinds(site.cycle(t0)) == [("signers-pending", 6, "operator")]
    assert site.cycle(t0 + DAY - 60) == []                                # the same bytes again: nothing yet
    assert site.pinned.read_text() == TWO_HUMANS
    assert kinds(site.cycle(t0 + DAY)) == [("signers-applied", 6, None)]
    assert "bob" not in site.pinned.read_text()


@pytest.mark.parametrize("shell", SHELLS)
def test_case_4_a_cooling_key_never_counts(shell, tmp_path):
    cool = pinned(("operator", A), ("bob", B), cooling={"bob": "20990101000000Z"})
    site = Site(tmp_path, shell, cool, applied(5, ("operator", A), ("bob", B)))
    d = doc(6, [("operator", A, SITE), ("bob", B, SITE)])
    site.drop(d, sig(d, A, B))                                          # bob's block doesn't verify yet
    assert kinds(site.cycle()) == [("signers-pending", 6, "operator")]


# --- rule 3: cancel and contested ----------------------------------------------------------------------------------

def _pend(site: Site, d: bytes, *by: SkKey) -> None:
    site.drop(d, sig(d, *by))
    assert kinds(site.cycle())[0][0] == "signers-pending"


@pytest.mark.parametrize("shell", SHELLS)
def test_case_5_a_cancel_by_a_surviving_key_cancels_and_a_wrong_hash_is_refused(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, EVERYONE + [("carol", C, ["strugglebus-fleet"])])
    _pend(site, d, A)
    wrong = cancel(7, d + b"#", 6)
    site.drop(wrong, sig(wrong, B))
    assert kinds(site.cycle()) == [("signers-refused", 7, "cancel-mismatch")]
    ok = cancel(8, d, 6)
    site.drop(ok, sig(ok, B))
    assert kinds(site.cycle()) == [("signers-cancelled", 6, "bob")]
    assert site.state()["pending"] is None
    site.drop(d, sig(d, A))                                              # the cancelled document, dropped again:
    assert site.cycle() == []                                            # decided once, so ignored, never re-pended
    assert site.state()["pending"] is None and site.pinned.read_text() == TWO_HUMANS


@pytest.mark.parametrize("shell", SHELLS)
def test_case_5_kind_is_required_so_a_cancel_cant_pass_as_a_signers_document(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, EVERYONE).replace(b'kind = "signers"\n', b"")
    site.drop(d, sig(d, A, B))
    assert kinds(site.cycle()) == [("signers-refused", 0, "toml-invalid")]


@pytest.mark.parametrize("shell", SHELLS)
def test_case_6_a_cancel_by_a_key_the_change_removes_is_contested_until_two_humans(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    thief = doc(6, [("operator", A, SITE), ("operator", A2, SITE)])     # removes bob
    _pend(site, thief, A)
    c = cancel(7, thief, 6)
    site.drop(c, sig(c, B))                                              # bob, whom the change removes, cancels
    assert kinds(site.cycle()) == [("signers-contested", 6, "bob")]
    one = doc(8, EVERYONE)
    site.drop(one, sig(one, A))
    assert kinds(site.cycle()) == [("signers-refused", 8, "contested")]
    two = doc(9, EVERYONE)
    site.drop(two, sig(two, A, B))
    assert kinds(site.cycle()) == [("signers-applied", 9, None)]
    assert site.state()["contested"] is False


# --- rule 4: the floor and the shape -----------------------------------------------------------------------------------

@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("dropped", ["strugglebus-fleet", "strugglebus-host-command", "strugglebus-signers"])
def test_case_7_the_floor_for_each_namespace(shell, tmp_path, dropped):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    narrowed = [n for n in SITE if n != dropped]
    d = doc(6, [(h, k, narrowed) for h, k, _ in EVERYONE])
    site.drop(d, sig(d, A, B))
    assert kinds(site.cycle()) == [("signers-refused", 6, "floor")]


@pytest.mark.parametrize("shell", SHELLS)
def test_case_7_only_cooling_keys_left_is_below_the_floor(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, [("carol", C, SITE)])                                     # every known key removed; carol is new
    site.drop(d, sig(d, A, B))
    assert kinds(site.cycle()) == [("signers-refused", 6, "floor")]


SHAPES = [
    ("release-key", lambda: [("release", A, SITE), ("bob", B, SITE)]),
    ("release-key", lambda: [("operator", A, SITE + ["strugglebus-release"]), ("bob", B, SITE)]),
    ("key-type", lambda: [("operator", A, SITE), ("bob", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtl", SITE)]),
    ("key-twice", lambda: [("operator", A, SITE), ("bob", A, SITE)]),
    ("human-name", lambda: [("Operator", A, SITE), ("bob", B, SITE)]),
    ("namespace", lambda: [("operator", A, SITE + ["strugglebus-baseline"]), ("bob", B, SITE)]),
    ("namespace", lambda: [("operator", A, SITE + ["strugglebus-fleet"]), ("bob", B, SITE)]),
]


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("why, signers", SHAPES)
def test_case_8_the_shape(shell, tmp_path, why, signers):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, signers())
    site.drop(d, sig(d, A, B))
    assert kinds(site.cycle()) == [("signers-refused", 6, why)]


@pytest.mark.parametrize("shell", SHELLS)
def test_case_9_serial_count_and_strictness(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    old = doc(5, EVERYONE + [("carol", C, ["strugglebus-fleet"])])
    site.drop(old, sig(old, A, B))
    assert kinds(site.cycle()) == [("signers-refused", 5, "serial-not-rising")]
    many = doc(6, EVERYONE + [(f"h{i}", SkKey(f"k{i}".encode()), ["strugglebus-tools"]) for i in range(30)])
    site.drop(many, sig(many, A, B))
    assert kinds(site.cycle()) == [("signers-refused", 0, "too-many-signers")]   # counted before parsing
    dup = doc(7, EVERYONE, extra="serial = 8")
    site.drop(dup, sig(dup, A, B))
    assert kinds(site.cycle()) == [("signers-refused", 0, "duplicate-key")]


@pytest.mark.parametrize("shell", SHELLS)
def test_case_9_a_document_over_64_kb_is_never_read(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    big = doc(6, EVERYONE) + b"#" * (64 * 1024)
    site.drop(big, sig(big, A, B))
    assert kinds(site.cycle()) == [("signers-refused", 0, "too-large")]   # read to the cap + 1 byte, no further
    assert site.pinned.read_text() == TWO_HUMANS


@pytest.mark.parametrize("shell", SHELLS)
def test_case_10_wrong_namespace_a_stranger_or_no_pin_is_refused(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, EVERYONE)
    site.drop(d, sig(d, A, B, ns="strugglebus-fleet"))
    assert kinds(site.cycle()) == [("signers-refused", 0, "signature-invalid")]
    d2 = doc(7, EVERYONE)
    site.drop(d2, sig(d2, C, NEW))                                       # keys not in the applied list
    assert kinds(site.cycle()) == [("signers-refused", 0, "signature-invalid")]
    d3 = doc(8, EVERYONE)
    site.drop(d3, sig(d3, A, B, flags=0x01))                             # touch without the PIN
    assert kinds(site.cycle()) == [("signers-refused", 0, "signature-invalid")]   # sk-no-pin: the whole document


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("mangle", ["five-blocks", "garbage-between"])
def test_the_signature_file_holds_one_to_four_blocks_and_nothing_else(shell, tmp_path, mangle):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, EVERYONE)
    s = sig(d, A, B, A2, A, B) if mangle == "five-blocks" else sig(d, A) + b"junk\n" + sig(d, B)
    site.drop(d, s)
    assert kinds(site.cycle()) == [("signers-refused", 0, "signature-invalid")]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_same_bytes_are_decided_once_and_the_record_numbers_each_outcome(shell, tmp_path):
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, EVERYONE)
    site.drop(d, sig(d, A, B, ns="strugglebus-fleet"))
    assert len(site.cycle()) == 1
    assert site.cycle() == []
    rec = json.loads((site.dir / "record.json").read_text(encoding="utf-8-sig"))
    assert rec["n"] == 1 and rec["events"][0]["n"] == 1 and rec["events"][0]["type"] == "signers-refused"


# --- u64-security's review of PR 333 (38015) ---------------------------------------------------------------------------

@pytest.mark.parametrize("shell", SHELLS)
def test_38015_1_a_folder_a_standard_user_can_write_is_never_written(shell, tmp_path):
    """The real Test-PinnedFolderSafe on this test's own temp folder (the test account owns it): it isn't admin-only,
    so a document that would apply is refused write-failed, and the pinned file is untouched."""
    assert run(f"ConvertTo-Json @(Test-PinnedFolderSafe '{tmp_path}')", shell) == [False]
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    d = doc(6, EVERYONE + [("carol", C, ["strugglebus-fleet"])])
    site.drop(d, sig(d, A, B))
    assert kinds(site.cycle(folder_safe=False)) == [("signers-refused", 6, "write-failed")]
    assert site.pinned.read_text() == TWO_HUMANS
    assert [p.name for p in site.dir.iterdir() if p.suffix == ".tmp"] == []


@pytest.mark.parametrize("shell", SHELLS)
def test_38015_2_a_cancel_by_a_key_the_change_narrows_is_contested(shell, tmp_path):
    """Narrowing is removal: the pending change keeps bob's key but takes away strugglebus-signers, so bob's cancel
    can't be told from a thief's (u64-security 37958)."""
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    narrowed = doc(6, [("operator", A, SITE), ("operator", A2, SITE), ("bob", B, ["strugglebus-fleet"])])
    _pend(site, narrowed, A)
    c = cancel(7, narrowed, 6)
    site.drop(c, sig(c, B))
    assert kinds(site.cycle()) == [("signers-contested", 6, "bob")]


@pytest.mark.parametrize("shell", SHELLS)
def test_38015_3_at_most_one_refusal_event_per_host_an_hour(shell, tmp_path):
    """A worker dropping new garbage every cycle: each is decided (and kept as decided), but only one refusal an hour
    is raised for that host, so it can't flood the SIEM."""
    site = Site(tmp_path, shell, TWO_HUMANS, TWO_STATE)
    t0 = int(time.time())
    raised = []
    for i in range(4):
        junk = doc(6 + i, EVERYONE)
        site.drop(junk, sig(junk, A, B, ns="strugglebus-fleet"))
        raised.append(kinds(site.cycle(t0 + 300 * i)))
    assert raised == [[("signers-refused", 0, "signature-invalid")], [], [], []]
    assert len(site.state()["seen"]) == 4
    late = doc(20, EVERYONE)
    site.drop(late, sig(late, A, B, ns="strugglebus-fleet"))
    assert kinds(site.cycle(t0 + 3600)) == [("signers-refused", 0, "signature-invalid")]
    rec = json.loads((site.dir / "record.json").read_text(encoding="utf-8-sig"))
    assert rec["n"] == 2
