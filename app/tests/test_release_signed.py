"""app/release-signed.ps1, the script that signs an Android release on the owner's PC.

Its pure parts are dot-sourced and run here with no Java and no GitHub: the tag and version check (which the release
workflow uses too), the SHA-256 check of the downloaded bundle, choosing the tag's workflow run, the check of GitHub's
attestation (with a fake `gh`), the check of the Java tools' Windows signatures (with a fake signature, and a real
unsigned file), and the arguments given to jarsigner, which must never hold a password. If a JDK is on the PATH, on
Windows, two more tests run the whole script with a fake `gh`: one signs a throwaway bundle with a throwaway key made
inside the test, as the owner would, and deletes both; the other is given a bundle attested for another commit, and
signs nothing."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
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
    # The script reads the same one versionName the file holds: not pinned to a release, so
    # bumping the version needs no change here.
    text = Path(BUILD_FILE).read_text(encoding="utf-8")
    names = re.findall(r'^\s*versionName\s*=\s*"([^"]+)"', text, re.M)
    assert len(names) == 1
    assert ps(f"Get-BuildVersionName {quote(BUILD_FILE)} | ConvertTo-Json") == names[0]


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


def test_a_jdk_folder_must_be_a_full_path():
    assert "-Jdk must be a full path" in fails("Find-JavaTool jarsigner -Jdk 'jdk-17'")


def said_and_returned(body: str):
    """Runs `body`, returning what it wrote with Write-Host followed by what it returned, as text."""
    return ps(f"ConvertTo-Json -InputObject @({body} 6>&1 | ForEach-Object {{ \"$_\" }})")


def test_with_no_jdk_it_says_which_jarsigner_on_the_path_it_will_use(tmp_path):
    tool = tmp_path / "jarsigner.exe"
    tool.write_bytes(b"")
    said = said_and_returned(f"$env:PATH = {quote(tmp_path)}; Find-JavaTool jarsigner")
    assert said[0] == f"No -Jdk given, so this uses the first jarsigner on the PATH: {tool}"
    assert Path(said[1]) == tool


# --- the Java tools' Windows signatures -----------------------------------------------------------------------------

def fake_signature(status: str, subject: str | None) -> str:
    """A stand-in for Get-AuthenticodeSignature: a function of the same name hides the cmdlet."""
    cert = "$null" if subject is None else f"[pscustomobject]@{{ Subject = {quote(subject)} }}"
    return f"function Get-AuthenticodeSignature {{ [pscustomobject]@{{ Status = {quote(status)}; SignerCertificate = {cert} }} }}\n"


MICROSOFT = "CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US"
ECLIPSE = "CN=Eclipse Foundation, O=Eclipse Foundation, L=Bruxelles, C=BE"  # as Temurin 17's zip is signed
TOOL = "C:\\jdk\\bin\\jarsigner.exe"


@pytest.mark.parametrize("subject,publisher", [(MICROSOFT, "Microsoft Corporation"), (ECLIPSE, "Eclipse Foundation")])
def test_a_jdk_signed_by_microsoft_or_eclipse_is_used(subject, publisher):
    said = said_and_returned(fake_signature("Valid", subject) + f"Assert-JavaToolSigned {quote(TOOL)}")
    assert said[0].startswith(f"jarsigner.exe is signed by {publisher}")


@pytest.mark.parametrize("status,subject,words", [
    ("NotSigned", None, "it has no valid signature (Windows says 'NotSigned')"),
    ("HashMismatch", MICROSOFT, "Windows says 'HashMismatch', signed by 'CN=Microsoft Corporation"),
    ("UnknownError", "CN=Someone, O=Someone", "Windows says 'UnknownError', signed by 'CN=Someone, O=Someone'"),
    ("Valid", "CN=\"Oracle America, Inc.\", O=\"Oracle America, Inc.\", C=US", "signed by 'CN=\"Oracle America"),
    ("Valid", "CN=Microsoft Corporation, O=Someone Else, C=US", "signed by 'CN=Microsoft Corporation, O=Someone Else"),
    ("Valid", "O=Microsoft Corporation", "signed by 'O=Microsoft Corporation'"),
    ("Valid", "CN=Eclipse Foundation Fake, O=Eclipse Foundation Fake", "signed by 'CN=Eclipse Foundation Fake"),
])
def test_an_unsigned_or_wrongly_signed_jdk_is_refused_with_what_was_found(status, subject, words):
    message = fails(fake_signature(status, subject) + f"Assert-JavaToolSigned {quote(TOOL)}")
    assert f"Refusing to run '{TOOL}'" in message and words in message, message
    assert "Microsoft Build of OpenJDK" in message and "Temurin" in message


@pytest.mark.skipif(sys.platform != "win32", reason="Authenticode is Windows'")
def test_a_real_unsigned_jarsigner_is_refused(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "jarsigner.exe").write_bytes(b"MZ not a real program")
    message = fails(f"Assert-JavaToolSigned (Find-JavaTool jarsigner -Jdk {quote(tmp_path)})")
    assert "Refusing to run" in message and "has no valid signature" in message


@pytest.mark.skipif(sys.platform != "win32" or not shutil.which("jarsigner"), reason="no JDK on the PATH, on Windows")
def test_the_real_jdk_on_the_path_passes_the_check():
    ps("Assert-JavaToolSigned (Find-JavaTool jarsigner 6>$null) 6>$null; Assert-JavaToolSigned (Find-JavaTool keytool 6>$null) 6>$null")


def main_part() -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    return text[text.index("if ($MyInvocation.InvocationName -eq '.')"):]


def test_both_tools_are_checked_before_either_runs():
    main = main_part()
    first_run = min(main.index("Invoke-Interactive $jarsigner"), main.index("Invoke-Capture $keytool"))
    assert main.index("Assert-JavaToolSigned $jarsigner") < first_run
    assert main.index("Assert-JavaToolSigned $keytool") < first_run


# --- GitHub's attestation of where the bundle was built ------------------------------------------------------------

COMMIT = "0123456789abcdef0123456789abcdef01234567"
OTHER_COMMIT = "fedcba9876543210fedcba9876543210fedcba98"
TAG = "android/v1.9"


def attestation(sha256: str, commit=COMMIT, tag=TAG, workflow="android-release.yml", repo="u64a/strugglebus",
                runner="github-hosted") -> dict:
    """One result as 'gh attestation verify --format json' gives it, cut to the fields the script reads."""
    return {"verificationResult": {
        "signature": {"certificate": {
            "buildSignerURI": f"https://github.com/{repo}/.github/workflows/{workflow}@refs/tags/{tag}",
            "sourceRepositoryURI": f"https://github.com/{repo}", "sourceRepositoryDigest": commit,
            "sourceRepositoryRef": f"refs/tags/{tag}", "runnerEnvironment": runner}},
        "statement": {"subject": [{"name": "strugglebus-android-1.9-unsigned.aab", "digest": {"sha256": sha256}}]}}}


def fake_gh(stdout: str | None, exit_code=0, stderr="") -> str:
    """A stand-in for gh: a function of the same name hides it. It keeps what it was given, and answers."""
    out = f"Write-Output {quote(stdout)}; " if stdout is not None else ""
    err = (f"Write-Output ([Management.Automation.ErrorRecord]::new([Exception]::new({quote(stderr)}), 'gh', 'NotSpecified', $null)); "
           if stderr else "")
    return f"function gh {{ $global:GhArgs = $args; {out}{err}$global:LASTEXITCODE = {exit_code} }}\n"


def attested(b: Path, stdout, **kw) -> str:
    sha = hashlib.sha256(b.read_bytes()).hexdigest()
    return fake_gh(stdout, **kw) + f"Assert-BundleAttested -Bundle {quote(b)} -Commit '{COMMIT}' -Tag '{TAG}' -Sha256 '{sha}'"


def sha_of(b: Path) -> str:
    return hashlib.sha256(b.read_bytes()).hexdigest()


def test_a_bundle_this_workflow_built_from_the_tag_commit_passes_and_gh_is_told_what_to_enforce(tmp_path):
    b, _ = bundle(tmp_path)
    args = ps(attested(b, json.dumps([attestation(sha_of(b))])) + "\n$global:GhArgs | ConvertTo-Json")
    assert args == ["attestation", "verify", str(b), "--repo", "u64a/strugglebus",
                    "--signer-workflow", "u64a/strugglebus/.github/workflows/android-release.yml",
                    "--source-digest", COMMIT, "--source-ref", "refs/tags/android/v1.9",
                    "--deny-self-hosted-runners", "--format", "json"]


def test_a_bundle_with_no_attestation_is_refused(tmp_path):
    b, _ = bundle(tmp_path)
    message = fails(attested(b, None, exit_code=1, stderr="Error: no attestations found"))
    assert "Refusing to sign it" in message and "no attestations found" in message
    assert "There is no attestation" in fails(attested(b, "[]"))
    assert "did not give JSON" in fails(attested(b, "not json"))


@pytest.mark.parametrize("change,words", [
    ({"workflow": "android.yml"}, "workflow is 'https://github.com/u64a/strugglebus/.github/workflows/android.yml@"),
    ({"repo": "someone/strugglebus"}, "workflow is 'https://github.com/someone/strugglebus/"),
    ({"commit": OTHER_COMMIT}, f"commit is '{OTHER_COMMIT}', not '{COMMIT}'"),
    ({"tag": "android/v1.8"}, "android/v1.8"),
    ({"runner": "self-hosted"}, "runner is 'self-hosted'"),
])
def test_a_bundle_from_another_workflow_commit_tag_or_runner_is_refused(tmp_path, change, words):
    b, _ = bundle(tmp_path)
    message = fails(attested(b, json.dumps([attestation(sha_of(b), **change)])))
    assert "Refusing to sign it" in message and words in message, message
    # One good attestation does not excuse a bad one beside it.
    assert "Refusing to sign it" in fails(attested(b, json.dumps([attestation(sha_of(b)), attestation(sha_of(b), **change)])))


def test_an_attestation_for_another_file_is_refused(tmp_path):
    b, _ = bundle(tmp_path)
    assert "is for another file" in fails(attested(b, json.dumps([attestation("ab" * 32)])))


def test_the_attestation_is_checked_before_anything_is_signed():
    main = main_part()
    assert main.index("Assert-BundleAttested") < main.index("Invoke-Interactive $jarsigner")
    # -BundleDir skips only the download, never the tag check or the attestation.
    assert main.index("$commit = Get-TagCommit") < main.index("if ($BundleDir)")


# --- the whole signing step, with a throwaway key, if a JDK is here ---------------------------------------------------

KEYTOOL = shutil.which("keytool")
WHOLE_SCRIPT = pytest.mark.skipif(sys.platform != "win32" or not (KEYTOOL and shutil.which("jarsigner")),
                                  reason="no JDK on the PATH, on Windows")

# A gh that answers the four questions the script asks when given -BundleDir. Its answers are in answers.json beside it.
FAKE_GH = """
import hashlib, json, pathlib, sys
answers = json.loads((pathlib.Path(__file__).parent / "answers.json").read_text())
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    print("Logged in")
elif args[:1] == ["api"] and "/commits/tags/" in args[1]:
    print(answers["tag_commit"])
elif args[:1] == ["api"] and "/compare/main..." in args[1]:
    print("identical")
elif args[:2] == ["attestation", "verify"]:
    result = answers["attestation"]
    result["verificationResult"]["statement"]["subject"][0]["digest"]["sha256"] = hashlib.sha256(
        pathlib.Path(args[2]).read_bytes()).hexdigest()
    print(json.dumps([result]))
else:
    sys.exit("fake gh was not expecting: " + " ".join(args))
"""


def install_fake_gh(folder: Path, attested_commit: str) -> dict:
    """Puts a fake gh.cmd first on the PATH; returns the environment to run the script in."""
    folder.mkdir()
    (folder / "fake_gh.py").write_text(FAKE_GH)
    (folder / "answers.json").write_text(json.dumps({"tag_commit": COMMIT, "attestation": attestation("", commit=attested_commit)}))
    (folder / "gh.cmd").write_text(f'@"{sys.executable}" -I "%~dp0fake_gh.py" %*\r\n')
    return {**os.environ, "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"}


@WHOLE_SCRIPT
def test_the_whole_script_signs_nothing_when_the_bundle_was_attested_for_another_commit(tmp_path):
    env = install_fake_gh(tmp_path / "fake-gh", OTHER_COMMIT)
    (tmp_path / "in").mkdir()
    unsigned, _ = bundle(tmp_path / "in")
    keystore = tmp_path / "not-a-keystore.jks"
    keystore.write_bytes(b"jarsigner must never be reached")
    out = tmp_path / "out"
    r = subprocess.run([PWSH, "-NoProfile", "-File", str(SCRIPT), "-Version", "1.9", "-BundleDir", str(unsigned.parent),
                        "-Keystore", str(keystore), "-OutDir", str(out)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300, env=env)
    assert r.returncode != 0
    said = r.stderr + r.stdout  # PowerShell wraps the error's lines, so its words are looked for one by one
    assert "Refusing to sign it" in said and "The attestation's commit is" in said and OTHER_COMMIT in said, said
    assert "will now ask for the keystore password" not in r.stdout
    assert not out.exists()


@WHOLE_SCRIPT
def test_a_throwaway_bundle_is_signed_verified_and_its_certificate_printed():
    password = secrets.token_hex(12)  # for a key made here and deleted below; never a real one
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        env = install_fake_gh(d / "fake-gh", COMMIT)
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
                           input=password + "\n", capture_output=True, text=True, timeout=300, env=env)
        assert r.returncode == 0, r.stderr + r.stdout
        assert f"built by android-release.yml from tag android/v1.9, commit {COMMIT}" in r.stdout
        assert "jarsigner.exe is signed by" in r.stdout and "keytool.exe is signed by" in r.stdout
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
