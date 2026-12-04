"""A security key's signature must carry both the touch and the PIN flag (workerhost/selfcheck.py touch_and_pin,
which signing.py uses), and a signature by any key that isn't a security key is refused.

`ssh-keygen -Y verify` accepts a security key's signature whatever its flags, even 0x00 (twb-dev 33889), and
allowed_signers has no option to demand them, so every verifier reads the flags itself. The end-to-end tests below use
genuine security-key signatures made in software (tests/sksigner.py), at each flag value, against the real ssh-keygen
and all four verifiers: the host's signing.verify, its start check selfcheck.verify, the bootstrap and the tools
updater (u64-security 33891)."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from sksigner import SkKey
from workerhost import selfcheck, signing

ROOT = Path(__file__).resolve().parent.parent


def s(b: bytes) -> bytes:
    return len(b).to_bytes(4, "big") + b


def armour(blob: bytes) -> bytes:
    b64 = base64.b64encode(blob).decode()
    body = "\n".join(b64[i:i + 70] for i in range(0, len(b64), 70))
    return f"-----BEGIN SSH SIGNATURE-----\n{body}\n-----END SSH SIGNATURE-----\n".encode()


def sshsig(sig_type: bytes, tail: bytes = b"") -> bytes:
    """An SSHSIG in the real layout: magic, version, public key, namespace, reserved, hash, then the signature field
    (type, signature bytes and, for a security key, flags and counter)."""
    pub = s(sig_type) + s(b"\x00" * 32) + (s(b"ssh:strugglebus-signing") if sig_type.startswith(b"sk-") else b"")
    inner = s(sig_type) + s(b"\x11" * 64) + tail
    return armour(b"SSHSIG" + (1).to_bytes(4, "big") + s(pub) + s(b"strugglebus-release") + s(b"") + s(b"sha512")
                  + s(inner))


SK = b"sk-ssh-ed25519@openssh.com"


@pytest.mark.parametrize("flags, ok", [(0x05, True), (0x01, False), (0x04, False), (0x00, False), (0x25, True)])
def test_a_security_key_signature_needs_both_touch_and_pin(flags, ok):
    sig = sshsig(SK, bytes([flags]) + (319).to_bytes(4, "big"))
    assert signing.sk_flags(sig) == flags
    assert signing.touch_and_pin(sig) is ok


def test_other_key_types_have_no_flags_and_every_check_refuses_them():
    """A plain key's signature carries no touch or PIN at all: refused by selfcheck (u64-security 33891) and, now the
    contract vectors are hardware-key-shaped, by signing.py too (33892's gap closed; u64-security 34440)."""
    for kind in (b"rsa-sha2-512", b"ssh-ed25519", b"ecdsa-sha2-nistp256"):
        sig = sshsig(kind)
        assert signing.sk_flags(sig) is None and selfcheck.touch_and_pin(sig) is False
        assert signing.touch_and_pin(sig) is False


def test_the_start_check_takes_only_the_release_keys_type():
    sk_ecdsa = sshsig(b"sk-ecdsa-sha2-nistp256@openssh.com", b"\x05" + (1).to_bytes(4, "big"))
    assert selfcheck.touch_and_pin(sk_ecdsa) is True
    assert signing.touch_and_pin(sk_ecdsa) is False   # fleets and commands: sk-ssh-ed25519 only, as the App
    assert selfcheck.touch_and_pin(sk_ecdsa, (selfcheck.SK_ED25519,)) is False


def test_a_webauthn_signature_is_refused_though_ssh_keygen_takes_it():
    """Its signed data differs (u64-security 34440.4); contracts/fleet/fleet-webauthn.toml is one ssh-keygen verifies."""
    webauthn = sshsig(b"webauthn-sk-ecdsa-sha2-nistp256@openssh.com", b"\x05" + (1).to_bytes(4, "big"))
    assert signing.sk_flags(webauthn) is None
    assert signing.touch_and_pin(webauthn) is False and selfcheck.touch_and_pin(webauthn) is False


@pytest.mark.parametrize("tail", [
    b"\x05",                                   # cut before the counter
    b"\x05" + b"\x00\x00\x01",                  # a counter one byte short
    b"\x05" + (1).to_bytes(4, "big") + b"\x00",  # something after the counter
])
def test_a_flags_byte_without_exactly_its_counter_is_malformed(tail):
    """u64-security 34440.3: refused as malformed, never an exception that escapes."""
    sig = sshsig(SK, tail)
    with pytest.raises(ValueError):
        signing.sk_flags(sig)
    assert signing.touch_and_pin(sig) is False and selfcheck.touch_and_pin(sig) is False


@pytest.mark.parametrize("sig", [
    b"-----BEGIN SSH SIGNATURE-----\nnot base64!\n-----END SSH SIGNATURE-----\n",
    armour(b"NOTSIG" + b"\x00" * 40),
    sshsig(SK),            # no flags at all
    armour(b"SSHSIG\x00\x00\x00\x01" + s(b"short")),
])
def test_a_signature_that_cannot_be_taken_apart_is_refused(sig):
    assert signing.touch_and_pin(sig) is False


def test_the_real_release_signature_here_carries_touch_and_pin():
    """This repository's own release.toml.sig, made with the project's YubiKey (where the release lives here)."""
    real = ROOT / "release.toml.sig"
    if not real.is_file():
        pytest.skip("no release.toml.sig in this layout")
    assert signing.sk_flags(real.read_bytes()) == 0x05


def test_verify_refuses_a_touch_only_signature_that_ssh_keygen_accepted(tmp_path, monkeypatch):
    signers = tmp_path / "allowed_signers"
    signers.write_text('alice namespaces="strugglebus-release" sk-ssh-ed25519@openssh.com AAAA x\n')
    monkeypatch.setattr(signing, "_verify_as", lambda *a: 'Good "strugglebus-release" signature for alice with '
                                                          "ED25519-SK key SHA256:abc")
    touch_only = sshsig(SK, b"\x01" + (5).to_bytes(4, "big"))
    with_pin = sshsig(SK, b"\x05" + (6).to_bytes(4, "big"))
    v = signing.verify(b"data", touch_only, signing.NS_RELEASE, signers, "ssh-keygen", tmp_path / "w")
    assert (v.ok, v.reason, v.principal) == (False, "sk-no-pin", "alice")
    v = signing.verify(b"data", with_pin, signing.NS_RELEASE, signers, "ssh-keygen", tmp_path / "w")
    assert (v.ok, v.reason) == (True, "good")


KEYGEN = next((k for k in signing.KEYGEN_CANDIDATES[:2] if os.path.isfile(k)), None)
needs_keygen = pytest.mark.skipif(KEYGEN is None, reason="no Windows OpenSSH ssh-keygen")
FLAGS = [(0x05, True), (0x04, False), (0x01, False), (0x00, False)]
ALICE = SkKey(b"alice")
DATA = b"serial = 1\n"


def _signers(tmp_path: Path, namespaces: str, principal: str = "alice") -> Path:
    f = tmp_path / "allowed_signers"
    f.write_text(ALICE.signer_line(principal, namespaces) + "\n", encoding="ascii")
    return f


def _keygen_says(signers: Path, principal: str, ns: str, sig: bytes, tmp_path: Path) -> bool:
    (tmp_path / "s.sig").write_bytes(sig)
    (tmp_path / "d").write_bytes(DATA)
    with open(tmp_path / "d", "rb") as stdin:
        r = subprocess.run([KEYGEN, "-Y", "verify", "-f", str(signers), "-I", principal, "-n", ns, "-s",
                            str(tmp_path / "s.sig")], stdin=stdin, capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.startswith(f'Good "{ns}" signature')


@needs_keygen
@pytest.mark.parametrize("flags, ok", FLAGS)
def test_ssh_keygen_takes_any_flags_and_the_host_takes_only_touch_and_pin(flags, ok, tmp_path):
    """twb-dev 33889, pinned: ssh-keygen says Good at every flag value; signing.verify refuses all but 0x05."""
    signers = _signers(tmp_path, signing.NS_FLEET)
    sig = ALICE.sign(DATA, signing.NS_FLEET, flags)
    assert _keygen_says(signers, "alice", signing.NS_FLEET, sig, tmp_path)
    v = signing.verify(DATA, sig, signing.NS_FLEET, signers, KEYGEN, tmp_path / "w")
    assert (v.ok, v.reason) == ((True, "good") if ok else (False, "sk-no-pin"))
    assert signing.verify(b"serial = 2\n", sig, signing.NS_FLEET, signers, KEYGEN, tmp_path / "w").ok is False


@needs_keygen
@pytest.mark.parametrize("flags, ok", FLAGS)
def test_the_start_check_takes_only_touch_and_pin(flags, ok, tmp_path):
    signers = _signers(tmp_path, selfcheck.NAMESPACE)
    sig = ALICE.sign(DATA, selfcheck.NAMESPACE, flags)
    assert selfcheck.verify(DATA, sig, signers, KEYGEN, tmp_path / "w") is ok


@needs_keygen
def test_a_plain_key_is_refused_end_to_end_by_the_start_check(tmp_path):
    """A plain ed25519 key that ssh-keygen verifies (no flags at all): the start check and signing.verify both refuse
    it."""
    key = tmp_path / "id"
    subprocess.run([KEYGEN, "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True, capture_output=True)
    kind, blob = (tmp_path / "id.pub").read_text().split()[:2]
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'bob namespaces="strugglebus-fleet,strugglebus-release" {kind} {blob} t\n')
    data = tmp_path / "doc"
    data.write_bytes(DATA)
    for ns in ("strugglebus-fleet", "strugglebus-release"):
        subprocess.run([KEYGEN, "-Y", "sign", "-f", str(key), "-n", ns, str(data)], check=True, capture_output=True)
        sig = (tmp_path / "doc.sig").read_bytes()
        (tmp_path / "doc.sig").unlink()
        assert _keygen_says(signers, "bob", ns, sig, tmp_path)
        if ns == "strugglebus-fleet":
            v = signing.verify(DATA, sig, ns, signers, KEYGEN, tmp_path / "w")
            assert (v.ok, v.reason) == (False, "sk-no-pin")
        else:
            assert selfcheck.verify(DATA, sig, signers, KEYGEN, tmp_path / "w") is False


SHELLS = [s for s in (shutil.which("pwsh"), shutil.which("powershell")) if s]


def _ps(shell: str, script: Path, body: str):
    env = dict(os.environ)
    if shell.lower().endswith("powershell.exe"):
        env.pop("PSModulePath", None)
    driver = f"$ErrorActionPreference = 'Stop'\n. '{script}'\n{body}"
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", driver], capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL, env=env)
    assert r.returncode == 0, r.stderr + r.stdout
    return json.loads(r.stdout)


@needs_keygen
@pytest.mark.parametrize("shell", SHELLS)
def test_the_bootstrap_and_the_tools_updater_take_only_touch_and_pin(shell, tmp_path):
    """The two PowerShell verifiers, at every flag value, with the same genuine signatures."""
    out = {}
    for flags, _ in FLAGS:
        (tmp_path / f"rel-{flags}.sig").write_bytes(ALICE.sign(DATA, "strugglebus-release", flags))
        (tmp_path / f"tools-{flags}.sig").write_bytes(ALICE.sign(DATA, "strugglebus-tools", flags))
    (tmp_path / "data").write_bytes(DATA)
    rel_line = ALICE.signer_line("release", "strugglebus-release")
    tools_signers = tmp_path / "tools_signers"
    tools_signers.write_text(ALICE.signer_line("chris", "strugglebus-fleet,strugglebus-tools") + "\n", encoding="ascii")
    flags_list = ", ".join(str(f) for f, _ in FLAGS)
    boot = (f"$Keygen = '{KEYGEN}'; function Get-ReleaseSigners {{ '{rel_line}' + \"`n\" }}; "
            f"$d = [IO.File]::ReadAllBytes('{tmp_path / 'data'}'); "
            f"ConvertTo-Json -Compress @(foreach ($f in @({flags_list})) {{ "
            f"$r = Test-ReleaseSignature $d ([IO.File]::ReadAllText(\"{tmp_path}\\rel-$f.sig\")) $Keygen '{tmp_path}'; "
            "\"$($r[0]):$($r[1])\" })")
    out["bootstrap"] = _ps(shell, Path(__file__).resolve().parent.parent / "tools" / "bootstrap.ps1", boot)
    work = tmp_path / "work"
    work.mkdir()
    tools = (f"$Keygen = '{KEYGEN}'; $d = [IO.File]::ReadAllBytes('{tmp_path / 'data'}'); "
             f"ConvertTo-Json -Compress @(foreach ($f in @({flags_list})) {{ "
             f"$r = Test-ToolsSignature $d ([IO.File]::ReadAllText(\"{tmp_path}\\tools-$f.sig\")) '{work}' '{tools_signers}'; "
             "\"$($r[0]):$($r[1])\" })")
    out["tools"] = _ps(shell, Path(__file__).resolve().parent.parent / "setup" / "Update-Engines.ps1", tools)
    want = ["True:good", "False:no-pin", "False:no-pin", "False:no-pin"]
    assert out == {"bootstrap": want, "tools": want}
