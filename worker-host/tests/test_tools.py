"""B-106: the host carries the site's signed tool list (workerhost/tools.py, docs/host-tools.md)."""
from __future__ import annotations

import base64
import os
import subprocess

import pytest

from workerhost import signing, tools

KEYGEN = next((k for k in signing.KEYGEN_CANDIDATES if os.path.isfile(k)), None)
needs_keygen = pytest.mark.skipif(KEYGEN is None, reason="no ssh-keygen")
HASH_A, HASH_B = "a" * 64, "b" * 64

# The App's own exact bytes (app/windows ToolsDocumentTests.TheDocumentIsTheDesignsExactBytes, PR 212): what the App
# composes, the host must read.
APP_BYTES = ("serial = 3\n\n"
             "[[tool]]\nkind = \"psgallery\"\nname = \"Pester\"\nversion = \"5.7.1\"\nsha256 = \"" + HASH_A + "\"\n"
             "publisher = \"Pester Team\"\nhosts = [\"surface\", \"desktop-5nevpi5\"]\n\n"
             "[[tool]]\nkind = \"wheel\"\npython = \"3.12\"\nname = \"PyYAML\"\nversion = \"6.0.2\"\n"
             "file = \"PyYAML-6.0.2-cp312-cp312-win_amd64.whl\"\nsha256 = \"" + HASH_B + "\"\n").encode("utf-8")


def test_the_host_reads_what_the_app_composes():
    got = tools.parse(APP_BYTES)
    assert got.serial == 3 and [t.key for t in got.tools] == ["psgallery:pester", "wheel:pyyaml"]
    pester, pyyaml = got.tools
    assert (pester.version, pester.sha256, pester.publisher, pester.hosts) == (
        "5.7.1", HASH_A, "Pester Team", ("surface", "desktop-5nevpi5"))
    assert (pyyaml.python, pyyaml.file, pyyaml.hosts) == ("3.12", "PyYAML-6.0.2-cp312-cp312-win_amd64.whl", None)
    assert pester.for_host("SURFACE") and not pester.for_host("u64-5213") and pyyaml.for_host("anything")
    assert tools.parse(b"serial = 1\n").tools == ()


def _with(line_old: str, line_new: str) -> bytes:
    text = APP_BYTES.decode("utf-8")
    assert line_old in text
    return text.replace(line_old, line_new, 1).encode("utf-8")


@pytest.mark.parametrize("data, problem", [
    (_with('python = "3.12"', 'python = "3.13"'), "python"),                     # never the host's own Python
    (_with('name = "PyYAML"', 'name = "pyyaml-other"'), "file is not"),           # the file must be that wheel
    (_with('kind = "wheel"', 'kind = "msi"'), "kind"),
    (_with('version = "5.7.1"', 'version = "https://x"'), "version"),              # no address in any value
    (_with('name = "Pester"', 'name = "..\\\\Pester"'), "name"),
    (_with('sha256 = "' + HASH_A + '"', 'sha256 = "' + HASH_A.upper() + '"'), "sha256"),
    (_with('publisher = "Pester Team"', 'url = "https://evil.example/p.nupkg"'), "unknown url"),
    (_with('hosts = ["surface", "desktop-5nevpi5"]', 'hosts = ["Surface"]'), "hosts"),
    (_with('hosts = ["surface", "desktop-5nevpi5"]', 'hosts = []'), "hosts"),
    (b"serial = 0\n", "serial"),
    (b'serial = "3"\n', "serial"),
    (b"serial = 3\nowner = \"x\"\n", "unknown owner"),
    (b"serial = 3\n[[tool]]\nkind = \"psgallery\"\nname = \"Pester\"\nversion = \"5\"\n", "missing sha256"),
])
def test_anything_outside_the_forms_is_refused(data, problem):
    with pytest.raises(tools.ToolsError, match=problem.replace(".", r"\.")):
        tools.parse(data)


def test_a_tool_twice_is_refused_whatever_its_case_or_separators():
    twice = APP_BYTES + ("\n[[tool]]\nkind = \"psgallery\"\nname = \"PESTER\"\nversion = \"5.6.0\"\n"
                         "sha256 = \"" + HASH_B + "\"\n").encode("utf-8")
    with pytest.raises(tools.ToolsError, match="twice"):
        tools.parse(twice)
    assert tools.normalised("Py_YAML.x-y") == "py-yaml-x-y"


# --- the host carries it: fetched from the bus, checked, kept for the updater -----------------------------------

class FakeBus:
    def __init__(self, data: bytes | None, sig: bytes = b"", status: int = 200):
        self.data, self.sig, self.status = data, sig, status

    def call(self, method, path):
        assert (method, path) == ("GET", tools.BUS_PATH)
        if self.data is None:
            return self.status, None
        return self.status, {"name": "tools", "serial": 3, "body": base64.b64encode(self.data).decode(),
                             "signature": self.sig.decode("ascii")}


def key_pair(tmp_path, name="site"):
    key = tmp_path / name
    subprocess.run([KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)
    return key, " ".join((tmp_path / f"{name}.pub").read_text().split()[:2])


def sign(key, data: bytes, tmp_path, namespace=signing.NS_TOOLS) -> bytes:
    f = tmp_path / "to-sign.toml"
    f.write_bytes(data)
    (tmp_path / "to-sign.toml.sig").unlink(missing_ok=True)
    subprocess.run([KEYGEN, "-Y", "sign", "-f", str(key), "-n", namespace, str(f)], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)
    return (tmp_path / "to-sign.toml.sig").read_bytes()


@pytest.fixture
def site(tmp_path):
    key, pub = key_pair(tmp_path)
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'chris namespaces="{signing.NS_TOOLS}" {pub}\n', encoding="utf-8")
    return key, tools.ToolsSync(tmp_path / "state" / "tools", KEYGEN, signers)


@needs_keygen
def test_a_signed_list_is_kept_for_the_updater_then_unchanged(tmp_path, site):
    key, sync = site
    out = sync.refresh(FakeBus(APP_BYTES, sign(key, APP_BYTES, tmp_path)))
    assert out.status == "tools-accepted" and out.tools.serial == 3
    assert (sync.store / tools.FILE).read_bytes() == APP_BYTES and sync.kept().sha256 == out.tools.sha256
    assert sync.refresh(FakeBus(APP_BYTES, sign(key, APP_BYTES, tmp_path))).status == "unchanged"


@needs_keygen
def test_an_older_serial_or_a_wrong_namespace_is_refused_and_nothing_is_kept(tmp_path, site):
    key, sync = site
    sync.refresh(FakeBus(APP_BYTES, sign(key, APP_BYTES, tmp_path)))
    older = APP_BYTES.replace(b"serial = 3", b"serial = 2")
    assert sync.refresh(FakeBus(older, sign(key, older, tmp_path))).status == "tools-old"
    newer = APP_BYTES.replace(b"serial = 3", b"serial = 4")
    fleet_sig = sign(key, newer, tmp_path, namespace=signing.NS_FLEET)   # a fleet signature is not a tools one
    assert sync.refresh(FakeBus(newer, fleet_sig)).status == "tools-bad-signature"
    assert sync.kept().serial == 3


@needs_keygen
def test_a_kept_list_changed_on_disk_is_not_trusted(tmp_path, site):
    key, sync = site
    sync.refresh(FakeBus(APP_BYTES, sign(key, APP_BYTES, tmp_path)))
    (sync.store / tools.FILE).write_bytes(APP_BYTES.replace(HASH_A.encode(), b"c" * 64))
    assert sync.kept() is None


def test_what_the_bus_says_when_there_is_nothing_or_something_odd(site):
    _, sync = site
    assert sync.refresh(None).status == "fetch-failed"
    assert sync.refresh(FakeBus(None, status=404)).status == "tools-missing"
    assert sync.refresh(FakeBus(None, status=500)).status == "fetch-failed"


# --- the status field: what the updater installed, in the bus's forms (bus 0.2.83, B-106a) ----------------------

def test_the_buses_own_tools_snapshot_is_what_the_host_reports_and_strips():
    import json
    from vectors import path
    from workerhost import hoststatus
    snap = json.loads(path("host-status", "snapshot-v2-tools.json").read_text(encoding="utf-8"))
    assert hoststatus.tools_field(snap["tools"]) == snap["tools"]
    assert "tools" not in hoststatus.for_device(snap) and hoststatus.has_newer(snap)


def test_a_row_outside_the_buses_forms_is_left_out_not_sent():
    from workerhost import hoststatus
    raw = {"serial": 4, "installed": [
        {"kind": "psgallery", "name": "Pester", "version": "5.7.1", "sha256": "a" * 64},
        {"kind": "wheel", "name": "x", "version": "1.0!post", "sha256": "b" * 64},         # "!" is the list's only
        {"kind": "msi", "name": "y", "version": "1", "sha256": "c" * 64}],
        "failed": [{"name": "PyYAML", "reason": "hash-mismatch"}, {"name": "z", "reason": "Not A Code"}]}
    assert hoststatus.tools_field(raw) == {
        "serial": 4, "installed": [{"kind": "psgallery", "name": "Pester", "version": "5.7.1", "sha256": "a" * 16}],
        "failed": [{"name": "PyYAML", "reason": "hash-mismatch"}]}
    assert hoststatus.tools_field(None) is None
    assert hoststatus.tools_field({"serial": "x"})["serial"] == 0


def test_the_updaters_tools_section_is_read_from_its_result(tmp_path):
    from workerhost import engineupdate
    result = tmp_path / "result.json"
    result.write_text('{"state": "done", "written_at": 1, "results": [], "tools": {"serial": 2, "installed": [], '
                      '"failed": []}}', encoding="utf-8")
    assert engineupdate.read_tools(result) == {"serial": 2, "installed": [], "failed": []}
    result.write_text('{"state": "done"}', encoding="utf-8")
    assert engineupdate.read_tools(result) is None
    assert engineupdate.read_tools(tmp_path / "missing.json") is None


# --- the host: fetched as often as the fleet, each new outcome logged once ----------------------------------------

@pytest.fixture
def host(tmp_path, shared_bus, monkeypatch):
    from conftest import COORD, HOST_A, FakeVault
    from workerhost import resources
    from workerhost.config import Config
    from workerhost.host import Host
    monkeypatch.setattr(resources, "sample", lambda root: resources.Sample(
        100 * resources.GB, 10 * resources.GB, 100 * resources.GB, 128 * resources.GB, 500 * resources.GB, set()))
    cfg = Config(host_name="alpha", agent_prefix="host-alpha", poll_seconds=0, settle_seconds=0, workers_root=tmp_path / "w",
                 repos={"app-core": "acme/app-core"}, allowed_models=["claude-opus-5.5"],
                 home=tmp_path / "home", hosts=[{"agent_name": HOST_A.agent_name, "agent_id": HOST_A.agent_id}])
    h = Host(cfg, bus=shared_bus.client(HOST_A), vault=FakeVault())
    h.pins = {"coordinator": COORD, "host": HOST_A}
    return h


def test_the_host_logs_each_new_tools_outcome_once_and_waits_between_fetches(host, monkeypatch):
    calls = []

    def refresh(bus):
        calls.append(bus)
        return tools.Outcome("tools-missing")

    monkeypatch.setattr(host.tools_sync, "refresh", refresh)
    assert host.refresh_tools().status == "tools-missing"
    assert host.refresh_tools() is None                     # not due yet
    assert host.refresh_tools(force=True).status == "tools-missing"
    log = "".join(p.read_text(encoding="utf-8") for p in host.cfg.logs_dir.glob("host-*.log"))
    assert log.count("tools-missing") == 1 and len(calls) == 2


def test_status_reports_tools_only_on_a_host_with_the_machines_updater(host, monkeypatch):
    from workerhost import engineupdate
    monkeypatch.setattr(engineupdate, "read_tools", lambda: {"serial": 1, "installed": [], "failed": []})
    assert host.status_facts().tools is None                 # not a dedicated host: no updater serves it
    monkeypatch.setattr(host.cfg, "dedicated_account", True)
    assert host.status_facts().tools == {"serial": 1, "installed": [], "failed": []}


# --- stage 2: the updater's per-tool outcomes become the host's events, once -------------------------------------

def test_only_well_formed_tool_outcomes_are_kept():
    from workerhost import engineupdate
    got = engineupdate.tool_events([
        {"tool": "pyyaml", "outcome": "installed", "version": "6.0.2"},
        {"tool": "pester", "outcome": "failed", "reason": "hash-mismatch"},
        {"tool": "x", "outcome": "failed", "reason": "Not A Code"},
        {"tool": "PyYAML", "outcome": "installed"},                     # not a normalised name
        {"tool": "y", "outcome": "deleted"},
        {"tool": "z", "outcome": "would-install", "version": "2.0.1+local.1"}])
    assert got == [{"tool": "pyyaml", "outcome": "installed", "version": "6.0.2", "reason": None},
                   {"tool": "pester", "outcome": "failed", "version": None, "reason": "hash-mismatch"},
                   {"tool": "x", "outcome": "failed", "version": None, "reason": "unknown"},
                   {"tool": "z", "outcome": "would-install", "version": None, "reason": None}]
    assert engineupdate.tool_events(None) == []


def test_the_host_logs_each_tool_outcome_once_as_the_engines(host, monkeypatch, tmp_path):
    from workerhost import engineupdate
    monkeypatch.setattr(host.cfg, "dedicated_account", True)
    result = {"written_at": 100, "results": [], "tools_dry_run": False, "tool_events": [
        {"tool": "pester", "outcome": "installed", "version": "5.7.1", "reason": None},
        {"tool": "pyyaml", "outcome": "failed", "version": None, "reason": "hash-mismatch"},
        {"tool": "requests", "outcome": "would-install", "version": "2.32.3", "reason": None}]}
    monkeypatch.setattr(engineupdate, "read_result", lambda: result)
    host.st.data["engine_result_at"] = 50
    host.engine_update_tick()
    host.engine_checked = 0.0
    host.engine_update_tick()                               # the same run again: nothing new
    log = "".join(p.read_text(encoding="utf-8") for p in host.cfg.logs_dir.glob("host-*.log"))
    assert log.count("tool-updated tool=pester version=5.7.1") == 1
    assert log.count("tool-update-failed tool=pyyaml reason=hash-mismatch") == 1
    assert log.count("tool-dry-run tool=requests version=2.32.3") == 1
