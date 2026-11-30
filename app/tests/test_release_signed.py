"""app/release-signed.ps1, the script that signs an Android release on the owner's PC.

Its pure parts are dot-sourced and run here with no Java and no GitHub: the tag and version check (which the release
workflow uses too), the SHA-256 check of the downloaded bundle, choosing the tag's workflow run, and the arguments given
to jarsigner, which must never hold a password. If a JDK is on the PATH, one more test signs a throwaway bundle with a
throwaway key made inside the test, as the owner would, and deletes both."""
from __future__ import annotations

import hashlib
import json
import secrets
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent
SCRIPT = APP / "release-signed.ps1"
BUILD_FILE = APP / "app" / "build.gradle.kts"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(not PWSH, reason="no PowerShell 7")


def quote(text) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def ps(body: str):
    """Dot-source the script, run `body`; returns its JSON output, or raises with the error PowerShell gave."""
    driver = (f"$ErrorActionPreference = 'Stop'; Set-StrictMode -Version Latest; . {quote(SCRIPT)}\n"
              f"try {{\n{body}\n}} catch {{ [Console]::Error.WriteLine($_.Exception.Message); exit 1 }}")
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", driver], capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError(r.stderr + r.stdout)
    return json.loads(r.stdout) if r.stdout.strip() else None


def fails(body: str) -> str:
    with pytest.raises(RuntimeError) as e:
        ps(body)
    return str(e.value)


# --- the tag and the version ---------------------------------------------------------------------------------------

def build_file(tmp_path: Path, version_name: str) -> Path:
    f = tmp_path / "build.gradle.kts"
    f.write_text(f'android {{\n    defaultConfig {{\n        versionCode = 11\n        versionName = "{version_name}"\n    }}\n}}\n')
    return f


def test_a_version_becomes_its_tag():
    assert ps("Get-ReleaseTag '1.9' | ConvertTo-Json") == "android/v1.9"
    assert ps("Get-ReleaseTag '2.0.1' | ConvertTo-Json") == "android/v2.0.1"


@pytest.mark.parametrize("bad", ["", "v1.9", "1", "1.9-beta", "1.9; rm", "android/v1.9"])
def test_a_version_that_is_not_one_is_refused(bad):
    assert "is not a version like 1.9" in fails(f"Get-ReleaseTag {quote(bad)}")


def test_the_tag_that_matches_the_build_file_passes(tmp_path):
    assert ps(f"Assert-TagMatchesBuild -Tag 'android/v1.9' -BuildFile {quote(build_file(tmp_path, '1.9'))} | ConvertTo-Json") == "1.9"


def test_the_real_build_file_has_one_version_name():
    assert ps(f"Get-BuildVersionName {quote(BUILD_FILE)} | ConvertTo-Json") == "1.9"


@pytest.mark.parametrize("tag,words", [
    ("android/v1.8", "says versionName = \"1.9\""),
    ("android/v1.9.0", "says versionName = \"1.9\""),
    ("windows/v1.9", "does not start with 'android/v'"),
    ("v1.9", "does not start with 'android/v'"),
])
def test_a_tag_that_does_not_match_the_build_file_fails_with_words(tmp_path, tag, words):
    assert words in fails(f"Assert-TagMatchesBuild -Tag {quote(tag)} -BuildFile {quote(build_file(tmp_path, '1.9'))}")


def test_a_build_file_with_no_or_two_version_names_is_refused(tmp_path):
    f = tmp_path / "two.gradle.kts"
    f.write_text('versionName = "1.9"\nversionName = "2.0"\n')
    assert "found 2" in fails(f"Get-BuildVersionName {quote(f)}")
    f.write_text("versionCode = 11\n")
    assert "found 0" in fails(f"Get-BuildVersionName {quote(f)}")


# --- the SHA-256 ---------------------------------------------------------------------------------------------------

def bundle(tmp_path: Path, version="1.9", content=b"an unsigned bundle") -> tuple[Path, Path]:
    b = tmp_path / f"strugglebus-android-{version}-unsigned.aab"
    b.write_bytes(content)
    h = tmp_path / (b.name + ".sha256")
    h.write_text(f"{hashlib.sha256(content).hexdigest()}  {b.name}\n")  # as sha256sum writes it
    return b, h


def test_the_bundle_github_built_passes_the_hash_check(tmp_path):
    b, h = bundle(tmp_path)
    assert ps(f"Assert-BundleHash -Bundle {quote(b)} -HashFile {quote(h)} | ConvertTo-Json") == hashlib.sha256(b.read_bytes()).hexdigest()


def test_an_upper_case_or_binary_mode_hash_line_is_read_too(tmp_path):
    b, h = bundle(tmp_path)
    h.write_text(f"{hashlib.sha256(b.read_bytes()).hexdigest().upper()} *{b.name}\n")
    ps(f"$null = Assert-BundleHash -Bundle {quote(b)} -HashFile {quote(h)}")


def test_a_changed_bundle_is_refused(tmp_path):
    b, h = bundle(tmp_path)
    b.write_bytes(b"an unsigned bundle, changed")
    assert "is not the file GitHub built" in fails(f"Assert-BundleHash -Bundle {quote(b)} -HashFile {quote(h)}")


def test_a_hash_of_another_file_is_refused(tmp_path):
    b, h = bundle(tmp_path)
    h.write_text(f"{hashlib.sha256(b.read_bytes()).hexdigest()}  something-else.aab\n")
    assert "not of 'strugglebus-android-1.9-unsigned.aab'" in fails(f"Assert-BundleHash -Bundle {quote(b)} -HashFile {quote(h)}")


@pytest.mark.parametrize("line", ["", "not a hash", "abc123  strugglebus-android-1.9-unsigned.aab", "0" * 64])
def test_a_hash_file_that_is_not_one_is_refused(tmp_path, line):
    b, h = bundle(tmp_path)
    h.write_text(line)
    assert "is not a SHA-256 line" in fails(f"Assert-BundleHash -Bundle {quote(b)} -HashFile {quote(h)}")


def test_the_bundle_and_its_hash_must_both_be_there_and_for_this_version(tmp_path):
    b, h = bundle(tmp_path)
    found = ps(f"Find-BundleFiles -Folder {quote(tmp_path)} -Version '1.9' | ConvertTo-Json")
    assert Path(found["Bundle"]) == b and Path(found["HashFile"]) == h
    assert "'strugglebus-android-2.0-unsigned.aab' is not in" in fails(f"Find-BundleFiles -Folder {quote(tmp_path)} -Version '2.0'")
    h.unlink()
    assert ".sha256' is not in" in fails(f"Find-BundleFiles -Folder {quote(tmp_path)} -Version '1.9'")


# --- the run -------------------------------------------------------------------------------------------------------

def test_only_a_run_the_tag_push_started_is_chosen():
    runs = [
        {"databaseId": 3, "headBranch": "main", "event": "push", "status": "completed", "conclusion": "success"},
        {"databaseId": 2, "headBranch": "android/v1.9", "event": "workflow_dispatch", "status": "completed", "conclusion": "success"},
        {"databaseId": 1, "headBranch": "android/v1.9", "event": "push", "status": "completed", "conclusion": "success"},
        {"databaseId": 0, "headBranch": "android/v1.9", "event": "push", "status": "completed", "conclusion": "failure"},
    ]
    body = f"$runs = {quote(json.dumps(runs))} | ConvertFrom-Json; (Select-TagRun -Runs @($runs) -Tag 'android/v1.9').databaseId | ConvertTo-Json"
    assert ps(body) == 1  # the newest run of the tag's push; gh lists newest first
    assert ps(f"$runs = {quote(json.dumps(runs[:2]))} | ConvertFrom-Json; $null -eq (Select-TagRun -Runs @($runs) -Tag 'android/v1.9') | ConvertTo-Json") is True


def test_the_run_is_found_by_tag_never_as_the_latest_run():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "'--commit', $commit" in text and "Select-TagRun -Runs" in text
    assert "--limit" not in text and "'-L'" not in text


# --- jarsigner -----------------------------------------------------------------------------------------------------

def test_jarsigner_is_given_the_algorithms_the_keystore_and_alias_and_no_password():
    args = ps("Get-SignArguments -Bundle 'C:\\in\\u.aab' -SignedBundle 'C:\\out\\s.aab' -Keystore 'C:\\k\\up load.jks' -Alias 'struggleapp-upload' | ConvertTo-Json")
    assert args == ["-sigalg", "SHA256withRSA", "-digestalg", "SHA-256", "-keystore", "C:\\k\\up load.jks",
                    "-signedjar", "C:\\out\\s.aab", "C:\\in\\u.aab", "struggleapp-upload"]
    for every in (args, ps("Get-VerifyArguments 'C:\\out\\s.aab' | ConvertTo-Json"),
                  ps("Get-CertificateArguments 'C:\\out\\s.aab' | ConvertTo-Json")):
        assert not any(a.lower() in ("-storepass", "-keypass") or "pass" in a.lower() for a in every), every


def test_the_script_takes_no_password_from_anywhere():
    text = SCRIPT.read_text(encoding="utf-8").lower()
    for never in ("-storepass", "-keypass", ":env", "securestring", "read-host", "storepassword", "keypassword"):
        assert never not in text, never
    params = ps("(Get-Command " + quote(SCRIPT) + ").Parameters.Keys | Where-Object { $_ -notin [System.Management.Automation.PSCmdlet]::CommonParameters } | ConvertTo-Json")
    assert sorted(params) == sorted(["Version", "Keystore", "Alias", "Jdk", "OutDir", "BundleDir"])


def test_the_defaults_are_the_upload_key():
    defaults = ps("$k = (Get-Command " + quote(SCRIPT) + ").ScriptBlock.Ast.ParamBlock.Parameters | ForEach-Object { @{ $_.Name.VariablePath.UserPath = \"$($_.DefaultValue)\" } }; $k | ConvertTo-Json")
    merged = {k: v for d in defaults for k, v in d.items()}
    assert merged["Keystore"] == "(Join-Path $HOME '.android\\struggleapp-upload.jks')"
    assert merged["Alias"] == "'struggleapp-upload'"


def test_the_certificate_fingerprint_is_read_from_keytool():
    sha = ":".join(["AB"] * 32)
    out = f"Signer #1:\n\nCertificate #1:\nOwner: CN=x\nCertificate fingerprints:\n\t SHA1: {':'.join(['01'] * 20)}\n\t SHA256: {sha.lower()}\nSignature algorithm name: SHA256withRSA\n"
    assert ps(f"Get-CertificateSha256 {quote(out)} | ConvertTo-Json") == sha
    assert "found 0" in fails("Get-CertificateSha256 'no certificate here'")


def test_with_no_jarsigner_it_says_how_to_get_one_without_installing(tmp_path):
    message = fails(f"$env:PATH = {quote(tmp_path)}; Find-JavaTool jarsigner")
    for words in ("JDK 17", "no administrator rights", "learn.microsoft.com", "adoptium.net", "-Jdk"):
        assert words in message, words
    assert "There is no jarsigner in" in fails(f"Find-JavaTool jarsigner -Jdk {quote(tmp_path)}")


def test_a_jdk_folder_is_used_when_given(tmp_path):
    (tmp_path / "bin").mkdir()
    tool = tmp_path / "bin" / "jarsigner.exe"
    tool.write_bytes(b"")
    assert Path(ps(f"Find-JavaTool jarsigner -Jdk {quote(tmp_path)} | ConvertTo-Json")) == tool


# --- the whole signing step, with a throwaway key, if a JDK is here ---------------------------------------------------

KEYTOOL = shutil.which("keytool")


@pytest.mark.skipif(not (KEYTOOL and shutil.which("jarsigner")), reason="no JDK on the PATH")
def test_a_throwaway_bundle_is_signed_verified_and_its_certificate_printed():
    password = secrets.token_hex(12)  # for a key made here and deleted below; never a real one
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        keystore = d / "throwaway.jks"
        subprocess.run([KEYTOOL, "-genkeypair", "-keystore", str(keystore), "-storetype", "PKCS12", "-alias", "throwaway",
                        "-keyalg", "RSA", "-keysize", "2048", "-validity", "2", "-dname", "CN=throwaway test key",
                        "-storepass", password, "-keypass", password], check=True, capture_output=True, timeout=120)
        unsigned = d / "in" / "strugglebus-android-1.9-unsigned.aab"
        unsigned.parent.mkdir()
        with zipfile.ZipFile(unsigned, "w") as z:
            z.writestr("base/manifest/AndroidManifest.xml", "not a real manifest")
        unsigned.with_name(unsigned.name + ".sha256").write_text(
            f"{hashlib.sha256(unsigned.read_bytes()).hexdigest()}  {unsigned.name}\n")
        out = d / "out"
        # jarsigner asks for the password itself; here it reads it from the pipe the test holds, never an argument.
        r = subprocess.run([PWSH, "-NoProfile", "-File", str(SCRIPT), "-Version", "1.9", "-BundleDir", str(unsigned.parent),
                            "-Keystore", str(keystore), "-Alias", "throwaway", "-OutDir", str(out)],
                           input=password + "\n", capture_output=True, text=True, timeout=300)
        assert r.returncode == 0, r.stderr + r.stdout
        signed = out / "strugglebus-android-1.9.aab"
        assert signed.is_file()
        printed = subprocess.run([KEYTOOL, "-printcert", "-jarfile", str(signed)], capture_output=True, text=True, check=True).stdout
        fingerprint = next(line.split("SHA256:")[1].strip() for line in printed.splitlines() if "SHA256:" in line)
        assert fingerprint.upper() in r.stdout
        assert "Nothing has been uploaded" in r.stdout and str(signed) in r.stdout
        assert password not in r.stdout and password not in r.stderr
        with zipfile.ZipFile(signed) as z:
            names = z.namelist()
        assert "META-INF/THROWAWA.SF" in names and "META-INF/THROWAWA.RSA" in names
