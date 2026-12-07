"""B-104 phase 1: the host checks its own installed code against the signed release it came from, before anything else of
the host's is imported (selfcheck.py, wh.py; docs/host-code-integrity.md; u64-security 31793, 32451)."""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import COORD, HOST_A, FakeVault
from sksigner import SkKey
from workerhost import hostevents, hoststatus, resources, selfcheck, signing, update
from workerhost.config import Config
from workerhost.host import Host

ROOT = Path(__file__).resolve().parents[1]
KEYGEN = next((k for k in signing.KEYGEN_CANDIDATES if os.path.isfile(k)), None)
needs_keygen = pytest.mark.skipif(KEYGEN is None, reason="no ssh-keygen")
FILES = {"wh.py": b"print('wh')\n", "config.template.toml": b"x = 1\n", "README.md": b"# r\n",
         "workerhost/__init__.py": b"", "workerhost/host.py": b"HOST = 1\n"}


# --- it stays the same as the code it stands in for, and imports nothing of the host's ----------------------------

def test_the_copies_match_what_they_stand_in_for():
    assert selfcheck.ROOT_FILES == update.ROOT_FILES and selfcheck.PACKAGE == update.PACKAGE
    assert selfcheck.INSTALLED == update.INSTALLED and (selfcheck.KEPT, selfcheck.KEPT_SIG) == (update.KEPT, update.KEPT_SIG)
    assert selfcheck.NAMESPACE == signing.NS_RELEASE and selfcheck.KEYGEN_CANDIDATES is signing.KEYGEN_CANDIDATES
    assert selfcheck.PRINCIPAL_RE.pattern == signing.PRINCIPAL_RE.pattern
    assert selfcheck.tree_sha256(FILES) == update.tree_sha256(FILES)
    # conftest stubs signing.pinned_path for every test, so read the source: it is selfcheck's
    assert "return selfcheck.pinned_signers()" in (ROOT / "workerhost" / "signing.py").read_text(encoding="utf-8")


# --- the machine's folders come from Windows, never the environment (u64-security 32593) ---------------------------

def test_planted_programdata_and_systemroot_are_never_followed(monkeypatch, tmp_path):
    from workerhost import engineupdate, winupdate

    real = (selfcheck.program_data(), selfcheck.windows_dir(), selfcheck.pinned_signers(),
            engineupdate.folder())
    for name in ("ProgramData", "ALLUSERSPROFILE", "SystemRoot", "windir"):
        monkeypatch.setenv(name, str(tmp_path / f"planted-{name}"))
    assert (selfcheck.program_data(), selfcheck.windows_dir(), selfcheck.pinned_signers(),
            engineupdate.folder()) == real
    assert str(tmp_path) not in selfcheck.pycache_prefix()
    assert not any(str(tmp_path) in c for c in selfcheck.KEYGEN_CANDIDATES)
    assert sorted(selfcheck.env_overridden()) == ["ALLUSERSPROFILE", "ProgramData", "SystemRoot", "windir"]


def test_no_trust_or_tool_path_reads_these_variables():
    """The sweep (u64-security 32593): only selfcheck's env_overridden and safe_environment may name them."""
    names = ("ProgramData", "SystemRoot", "windir", "ALLUSERSPROFILE", "ProgramFiles", "ComSpec")
    for p in sorted((ROOT / "workerhost").glob("*.py")):
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#")[0]
            if any(f'environ.get("{v}"' in code or f'environ["{v}"]' in code or f'getenv("{v}"' in code for v in names):
                raise AssertionError(f"{p.name}:{n} reads a machine folder from the environment: {line.strip()}")


def test_after_the_check_the_environment_is_the_machines_and_no_current_folder_search(monkeypatch, tmp_path):
    monkeypatch.setenv("ProgramData", str(tmp_path / "planted"))
    monkeypatch.setenv("SystemRoot", str(tmp_path / "planted-sr"))
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.setattr(selfcheck, "RESULT", None)
    r = selfcheck.startup(tmp_path / "app", tmp_path, isolated=True)
    assert r.state == "none"  # a dev install: nothing to check, the environment is still made safe
    assert os.environ["ProgramData"] == selfcheck.program_data() and os.environ["SystemRoot"] == selfcheck.windows_dir()
    assert os.environ["NoDefaultCurrentDirectoryInExePath"] == "1"


@needs_keygen
def test_an_overridden_environment_fails_the_check_after_the_tree_passes(tmp_path):
    app, signers, _, _ = install(tmp_path)
    r = selfcheck.check(app, signers, KEYGEN, tmp_path / "w", True, env={"ProgramData": str(tmp_path)}, user_site=[])
    assert r.reason == "env-override" and "ProgramData" in r.detail


def test_it_imports_only_the_standard_library():
    tree = ast.parse((ROOT / "workerhost" / "selfcheck.py").read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, "no relative import: nothing of the host's"
            names.add(node.module.split(".")[0])
        elif isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
    assert names <= set(sys.stdlib_module_names) | {"__future__"}


def test_principals_agree_with_the_hosts_own_reading(tmp_path):
    f = tmp_path / "allowed_signers"
    f.write_text("# pinned\n"
                 'alice namespaces="strugglebus-fleet,strugglebus-release" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== a\n'
                 'bob namespaces="strugglebus-baseline" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== b\n'
                 "carol,alice ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== c\n"
                 "*@example.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== d\n", encoding="utf-8")
    assert selfcheck.principals(f) == signing.principals_for(f, signing.NS_RELEASE) == ["alice", "carol"]


def test_principals_read_a_cooling_keys_line(tmp_path):
    """B-121 phase 3, rule 5: valid-after beside namespaces= changes nothing about who may sign releases here."""
    f = tmp_path / "allowed_signers"
    f.write_text('alice namespaces="strugglebus-release",valid-after="20990101000000Z" '
                 "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== a\n"
                 'bob valid-after="20990101Z",namespaces="strugglebus-fleet" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA==\n',
                 encoding="utf-8")
    assert selfcheck.principals(f) == signing.principals_for(f, signing.NS_RELEASE) == ["alice"]


# --- an installed app and its signed release ----------------------------------------------------------------------

def key_pair(tmp_path, name="rel"):
    """A release key: a security key's, made in software (tests/sksigner.py), because the start check takes only a
    security key's signature with the touch and the PIN (u64-security 33891)."""
    key = SkKey(name.encode("ascii"))
    return key, key.signer_line("x", "x").split(" ", 2)[2]


def sign(key, data: bytes, tmp_path) -> bytes:
    return key.sign(data, signing.NS_RELEASE)


def install(tmp_path, files=FILES, serial=5):
    """An app folder as a release leaves it, a key pinned for releases, and that key's signed release.toml kept."""
    app = tmp_path / "home" / "app"
    update.write_files(files, app)
    key, pub = key_pair(tmp_path)
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'release namespaces="{signing.NS_RELEASE}" {pub}\n', encoding="utf-8")
    data = (f'serial = {serial}\nversion = "2026.12.03"\ncommit = "{"a" * 40}"\n'
            f'tree_sha256 = "{update.tree_sha256(files)}"\n').encode()
    rel = update.Release(serial, "2026.12.03", "a" * 40, update.tree_sha256(files), signed=data, sig=sign(key, data, tmp_path))
    (app / update.INSTALLED).write_text(json.dumps({"version": rel.version, "serial": serial, "commit": rel.commit}),
                                        encoding="utf-8")
    update.keep_release(app, rel)
    return app, signers, key, rel


def check(app, signers, tmp_path, isolated=True):
    # user_site=[]: this machine's own user site is not what these tests are about (see the user-site tests)
    return selfcheck.check(app, signers, KEYGEN, tmp_path / "work", isolated, user_site=[])


@needs_keygen
def test_the_installed_release_passes(tmp_path):
    app, signers, _, _ = install(tmp_path)
    (app / "wh.cmd").write_text("@echo off\n", encoding="utf-8")       # the installer's own file is expected
    (app / "workerhost" / "__pycache__").mkdir()
    assert check(app, signers, tmp_path) == selfcheck.Result("ok")


@needs_keygen
@pytest.mark.parametrize("plant", [
    lambda app: (app / "workerhost" / "host.py").write_bytes(b"HOST = 2\n"),                # a changed module
    lambda app: (app / "workerhost" / "evil.py").write_bytes(b"x = 1\n"),                   # an added module
    lambda app: (app / "workerhost" / "host.cp313-win_amd64.pyd").write_bytes(b"MZ"),       # imported before host.py
    lambda app: (app / "workerhost" / "sub").mkdir(),                                       # a sub-package
    lambda app: (app / "json.py").write_bytes(b"x = 1\n"),                                  # beside wh.py
    lambda app: (app / "workerhost" / "host.py").unlink(),                                  # a module removed
])
def test_any_change_where_python_would_import_it_is_a_tree_mismatch(tmp_path, plant):
    app, signers, _, _ = install(tmp_path)
    plant(app)
    assert check(app, signers, tmp_path).reason == "tree-mismatch"


@needs_keygen
def test_a_release_signed_by_a_key_not_pinned_is_signature_invalid(tmp_path):
    app, signers, _, rel = install(tmp_path)
    other, _ = key_pair(tmp_path, "other")
    (app / update.KEPT_SIG).write_bytes(sign(other, rel.signed, tmp_path))
    assert check(app, signers, tmp_path).reason == "signature-invalid"


@needs_keygen
def test_an_edited_kept_release_is_signature_invalid(tmp_path):
    """A worker that changes the code and writes the new tree's hash into the kept release.toml."""
    app, signers, _, rel = install(tmp_path)
    (app / "workerhost" / "host.py").write_bytes(b"HOST = 2\n")
    files, _ = selfcheck.installed_files(app)
    (app / update.KEPT).write_bytes(rel.signed.replace(rel.tree_sha256.encode(), selfcheck.tree_sha256(files).encode()))
    assert check(app, signers, tmp_path).reason == "signature-invalid"


@needs_keygen
def test_no_kept_release_on_a_released_install_is_release_missing(tmp_path):
    app, signers, _, _ = install(tmp_path)
    (app / update.KEPT).unlink()
    assert check(app, signers, tmp_path).reason == "release-missing"


def test_a_dev_install_has_nothing_to_check(tmp_path):
    app = tmp_path / "app"
    update.write_files(FILES, app)
    (app / update.INSTALLED).write_text('{"version": "manual", "serial": 0}', encoding="utf-8")
    assert selfcheck.check(app, tmp_path / "none", None, tmp_path / "w", False).state == "none"


@needs_keygen
def test_python_not_isolated_fails_after_the_tree_passes(tmp_path):
    app, signers, _, _ = install(tmp_path)
    assert check(app, signers, tmp_path, isolated=False).reason == "not-isolated"


def test_bytecode_is_removed(tmp_path):
    for d in (tmp_path / "__pycache__", tmp_path / "workerhost" / "__pycache__"):
        d.mkdir(parents=True)
        (d / "host.cpython-313.pyc").write_bytes(b"planted")
    selfcheck.purge_bytecode(tmp_path)
    assert not list(tmp_path.rglob("*.pyc"))


def test_only_an_enforced_failure_refuses_work(monkeypatch):
    r = selfcheck.Result("failed", "tree-mismatch")
    assert r.failed and not r.refuses  # this release reports only
    monkeypatch.setattr(selfcheck, "ENFORCE", True)
    assert r.refuses and not selfcheck.Result("ok").refuses


@pytest.mark.parametrize("argv, home", [(["--home", "C:/h", "run"], "C:/h"), (["--home=C:/h", "run"], "C:/h"),
                                        (["status"], None)])
def test_home_is_read_the_way_the_cli_reads_it(argv, home):
    assert selfcheck.home_from_argv(argv) == (Path(home) if home else None)


# --- wh.py: the check runs before ANY import of the host's (u64-security 32451.4) -----------------------------------

@needs_keygen
def test_wh_py_checks_before_a_planted_module_can_run(tmp_path):
    """The real wh.py and selfcheck.py, a release of them, then a planted package __init__ that records whether the
    check had already run when it was imported, and a json.py beside wh.py that would record being imported."""
    real = {p: (ROOT / p).read_bytes() for p in ("wh.py", "workerhost/selfcheck.py")}
    files = {**FILES, **real, "workerhost/cli.py": b"def main():\n    return 0\n"}
    app, signers, _, _ = install(tmp_path, files)
    marker, shadow = tmp_path / "marker.txt", tmp_path / "shadow.txt"
    (app / "workerhost" / "__init__.py").write_text(
        "import sys\nr = sys.modules['workerhost.selfcheck'].RESULT\n"
        f"open({str(marker)!r}, 'w').write(r.reason if r else 'not-checked')\n", encoding="utf-8")
    (app / "json.py").write_text(f"open({str(shadow)!r}, 'w').write('shadowed')\n", encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(app / "wh.py"), "--home", str(app.parent), "status"],
                       capture_output=True, text=True, timeout=120, cwd=str(tmp_path), stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    # the planted import ran only after the check, which had already failed (this PC's pinned signers don't hold the
    # test key, so the first failure is the signature; the tree and the planted file would fail it next)
    assert marker.read_text() in selfcheck.REASONS
    assert not shadow.exists()                         # the standard library was never shadowed
    assert not list(app.rglob("*.pyc"))                # and no bytecode was written


@needs_keygen
def test_wh_py_never_trusts_signers_planted_through_programdata(tmp_path):
    """A worker's HKCU ProgramData pointing at a folder with its own allowed_signers (which DOES hold the key that
    signed this release): the real wh.py still checks against the machine's own pinned file, so it never says ok."""
    real = {p: (ROOT / p).read_bytes() for p in ("wh.py", "workerhost/selfcheck.py")}
    cli = b"import sys\ndef main():\n    r = sys.modules['workerhost.selfcheck'].RESULT\n    print(r.state, r.reason)\n    return 0\n"
    app, signers, _, _ = install(tmp_path, {**FILES, **real, "workerhost/cli.py": cli})
    pd = tmp_path / "ProgramData" / "strugglebus"
    pd.mkdir(parents=True)
    shutil.copy(signers, pd / "allowed_signers")
    env = {**os.environ, "ProgramData": str(tmp_path / "ProgramData"), "SystemRoot": str(tmp_path / "Windows")}
    r = subprocess.run([sys.executable, "-I", str(app / "wh.py"), "--home", str(app.parent), "status"], env=env,
                       capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    state, reason = r.stdout.strip().splitlines()[-1].split()
    assert state == "failed" and reason in ("signature-invalid", "env-override"), r.stderr


@needs_keygen
def test_startup_says_ok_for_its_signed_release(tmp_path, monkeypatch):
    app, signers, _, _ = install(tmp_path)
    monkeypatch.setattr(selfcheck, "pinned_signers", lambda: signers)
    monkeypatch.setattr(selfcheck, "find_keygen", lambda: KEYGEN)
    monkeypatch.setattr(selfcheck, "user_site_problems", lambda: [])
    for name in ("ProgramData", "SystemRoot"):  # the machine's own values, so no override is seen
        monkeypatch.setenv(name, selfcheck.program_data() if name == "ProgramData" else selfcheck.windows_dir())
    monkeypatch.setattr(selfcheck, "RESULT", None)
    assert selfcheck.startup(app, app.parent, isolated=True) == selfcheck.Result("ok")


# --- applying a release keeps it; a rollback restores the previous one ----------------------------------------------

def test_apply_keeps_the_signed_release_and_restore_puts_the_old_one_back(tmp_path):
    app, prev = tmp_path / "app", tmp_path / "app.prev"
    old = update.Release(1, "2026.12.01", "a" * 40, "0" * 64, signed=b"old", sig=b"old-sig")
    update.apply_files(FILES, app, prev, old)
    new = update.Release(2, "2026.12.02", "b" * 40, "1" * 64, signed=b"new", sig=b"new-sig")
    update.apply_files({**FILES, "README.md": b"# new\n"}, app, prev, new)
    assert (app / update.KEPT).read_bytes() == b"new" and (app / update.KEPT_SIG).read_bytes() == b"new-sig"
    assert update.restore(app, prev)
    assert (app / update.KEPT).read_bytes() == b"old" and (app / update.KEPT_SIG).read_bytes() == b"old-sig"


def test_a_release_without_signed_bytes_leaves_no_stale_kept_release(tmp_path):
    app = tmp_path / "app"
    update.apply_files(FILES, app, tmp_path / "prev", update.Release(1, "2026.12.01", "a" * 40, "0" * 64, signed=b"x",
                                                                      sig=b"y"))
    update.apply_files(FILES, app, tmp_path / "prev", update.Release(2, "2026.12.02", "b" * 40, "1" * 64))
    assert not (app / update.KEPT).exists() and not (app / update.KEPT_SIG).exists()


# --- the host: adopts a missing kept release, reports, refuses only when enforced -----------------------------------

@pytest.fixture
def host(tmp_path, shared_bus, monkeypatch):
    monkeypatch.setattr(resources, "sample", lambda root: resources.Sample(
        100 * resources.GB, 10 * resources.GB, 100 * resources.GB, 128 * resources.GB, 500 * resources.GB, set()))
    cfg = Config(host_name="alpha", agent_prefix="host-alpha", poll_seconds=0, settle_seconds=0, workers_root=tmp_path / "w",
                 repos={"app-core": "acme/app-core"}, allowed_models=["claude-opus-5.5"],
                 home=tmp_path / "home", hosts=[{"agent_name": HOST_A.agent_name, "agent_id": HOST_A.agent_id}])
    h = Host(cfg, bus=shared_bus.client(HOST_A), vault=FakeVault())
    h.pins = {"coordinator": COORD, "host": HOST_A}
    return h


def log_of(h) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in h.cfg.logs_dir.glob("host-*.log"))


@needs_keygen
def test_the_host_adopts_the_mirrors_release_when_it_is_exactly_whats_installed(host, tmp_path, monkeypatch):
    app, signers, _, rel = install(tmp_path, serial=27)
    (app / update.KEPT).unlink()
    host.app_dir, host.signers, host.ssh_keygen = app, signers, KEYGEN
    monkeypatch.setattr(host.release_source, "read", lambda: (rel, "ok"))
    monkeypatch.setattr(selfcheck, "RESULT", selfcheck.Result("failed", "release-missing"))
    host.self_check_at_start()
    assert (app / update.KEPT).read_bytes() == rel.signed and "self-check-adopted" in log_of(host)
    # checked again against the adopted release: the tree passes, so only isolation can be left (pytest isn't -I)
    assert host.self_check.reason == ("" if sys.flags.isolated else "not-isolated")


@needs_keygen
def test_a_newer_release_on_the_mirror_is_not_adopted(host, tmp_path, monkeypatch):
    app, signers, _, rel = install(tmp_path, serial=27)
    (app / update.KEPT).unlink()
    host.app_dir, host.signers, host.ssh_keygen = app, signers, KEYGEN
    newer = update.Release(28, "2026.12.04", "c" * 40, rel.tree_sha256, signed=rel.signed, sig=rel.sig)
    monkeypatch.setattr(host.release_source, "read", lambda: (newer, "ok"))
    monkeypatch.setattr(selfcheck, "RESULT", selfcheck.Result("failed", "release-missing"))
    host.self_check_at_start()
    assert not (app / update.KEPT).exists() and host.self_check.reason == "release-missing"


def test_a_failed_check_is_a_problem_and_an_event_and_refuses_work_only_when_enforced(host, monkeypatch):
    monkeypatch.setattr(selfcheck, "RESULT", selfcheck.Result("failed", "tree-mismatch", "workerhost/evil.py"))
    host.self_check_at_start()
    assert "self-check-failed" in log_of(host) and "reason=tree-mismatch" in log_of(host)
    facts = host.status_facts()
    assert hoststatus.problem_of(facts) == "self-check-failed" and hoststatus.state_of(facts) != "error"
    assert host.resource_verdict() is None                     # reported, not enforced, in this release
    monkeypatch.setattr(selfcheck, "ENFORCE", True)
    assert host.resource_verdict() == ("self-check", {})
    assert hoststatus.state_of(host.status_facts()) == "error"


def test_the_event_carries_only_the_reason():
    got = []
    tap = hostevents.Tap(type("Q", (), {"add": lambda self, e: got.append(e)})())
    tap.on_log("self-check-failed", {"reason": "tree-mismatch", "detail": "workerhost/evil.py", "enforced": False})
    ev = got[0]
    assert ev["type"] == "self-check-failed" and ev.get("reason") == "tree-mismatch" and "detail" not in json.dumps(ev)
    assert "self-check-failed" in hostevents.SECURITY


def test_no_check_outside_wh_py_changes_nothing(host, monkeypatch):
    monkeypatch.setattr(selfcheck, "RESULT", None)
    host.self_check_at_start()
    assert host.self_check is None and hoststatus.problem_of(host.status_facts()) != "self-check-failed"


# --- every launch stays isolated, profile-free and AutoRun-free (u64-security 32451.1-2) ---------------------------

def _sources(pattern):
    return [(p, line) for p in sorted((ROOT / "workerhost").glob("*.py"))
            for line in p.read_text(encoding="utf-8").splitlines() if pattern in line and not line.strip().startswith("#")]


def test_every_python_the_host_starts_runs_isolated():
    launches = [(p.name, line) for p, line in _sources('"wh.py"') if "INSTALL_DIR" in line or "staged_app" in line]
    assert launches, "the launch sites moved: update this test"
    assert all('"-I"' in line for _, line in launches), launches
    install = (ROOT / "install.ps1").read_text(encoding="utf-8")
    assert install.count("-I `\"$App") == 4  # the task, the panel, wh.cmd and the probe


def test_every_powershell_the_host_starts_skips_profiles():
    calls = _sources('"-EncodedCommand"') + _sources('"-Command"') + _sources('"-File"')
    assert len(calls) >= 3
    assert all('"-NoProfile", "-NonInteractive"' in line for _, line in calls), calls


def test_the_host_starts_no_cmd_and_the_scripts_only_with_d():
    assert not _sources("cmd.exe") and not _sources('["cmd", ') and not _sources('"COMSPEC"')  # ("cmd" is a dict key)
    for script in ("tools/bootstrap.ps1", "install.ps1", *[f"setup/{p.name}" for p in (ROOT / "setup").glob("*.ps1")]):
        text = (ROOT / script).read_text(encoding="utf-8")
        for i, line in enumerate(text.splitlines()):
            if "cmd.exe" in line and not line.strip().startswith("#"):
                window = " ".join(text.splitlines()[i:i + 2])
                assert "/d" in window, (script, i + 1)


# --- (a) the worker's own copy of the bus client, instead of the host's code in its allowed folders ----------------

def test_each_task_gets_a_read_only_copy_of_the_bus_client_beside_its_temp(tmp_path):
    from workerhost import launcher

    source = ROOT / "workerhost" / "busclient.py"
    temp = tmp_path / "workers" / "tmp" / "w1-41"
    copy = launcher.client_copy(source, temp)
    assert copy == tmp_path / "workers" / "bin" / "w1-41" / "workerhost" / "busclient.py"
    assert sorted(p.name for p in copy.parent.iterdir()) == sorted(launcher.CLIENT_FILES)
    for name in launcher.CLIENT_FILES:
        assert (copy.parent / name).read_bytes() == (source.parent / name).read_bytes()
        assert not os.access(copy.parent / name, os.W_OK)
    assert launcher.client_copy(source, temp) == copy           # a resumed task: its earlier copy is replaced
    assert launcher.remove_client_copy(temp) and not copy.parent.parent.exists()


def _host_imports(module: str) -> set[str]:
    """The workerhost modules a module imports (absolute or relative), by name."""
    tree = ast.parse((ROOT / "workerhost" / module).read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level == 1 and node.module:
                out.add(node.module.split(".")[0] + ".py")
            elif node.level == 1:
                out.update(a.name + ".py" for a in node.names)
            elif node.module and node.module.startswith("workerhost."):
                out.add(node.module.split(".")[1] + ".py")
            elif node.module == "workerhost":
                out.update(a.name + ".py" for a in node.names)
    return out


def test_the_copied_files_are_everything_the_bus_client_imports():
    from workerhost import launcher

    seen, todo = set(), ["busclient.py"]
    while todo:
        m = todo.pop()
        if m not in seen:
            seen.add(m)
            todo.extend(_host_imports(m))
    assert seen | {"__init__.py"} == set(launcher.CLIENT_FILES)


def test_the_copy_runs_on_its_own(tmp_path):
    """Run as a worker runs it (-I, from somewhere else): it imports its own copies, not the host's."""
    from workerhost import launcher

    copy = launcher.client_copy(ROOT / "workerhost" / "busclient.py", tmp_path / "tmp" / "w1-41")
    probe = ("import runpy, sys; sys.argv = [sys.argv[0]]\n"
             "try:\n    runpy.run_path(sys.argv[0] if False else %r, run_name='__main__')\n"
             "except SystemExit:\n    pass\n"
             "print('|'.join(sorted(m.__file__ for n, m in sys.modules.items() if n.startswith('workerhost'))))\n"
             ) % str(copy)
    r = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=60,
                       cwd=str(tmp_path), stdin=subprocess.DEVNULL)
    files = r.stdout.strip().splitlines()[-1]
    assert "ModuleNotFoundError" not in r.stderr and str(copy.parent) in files and str(ROOT) not in files, r.stderr


def test_neither_engine_is_given_the_hosts_code(tmp_path, monkeypatch):
    from workerhost import engines, launcher
    from workerhost.config import INSTALL_DIR

    client = tmp_path / "bin" / "w1-41" / "busclient.py"
    exe = tmp_path / "copilot.exe"
    exe.write_bytes(b"")
    cmd = launcher.build(str(exe), "x", str(client), "m", "0cb916db-26aa-40f2-86b5-1ba81b225fd2", False)
    assert cmd[cmd.index("--add-dir") + 1] == str(client.parent) and str(INSTALL_DIR) not in cmd
    monkeypatch.setattr(engines, "resolve", lambda exe: str(exe))
    claude, _ = launcher.build_claude("claude.exe", "x", str(client), "m", "0cb916db-26aa-40f2-86b5-1ba81b225fd2", False)
    assert claude[claude.index("--add-dir") + 1] == str(client.parent) and str(INSTALL_DIR) not in claude


# --- no bytecode is read from app\ at all (u64-security 32482.2) ----------------------------------------------------

@needs_keygen
def test_wh_py_never_reads_bytecode_beside_the_sources(tmp_path):
    """A .pyc planted in app's __pycache__ (with a header matching its source) would run instead of the source; with
    the prefix set before anything else, Python looks only under the machine's ProgramData/strugglebus/no-bytecode,
    found from Windows, so a planted ProgramData doesn't move it either."""
    real = {p: (ROOT / p).read_bytes() for p in ("wh.py", "workerhost/selfcheck.py")}
    cli = (b"import importlib.util, sys\ndef main():\n"
           b"    print(sys.pycache_prefix)\n"
           b"    print(importlib.util.cache_from_source(__file__))\n    return 0\n")
    app, _, _, _ = install(tmp_path, {**FILES, **real, "workerhost/cli.py": cli})
    env = {**os.environ, "ProgramData": str(tmp_path / "planted")}
    r = subprocess.run([sys.executable, "-I", str(app / "wh.py"), "--home", str(app.parent), "status"], env=env,
                       capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    prefix, cached = r.stdout.strip().splitlines()[-2:]
    assert prefix == selfcheck.pycache_prefix() and str(tmp_path) not in prefix, r.stderr
    assert cached.startswith(prefix) and "__pycache__" not in cached   # never app\workerhost\__pycache__
    assert not Path(prefix).exists()                                   # and nothing is written there


def test_the_prefix_is_set_before_any_other_import():
    src = (ROOT / "wh.py").read_text(encoding="utf-8")
    # selfcheck compiled from its source (never bytecode), then the prefix, then the check, then any other import
    assert (src.index("exec(compile(") < src.index("sys.pycache_prefix =") < src.index("selfcheck.startup(")
            < src.index("from workerhost.cli import"))
    assert "importlib" not in src and "spec_from_file_location" not in src


def test_no_script_takes_a_machine_folder_from_the_environment():
    """install.ps1, the bootstrap, the setup scripts and the signing tools: [Environment]::GetFolderPath, never
    $env:ProgramData, SystemRoot, windir, ProgramFiles or ALLUSERSPROFILE (u64-security 32593). On an owner-account
    host the workers run as the account an owner might run these from, elevated."""
    import re as _re
    for p in sorted([*ROOT.glob("*.ps1"), *(ROOT / "tools").glob("*.ps1"), *(ROOT / "setup").glob("*.ps1")]):
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if _re.search(r"\$env:(ProgramData|SystemRoot|windir|ProgramFiles|ALLUSERSPROFILE)\b", line.split("#")[0]):
                raise AssertionError(f"{p.relative_to(ROOT)}:{n}: {line.strip()}")


# --- STOPGAP: isolated mode without changing the task, and the user-site check (u64-security 32911.2) -------------

def test_only_the_machines_own_python_is_run_again(tmp_path, monkeypatch):
    monkeypatch.setattr(selfcheck, "program_files", lambda: str(tmp_path / "PF"))
    good = tmp_path / "PF" / "Python313" / "python.exe"
    good.parent.mkdir(parents=True)
    good.write_bytes(b"")
    old = tmp_path / "PF" / "Python27" / "python.exe"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"")
    mine = tmp_path / "Users" / "x" / "Python313" / "python.exe"
    mine.parent.mkdir(parents=True)
    mine.write_bytes(b"")
    assert selfcheck.admin_python(str(good))
    assert not selfcheck.admin_python(str(old)) and not selfcheck.admin_python(str(mine))
    assert not selfcheck.admin_python(str(tmp_path / "PF" / "Python313" / "pythonw.exe"))   # not there


def test_wh_runs_itself_again_under_dash_i_once(tmp_path, monkeypatch):
    monkeypatch.setattr(selfcheck, "admin_python", lambda exe: exe == "C:/PF/Python313/python.exe")
    ran = []
    fake = lambda cmd: (ran.append(cmd), type("R", (), {"returncode": 7})())[1]  # noqa: E731
    argv = ["--home", "C:/h", "supervise"]
    assert selfcheck.reexec_isolated("C:/app/wh.py", argv, False, "C:/PF/Python313/python.exe", fake) == 7
    assert ran == [["C:/PF/Python313/python.exe", "-I", "C:/app/wh.py", selfcheck.REEXEC_FLAG, *argv]]
    # never again: already isolated, a re-run that still isn't isolated (the loop guard), or not the machine's Python
    assert selfcheck.reexec_isolated("w", argv, True, "C:/PF/Python313/python.exe", fake) is None
    assert selfcheck.reexec_isolated("w", [selfcheck.REEXEC_FLAG, *argv], False, "C:/PF/Python313/python.exe",
                                     fake) is None
    assert selfcheck.reexec_isolated("w", argv, False, "C:/Users/x/python.exe", fake) is None
    assert len(ran) == 1
    assert selfcheck.strip_reexec_flag([selfcheck.REEXEC_FLAG, *argv]) == (argv, True)
    assert selfcheck.strip_reexec_flag(argv) == (argv, False)


def test_user_site_finds_redirects_and_hooks(tmp_path):
    site = tmp_path / "Python" / "Python313" / "site-packages"
    site.mkdir(parents=True)
    for name in ("usercustomize.py", "evil.pth", "harmless.py"):
        (site / name).write_text("x = 1\n", encoding="utf-8")
    found = selfcheck.user_site_problems(["Path", "TEMP", "PYTHONPATH", "pythonstartup", "APPDATA", "OneDrive"],
                                         [site, tmp_path / "missing"])
    assert found == ["env:PYTHONPATH", "env:pythonstartup", "env:APPDATA", "hook:evil.pth", "hook:usercustomize.py"]
    assert selfcheck.user_site_problems(["Path", "TEMP", "TMP", "DARKSTAR_BUS_CA"], [tmp_path / "missing"]) == []


def test_user_site_folders_follow_the_known_folder_and_appdata(monkeypatch, tmp_path):
    monkeypatch.setattr(selfcheck, "known_folder", lambda fid, default: str(tmp_path / "Roaming"))
    tail = Path("Python") / f"Python{sys.version_info[0]}{sys.version_info[1]}" / "site-packages"
    assert selfcheck.user_site_folders({"APPDATA": str(tmp_path / "Planted")}) == [
        tmp_path / "Roaming" / tail, tmp_path / "Planted" / tail]
    assert selfcheck.user_site_folders({"APPDATA": str(tmp_path / "Roaming")}) == [tmp_path / "Roaming" / tail]


@needs_keygen
def test_a_user_site_hook_fails_the_check_after_the_environment_passes(tmp_path):
    app, signers, _, _ = install(tmp_path)
    r = selfcheck.check(app, signers, KEYGEN, tmp_path / "w", True, env={}, user_site=["hook:usercustomize.py"])
    assert r.reason == "user-site" and "usercustomize.py" in r.detail


def test_wh_py_carries_on_when_its_python_is_not_the_machines(tmp_path):
    """This PC's and CI's Python live outside Program Files, so the real wh.py must NOT run itself again: it carries
    on, and the check says not-isolated (the honest answer). With the loop guard and -I, it records the re-run and the
    guard never reaches the host's own arguments."""
    real = {p: (ROOT / p).read_bytes() for p in ("wh.py", "workerhost/selfcheck.py")}
    cli = (b"import sys\ndef main():\n    s = sys.modules['workerhost.selfcheck']\n"
           b"    print(s.RESULT.reason or s.RESULT.state, s.REEXECUTED, sys.flags.isolated, ' '.join(sys.argv[1:]))\n"
           b"    return 0\n")
    app, _, _, _ = install(tmp_path, {**FILES, **real, "workerhost/cli.py": cli})
    plain = subprocess.run([sys.executable, str(app / "wh.py"), "--home", str(app.parent), "status"],
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    reason, reexec, isolated, rest = plain.stdout.strip().splitlines()[-1].split(" ", 3)
    assert isolated == "0" and reexec == "False" and reason != "ok", plain.stderr  # it never ran itself again
    guarded = subprocess.run([sys.executable, "-I", str(app / "wh.py"), selfcheck.REEXEC_FLAG, "--home",
                              str(app.parent), "status"], capture_output=True, text=True, timeout=120,
                             stdin=subprocess.DEVNULL)
    _, reexec, isolated, rest = guarded.stdout.strip().splitlines()[-1].split(" ", 3)
    assert reexec == "True" and isolated == "1" and selfcheck.REEXEC_FLAG not in rest and rest.endswith("status")


def test_the_host_logs_how_it_is_isolated(host, monkeypatch):
    monkeypatch.setattr(selfcheck, "RESULT", selfcheck.Result("ok"))
    monkeypatch.setattr(selfcheck, "REEXECUTED", True)
    host.self_check_at_start()
    assert "self-check state=ok isolation=reexec" in log_of(host)


@pytest.mark.skipif(os.name != "nt", reason="Job Objects are Windows'")
def test_the_re_run_never_outlives_the_process_that_started_it(tmp_path):
    """u64-security 32920: Task Scheduler stopping the task ends only the task's own (non-isolated) process. The
    isolated re-run is in a kill-on-close Job that process holds, so it ends too: no second, unseen host."""
    import time
    from workerhost import winapi

    pid_file = tmp_path / "child.pid"
    child = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(120)"
    helper = ("import sys, types\n"
              "m = types.ModuleType('selfcheck'); sys.modules['selfcheck'] = m\n"  # its dataclass needs this
              f"exec(compile(open({str(ROOT / 'workerhost' / 'selfcheck.py')!r}, 'rb').read(), 'selfcheck', 'exec'),"
              " m.__dict__)\n"
              f"m.run_in_kill_job([sys.executable, '-I', '-c', {child!r}])\n")
    parent = subprocess.Popen([sys.executable, "-I", "-c", helper], stdin=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if pid_file.exists() and pid_file.read_text().strip():
                break
            time.sleep(0.1)
        pid = int(pid_file.read_text())
        assert winapi.pid_alive(pid)            # the re-run is running under the parent
        parent.kill()                           # what Stop-ScheduledTask does to the task's process
        parent.wait(timeout=30)
        for _ in range(50):
            if not winapi.pid_alive(pid):
                break
            time.sleep(0.1)
        assert not winapi.pid_alive(pid)        # and it ended with it
    finally:
        if parent.poll() is None:
            parent.kill()


def test_a_re_run_that_cannot_be_isolated_leaves_the_host_running(monkeypatch, host):
    """u64-security 32929: if the Job can't be made (or the child can't be assigned or resumed), wh.py carries on in
    this process as the host, the check says not-isolated, and the host logs why. A stopgap never takes a host down."""
    monkeypatch.setattr(selfcheck, "admin_python", lambda exe: True)
    monkeypatch.setattr(selfcheck, "REEXEC_ERROR", "")

    def failing(cmd):
        raise OSError(5, "AssignProcessToJobObject failed")

    assert selfcheck.reexec_isolated("C:/app/wh.py", ["supervise"], False, "C:/PF/Python313/python.exe", failing) is None
    assert "AssignProcessToJobObject failed" in selfcheck.REEXEC_ERROR
    monkeypatch.setattr(selfcheck, "RESULT", selfcheck.Result("failed", "not-isolated"))
    host.self_check_at_start()
    assert "self-check-reexec-failed" in log_of(host) and "reason=not-isolated" in log_of(host)



SK_LINE = SkKey(b"a").signer_line("x", "x").split(" ", 2)[2]   # "sk-ssh-ed25519@openssh.com <blob>"
PLAIN = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGtleQ"


@pytest.mark.parametrize("lines, want", [
    ([f'release namespaces="strugglebus-release" {SK_LINE}'], []),
    ([f'chris namespaces="strugglebus-fleet,strugglebus-host-command,strugglebus-tools" {SK_LINE} yk'], []),
    ([f'old namespaces="strugglebus-release" {PLAIN}'], ["old (ssh-ed25519)"]),
    ([f'app namespaces="strugglebus-host-command" {PLAIN} c'], ["app (ssh-ed25519)"]),
    ([f'tools namespaces="strugglebus-baseline,strugglebus-tools" {PLAIN}'], ["tools (ssh-ed25519)"]),
    ([f"any {PLAIN}"], ["any (ssh-ed25519)"]),                         # no namespaces: valid for every one
    ([f'opt valid-after="20260101" {PLAIN}'], ["opt (ssh-ed25519)"]),  # options, but no namespaces
    ([f'base namespaces="strugglebus-baseline" {PLAIN}'], []),         # trusted for nothing that runs or decides
    # B-121 phase 3, rule 5: a cooling key's line, valid-after after (or before) namespaces=
    ([f'operator namespaces="strugglebus-fleet",valid-after="20990101000000Z" {SK_LINE} yk'], []),
    ([f'bad namespaces="strugglebus-fleet",valid-after="20990101000000Z" {PLAIN}'], ["bad (ssh-ed25519)"]),
    ([f'bad valid-after="20990101Z",namespaces="strugglebus-host-command" {PLAIN}'], ["bad (ssh-ed25519)"]),
    ([f'base namespaces="strugglebus-baseline",valid-after="20990101Z" {PLAIN}'], []),
    ([f'keys namespaces="strugglebus-signers" {PLAIN}'], ["keys (ssh-ed25519)"]),   # B-121 3a: decides every key
    (["# a comment ssh-rsa AAAA", "", f'release namespaces="strugglebus-release" {SK_LINE}'], []),
])
def test_a_plain_key_pinned_for_anything_trusted_is_named(tmp_path, lines, want):
    f = tmp_path / "allowed_signers"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert selfcheck.plain_signers(f) == want


def test_a_plain_key_in_the_pinned_list_fails_the_check_first(tmp_path):
    """u64-security 33902: until signing.verify refuses plain keys itself, one can never be pinned silently."""
    app, signers, _, _ = install(tmp_path)
    assert check(app, signers, tmp_path) == selfcheck.Result("ok")
    with open(signers, "a", encoding="utf-8") as f:
        f.write(f'app namespaces="strugglebus-host-command" {PLAIN} c\n')
    r = check(app, signers, tmp_path)
    assert (r.state, r.reason) == ("failed", "signer-not-sk") and "app (ssh-ed25519)" in r.detail
    assert "signer-not-sk" in selfcheck.REASONS
