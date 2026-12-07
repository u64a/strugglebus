"""tools/bootstrap.ps1, verifying the host code before any of it runs (docs/app-host-integration.md 2.2 step 3): the
built-in release keys, the security-key flags, the host's own tree_sha256 rule and the release.toml reader. Each is
checked against the host's Python code or a real signature, in PowerShell 7 and in Windows PowerShell 5.1 (all a
fresh PC has)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from workerhost import signing, update

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "bootstrap.ps1"
PWSH = shutil.which("pwsh")
WINPS = shutil.which("powershell")
KEYGEN = next((k for k in signing.KEYGEN_CANDIDATES[:2] if Path(k).is_file()), None)
SHELLS = [s for s in (PWSH, WINPS) if s]
pytestmark = pytest.mark.skipif(not SHELLS, reason="no PowerShell")
REAL_TOML, REAL_SIG = ROOT / "release.toml", ROOT / "release.toml.sig"
# A real release and its real signature (serial 9, YubiKey A, touch and PIN), kept as test data: the live pair above
# doesn't match while a release PR waits for its signature, and that must not turn every release PR red.
SIGNED = ROOT / "tests" / "data" / "signed-release"
SIGNED_TOML, SIGNED_SIG = SIGNED / "release.toml", SIGNED / "release.toml.sig"


def clean_env(shell: str) -> dict:
    """Windows PowerShell 5.1 started from a PowerShell 7 session inherits 7's PSModulePath and then can't load its
    own modules (Get-Acl, Get-AuthenticodeSignature). A fresh PC starts 5.1 directly, so the tests drop it."""
    env = dict(os.environ)
    if shell == WINPS:
        env.pop("PSModulePath", None)
    return env


def run(body: str, shell: str):
    driver = f"$ErrorActionPreference = 'Stop'\n. '{SCRIPT}'\n{body}"
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", driver], capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL, env=clean_env(shell))
    assert r.returncode == 0, r.stderr + r.stdout
    return json.loads(r.stdout)


def test_the_release_keys_are_the_three_that_sign_bootstrap_pins():
    """The same YubiKeys everywhere: bootstrap.ps1's built-in keys have exactly sign-bootstrap.ps1's fingerprints."""
    text = SCRIPT.read_text(encoding="ascii")
    blobs = re.findall(r"'sk-ssh-ed25519@openssh\.com (AAAA[A-Za-z0-9+/=]+)'", text)
    fps = {"SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(b)).digest()).decode().rstrip("=")
           for b in blobs}
    pinned = set(re.findall(r"SHA256:[A-Za-z0-9+/]{43}", (ROOT / "tools" / "sign-bootstrap.ps1").read_text()))
    assert len(blobs) == 3 and fps == pinned


@pytest.mark.parametrize("shell", SHELLS)
def test_the_signers_file_allows_the_release_namespace_only(shell):
    out = run("ConvertTo-Json @(Get-ReleaseSigners)", shell)
    lines = [ln for ln in out[0].split("\n") if ln]
    assert len(lines) == 3 and all(ln.startswith('release namespaces="strugglebus-release" sk-ssh-ed25519') for ln in lines)


@pytest.mark.parametrize("shell", SHELLS)
def test_the_flags_of_the_real_release_signature(shell, tmp_path):
    out = run(f"ConvertTo-Json @(Get-SkFlags ([IO.File]::ReadAllText('{SIGNED_SIG}')))", shell)
    assert out == [5]  # touch and PIN, as the host's own check reads it (workerhost/signing.py)


def _with_tail(sig: bytes, tail: bytes) -> str:
    """An armoured SSHSIG whose inner signature blob ends in `tail` instead of its flags byte and counter."""
    import base64

    lines = sig.decode("ascii").splitlines()
    blob = base64.b64decode("".join(ln for ln in lines if not ln.startswith("-----")))
    i = 10
    for _ in range(4):
        i += 4 + int.from_bytes(blob[i:i + 4], "big")
    n = int.from_bytes(blob[i:i + 4], "big")
    inner = blob[i + 4:i + 4 + n][:-5] + tail
    out = blob[:i] + len(inner).to_bytes(4, "big") + inner
    b64 = base64.b64encode(out).decode("ascii")
    return "-----BEGIN SSH SIGNATURE-----\n" + b64 + "\n-----END SSH SIGNATURE-----\n"


@pytest.mark.parametrize("shell", SHELLS)
def test_the_flags_need_exactly_a_counter_after_them(shell):
    """u64-security 34503: a flags byte without exactly its four-byte counter is malformed, as selfcheck._sk_parts
    has it, so the PowerShell readers and the Python one agree on every signature."""
    from sksigner import SkKey

    good = SkKey(b"alice").sign(b"x", "strugglebus-release", 0x05)
    cases = {"exact": _with_tail(good, b"\x05" + (1).to_bytes(4, "big")), "cut": _with_tail(good, b"\x05"),
             "short": _with_tail(good, b"\x05\x00\x00\x01"), "extra": _with_tail(good, b"\x05" + (1).to_bytes(4, "big") + b"\x00")}
    body = "ConvertTo-Json -Compress @(" + ", ".join(
        f"$(try {{ Get-SkFlags '{v}' }} catch {{ 'threw' }})" for v in cases.values()) + ")"
    assert run(body, shell) == [5, "threw", "threw", "threw"]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_malformed_signature_throws(shell):
    out = run("try { Get-SkFlags \"-----BEGIN SSH SIGNATURE-----`nAAAA`n-----END SSH SIGNATURE-----\"; "
              "ConvertTo-Json @('no throw') } catch { ConvertTo-Json @('threw') }", shell)
    assert out == ["threw"]


@pytest.mark.parametrize("shell", SHELLS)
def test_tree_sha256_matches_the_hosts_rule_including_its_ordinal_sort(shell, tmp_path):
    files = {"wh.py": b"print('wh')\n", "README.md": b"# r\n", "config.template.toml": b"x = 1\n",
             "workerhost/Zed.py": b"z\n", "workerhost/abc.py": b"a\r\n", "workerhost/_b.py": b""}
    for p, data in files.items():
        (tmp_path / p).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / p).write_bytes(data)
    body = ("$f = @{}; " + "; ".join(f"$f['{p}'] = [IO.File]::ReadAllBytes('{tmp_path / p}')" for p in files)
            + "; ConvertTo-Json @(Get-TreeSha256 $f)")
    assert run(body, shell) == [update.tree_sha256(files)]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_installed_path_rule_is_the_hosts(shell):
    paths = ["wh.py", "README.md", "config.template.toml", "workerhost/host.py", "workerhost/sub/x.py",
             "workerhost/x.txt", "install.ps1", "tools/make-release.py", "WH.PY", "workerhost/a-b.py"]
    out = run("ConvertTo-Json @(" + ", ".join(f"(Test-InstalledPath '{p}')" for p in paths) + ")", shell)
    assert out == [update.wanted(p) for p in paths]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_real_release_toml_reads(shell):
    if not REAL_TOML.is_file():
        pytest.skip("no release.toml in this layout")
    out = run(f"ConvertTo-Json (Read-ReleaseText ([IO.File]::ReadAllText('{REAL_TOML}'))) -Compress", shell)
    rel = update.parse_release(REAL_TOML.read_bytes())
    assert (out["serial"], out["version"], out["commit"], out["tree_sha256"]) == (
        rel.serial, rel.version, rel.commit, rel.tree_sha256)


@pytest.mark.parametrize("text, why", [
    ('serial = 1\nversion = "1"\ncommit = "' + "a" * 40 + '"\n', "no tree_sha256"),
    ('serial = 1\nserial = 2\nversion = "1"\ncommit = "' + "a" * 40 + '"\ntree_sha256 = "' + "b" * 64 + '"\n', "twice"),
    ('serial = 1\nversion = "1"\ncommit = "ABC"\ntree_sha256 = "' + "b" * 64 + '"\n', "no commit"),
    ('serial = 1\nversion = "1"\n[t]\ncommit = "' + "a" * 40 + '"\ntree_sha256 = "' + "b" * 64 + '"\n', "no commit"),
])
def test_a_bad_release_toml_is_refused(text, why):
    out = run("try { Read-ReleaseText \"" + text.replace('"', '`"').replace("\n", "`n")
              + "\" | Out-Null; ConvertTo-Json @('read') } catch { ConvertTo-Json @($_.Exception.Message) }", SHELLS[0])
    assert why in out[0]


@pytest.mark.skipif(KEYGEN is None, reason="no Windows OpenSSH ssh-keygen")
@pytest.mark.parametrize("shell", SHELLS)
def test_the_real_release_verifies_and_a_changed_byte_does_not(shell, tmp_path):
    changed = tmp_path / "changed.toml"
    changed.write_bytes(SIGNED_TOML.read_bytes().replace(b"serial = ", b"serial =  ", 1))
    body = (f"$w = '{tmp_path}'; $sig = [IO.File]::ReadAllText('{SIGNED_SIG}'); "
            f"$a = Test-ReleaseSignature ([IO.File]::ReadAllBytes('{SIGNED_TOML}')) $sig '{KEYGEN}' $w; "
            f"$b = Test-ReleaseSignature ([IO.File]::ReadAllBytes('{changed}')) $sig '{KEYGEN}' $w; "
            "ConvertTo-Json @(($a -join ':'), ($b -join ':'))")
    assert run(body, shell) == ["True:good", "False:bad-signature"]


def load_make_release():
    import importlib.util

    spec = importlib.util.spec_from_file_location("make_release", ROOT / "tools" / "make-release.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("shell", SHELLS)
def test_the_installer_rule_is_the_same_in_both_places(shell):
    mr = load_make_release()
    paths = ["install.ps1", "setup/10-debloat.ps1", "setup/debloat.txt", "setup/sub/x.ps1", "setup/x.py",
             "tools/bootstrap.ps1", "INSTALL.PS1", "wh.py"]
    out = run("ConvertTo-Json @(" + ", ".join(f"(Test-InstallerPath '{p}')" for p in paths) + ")", shell)
    assert out == [bool(mr.INSTALLER_RE.fullmatch(p)) for p in paths]


def test_installer_sha256_covers_install_ps1_and_setup_at_a_commit():
    """Against this repository's HEAD, in either layout (the code at the top, or in worker-host/)."""
    mr = load_make_release()
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=ROOT, capture_output=True, text=True,
                         check=True).stdout.strip()
    path = "" if Path(top).resolve() == ROOT.resolve() else ROOT.relative_to(Path(top)).as_posix()
    files = mr.installer_files("HEAD", path)
    assert "install.ps1" in files and any(p.startswith("setup/") for p in files)
    assert all(mr.INSTALLER_RE.fullmatch(p) for p in files)
    assert mr.installer_sha256("HEAD", path) == update.tree_sha256(files)
    text = mr.release_text(9, "2026.11.28", "a" * 40, "b" * 64, False, "n", installer="c" * 64)
    assert 'installer_sha256 = "' + "c" * 64 + '"' in text and update.parse_release(text.encode()).serial == 9


@pytest.mark.parametrize("shell", SHELLS)
def test_an_older_release_or_one_without_installer_sha256_is_refused(shell):
    base = {"serial": 9, "version": "x", "commit": "a" * 40, "tree_sha256": "b" * 64}
    cases = [dict(base, installer_sha256="c" * 64), dict(base, serial=8, installer_sha256="c" * 64), base]
    body = "ConvertTo-Json @(" + ", ".join(
        "(Test-ReleaseFloor @{" + "; ".join(f"{k} = '{v}'" for k, v in c.items()) + "})" for c in cases) + ")"
    assert run(body, shell) == [True, False, False]


def test_the_signed_test_release_is_a_real_one():
    """The test data is the real serial 9 (u64a/strugglebus 5ae86d2), byte for byte, and parses as a release."""
    assert hashlib.sha256(SIGNED_TOML.read_bytes()).hexdigest() == \
        "c02a2431331fb8cd8b64a63ccd008c1d8154466c95da14be92e3bdbc089492ce"
    assert hashlib.sha256(SIGNED_SIG.read_bytes()).hexdigest() == \
        "6c17021d84739891da7e55c4d8f34603e502cfa2331212d62e11cc36d4cff839"
    rel = update.parse_release(SIGNED_TOML.read_bytes())
    assert (rel.serial, rel.version) == (9, "2026.11.27.4")


@pytest.mark.parametrize("shell", SHELLS)
def test_the_prerequisites_follow_the_engines(shell):
    out = run("ConvertTo-Json @(((Get-NeededPrereqs @('ghcp')) -join ','), ((Get-NeededPrereqs @('claude', 'ghcp')) -join ','), "
              "((Get-NeededPrereqs @('evil')) -join ','))", shell)
    assert out == ["python,git,pwsh,gh,ghcp", "python,git,pwsh,gh,claude,ghcp", "python,git,pwsh,gh"]


def test_the_release_source_and_ssh_keygen_are_built_in_not_from_the_data_file():
    text = SCRIPT.read_text(encoding="ascii")
    assert "$ReleaseRepo = 'https://github.com/u64a/strugglebus'" in text and "$ReleaseFolder = 'worker-host'" in text
    assert "System32\\OpenSSH\\ssh-keygen.exe" in text and "$SB.release" not in text


@pytest.mark.skipif(KEYGEN is None or shutil.which("git") is None, reason="needs git and Windows OpenSSH")
def test_the_whole_fetch_against_this_repositorys_signed_release(tmp_path):
    """Get-VerifiedRelease against a clone of this repository's own main: the real signed release is verified and
    exactly its host and installer files are staged. A release without installer_sha256 is refused before anything
    is staged instead. (The VM test runs the same against github.com.)"""
    top = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip())
    folder = ROOT.relative_to(top).as_posix() if top.resolve() != ROOT.resolve() else ""
    if not folder:
        pytest.skip("needs the monorepo layout")
    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", "main"], cwd=top, capture_output=True).returncode:
        pytest.skip("no local main branch to clone (a CI checkout)")
    # A push to main checks out with a main branch but shallow (actions/checkout, depth 1), and a partial
    # (--filter=blob:none) clone of a shallow folder never finishes: the job timed out on every push to main
    # (bus-dev, #humans 29253). A host always clones from github.com, never a shallow folder.
    if subprocess.run(["git", "rev-parse", "--is-shallow-repository"], cwd=top, capture_output=True,
                      text=True).stdout.strip() == "true":
        pytest.skip("a shallow checkout can't be partially cloned (a CI push to main)")
    main_toml = subprocess.run(["git", "show", f"main:{folder}/release.toml"], cwd=top, capture_output=True).stdout
    git = shutil.which("git")
    body = (f"function Say([string]$t) {{ }}; $Keygen = '{KEYGEN}'; $GitTestAllow = @('-c', 'protocol.file.allow=always'); "
            f"try {{ $r = Get-VerifiedRelease '{git}' '{tmp_path}' '{top.as_posix()}' '{folder}'; "
            "ConvertTo-Json @(\"serial $($r.release.serial)\", (Test-SameBytes (Join-Path $r.stage 'setup\\Update-Engines.ps1') "
            "([byte[]]$r.installer['setup/Update-Engines.ps1']))) } catch { ConvertTo-Json @($_.Exception.Message) }")
    out = run(body, PWSH or SHELLS[0])
    if b"installer_sha256" not in main_toml:
        assert "no installer_sha256" in out[0] and not (tmp_path / "stage").exists()
        return
    rel = update.parse_release(main_toml)
    assert out == [f"serial {rel.serial}", True], out   # the updater's script staged as the signed bytes (33599)
    staged = sorted(p.relative_to(tmp_path / "stage").as_posix() for p in (tmp_path / "stage").rglob("*") if p.is_file())
    assert "wh.py" in staged and "install.ps1" in staged and any(p.startswith("setup/") for p in staged)
    assert all(update.wanted(p) or load_make_release().INSTALLER_RE.fullmatch(p) for p in staged)


def test_what_the_elevated_scripts_load_is_all_covered_by_the_signed_hashes():
    """install.ps1 and setup\\*.ps1 run as administrator from the bootstrap. Every file they load from their own
    folder must be covered by tree_sha256 or installer_sha256 (u64-security, #humans 28905), so a new helper can't
    run unhashed. Two named exceptions: keys\\allowed_signers (only with -PinSigners, never used by the bootstrap,
    which pins its own) and the .git existence check."""
    mr = load_make_release()
    allowed_exceptions = {"keys/allowed_signers", ".git"}
    for script in [ROOT / "install.ps1", *sorted((ROOT / "setup").glob("*.ps1"))]:
        text = script.read_text(encoding="utf-8")
        assert not re.search(r"Import-Module|\.psm1|\.psd1|^\s*\.\s+\S", text, re.M), script.name
        for ref in re.findall(r"Join-Path \$(?:Source|PSScriptRoot)\s+'([^']+)'", text, re.I):
            rel = ref.replace("\\", "/")
            base = "setup/" if script.parent.name == "setup" else ""
            path = base + rel
            if path in allowed_exceptions:
                continue
            if path.endswith("/*.py"):
                assert path == "workerhost/*.py", path  # every one of them is in tree_sha256
                continue
            assert update.wanted(path) or mr.INSTALLER_RE.fullmatch(path), f"{script.name} loads {path}, not hashed"


def test_setup_holds_only_files_the_installer_hash_covers():
    mr = load_make_release()
    extra = [p.name for p in (ROOT / "setup").iterdir() if not mr.INSTALLER_RE.fullmatch(f"setup/{p.name}")]
    assert extra == []  # the bootstrap refuses a release whose setup\ holds anything else


@pytest.mark.parametrize("shell", SHELLS)
def test_microsoft_is_read_from_the_organisation_field_only(shell):
    names = ["CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US",
             "CN=Microsoft Code Signing PCA 2011, O=Microsoft Corporation, L=Redmond, S=Washington, C=US",
             "CN=Evil, O=Microsoft Corporation Ltd, C=US", "CN=O=Microsoft Corporation, O=Evil", "O=microsoft corporation"]
    out = run("ConvertTo-Json @(" + ", ".join(f"(Test-MicrosoftName '{n}')" for n in names) + ")", shell)
    assert out == [True, True, False, False, False]


def test_the_powershell_pin_is_the_agreed_one():
    """Three independent sources agreed on this file (#humans 28927-28929): change it only with a new agreement."""
    text = SCRIPT.read_text(encoding="ascii")
    assert "version = '7.6.10'; line = 'LTS'; file = 'PowerShell-7.6.10-win-x64.zip'; size = 109626781" in text
    assert "sha256 = '7D871531806EB1646264E4BBABD9F0C30C23355591BC756BB9909448C29AE166'" in text
    assert "url = 'https://github.com/PowerShell/PowerShell/releases/download/v7.6.10/PowerShell-7.6.10-win-x64.zip'" in text
    assert "Microsoft.PowerShell" not in text  # never the MSIX


@pytest.mark.parametrize("shell", SHELLS)
def test_user_writable_folders_are_spotted(shell, tmp_path):
    mine = tmp_path / "mine"
    mine.mkdir()
    out = run(f"ConvertTo-Json @((Test-UserWritable '{tmp_path / 'missing'}'), (Test-UserWritable 'C:\\Windows\\System32'))",
              shell)
    assert out == [True, False]  # a missing folder counts as writable; System32 is not


def test_the_bootstrap_parses():
    """A parse error stops the whole script loading (a "$Name:" in a string is the usual one)."""
    r = subprocess.run([SHELLS[0], "-NoProfile", "-NonInteractive", "-Command",
                        f"$t = $null; $e = $null; [void][Management.Automation.Language.Parser]::ParseFile('{SCRIPT}', "
                        "[ref]$t, [ref]$e); $e.Count"], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "0", r.stdout + r.stderr


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_hostile_user_gitconfig_cannot_steer_the_elevated_git(tmp_path):
    """The operator's ~/.gitconfig is writable by any unelevated program of theirs: an `insteadOf` to `ext::` would run
    a command as administrator at the clone (u64-security, #humans 28966). The bootstrap's git reads no user or
    system config and allows only https (here, plus the test's own file transport)."""
    origin = tmp_path / "origin"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    hostile_home = tmp_path / "hostile-home"
    hostile_home.mkdir()
    marker = tmp_path / "PWNED.txt"
    (hostile_home / ".gitconfig").write_text(
        f'[url "ext::cmd.exe /c echo pwned > {marker.as_posix()}"]\n\tinsteadOf = {origin.as_posix()}\n'
        '[protocol "ext"]\n\tallow = always\n[core]\n\tsshCommand = cmd.exe /c echo pwned\n', encoding="ascii")
    work = tmp_path / "work"
    work.mkdir()
    env = dict(os.environ, HOME=str(hostile_home), USERPROFILE=str(hostile_home), XDG_CONFIG_HOME=str(hostile_home))
    git = shutil.which("git")
    driver = (f"$ErrorActionPreference = 'Stop'\n. '{SCRIPT}'\n$GitTestAllow = @('-c', 'protocol.file.allow=always')\n"
              f"try {{ Invoke-GitBytes '{git}' @('clone', '--quiet', '--bare', '{origin.as_posix()}', '{(work / 'm').as_posix()}') "
              f"'{work}' | Out-Null; 'cloned' }} catch {{ \"failed: $($_.Exception.Message)\" }}\n"
              f"$c = Invoke-GitBytes '{git}' @('config', '--show-origin', '--list') '{work}'; [Text.Encoding]::UTF8.GetString($c)")
    r = subprocess.run([PWSH or SHELLS[0], "-NoProfile", "-NonInteractive", "-Command", driver], capture_output=True,
                       text=True, timeout=120, env=env)
    assert not marker.exists(), "the hostile config ran a command"
    assert "cloned" in r.stdout, r.stdout + r.stderr
    assert "hostile-home" not in r.stdout and "insteadof" not in r.stdout.lower()  # the user's config wasn't read at all


def test_winget_is_never_called_through_path():
    text = SCRIPT.read_text(encoding="ascii")
    assert "& winget" not in text and "& (Get-Winget)" in text
    assert "Get-AppxPackage -Name 'Microsoft.DesktopAppInstaller'" in text


def test_the_usage_example_skips_the_operators_profile():
    text = SCRIPT.read_text(encoding="ascii")
    assert "powershell -NoProfile -ExecutionPolicy Bypass -File .\\bootstrap.ps1" in text
    assert "powershell -ExecutionPolicy Bypass -File" not in text


@pytest.mark.parametrize("shell", SHELLS)
def test_the_account_password_is_long_random_and_varied(shell):
    body = ("$a = @(1..3 | ForEach-Object { $s = New-RandomPassword; "
            "$b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s); "
            "try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) } }); "
            "ConvertTo-Json @($a)")
    pws = run(body, shell)
    assert len(set(pws)) == 3 and all(len(p) == 32 for p in pws)
    for p in pws:
        assert re.search("[A-Z]", p) and re.search("[a-z]", p) and re.search("[0-9]", p) and re.search(r"[^A-Za-z0-9]", p)
        assert not re.search(r"[\s\"'`$]", p)  # nothing a shell or a quote could break


@pytest.mark.parametrize("shell", SHELLS)
def test_the_pinned_list_is_the_sites_keys_plus_the_release_keys(shell):
    site = ['coord namespaces="strugglebus-fleet" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA test']
    out = run(f"ConvertTo-Json @(Get-PinnedSignersText @('{site[0]}'))", shell)
    lines = [ln for ln in out[0].split("\n") if ln]
    assert lines[0] == site[0] and len(lines) == 4
    assert all(ln.startswith('release namespaces="strugglebus-release" sk-ssh-ed25519@openssh.com ') for ln in lines[1:])


@pytest.mark.parametrize("shell", SHELLS)
def test_the_generated_site_file_is_one_the_host_accepts(shell, tmp_path):
    body = ("ConvertTo-Json @(Get-SiteText @{ bus_url = 'https://bus.example.lan'; fleet_source = 'bus'; "
            "remotes = @('https://github.com/acme/', 'https://forgejo.example.lan/') })")
    text = run(body, shell)[0]
    site = tmp_path / "site.toml"
    site.write_text(text, encoding="ascii")
    r = subprocess.run([sys.executable, "-I", str(ROOT / "workerhost" / "sitefile.py"), str(site)], capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "bus.example.lan" in r.stdout and "acme" in r.stdout


def test_steps_4_to_6_keep_the_password_out_of_arguments_and_transcripts():
    """u64-security, #humans 28966: the password goes to install.ps1 on stdin only; no transcript, no plain-text
    conversion beyond that one write."""
    text = SCRIPT.read_text(encoding="ascii")
    assert "Start-Transcript" not in text and "ConvertFrom-SecureString" not in text
    assert "'-PasswordStdin'" in text and "-Password $" not in text.split("function Invoke-Install")[1].split("if ($MyInvocation")[0]
    assert text.count("PtrToStringBSTR") == 1  # the stdin write, nowhere else


INF = ("[Unicode]\r\nUnicode=yes\r\n[Privilege Rights]\r\nSeBatchLogonRight = *S-1-5-32-544,*S-1-5-32-551\r\n"
       "SeDenyNetworkLogonRight = *S-1-5-32-546\r\n[Version]\r\nsignature=\"$CHICAGO$\"\r\nRevision=1\r\n")


@pytest.mark.parametrize("shell", SHELLS)
def test_the_four_logon_denials_are_added_once_and_nothing_else_changes(shell, tmp_path):
    f = tmp_path / "rights.inf"
    f.write_text(INF, encoding="ascii", newline="")
    sid = "S-1-5-21-1-2-3-1001"
    body = (f"$t = [IO.File]::ReadAllText('{f}'); $a = Update-UserRightsInf $t '{sid}' $DeniedRights; "
            f"$b = Update-UserRightsInf $a '{sid}' $DeniedRights; ConvertTo-Json @($a, ($a -ceq $b))")
    out, same = run(body, shell)
    lines = out.split("\r\n")
    assert same is True  # running it again changes nothing
    assert "SeDenyNetworkLogonRight = *S-1-5-32-546,*" + sid in lines  # an existing holder kept, ours added
    for right in ("SeDenyInteractiveLogonRight", "SeDenyRemoteInteractiveLogonRight", "SeDenyServiceLogonRight"):
        assert f"{right} = *{sid}" in lines
    assert "SeBatchLogonRight = *S-1-5-32-544,*S-1-5-32-551" in lines  # the batch right untouched
    assert lines.index("[Version]") > max(i for i, ln in enumerate(lines) if ln.startswith("SeDeny"))  # inside the section


def test_the_one_time_code_never_reaches_a_command_line():
    text = SCRIPT.read_text(encoding="ascii")
    enrol = text.split("function Invoke-Enrol")[1].split("function Start-Host")[0]
    assert "'--code-stdin'" in enrol and "$data.enrol_code)" not in enrol.split("Invoke-AsAccount")[1].split(")")[0]
    assert "Clear-EnrolCode $data" in enrol  # blanked in the file straight after


@pytest.mark.parametrize("target, want", [
    (r"C:\Program Files\WinGet\Packages\GitHub.Copilot_x\copilot.exe", r"C:\Program Files\WinGet\Packages\GitHub.Copilot_x"),
    (r"c:\program files\winget\packages\Anthropic.ClaudeCode_x\bin\claude.exe",
     r"C:\Program Files\WinGet\Packages\Anthropic.ClaudeCode_x"),
    (r"C:\Program Files\WinGet\Packages\..\..\Windows\notepad.exe", None),   # never resets outside the root
    (r"C:\Program Files\WinGet\Packages", None),
    (r"C:\Program Files\GitHub CLI\gh.exe", None),
    (r"C:\Program Files\WinGet\PackagesEvil\x\y.exe", None),
])
@pytest.mark.parametrize("shell", SHELLS)
def test_only_a_winget_package_folder_has_its_permissions_reset(target, want, shell):
    got = run(f"ConvertTo-Json @(Get-WingetPackageDir '{target}' 'C:\\Program Files\\WinGet\\Packages')", shell)
    assert got == [want]


ISOLATION_SHA256 ="f06206c54d3d5dfbe8cf35b55563af1cf0021554d0b12505c4a08ccc3cc4b3b9"  # B-127's two exec hits, for u64-security's review (35695); was a938e459 (32606)


def test_the_vendored_isolation_check_is_u64_securitys_reviewed_version():
    """It's dot-sourced ELEVATED by the bootstrap, so an update is a security change: u64-security posts the new hash
    and reviews it, and this pin changes with it (#humans 29003)."""
    script = ROOT / "setup" / "Get-WorkerIsolationHits.ps1"
    if not script.is_file():
        pytest.skip("not vendored in this checkout yet (u64a/strugglebus PR 59)")
    # The COMMITTED bytes (LF), as the bootstrap reads them; a Windows checkout writes .ps1 with CRLF
    # (.gitattributes), so the working file is compared with its line endings undone.
    blob = subprocess.run(["git", "cat-file", "blob", "HEAD:./setup/Get-WorkerIsolationHits.ps1"], cwd=ROOT,
                          capture_output=True)
    raw = blob.stdout if blob.returncode == 0 else script.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == ISOLATION_SHA256 and b"\r" not in raw


def test_step_11_shows_paths_at_the_console_only_and_gives_the_host_counts():
    text = SCRIPT.read_text(encoding="ascii")
    step = text.split("function Invoke-IsolationCheck")[1].split("function Remove-DataFileOffer")[0]
    assert "setup\\Get-WorkerIsolationHits.ps1" in step and "-Account $account -Exclude" in step
    record = step.split("$record = ")[1].split("}")[0]
    assert "exec_hits = $execCount" in record and "info_hits = $info.Count" in record
    assert "$execCount = -1" in step  # a check that fails counts as weak, never as clean
    assert "$h" not in record and ".Path" not in record and ".Source" not in record  # counts only, never a path


@pytest.mark.parametrize("shell", SHELLS)
def test_sign_in_commands_for_a_device_code_and_for_a_browser_here(shell):
    body = ("$r = @{}; foreach ($m in 'device', 'browser') { foreach ($e in 'gh', 'ghcp', 'claude') { "
            "$r[\"$e-$m\"] = (Get-SignInCommand $e \"C:\\t\\$e.exe\" $m).cmd } }; ConvertTo-Json $r")
    got = run(body, shell)
    assert got["ghcp-device"] == '"C:\\t\\ghcp.exe" login --device-code'
    assert got["ghcp-browser"] == '"C:\\t\\ghcp.exe" login'
    assert got["gh-device"].startswith('set "GH_BROWSER=') and "auth setup-git" in got["gh-device"]
    assert "GH_BROWSER" not in got["gh-browser"] and "auth setup-git" in got["gh-browser"]
    assert got["claude-device"] == got["claude-browser"] == '"C:\\t\\claude.exe"'


def test_enrolment_runs_before_the_sign_ins_and_the_denials_always_follow():
    main = SCRIPT.read_text(encoding="ascii").split("InvocationName -eq '.') { return }")[1]
    inner = next(part for part in main.split("try {")[1:] if "Invoke-Enrol" in part.split("} finally {")[0])
    block = inner.split("} finally {")  # the sign-ins' own try, inside the work folder's
    assert block[0].index("Invoke-Enrol") < block[0].index("Invoke-SignIn")  # the App's code lasts 15 minutes
    assert "Set-HostLogonRights" in block[1]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_stray_windows_gitconfig_is_refused_before_and_removed_after(shell, tmp_path):
    stray = tmp_path / ".gitconfig"
    body = (f"function Say {{ }}; $StrayGitConfig = '{stray}'; $r = @{{}}; "
            "try { Test-StrayGitConfig; $r.absent = 'ok' } catch { $r.absent = $_.Exception.Message }; "
            "Set-Content -LiteralPath $StrayGitConfig 'x'; "
            "try { Test-StrayGitConfig; $r.before = 'ok' } catch { $r.before = 'refused' }; "
            "Test-StrayGitConfig -Remove; $r.after = (Test-Path -LiteralPath $StrayGitConfig); ConvertTo-Json $r")
    got = run(body, shell)
    assert got == {"absent": "ok", "before": "refused", "after": False}


def test_the_stray_gitconfig_is_checked_at_the_start_and_after_the_sign_ins():
    main = SCRIPT.read_text(encoding="ascii").split("InvocationName -eq '.') { return }")[1]
    assert main.index("Test-StrayGitConfig\n") < main.index("Install-Prereqs")
    assert main.index("Invoke-SignIn") < main.index("Test-StrayGitConfig -Remove") < main.index("} finally {")


ADMINS, SYSTEM_SID, USERS, AUTH_USERS, BOB = "S-1-5-32-544", "S-1-5-18", "S-1-5-32-545", "S-1-5-11", "S-1-5-21-1-2-3-1001"
FULL, READ_RUN, MODIFY, WRITE_DATA = 2032127, 1179817, 1245631, 2


@pytest.mark.parametrize("owner, aces, bad", [
    (ADMINS, [(ADMINS, FULL, True, False), (SYSTEM_SID, FULL, True, False), (USERS, READ_RUN, True, False),
              ("S-1-3-0", FULL, True, True)], None),                        # what the test VM's root has
    (BOB, [(ADMINS, FULL, True, False)], "owned by"),                        # owned by a user
    (ADMINS, [(USERS, MODIFY, True, False)], "may write"),                   # Users can change it
    (ADMINS, [(AUTH_USERS, WRITE_DATA, True, False)], "may write"),          # one write bit is enough
    (ADMINS, [(BOB, FULL, True, False)], "may write"),
    (ADMINS, [("S-1-3-0", FULL, True, False)], "may write"),                 # CREATOR OWNER on the folder itself
    (ADMINS, [(USERS, MODIFY, False, False)], None),                         # a deny entry grants nothing
])
@pytest.mark.parametrize("shell", SHELLS)
def test_the_winget_root_must_be_safe_before_a_package_inherits_from_it(owner, aces, bad, shell):
    items = ", ".join(f"@{{ sid = '{s}'; rights = {r}; allow = ${str(a).lower()}; inheritOnly = ${str(i).lower()} }}"
                      for s, r, a, i in aces)
    got = run(f"ConvertTo-Json @(Get-AclProblem '{owner}' @({items}))", shell)
    assert (got == [None]) if bad is None else (bad in got[0])


@pytest.mark.parametrize("shell", SHELLS)
def test_the_winget_root_check_reads_the_acl_in_both_powershells(shell, tmp_path):
    """Under PowerShell 7 the check died calling DirectoryInfo.GetAccessControl, which .NET Core doesn't have (the
    DevBox, 28 Nov). A test's temporary folder must be refused BY THE CHECK, in both shells: its reason depends on the
    machine (owned by the test user here; OWNER RIGHTS may write on GitHub's runner, whose user is an administrator)."""
    got = run(f"try {{ Assert-WingetRootSafe '{tmp_path}'; ConvertTo-Json @('passed') }} "
              "catch { ConvertTo-Json @($_.Exception.Message) }", shell)
    assert "is not safe to inherit from" in got[0] and ("owned by" in got[0] or "may write" in got[0]), got


@pytest.mark.parametrize("shell", SHELLS)
def test_the_work_folder_is_removed_and_nothing_else_ever_is(shell, tmp_path):
    """u64-security 29403: the DevBox's runs left their bootstrap-<guid> folders (a git mirror, staged copies)."""
    sb = tmp_path / "strugglebus"
    work = sb / ("bootstrap-" + "a" * 32)
    (work / "mirror" / "objects").mkdir(parents=True)
    obj = work / "mirror" / "objects" / "pack"
    obj.write_bytes(b"x")
    os.chmod(obj, 0o444)  # git's objects are read-only
    other = sb / "bootstrap"  # prox-manager's sbdrop chroot: never touched
    other.mkdir()
    odd = sb / ("bootstrap-" + "b" * 31)
    odd.mkdir()
    outside = tmp_path / ("bootstrap-" + "c" * 32)
    outside.mkdir()
    pd = str(tmp_path)
    run(f"function Say([string]$t) {{ }}; "  # the root as a parameter: the script never reads $env:ProgramData
        f"foreach ($w in @('{work}', '{other}', '{odd}', '{outside}')) {{ Remove-WorkFolder $w '{pd}' }}; ConvertTo-Json @('ok')", shell)
    assert not work.exists() and other.is_dir() and odd.is_dir() and outside.is_dir()


def test_the_work_folder_goes_in_a_finally_round_every_step():
    main = SCRIPT.read_text(encoding="ascii").split("if ($MyInvocation.InvocationName -eq '.') { return }")[1]
    body = main.split("$work = New-AdminOnlyFolder")[1]
    assert body.index("try {") < body.index("Install-Prereqs") < body.index("Remove-DataFileOffer")
    assert body.rstrip().endswith("} finally {\n    Remove-WorkFolder $work\n}")


def test_a_missing_machine_copy_is_installed_even_beside_a_per_user_one():
    """winget says "already installed" for a per-user copy and installs nothing machine-wide without --force."""
    prereqs = SCRIPT.read_text(encoding="ascii").split("function Install-Prereqs")[1].split("\n}\n")[0]
    assert "'--scope', 'machine', '--force'" in prereqs


def test_the_winget_root_is_checked_before_any_reset():
    repair = SCRIPT.read_text(encoding="ascii").split("function Repair-WingetPackageAcl")[1].split("\n}\n")[0]
    assert repair.index("Assert-WingetRootSafe") < repair.index("/reset")


@pytest.mark.parametrize("shell", SHELLS)
def test_the_installed_release_record_is_what_the_host_updates_from(shell, tmp_path):
    from workerhost import update

    rel = {"version": "2026.11.28", "serial": 11, "commit": "86cb1bd3e20178673fd835eca8367f0aa2c4bcd0",
           "tree_sha256": "a" * 64}
    items = "; ".join(f"{k} = '{v}'" for k, v in rel.items())
    got = run(f"ConvertTo-Json @(Get-ReleaseRecordText @{{ {items} }})", shell)
    app = tmp_path / "app"
    app.mkdir()
    (app / update.INSTALLED).write_text(got[0], encoding="utf-8")
    inst = update.installed(app)  # the host's own reader
    assert (inst["version"], inst["serial"], inst["commit"]) == ("2026.11.28", 11, rel["commit"])
    assert inst["moved_to"] == ("https://github.com/u64a/strugglebus", "worker-host")


def test_the_release_record_is_written_right_after_the_install():
    main = SCRIPT.read_text(encoding="ascii").split("InvocationName -eq '.') { return }")[1]
    assert main.index("Invoke-Install") < main.index("Write-ReleaseRecord $hostHome $verified.release") < main.index("Start-Host")


@pytest.mark.parametrize("existing, want", [
    ([], "StrugglebusWorkerHost"),
    (["Other"], "StrugglebusWorkerHost"),
    (["StrugglebusWorkerHost"], "StrugglebusWorkerHost-sbworker"),                 # the DevBox, beside devhost01's host
    (["StrugglebusWorkerHost", "StrugglebusWorkerHost-sbworker"], "error"),       # never replaces either
])
@pytest.mark.parametrize("shell", SHELLS)
def test_a_second_host_on_a_pc_gets_its_own_task_name(existing, want, shell):
    names = ", ".join(f"'{n}'" for n in existing) or ""
    got = run(f"try {{ ConvertTo-Json @(Get-HostTaskName @({names}) 'sbworker') }} catch {{ ConvertTo-Json @('error') }}", shell)
    assert got == [want]


@pytest.mark.parametrize("shell", SHELLS)
def test_a_different_trust_root_is_kept_and_said_never_replaced_silently(shell, tmp_path):
    f = tmp_path / "allowed_signers"
    body = (f"function Say {{ }}; $f = '{f}'; $r = @{{}}; "
            "$r.none = (Save-IfDifferent $f ([byte[]](1,2)) 'S') -eq $null; "
            "[IO.File]::WriteAllBytes($f, [byte[]](1,2)); "
            "$r.same = (Save-IfDifferent $f ([byte[]](1,2)) 'S') -eq $null; "
            "$c = Save-IfDifferent $f ([byte[]](3)) 'S'; $r.copy = Split-Path $c -Leaf; "
            "$r.kept = [Convert]::ToBase64String([IO.File]::ReadAllBytes($c)); ConvertTo-Json $r")
    got = run(body, shell)
    assert got == {"none": True, "same": True, "copy": "allowed_signers.before-S", "kept": "AQI="}


@pytest.mark.parametrize("shell", SHELLS)
def test_each_hosts_offboarding_record_is_its_own_file(shell):
    got = run("ConvertTo-Json @((Get-AccountRecordPath 'sbworker' 'C:\\P'), (Get-AccountRecordPath 'sbworker2' 'C:\\P'))",
              shell)
    assert got == ["C:\\P\\host-account-sbworker.json", "C:\\P\\host-account-sbworker2.json"]
    assert "'host-account.json'" not in SCRIPT.read_text(encoding="ascii")  # never one shared record again


def test_still_ascii_and_lf_only():
    raw = SCRIPT.read_bytes()
    assert max(raw) < 128 and b"\r" not in raw


# --- -EngineUpdater (B-106; sbworkerhost-project 33596, u64-security 33595.1) ------------------------------------



def _blob(kind: str, fill: int) -> str:
    """A well-formed public key blob of this type, built at run time: a literal one reads as a secret to the
    repository's scan (bus-dev 33632)."""
    t = kind.encode("ascii")
    body = len(t).to_bytes(4, "big") + t + (32).to_bytes(4, "big") + bytes([fill]) * 32
    if kind.startswith("sk-"):
        body += (4).to_bytes(4, "big") + b"ssh:"
    return base64.b64encode(body).decode("ascii")


SK_A = _blob("sk-ssh-ed25519@openssh.com", 1)
ED_B = _blob("ssh-ed25519", 2)


@pytest.mark.parametrize("shell", SHELLS)
def test_a_data_file_signer_may_carry_the_tools_namespace(shell):
    """The App puts strugglebus-tools in the data file's signer lines (bus-dev 33598), so a new host pins it."""
    ok = ["strugglebus-fleet,strugglebus-host-command,strugglebus-tools", "strugglebus-tools",
          "strugglebus-tools,strugglebus-fleet", "strugglebus-fleet,strugglebus-host-command"]
    bad = ["strugglebus-release", "strugglebus-fleet,strugglebus-release", "strugglebus-tool", "strugglebus-tools,",
           "a,b,c,d", "strugglebus-fleet,strugglebus-host-command,strugglebus-tools,strugglebus-fleet"]
    lines = [f'owner namespaces="{n}" ssh-ed25519 {ED_B} key-a' for n in ok + bad]
    body = "ConvertTo-Json @(" + ", ".join(f"('{ln}' -match $Patterns.signer)" for ln in lines) + ")"
    assert run(body, shell) == [True] * len(ok) + [False] * len(bad)


PINNED = (f'owner namespaces="strugglebus-fleet,strugglebus-host-command" sk-ssh-ed25519@openssh.com {SK_A} key-a\n'
          f'coord namespaces="strugglebus-host-command" ssh-ed25519 {ED_B} c\n'
          f'done namespaces="strugglebus-fleet,strugglebus-tools" sk-ssh-ed25519@openssh.com {SK_A}\n'
          f'release namespaces="strugglebus-release" sk-ssh-ed25519@openssh.com {SK_A}\n'
          f'chris namespaces="strugglebus-fleet,strugglebus-release" sk-ssh-ed25519@openssh.com {SK_A} yk\n'
          '# a comment namespaces="strugglebus-fleet" x y\n'
          '\n')


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("nl", ["\n", "\r\n"])
def test_the_tools_namespace_goes_only_to_keys_that_sign_the_fleet(shell, nl, tmp_path):
    src = tmp_path / "allowed_signers"
    src.write_bytes(PINNED.replace("\n", nl).encode("ascii"))
    out = run(f"$r = Add-ToolsNamespace ([IO.File]::ReadAllText('{src}')); ConvertTo-Json @($r.text, @($r.added).Count)",
              shell)
    # B-121 phase 3a: the same rerun gives every fleet key strugglebus-signers too, whatever it already had
    want = PINNED.replace('owner namespaces="strugglebus-fleet,strugglebus-host-command"',
                          'owner namespaces="strugglebus-fleet,strugglebus-host-command,strugglebus-tools,strugglebus-signers"')
    want = want.replace('done namespaces="strugglebus-fleet,strugglebus-tools"',
                        'done namespaces="strugglebus-fleet,strugglebus-tools,strugglebus-signers"')
    want = want.replace('chris namespaces="strugglebus-fleet,strugglebus-release"',
                        'chris namespaces="strugglebus-fleet,strugglebus-release,strugglebus-tools,strugglebus-signers"')
    assert out == [want.replace("\n", nl), 3]   # the same keys, the same order, the endings kept; nothing else changed
    again = run(f"$r = Add-ToolsNamespace ([IO.File]::ReadAllText('{src}')); "
                f"$s = Add-ToolsNamespace $r.text; ConvertTo-Json @(($s.text -ceq $r.text), @($s.added).Count)", shell)
    assert again == [True, 0]   # a second run changes nothing


COOLING = ',valid-after="20990101000000Z"'   # B-121 phase 3: a new key, refused by OpenSSH until then


@pytest.mark.parametrize("shell", SHELLS)
def test_a_cooling_keys_valid_after_is_kept_when_the_tools_namespace_is_added(shell, tmp_path):
    """B-121 phase 3, rule 5: SYSTEM writes a new key as namespaces="...",valid-after="...". Adding strugglebus-tools
    keeps that option byte for byte; a line whose other option comes first is left as it is."""
    src = tmp_path / "allowed_signers"
    src.write_bytes((f'operator namespaces="strugglebus-fleet,strugglebus-host-command"{COOLING} '
                     f'sk-ssh-ed25519@openssh.com {SK_A} key-a\n'
                     f'bob valid-after="20990101Z",namespaces="strugglebus-fleet" sk-ssh-ed25519@openssh.com {SK_A}\n'
                     f'release namespaces="strugglebus-release" sk-ssh-ed25519@openssh.com {SK_A}\n').encode("ascii"))
    text, added = run(f"$r = Add-ToolsNamespace ([IO.File]::ReadAllText('{src}')); "
                      "ConvertTo-Json @($r.text, @($r.added).Count)", shell)
    assert text.splitlines() == [
        f'operator namespaces="strugglebus-fleet,strugglebus-host-command,strugglebus-tools,strugglebus-signers"{COOLING} '
        f'sk-ssh-ed25519@openssh.com {SK_A} key-a',
        f'bob valid-after="20990101Z",namespaces="strugglebus-fleet" sk-ssh-ed25519@openssh.com {SK_A}',
        f'release namespaces="strugglebus-release" sk-ssh-ed25519@openssh.com {SK_A}']
    assert added == 1


@pytest.mark.parametrize("shell", SHELLS)
def test_the_updater_reads_a_cooling_keys_namespaces(shell, tmp_path):
    """Get-SignersFor (Update-Engines.ps1) on lines with valid-after, whichever option comes first."""
    src = tmp_path / "allowed_signers"
    src.write_bytes((f'operator namespaces="strugglebus-tools"{COOLING} sk-ssh-ed25519@openssh.com {SK_A}\n'
                     f'bob valid-after="20990101Z",namespaces="strugglebus-tools" sk-ssh-ed25519@openssh.com {SK_A}\n'
                     f'carol namespaces="strugglebus-fleet"{COOLING} sk-ssh-ed25519@openssh.com {SK_A}\n'
                     ).encode("ascii"))
    driver = (f"$ErrorActionPreference = 'Stop'\n. '{ROOT / 'setup' / 'Update-Engines.ps1'}'\n"
              f"ConvertTo-Json @(Get-SignersFor ([IO.File]::ReadAllText('{src}')) 'strugglebus-tools' | ForEach-Object {{ $_ }})")
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", driver], capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL, env=clean_env(shell))
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == ["operator", "bob"]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_updater_then_finds_the_site_keys_for_the_tool_list(shell, tmp_path):
    """The re-pinned file, read by Update-Engines.ps1's own Get-SignersFor: exactly the keys that sign the fleet."""
    src = tmp_path / "allowed_signers"
    src.write_bytes(PINNED.encode("ascii"))
    fixed = run(f"ConvertTo-Json @((Add-ToolsNamespace ([IO.File]::ReadAllText('{src}'))).text)", shell)[0]
    src.write_bytes(fixed.encode("ascii"))
    driver = (f"$ErrorActionPreference = 'Stop'\n. '{ROOT / 'setup' / 'Update-Engines.ps1'}'\n"
              f"ConvertTo-Json @(Get-SignersFor ([IO.File]::ReadAllText('{src}')) 'strugglebus-tools' | ForEach-Object {{ $_ }})")
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", driver], capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL, env=clean_env(shell))
    assert r.returncode == 0, r.stderr
    assert sorted(json.loads(r.stdout)) == ["chris", "done", "owner"]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_updater_settings_gain_the_home_and_keep_the_rest(shell):
    home = r"C:\Users\devtest\AppData\Local\strugglebus-worker-host"
    body = (f"$a = Get-UpdaterSettingsText '' '{home}'; "
            f"$b = Get-UpdaterSettingsText '{{\"tools_dry_run\": false, \"host_homes\": [\"D:\\\\h\"]}}' '{home}'; "
            f"$c = Get-UpdaterSettingsText $b '{home}'; "
            "ConvertTo-Json @($a, $b, $c)")
    a, b, c = (json.loads(x) for x in run(body, shell))
    assert a == {"host_homes": [home]}   # never tools_dry_run: dry runs until an administrator says otherwise
    assert b == {"tools_dry_run": False, "host_homes": ["D:\\h", home]}
    assert c == b                        # once only


@pytest.mark.parametrize("shell", SHELLS)
def test_an_owner_host_home_is_a_full_path_to_a_hosts_folder(shell, tmp_path):
    good = tmp_path / "strugglebus-worker-host"
    good.mkdir()
    (good / "config.toml").write_text("", encoding="ascii")
    empty = tmp_path / "empty"
    empty.mkdir()
    cases = [str(good), str(empty), "strugglebus-worker-host", rf"{tmp_path}\x\..\strugglebus-worker-host",
             rf"{tmp_path}\.\strugglebus-worker-host", r"\\server\share\h", ""]
    body = "ConvertTo-Json @(" + ", ".join(f"(Test-OwnerHostHome '{c}')" for c in cases) + ")"
    assert run(body, shell) == [True, False, False, False, False, False, False]


def _function(text: str, name: str) -> str:
    start = text.index(f"function {name}(")
    end = text.find("\nfunction ", start + 1)
    return text[start:end if end > 0 else len(text)]


def test_the_engine_updater_mode_touches_only_the_updater_and_the_tools_key():
    text = SCRIPT.read_text(encoding="ascii")
    fn = _function(text, "Invoke-EngineUpdaterMode")
    for never in ("New-HostAccount", "Invoke-Enrol", "Invoke-SignIn", "Invoke-Install", "Write-PinnedFiles",
                  "Start-Host", "Set-HostLogonRights", "Grant-BatchLogon", "Install-Prereqs", "Protect-SbRoot",
                  "tools_dry_run =", "Remove-Item"):
        assert never not in fn, never
    # every check and the operator's Enter come before the first change
    first_change = min(fn.index(s) for s in ("Install-EngineUpdateTask", "Write-PinnedSignersText", "WriteAllText"))
    for before in ("Test-UserWritable", "Test-OwnerHostHome", "Get-VerifiedRelease", "Get-SignerFingerprint",
                   "Read-Host"):
        assert fn.index(before) < first_change, before
    assert "Remove-WorkFolder $work" in fn.split("finally")[-1]
    # the script is the signed release's bytes in the stage before the Enter, and again once copied (33599); the task
    # is shown first: program, arguments, account
    assert fn.index("Test-SameBytes $staged $signed") < fn.index("Read-Host")
    assert fn.index("Install-EngineUpdateTask") < fn.index("Test-SameBytes $installed $signed")
    for shown in ("S-1-5-18", "program:", "arguments:", "sha256 $digest"):
        assert fn.index(shown) < fn.index("Read-Host"), shown
    # the mode needs no data file and is taken before one is read
    main = text[text.index("if ($MyInvocation.InvocationName -eq '.') { return }"):]
    assert main.index("Invoke-EngineUpdaterMode") < main.index("ReadAllBytes((Resolve-Path -LiteralPath $DataFile)")
    assert main.index("Test-Elevated") < main.index("Invoke-EngineUpdaterMode")


@pytest.mark.parametrize("shell", SHELLS)
def test_same_bytes_means_exactly_the_same(shell, tmp_path):
    f = tmp_path / "f"
    f.write_bytes(b"abc\r\n")
    body = (f"ConvertTo-Json @((Test-SameBytes '{f}' ([byte[]](97, 98, 99, 13, 10))), "
            f"(Test-SameBytes '{f}' ([byte[]](97, 98, 99, 10))), (Test-SameBytes '{tmp_path / 'none'}' ([byte[]](97))))")
    assert run(body, shell) == [True, False, False]



# --- -AdminOwnedHome (B-104 part 2, P3b; host-code-integrity.md 4.2) ---------------------------------------------------

def _fn(text, name):
    start = text.index(f"function {name}(")
    end = text.find("\nfunction ", start + 1)
    return text[start:end if end > 0 else len(text)]


def test_the_reparse_walk_is_the_same_as_the_system_tasks():
    text = SCRIPT.read_text(encoding="ascii")
    engine = (ROOT / "setup" / "Update-Engines.ps1").read_text(encoding="ascii").replace("\r\n", "\n")
    body = lambda t: "\n".join(ln for ln in _fn(t, "Test-NoReparseUnder").splitlines()[1:]   # noqa: E731
                                  if not ln.strip().startswith("#"))   # the code itself, without the comments
    assert body(text) == body(engine)


def test_every_folder_the_host_makes_at_its_homes_root_is_one_the_account_keeps():
    """After the flip the account can't create a folder at its home's root, so each one config.py names is made by the
    flip with the account's full control (vault-export is the legacy one cleanup removes)."""
    config = (ROOT / "workerhost" / "config.py").read_text(encoding="utf-8")
    named = set(re.findall(r'self\.home / "([^"]+)"', config))
    text = SCRIPT.read_text(encoding="ascii")
    listed = lambda var: {x.strip().strip("'") for x in re.search(rf"\${var} = @\(([^)]*)\)", text).group(1).split(",")}  # noqa: E731
    kept, removed = listed("AccountFolders"), listed("RemovedFolders")
    assert removed == {"vault-export"} and not kept & removed
    assert named == (named & kept) | removed, named - kept - removed   # each one kept or removed, none left to a reset


@pytest.mark.parametrize("shell", SHELLS)
def test_the_flip_plan_keeps_the_accounts_folders_and_resets_the_rest(shell, tmp_path):
    home = tmp_path / "sbworker"
    for d in ("state", "logs", "app/workerhost"):
        (home / d).mkdir(parents=True)
    (home / "config.toml").write_text("x = 1\n", encoding="ascii")
    body = f"$p = Get-HomeFlipPlan '{home}'; ConvertTo-Json -Compress @(\"$($p.problem)\", @($p.reset | Sort-Object), @($p.make).Count)"
    assert run(body, shell) == ["", ["app", "config.toml"], 10]
    (home / "vault-export" / "abc").mkdir(parents=True)
    body = f"$p = Get-HomeFlipPlan '{home}'; ConvertTo-Json -Compress @(@($p.remove), @($p.reset | Sort-Object))"
    assert run(body, shell) == [["vault-export"], ["app", "config.toml"]]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_flip_is_refused_where_icacls_would_follow_a_link(shell, tmp_path):
    out = {}
    for case in ("deep", "named", "file-for-folder"):
        home = tmp_path / case
        (home / "app" / "workerhost").mkdir(parents=True)
        if case == "deep":
            r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(home / "app" / "workerhost" / "x"), str(tmp_path)],
                               capture_output=True)
        elif case == "named":
            r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(home / "state"), str(tmp_path)], capture_output=True)
        else:
            (home / "logs").write_text("not a folder", encoding="ascii")
            r = subprocess.CompletedProcess([], 0)
        if r.returncode:
            pytest.skip("can't make a junction here")
        out[case] = run(f"ConvertTo-Json -Compress @(\"$((Get-HomeFlipPlan '{home}').problem)\")", shell)[0]
    assert out == {"deep": "reparse-point under app", "named": "not-a-folder: state", "file-for-folder": "not-a-folder: logs"}


def test_the_flip_checks_everything_first_then_owns_resets_and_reads_back():
    text = SCRIPT.read_text(encoding="ascii")
    mode = _fn(text, "Invoke-EngineUpdaterMode")
    assert mode.index("Get-HomeFlipPlan") < mode.index("Read-Host") < mode.index("Invoke-HomeFlip")
    assert mode.index("Install-EngineUpdateTask") < mode.index("Invoke-HomeFlip")
    flip = _fn(text, "Set-HomeAdminOwned")
    assert flip.index("$icacls =") < flip.index("Get-HomeFlipPlan") < flip.index("Save-FlipAcls") < flip.index("try {")
    # every reset folder locked WITHOUT /T, then planned again, and only then the recursive icacls (34275.1)
    lock = flip[flip.index("foreach ($name in $first.reset)"):flip.index("$plan = Get-HomeFlipPlan")]
    assert "/T" not in lock and "/setowner" in lock and "Lock-FlipItem" in lock
    assert "/T" not in _fn(text, "Lock-FlipItem") + _fn(text, "Set-AccountFolder")
    assert flip.index("$plan = Get-HomeFlipPlan") < flip.index("Remove-TreeNoFollow") < flip.index("Set-AccountFolder") < flip.index("Reset-FlipItem")
    assert flip.index("Reset-FlipItem") < flip.index("Get-FlipAccessProblem") < flip.index("(Split-Path -Parent $hostHome), $SbRoot")
    assert flip.split("} catch {")[1].split("\n", 2)[1].strip() == "Restore-FlipAcls $saved"
    reset = _fn(text, "Reset-FlipItem")
    assert reset.index("/setowner '*S-1-5-32-544' /T") < reset.index("/reset /T")
    outer = _fn(text, "Invoke-HomeFlip")
    assert outer.index("Test-UserWritable $saveDir") < outer.index("Stop-ScheduledTask")
    assert outer.index("Get-HostTask") < outer.index("Stop-ScheduledTask") < outer.index("Test-AccountRunning") < outer.index("Set-HomeAdminOwned")
    assert outer.split("} finally {")[1].split("\n", 2)[1].strip() == "Start-ScheduledTask -InputObject $task"
    assert "$saveDir = Join-Path $SbRoot 'engine-update'" in outer
    assert "Invoke-HomeFlip $f.home $f.sid" in mode
    install = _fn(text, "Install-EngineUpdateTask")
    assert "-RepetitionInterval (New-TimeSpan -Minutes 5)" in install and "-RepetitionInterval (New-TimeSpan -Hours 1)" not in install
    assert "if ($AdminOwnedHome -and -not $EngineUpdater) { throw" in text



def test_the_flip_uses_the_system_tasks_own_link_safe_delete_and_task_lookup():
    text = SCRIPT.read_text(encoding="ascii")
    engine = (ROOT / "setup" / "Update-Engines.ps1").read_text(encoding="ascii").replace("\r\n", "\n")
    for name in ("Remove-TreeNoFollow", "Get-HostTask"):
        assert _fn(text, name) == _fn(engine, name), name



def _me():
    import ctypes  # noqa: F401  (Windows only, like the rest of this file's PowerShell tests)
    r = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True)
    return r.stdout.strip().split(",")[-1].strip('"')


def _dacl(path):
    r = subprocess.run(["icacls", str(path)], capture_output=True, text=True)
    return r.stdout.split("Successfully processed")[0]


@pytest.mark.parametrize("shell", SHELLS)
def test_the_lock_step_keeps_files_and_folders_readable_and_the_read_back_catches_an_empty_dacl(shell, tmp_path):
    """The exact icacls lines the flip runs, on a real file and folder, as whoever runs the tests (no admin needed):
    a file must not get (OI)(CI) grants, which icacls drops while exiting 0 (the VM, 34353)."""
    me = _me()
    _as_installed(tmp_path, me)
    (tmp_path / "app" / "workerhost").mkdir(parents=True)
    (tmp_path / "config.toml").write_text("x = 1\n", encoding="ascii")
    (tmp_path / "old.toml").write_text("x = 1\n", encoding="ascii")
    try:
        body = (f"Lock-FlipItem '{tmp_path / 'config.toml'}' '{me}'; Lock-FlipItem '{tmp_path / 'app'}' '{me}'\n"
                f"$c = [IO.File]::ReadAllText('{tmp_path / 'config.toml'}').Trim(); $a = @(Get-ChildItem -LiteralPath '{tmp_path / 'app'}').Count\n"
                f"& icacls '{tmp_path / 'old.toml'}' /inheritance:r /grant:r '*{me}:(OI)(CI)RX' /Q | Out-Null\n"
                f"ConvertTo-Json -Compress @($c, $a, (Test-SidRight '{tmp_path / 'config.toml'}' '{me}' 1), "
                f"(Test-SidRight '{tmp_path / 'old.toml'}' '{me}' 1), $LASTEXITCODE)")
        assert run(body, shell) == ["x = 1", 1, True, False, 0]
        assert "(OI)" not in _dacl(tmp_path / "config.toml") and "(OI)(CI)(RX)" in _dacl(tmp_path / "app")
    finally:
        for p in ("config.toml", "old.toml", "app"):
            subprocess.run(["icacls", str(tmp_path / p), "/reset", "/T", "/C", "/Q"], capture_output=True)


def _as_installed(folder, sid):
    """A home's ACL as install.ps1 makes it: Administrators, SYSTEM and the account by SID, (OI)(CI)F. (pytest's own
    temp root, made with mode 0o700 by Python 3.13, grants OWNER RIGHTS instead of a SID, which no host has.)"""
    r = subprocess.run(["icacls", str(folder), "/inheritance:r", "/grant:r", "*S-1-5-32-544:(OI)(CI)F",
                        "*S-1-5-18:(OI)(CI)F", f"*{sid}:(OI)(CI)F", "/Q"], capture_output=True)
    assert r.returncode == 0, r.stdout


def _flip_home(tmp_path):
    home = tmp_path / "host" / "sbworker"
    home.mkdir(parents=True)
    _as_installed(home, _me())
    for d in ("app/workerhost", "app.prev", "state", "vaults"):
        (home / d).mkdir(parents=True)
    (home / "app" / "wh.py").write_text("print(1)\n", encoding="ascii")
    (home / "config.toml").write_text("x = 1\n", encoding="ascii")
    (home / "config.toml.bak-1").write_text("x = 0\n", encoding="ascii")
    (tmp_path / "save").mkdir()
    return home


_FAULTS = {
    # where the failure happens: a function the flip calls, replaced by one that throws on its Nth call
    "after the first lock": ("Lock-FlipItem", 2),
    "at a working folder": ("Set-AccountFolder", 2),
    "after the home": ("Reset-FlipItem", 1),
    "after the first reset": ("Reset-FlipItem", 2),
    "at the read-back": None,   # as a non-admin the read-back itself fails: the owner isn't Administrators
}


@pytest.mark.parametrize("fault", list(_FAULTS))
@pytest.mark.parametrize("shell", SHELLS)
def test_a_flip_that_fails_at_any_step_puts_every_acl_back(shell, tmp_path, fault):
    """u64-security 34355.3: a throw after the home, after each reset item and so on leaves every DACL equal to the save."""
    me, home = _me(), _flip_home(tmp_path)
    entries = [home] + sorted(home.iterdir())
    hook = ""
    if _FAULTS[fault]:
        name, nth = _FAULTS[fault]
        hook = (f"$global:orig = ${{function:{name}}}; $global:calls = 0\n"
                f"function {name} {{ $global:calls++; if ($global:calls -ge {nth}) {{ throw 'injected fault' }}; & $global:orig @args }}\n")
    # the DACLs compared with the AI control flag set aside (writing a DACL through the API marks it auto-inherited,
    # which grants nothing) and the ACEs as a set (inherited ones come back in the home's order); every ACE here is an
    # allow, so the set is the access
    norm = ("ForEach-Object { $x = (Get-DaclSddl $_) -replace '^D:(P?)AI', 'D:$1'; "
            "($x -replace '[(].*$', '') + ((@([regex]::Matches($x, '[(][^)]*[)]') | ForEach-Object Value) | Sort-Object) -join '') }")
    body = (hook + f"$before = @({', '.join(repr(str(p)).replace(chr(92) * 2, chr(92)) for p in entries)} | {norm})\n"
            f"$msg = ''; try {{ Set-HomeAdminOwned '{home}' '{me}' '{tmp_path / 'save'}' 6>$null }} catch {{ $msg = $_.Exception.Message }}\n"
            f"$after = @({', '.join(repr(str(p)).replace(chr(92) * 2, chr(92)) for p in entries)} | {norm})\n"
            f"$saved = @(Get-ChildItem -LiteralPath '{tmp_path / 'save'}').Count\n"
            "ConvertTo-Json -Compress @($msg, (($before -join '|') -eq ($after -join '|')), $saved)")
    try:
        msg, same, saved = run(body, shell)
        assert msg and same and saved == 1, (msg, same)
        if _FAULTS[fault]:
            assert msg == "injected fault"
        assert (home / "config.toml").read_text(encoding="ascii") == "x = 1\n"
    finally:
        subprocess.run(["icacls", str(home), "/reset", "/T", "/C", "/Q"], capture_output=True)


@pytest.mark.parametrize("shell", SHELLS)
def test_an_account_only_folder_is_left_alone_and_unsaved(shell, tmp_path):
    """creds is owner_only: Administrators can't read it. The flip neither saves, changes nor checks it (34355.2)."""
    home = _flip_home(tmp_path)
    (home / "creds").mkdir()
    creds = str(home / "creds")
    body = (f"$global:real = ${{function:Get-DaclSecurity}}\n"
            f"function Get-DaclSecurity([string]$path) {{ if ($path -eq '{creds}') {{ throw (New-Object UnauthorizedAccessException 'denied') }}; & $global:real $path }}\n"
            f"$s = Save-FlipAcls '{home}' '{tmp_path / 'save'}' (Get-HomeFlipPlan '{home}')\n"
            f"Set-AccountFolder '{creds}' 'S-1-5-18'\n"
            f"ConvertTo-Json -Compress @((Test-AccountOnly '{creds}'), (Test-AccountOnly '{home / 'state'}'), @($s.dacls.Keys).Count)")
    before = _dacl(home / "creds")
    assert run(body, shell) == [True, False, len(list(home.iterdir()))]   # the home and each entry but creds
    assert _dacl(home / "creds") == before


@pytest.mark.parametrize("shell", SHELLS)
def test_a_working_folder_that_follows_the_home_keeps_its_rights_when_the_home_turns_read_only(shell, tmp_path):
    """vaults inherited the account's full control from the home on the VM: /inheritance:d copies it onto the folder."""
    me, home = _me(), _flip_home(tmp_path)
    try:
        body = (f"Set-AccountFolder '{home / 'vaults'}' '{me}'; Set-AccountFolder '{home / 'leaf'}' '{me}'\n"
                f"& icacls '{home}' /inheritance:r /grant:r '*{me}:(OI)(CI)RX' '*S-1-5-18:(OI)(CI)F' /Q | Out-Null\n"
                f"ConvertTo-Json -Compress @((Test-SidRight '{home / 'vaults'}' '{me}' $FullMask), "
                f"(Test-SidRight '{home / 'leaf'}' '{me}' $FullMask), (Test-SidRight '{home / 'state'}' '{me}' $FullMask))")
        assert run(body, shell) == [True, True, False]   # state wasn't kept: it lost its write with the home
    finally:
        subprocess.run(["icacls", str(home), "/reset", "/T", "/C", "/Q"], capture_output=True)



@pytest.mark.parametrize("shell", SHELLS)
def test_a_working_folder_left_as_it_was_must_be_exactly_as_saved_even_if_only_the_account_holds_it(shell, tmp_path):
    """The VM (34464): creds grants only the account, yet an elevated administrator can still read its DACL, so it isn't
    "account-only" to Test-AccountOnly. The read-back must accept it as it was, not demand Administrators' full
    control; and a kept folder whose ACL changed is a problem."""
    me, home = _me(), _flip_home(tmp_path)
    creds, state = home / "creds", home / "state"
    creds.mkdir()
    for folder, grants in ((creds, [f"*{me}:(OI)(CI)F"]),
                           (state, [f"*{me}:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"])):
        r = subprocess.run(["icacls", str(folder), "/inheritance:r", "/grant:r", *grants, "/Q"], capture_output=True)
        assert r.returncode == 0
    try:
        body = (f"$plan = Get-HomeFlipPlan '{home}'; $saved = Save-FlipAcls '{home}' '{tmp_path / 'save'}' $plan\n"
                f"foreach ($d in $plan.make) {{ Set-AccountFolder (Join-Path '{home}' $d) '{me}' }}   # as the flip does\n"
                f"$a = @(Get-FlipAccessProblem '{home}' '{me}' $plan $saved | Where-Object {{ $_ -match 'creds|state' }})\n"
                f"& icacls '{state}' /grant '*S-1-1-0:(R)' /Q | Out-Null\n"
                f"$b = @(Get-FlipAccessProblem '{home}' '{me}' $plan $saved | Where-Object {{ $_ -match 'creds|state' }})\n"
                "ConvertTo-Json -Compress @(@($a).Count, @($b))")
        count, after = run(body, shell)
        assert count == 0
        assert len(after) == 1 and after[0].endswith("state was to be left as it was, and its ACL changed"), after
    finally:
        subprocess.run(["icacls", str(home), "/reset", "/T", "/C", "/Q"], capture_output=True)
