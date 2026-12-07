"""The shared contract vectors (docs/app-host-integration.md; tests/vectors.py finds them): the files the App is built and
tested against. A throwaway RSA-2048 key made them (private half discarded), as a Windows Hello key would: SSHSIG,
rsa-sha2-512. Here: every fleet vector and every command signature gives the result expected.json names, through the
host's own verifier. The command CONTENT rules (host, times, nonce, verb) are tests/test_commands.py, against the
same vectors."""
from __future__ import annotations

import json
import os

import pytest

import vectors
from workerhost import fleet, signing

FLEET = json.loads(vectors.path("fleet", "expected.json").read_text(encoding="utf-8"))
COMMANDS = json.loads(vectors.path("host-command", "expected.json").read_text(encoding="utf-8"))
KEYGEN = next((k for k in signing.KEYGEN_CANDIDATES if os.path.isfile(k)), None)
needs_keygen = pytest.mark.skipif(KEYGEN is None, reason="no ssh-keygen")


def verify(contract: str, name: str, namespace: str, tmp_path) -> signing.Verified:
    return signing.verify(vectors.path(contract, name).read_bytes(), vectors.path(contract, f"{name}.sig").read_bytes(),
                          namespace, vectors.path(contract, "allowed_signers"), KEYGEN, tmp_path)


@pytest.mark.parametrize("contract", ["fleet", "host-command"])
def test_the_vectors_are_signed_by_hardware_key_shaped_keys_and_ship_no_private_key(contract):
    lines = vectors.path(contract, "allowed_signers").read_text(encoding="utf-8").splitlines()
    assert [ln.split()[0] for ln in lines] == ["owner", "owner-ecdsa", "owner-plain"]
    assert [ln.split()[2] for ln in lines] == ["sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com", "ssh-ed25519"]
    folder = vectors.path(contract, "allowed_signers").parent
    assert not any(b"PRIVATE KEY" in p.read_bytes() for p in folder.iterdir() if p.is_file())


@pytest.mark.parametrize("contract", ["fleet", "host-command", "host-enrol", "signers"])
def test_the_vectors_on_disk_are_byte_for_byte_what_git_stores(contract):
    """A checkout must never change a vector's bytes (core.autocrlf on Windows would): each file must hash to the
    blob git has for it (security review: a Windows clone without `-text` rewrote 23 of them)."""
    import hashlib
    import subprocess

    folder = vectors.path(contract, "expected.json" if contract != "host-enrol" else "sbhost-enrol.json").parent
    r = subprocess.run(["git", "ls-files", "-s", "-z", "--", "."], cwd=folder, capture_output=True)
    if r.returncode != 0 or not r.stdout:
        pytest.skip("not a git checkout")
    for entry in r.stdout.split(b"\0"):
        if not entry:
            continue
        meta, _, name = entry.partition(b"\t")
        sha = meta.split()[1].decode("ascii")
        data = (folder / name.decode("utf-8")).read_bytes()
        if (folder / name.decode("utf-8")).parent != folder:
            continue
        assert hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == sha, name.decode("utf-8")


@needs_keygen
@pytest.mark.parametrize("name", sorted(FLEET["fleet"]))
def test_fleet_vectors(name, tmp_path):
    v = verify("fleet", name, signing.NS_FLEET, tmp_path)
    want = FLEET["fleet"][name]
    assert (v.ok, v.reason) == ((True, "good") if want == "accept" else (False, want)), name


def test_the_good_fleet_vector_is_a_valid_fleet():
    f = fleet.parse(vectors.path("fleet", "fleet.toml").read_bytes())
    assert (f.serial, f.owner, [h.agent_name for h in f.hosts]) == (5, "Alex", [FLEET["this_host"]])


@needs_keygen
@pytest.mark.parametrize("name", COMMANDS["command_order"])
def test_command_signatures(name, tmp_path):
    # Only a command signed under the command namespace verifies; content checks are tests/test_commands.py.
    v = verify("host-command", name, "strugglebus-host-command", tmp_path)
    assert v.ok is (COMMANDS["commands"][name] != "bad-signature"), (name, v.reason)



def _fingerprints(contract: str) -> list[str]:
    import base64
    import hashlib

    out = []
    for line in vectors.path(contract, "allowed_signers").read_text(encoding="utf-8").splitlines():
        blob = base64.b64decode(line.split()[3])
        out.append("SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("="))
    return out


@pytest.mark.parametrize("contract", ["fleet", "host-command"])
def test_the_throwaway_vector_keys_are_pinned_nowhere_real(contract):
    """u64-security 34440: "discard the private half" made checkable. The test keys' fingerprints and public halves
    appear only in the contracts (the README names the fingerprints), never in a real pin: worker-host/keys, the
    scripts' own pins, the App's built-in pins, the bus deploy."""
    import subprocess

    root = vectors.CONTRACTS.parent
    for needle in _fingerprints(contract) + [ln.split()[3] for ln in vectors.path(contract, "allowed_signers").read_text(encoding="utf-8").splitlines()]:
        r = subprocess.run(["git", "grep", "-l", "-F", needle], cwd=root, capture_output=True, text=True)
        if r.returncode not in (0, 1):
            pytest.skip("not a git checkout")
        found = set(r.stdout.split())
        assert found <= {"contracts/README.md", "contracts/fleet/allowed_signers", "contracts/host-command/allowed_signers"}, (needle, found)


def _signers_keys() -> set[str]:
    """Every public key in contracts/signers/ (B-121 phase 3): the states' applied lines and the documents' keys, the
    hardware-key-shaped ones and the plain ones."""
    import re

    out: set[str] = set()
    for p in (vectors.CONTRACTS / "signers").iterdir():
        if p.name.endswith((".toml", ".state.json")):
            out.update(re.findall(r"(?:sk-ssh-ed25519@openssh\.com|ssh-ed25519) (AAAA[A-Za-z0-9+/=]+)",
                                  vectors.path("signers", p.name).read_text(encoding="utf-8")))
    return out


def test_the_throwaway_signers_keys_are_pinned_nowhere_real():
    """The same check for contracts/signers/: its keys (alice's two, bob, carol, dave, the thief's, the release one
    and the fillers) appear only there and in contracts/README.md."""
    import base64
    import hashlib
    import subprocess

    blobs = sorted(_signers_keys())
    assert len(blobs) >= 36
    needles = blobs + ["SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(b)).digest()).decode("ascii").rstrip("=")
                       for b in blobs]
    args = [a for n in needles for a in ("-e", n)]
    r = subprocess.run(["git", "grep", "-l", "-F", *args], cwd=vectors.CONTRACTS.parent, capture_output=True, text=True)
    if r.returncode not in (0, 1):
        pytest.skip("not a git checkout")
    assert all(f == "contracts/README.md" or f.startswith("contracts/signers/") for f in r.stdout.split()), r.stdout
