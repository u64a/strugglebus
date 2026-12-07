"""signing.verify trusts whichever principal the pinned allowed_signers names for the namespace, not a name built into
the code: a real ssh-keygen and throwaway keys."""
from __future__ import annotations

import os

import pytest

from sksigner import SkKey
from workerhost import signing

KEYGEN = next((k for k in signing.KEYGEN_CANDIDATES if os.path.isfile(k)), None)
needs_keygen = pytest.mark.skipif(KEYGEN is None, reason="no ssh-keygen")


def test_principals_for_a_namespace(tmp_path):
    f = tmp_path / "allowed_signers"
    f.write_text("# pinned\n"
                 'alice namespaces="strugglebus-fleet,strugglebus-release" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== a\n'
                 'bob namespaces="strugglebus-baseline" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== b\n'
                 "carol,alice ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== c\n"
                 "*@example.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== d\n", encoding="utf-8")
    assert signing.principals_for(f, "strugglebus-fleet") == ["alice", "carol"]  # carol's line has no restriction
    assert signing.principals_for(f, "strugglebus-baseline") == ["bob", "carol", "alice"]


def key_pair(tmp_path, name):
    """A hardware-key-shaped key (sk-ssh-ed25519, touch and PIN), as every real signer is: a plain key is refused."""
    key = SkKey(name.encode())
    return key, key.openssh()


def sign(key, data_file, namespace):
    return key.sign(data_file.read_bytes(), namespace)


@needs_keygen
def test_a_signature_by_any_pinned_principal_verifies_and_names_it(tmp_path):
    ka, pub_a = key_pair(tmp_path, "a")
    kb, pub_b = key_pair(tmp_path, "b")
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'alice namespaces="strugglebus-fleet" {pub_a}\nbob namespaces="strugglebus-fleet" {pub_b}\n',
                       encoding="utf-8")
    data = tmp_path / "fleet.toml"
    data.write_bytes(b"serial = 1\n")
    v = signing.verify(data.read_bytes(), sign(kb, data, "strugglebus-fleet"), "strugglebus-fleet", signers, KEYGEN,
                       tmp_path / "work")
    assert v.ok and v.principal == "bob" and v.fingerprint.startswith("SHA256:")


@needs_keygen
def test_a_key_not_pinned_for_the_namespace_does_not_verify(tmp_path):
    ka, pub_a = key_pair(tmp_path, "a")
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'alice namespaces="strugglebus-baseline" {pub_a}\n', encoding="utf-8")
    data = tmp_path / "release.toml"
    data.write_bytes(b"serial = 1\n")
    sig = sign(ka, data, "strugglebus-release")
    assert signing.verify(data.read_bytes(), sig, "strugglebus-release", signers, KEYGEN, tmp_path / "w").reason == \
        "no-signers"  # nobody may sign releases


@needs_keygen
def test_a_stranger_key_is_refused(tmp_path):
    ka, pub_a = key_pair(tmp_path, "a")
    kx, _ = key_pair(tmp_path, "x")
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'alice namespaces="strugglebus-fleet" {pub_a}\n', encoding="utf-8")
    data = tmp_path / "fleet.toml"
    data.write_bytes(b"serial = 1\n")
    v = signing.verify(data.read_bytes(), sign(kx, data, "strugglebus-fleet"), "strugglebus-fleet", signers, KEYGEN,
                       tmp_path / "w")
    assert not v.ok and v.reason == "bad-signature"


# --- B-121 phase 3, rule 5: a new key cools for 24 hours, and OpenSSH itself enforces it ---------------------------

FUTURE = 'valid-after="20990101000000Z"'
PAST = 'valid-after="20000101000000Z"'


def test_a_cooling_keys_line_is_read_whichever_option_comes_first(tmp_path):
    key = SkKey(b"cool").openssh()
    f = tmp_path / "allowed_signers"
    f.write_text(f'alice namespaces="strugglebus-fleet",{FUTURE} {key} a\n'
                 f'bob {FUTURE},namespaces="strugglebus-fleet" {key} b\n'
                 f'carol namespaces="strugglebus-tools",{FUTURE} {key}\n', encoding="utf-8")
    assert signing.principals_for(f, "strugglebus-fleet") == ["alice", "bob"]
    assert [(s.principal, s.namespaces, s.comment) for s in signing.read_signers(f)] == [
        ("alice", "strugglebus-fleet", "a"), ("bob", "strugglebus-fleet", "b"), ("carol", "strugglebus-tools", "")]


@needs_keygen
@pytest.mark.parametrize("when, ok", [(FUTURE, False), (PAST, True)])
def test_ssh_keygen_refuses_a_key_until_its_valid_after(tmp_path, when, ok):
    """The cooling the design relies on, with this PC's own ssh-keygen: until valid-after, the key's signature does
    not verify in any namespace; after it, it does, and the option changes nothing else."""
    key = SkKey(b"new")
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'operator namespaces="strugglebus-fleet",{when} {key.openssh()}\n', encoding="utf-8")
    data = tmp_path / "fleet.toml"
    data.write_bytes(b"serial = 9\n")
    v = signing.verify(data.read_bytes(), sign(key, data, "strugglebus-fleet"), "strugglebus-fleet", signers, KEYGEN,
                       tmp_path / "work")
    assert v.ok is ok
    if ok:
        assert v.principal == "operator"
