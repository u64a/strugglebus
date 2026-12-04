"""tools/sign-bootstrap.ps1: bootstrap.ps1 is Authenticode-signed only when it is exactly what a signed release
approved, and a signed copy passes only as "the released bytes + one timestamped signature by a certificate the
release names" (docs/app-host-integration.md 2.1; security review: sign only what the release key approved; check
the thumbprint, not the name; require the timestamp; pin current and next thumbprints in the release)."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "sign-bootstrap.ps1"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PWSH is None, reason="PowerShell 7 (pwsh) is not installed")

PLAIN = b"# bootstrap\nparam([string]$DataFile)\nWrite-Host 'hello'\n"
SHA = hashlib.sha256(PLAIN).hexdigest()
THUMB = "3FF059FA28ED74ACB229CBA2E670CEA565015238"
BLOCK = ("\r\n# SIG # Begin signature block\r\n# MIIFpAYJKoZIhvcNAQcCoIIFlTCCBZECAQExDzANBglghkgBZQMEAgEFADB5Bgor\r\n"
         "# BgEEAYI3AgEEoGswaTA0BgorBgEEAYI3AgEeMCYCAwEAAAQQH8w7YFlLCE63JNLG\r\n# SIG # End signature block\r\n")
AUTH = ROOT / "tests" / "data" / "authenticode"   # PLAIN, signed by signtool with a throwaway certificate (README.md there)
RELEASE = (f'serial = 7\nversion = "2026.11.27"\nbootstrap_sha256 = "{SHA}"\n'
           f'authenticode_thumbprints = ["{THUMB}", "{"A" * 40}"]\n')


def run(body: str, tmp_path: Path):
    driver = tmp_path / "d.ps1"
    driver.write_text(f". '{SCRIPT}'\n{body}", encoding="utf-8")
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(driver)], capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def bytes_literal(data: bytes) -> str:
    return "([byte[]](" + ",".join(str(b) for b in data) + "))" if data else "([byte[]]@())"


def facts_literal(text: str) -> str:
    return "(Get-ReleaseFacts '" + text.replace("'", "''") + "')"


def sig(status="Valid", thumb=THUMB, timestamp=True) -> str:
    stamp = "[pscustomobject]@{Subject='CN=Certum Timestamp'}" if timestamp else "$null"
    cert = f"[pscustomobject]@{{Thumbprint='{thumb}'}}" if thumb else "$null"
    return f"([pscustomobject]@{{Status='{status}'; SignerCertificate={cert}; TimeStamperCertificate={stamp}}})"


def test_the_release_facts_are_read_as_make_release_writes_them(tmp_path):
    got = run(f"ConvertTo-Json -Compress {facts_literal(RELEASE)}", tmp_path)
    assert got == {"bootstrap_sha256": SHA, "thumbprints": [THUMB, "A" * 40]}
    none = run(f"ConvertTo-Json -Compress {facts_literal('serial = 1')}", tmp_path)
    assert none["bootstrap_sha256"] == "" and none["thumbprints"] == []


def test_only_the_file_the_release_approved_is_signed(tmp_path):
    ok = run(f"ConvertTo-Json -Compress -InputObject (Test-UnsignedBootstrap {bytes_literal(PLAIN)} {facts_literal(RELEASE)})",
             tmp_path)
    assert ok == []
    doctored = run(f"ConvertTo-Json -Compress -InputObject (Test-UnsignedBootstrap {bytes_literal(PLAIN + b'#x')} "
                   f"{facts_literal(RELEASE)})", tmp_path)
    assert any("not the file this release approved" in p for p in doctored)
    already = run(f"ConvertTo-Json -Compress -InputObject (Test-UnsignedBootstrap {bytes_literal(PLAIN + BLOCK.encode())} "
                  f"{facts_literal(RELEASE)})", tmp_path)
    assert any("already signed" in p for p in already)
    nothumbs = run(f"ConvertTo-Json -Compress -InputObject (Test-UnsignedBootstrap {bytes_literal(PLAIN)} "
                   f"{facts_literal(RELEASE.split('authenticode')[0])})", tmp_path)
    assert any("authenticode_thumbprints" in p for p in nothumbs)


def problems(data: bytes, signature: str, tmp_path, release: str = RELEASE) -> list[str]:
    return run(f"ConvertTo-Json -Compress -InputObject (Test-SignedBootstrap {bytes_literal(data)} {facts_literal(release)} "
               f"{signature})", tmp_path)


def test_a_good_signed_copy_passes(tmp_path):
    good = (AUTH / "rfc3161-sha256.ps1").read_bytes()
    assert problems(good, sig(), tmp_path) == []
    assert problems(good, sig(thumb="A" * 40), tmp_path) == []  # the next certificate, pinned


@pytest.mark.parametrize("data, signature, why", [
    (PLAIN + b"#x" + BLOCK.encode(), sig(), "not the released bootstrap.ps1"),
    (PLAIN, sig(), "no signature block"),
    (PLAIN + BLOCK.encode() + b"Write-Host 'evil'\r\n", sig(), "something follows"),
    (PLAIN + BLOCK.encode() + BLOCK.encode()[2:], sig(), "more than one"),
    (PLAIN + BLOCK.replace("# BgEE", "Write-Host evil #").encode(), sig(), "not signature data"),
    (PLAIN + BLOCK.encode(), sig(status="HashMismatch"), "signature status"),
    (PLAIN + BLOCK.encode(), sig(status="NotSigned", thumb=""), "thumbprint"),
    (PLAIN + BLOCK.encode(), sig(thumb="B" * 40), "is not one the release names"),  # same name, other certificate
    (PLAIN + BLOCK.encode(), sig(timestamp=False), "no timestamp"),
    (PLAIN + BLOCK.encode(), sig(), "timestamp: unreadable"),
    ((AUTH / "legacy.ps1").read_bytes(), sig(), "a legacy (countersignature) timestamp"),
    ((AUTH / "none.ps1").read_bytes(), sig(), "no RFC 3161 timestamp"),
])
def test_anything_else_is_refused(data, signature, why, tmp_path):
    got = problems(data, signature, tmp_path)
    assert any(why in p for p in got), got


def test_the_release_must_verify_with_the_pinned_release_key(tmp_path):
    from workerhost import signing

    keygen = signing.find_ssh_keygen()
    if not keygen:
        pytest.skip("no ssh-keygen")
    for name in ("alice", "stranger"):
        subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(tmp_path / name)], check=True,
                       capture_output=True)
    kind, blob = (tmp_path / "alice.pub").read_text().split()[:2]
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'alice namespaces="strugglebus-release" {kind} {blob}\n')
    release = tmp_path / "release.toml"
    release.write_bytes(RELEASE.encode())

    def signed_by(key: str, ns: str) -> Path:
        Path(str(release) + ".sig").unlink(missing_ok=True)
        subprocess.run([keygen, "-Y", "sign", "-f", str(tmp_path / key), "-n", ns, str(release)], check=True,
                       capture_output=True)
        return Path(str(release) + ".sig")

    alice_fp = signing.read_signers(signers)[0].fingerprint

    def verifies(data: bytes, sig: Path, pinned: str = alice_fp) -> str:
        lit = bytes_literal(data)
        pin = f"@('{pinned}')" if pinned else "$ReleaseKeyFingerprints"
        return run(f"ConvertTo-Json (Test-ReleaseSignature '{keygen}' '{signers}' {lit} '{sig}' {pin})", tmp_path)

    assert verifies(RELEASE.encode(), signed_by("alice", "strugglebus-release")) == alice_fp
    assert verifies(RELEASE.encode() + b"#", signed_by("alice", "strugglebus-release")) == ""  # changed bytes
    assert verifies(RELEASE.encode(), signed_by("alice", "strugglebus-fleet")) == ""  # another namespace
    assert verifies(RELEASE.encode(), signed_by("stranger", "strugglebus-release")) == ""
    # The security review's case: a good signature by a key that the -Signers file lists but this script does not
    # pin (an agent could add its key to that file). With the script's own pins (the owner's YubiKeys), refused.
    assert verifies(RELEASE.encode(), signed_by("alice", "strugglebus-release"), pinned="") == ""


def test_the_pinned_release_keys_are_the_owners_three_yubikeys(tmp_path):
    got = run("ConvertTo-Json -Compress -InputObject $ReleaseKeyFingerprints", tmp_path)
    assert len(got) == 3 and all(fp.startswith("SHA256:") and len(fp) == 50 for fp in got)


def test_signing_appends_and_changes_nothing_before_the_block(tmp_path):
    """What the design rests on: signtool keeps the original bytes as an exact prefix, whatever the timestamp (the
    fixtures are PLAIN signed by a real signtool)."""
    for name in ("rfc3161-sha256.ps1", "legacy.ps1", "none.ps1"):
        got = run(f"$p = Split-SignedScript ([IO.File]::ReadAllBytes('{AUTH / name}')); ConvertTo-Json -Compress (Get-Sha256Hex $p.Content)",
                  tmp_path)
        assert got == SHA, name


def stamp_of(name, tmp_path):
    return run(f"$s = Get-BlockTimestamp (Split-SignedScript ([IO.File]::ReadAllBytes('{AUTH / name}'))).Block; "
               "ConvertTo-Json -Compress $s", tmp_path)


def test_the_timestamp_is_read_from_the_signature_itself(tmp_path):
    good = stamp_of("rfc3161-sha256.ps1", tmp_path)
    assert good["attributes"] == ["1.3.6.1.4.1.311.3.3.1"] and good["tokens"] == 1 and not good["legacy"]
    assert good["hash"] == "2.16.840.1.101.3.4.2.1" and good["covers"] is True and good["time"].endswith("Z")
    legacy = stamp_of("legacy.ps1", tmp_path)
    assert legacy["legacy"] is True and legacy["attributes"] == ["1.2.840.113549.1.9.6"] and legacy["tokens"] == 0
    assert stamp_of("none.ps1", tmp_path)["attributes"] == []


@pytest.mark.parametrize("change, why", [
    ({}, None),
    ({"hash": "1.3.14.3.2.26"}, "hash is 1.3.14.3.2.26, not SHA-256"),   # SHA-1: no TSA here will issue one, so built
    ({"covers": False}, "not over this signature"),                       # a token lifted from another signature
    ({"tokens": 2}, "2 RFC 3161 timestamps"),
    ({"hash": ""}, "could not be read"),
    ({"legacy": True}, "legacy"),
    ({"attributes": ["1.3.6.1.4.1.311.3.3.1", "1.3.6.1.4.1.311.2.4.1"]}, "unexpected unsigned attributes"),  # nested
])
def test_only_one_rfc3161_sha256_token_over_this_signature_passes(change, why, tmp_path):
    stamp = {"attributes": ["1.3.6.1.4.1.311.3.3.1"], "legacy": False, "tokens": 1, "hash": "2.16.840.1.101.3.4.2.1",
             "covers": True, "time": "2026-12-04T00:00:00Z"} | change
    lit = "@{" + "; ".join(f"{k} = {_ps(v)}" for k, v in stamp.items()) + "}"
    got = run(f"ConvertTo-Json -Compress -InputObject (Get-TimestampProblem {lit})", tmp_path)
    assert (got == []) if why is None else any(why in p for p in got), got


def _ps(v):
    if isinstance(v, bool):
        return "$true" if v else "$false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, list):
        return "@(" + ", ".join(f"'{x}'" for x in v) + ")"
    return f"'{v}'"


def test_signing_uses_signtool_with_an_rfc3161_sha256_timestamp_and_a_microsoft_signed_signtool():
    text = SCRIPT.read_text(encoding="ascii")
    assert "Set-AuthenticodeSignature" not in text.split("if ($Sign) {")[1]
    assert "'/tr', $TimestampServer, '/td', 'sha256'" in text and "'/fd', 'sha256'" in text and "'/sha1', $cert[0].Thumbprint" in text
    find = text[text.index("function Find-Signtool"):text.index("function Find-SshKeygen")]
    assert "Test-MicrosoftPublisher (Get-AuthenticodeSignature" in find
    assert find.index("Get-ChildItem 'C:") < find.index("Join-Path $env:LOCALAPPDATA")   # the admin-only SDK copy first


MS = "CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US"
MS_CA = "CN=Microsoft Code Signing PCA 2011, O=Microsoft Corporation, L=Redmond, S=Washington, C=US"


@pytest.mark.parametrize("status, subject, issuer, ok", [
    ("Valid", MS, MS_CA, True),
    ("Valid", MS, "CN=Some Public CA, O=Some CA Ltd, C=US", False),   # the right name, issued by someone else
    ("Valid", "CN=Microsoft Corporation, O=Evil Ltd", MS_CA, False),  # the CN alone is not the publisher
    ("Valid", MS.replace("Microsoft", "microsoft"), MS_CA, False),
    ("HashMismatch", MS, MS_CA, False),
    ("NotSigned", None, None, False),
])
def test_signtool_must_be_signed_by_microsoft_through_microsofts_own_chain(status, subject, issuer, ok, tmp_path):
    cert = "$null" if subject is None else f"[pscustomobject]@{{Subject='{subject}'; Issuer='{issuer}'}}"
    got = run(f"ConvertTo-Json (Test-MicrosoftPublisher ([pscustomobject]@{{Status='{status}'; SignerCertificate={cert}}}))",
              tmp_path)
    assert got is ok
