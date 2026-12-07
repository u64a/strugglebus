"""B-121 phase 3a: SYSTEM's own decision (setup\\Update-Engines.ps1 Get-SignersDecision) gives every outcome in the
shared vectors, contracts/signers/expected.json (PR 331; u64-security 37895 and 37934). The reference verifier
(signers_reference.py) is checked against the same file, so the two can't drift. Real ssh-keygen, both PowerShells,
every case in one run of each shell."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "setup" / "Update-Engines.ps1"
VECTORS = ROOT.parent / "contracts" / "signers"
PWSH, WINPS = shutil.which("pwsh"), shutil.which("powershell")
SHELLS = [s for s in (PWSH, WINPS) if s]
KEYGEN = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh-keygen.exe"
pytestmark = pytest.mark.skipif(not SHELLS or not KEYGEN.is_file() or not (VECTORS / "expected.json").is_file(),
                                reason="needs PowerShell, Windows' ssh-keygen and contracts/signers")

EXPECTED = json.loads((VECTORS / "expected.json").read_text(encoding="utf-8")) if (VECTORS / "expected.json").is_file() else {}
# The vectors' outcome names against SYSTEM's: a refusal is 'refused' with the host's reason code (37920).
DECIDED = {"pending", "apply", "cancelled", "contested"}


def epoch(t: str) -> int:
    return int(dt.datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp())


DRIVER = r"""
function ConvertTo-Epoch($v) {
    # PowerShell 7's ConvertFrom-Json makes an ISO time a DateTime, and Parse would then read it back through the PC's
    # locale (10 Dec as 12 Oct here): take a DateTime as it is, and parse a string exactly, as UTC.
    if ($v -is [datetime]) { return ([DateTimeOffset]$v.ToUniversalTime()).ToUnixTimeSeconds() }
    return [DateTimeOffset]::ParseExact([string]$v, "yyyy-MM-dd'T'HH:mm:ss'Z'", [Globalization.CultureInfo]::InvariantCulture,
        [Globalization.DateTimeStyles]::AssumeUniversal).ToUnixTimeSeconds()
}
$results = [ordered]@{}
foreach ($case in (Get-Content -LiteralPath '@CASES@' -Raw | ConvertFrom-Json)) {
    $st = Get-Content -LiteralPath (Join-Path '@VECTORS@' "$case.state.json") -Raw | ConvertFrom-Json
    $work = Join-Path '@WORK@' $case
    New-Item -ItemType Directory -Force -Path $work | Out-Null
    $pinned = Join-Path $work 'allowed_signers'
    [IO.File]::WriteAllText($pinned, $st.allowed_signers, [Text.Encoding]::ASCII)
    $humans = @{}
    foreach ($p in $st.humans.PSObject.Properties) { $humans[$p.Name] = [string]$p.Value }
    $pending = $null
    if ($st.pending) {
        $pending = @{ serial = [long]$st.pending.serial; sha256 = [string]$st.pending.sha256
                      first = ConvertTo-Epoch $st.pending.first_seen
                      keep = @($st.pending.signers | Where-Object { $_.namespaces -contains 'strugglebus-signers' } | ForEach-Object { ($_.key -split ' ')[1] }) }
    }
    $now = ConvertTo-Epoch $st.now
    $ctx = @{ signers = $pinned; now = $now; humans = $humans; pending = $pending; contested = [bool]$st.contested
              serial = [long]$st.serial; high = 0 }
    $data = [IO.File]::ReadAllBytes((Join-Path '@VECTORS@' "$case.toml"))
    $sig = [IO.File]::ReadAllText((Join-Path '@VECTORS@' "$case.toml.sig"))
    $d = Get-SignersDecision $data $sig $ctx $work
    $r = [ordered]@{ outcome = $d.outcome; reason = $d.reason; first = $d.first }
    if ($d.outcome -eq 'apply') { $r.pinned = New-PinnedSignersText $st.allowed_signers $d.doc $now }
    $results[$case] = $r
}
ConvertTo-Json -Depth 4 -InputObject $results
"""


def run_all(shell: str, tmp_path: Path) -> dict:
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps(sorted(EXPECTED)), encoding="utf-8")
    body = (DRIVER.replace("@CASES@", str(cases)).replace("@VECTORS@", str(VECTORS))
            .replace("@WORK@", str(tmp_path / "work")))
    env = dict(os.environ)
    head = ""
    if shell == WINPS:
        env.pop("PSModulePath", None)
        head = "Import-Module (Join-Path $PSHOME 'Modules\\Microsoft.PowerShell.Security\\Microsoft.PowerShell.Security.psd1')\n"
    driver = f"$ErrorActionPreference = 'Stop'\n{head}. '{SCRIPT}'\n{body}"
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", driver], capture_output=True, text=True,
                       timeout=900, stdin=subprocess.DEVNULL, env=env)
    assert r.returncode == 0, r.stderr + r.stdout
    return json.loads(r.stdout)


@pytest.fixture(scope="module", params=SHELLS)
def decided(request, tmp_path_factory):
    return run_all(request.param, tmp_path_factory.mktemp("signers"))


def test_every_case_in_the_vectors_is_decided(decided):
    assert sorted(decided) == sorted(EXPECTED) and len(EXPECTED) >= 48


@pytest.mark.parametrize("case", sorted(EXPECTED))
def test_systems_outcome_is_the_vectors(decided, case):
    want, got = EXPECTED[case], decided[case]
    if "reason" in want:
        assert (got["outcome"], got["reason"]) == ("refused", want["reason"]), f"{case} (rule {want['rule']})"
    else:
        assert want["outcome"] in DECIDED
        assert got["outcome"] == want["outcome"], f"{case} (rule {want['rule']})"
    if want["outcome"] == "pending":
        assert got["first"] + 24 * 3600 == epoch(want["apply_at"])
    for fingerprint, at in (want.get("valid_after") or {}).items():
        va = dt.datetime.fromtimestamp(epoch(at), dt.timezone.utc).strftime("%Y%m%d%H%M%SZ")
        lines = [ln for ln in got["pinned"].splitlines() if f'valid-after="{va}"' in ln]
        assert len(lines) == 1, f"{case}: one key cooling until {at}"
