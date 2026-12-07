"""The signers vectors (B-121 phase 3; contracts/signers/README.md): every case gives the outcome expected.json names,
through the reference verifier (tests/signers_reference.py); every file is pinned by SHA-256 (tests/vectors.py); and
no private key is in the folder."""
from __future__ import annotations

import json
import os

import pytest

import signers_reference
import vectors
from workerhost import signing

EXPECTED = json.loads(vectors.path("signers", "expected.json").read_text(encoding="utf-8"))
FOLDER = vectors.CONTRACTS / "signers"
KEYGEN = next((k for k in signing.KEYGEN_CANDIDATES if os.path.isfile(k)), None)


@pytest.mark.skipif(KEYGEN is None, reason="no ssh-keygen")
@pytest.mark.parametrize("case", sorted(EXPECTED))
def test_each_case_gives_its_expected_outcome(case, tmp_path):
    state = json.loads(vectors.path("signers", f"{case}.state.json").read_text(encoding="utf-8"))
    got = signers_reference.decide(vectors.path("signers", f"{case}.toml").read_bytes(),
                                   vectors.path("signers", f"{case}.toml.sig").read_bytes(), state, KEYGEN, tmp_path)
    want = {k: v for k, v in EXPECTED[case].items() if k != "rule"}
    assert got.as_expected() == want, case
    assert not any(tmp_path.iterdir())  # the verifier leaves nothing behind


def test_every_file_is_pinned_and_every_pin_is_a_file():
    on_disk = {p.name for p in FOLDER.iterdir() if p.is_file() and p.name != "README.md"}
    pinned = {k.split("/", 1)[1] for k in vectors.PINNED if k.startswith("signers/")}
    assert on_disk == pinned
    for name in sorted(on_disk):
        vectors.path("signers", name)  # checks the hash
    assert on_disk == {f"{c}{ext}" for c in EXPECTED for ext in (".toml", ".toml.sig", ".state.json")} | {"expected.json"}


def test_no_private_key_is_in_the_folder():
    for p in FOLDER.iterdir():
        data = p.read_bytes()
        assert b"PRIVATE KEY" not in data and b"openssh-key-v1" not in data, p.name


def test_every_case_names_a_known_outcome_and_rule():
    outcomes = {"apply", "pending", "cancelled", "contested", "bad-signature", "sk-no-pin", "serial-not-rising",
                "below-floor", "release-forbidden", "key-listed-twice", "key-two-humans", "bad-human-name",
                "bad-namespace", "not-sk-ed25519", "too-large", "too-many-signers", "duplicate-key", "bad-cancel",
                "toml-invalid"}
    seen = {want["outcome"] for want in EXPECTED.values()}
    assert seen == outcomes  # every outcome has a case, and no case has another
    assert {want["rule"] for want in EXPECTED.values()} == {"4.1", "4.2", "4.3", "4.4", "4.5", "format", "hardware-key"}
    for want in EXPECTED.values():
        assert ("apply_at" in want) is (want["outcome"] == "pending")
        assert ("namespace" in want) is (want["outcome"] == "below-floor")
        assert want.get("reason", "contested") in signers_reference.REASONS.values()
