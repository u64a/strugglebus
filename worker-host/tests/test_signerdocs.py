"""B-121 phase 3a, the host's half: it carries the site's signers document for SYSTEM and reports what SYSTEM did.
It checks nothing and decides nothing (design section 3); with nothing published and no record it changes nothing."""
from __future__ import annotations

import base64
import json

import pytest

from workerhost import engineupdate, hostevents, hoststatus, signerdocs

DOC = b'kind = "signers"\nserial = 7\n'
SIG = b"-----BEGIN SSH SIGNATURE-----\nU1NIU0lH\n-----END SSH SIGNATURE-----\n"


class Bus:
    def __init__(self, status=200, doc=None, raise_=None):
        self.status, self.doc, self.raise_, self.calls = status, doc, raise_, []

    def call(self, method, path, body=None):
        self.calls.append((method, path))
        if self.raise_:
            raise self.raise_
        return self.status, self.doc


def published(data=DOC, sig=SIG, name="signers"):
    return Bus(200, {"name": name, "body": base64.b64encode(data).decode(), "signature": sig.decode()})


# --- fetch and drop --------------------------------------------------------------------------------------------------

def test_the_document_is_fetched_by_its_one_name_whatever_its_kind():
    bus = published()
    assert signerdocs.fetch(bus) == (DOC, SIG)
    assert bus.calls == [("GET", "/api/site-documents/signers")]


@pytest.mark.parametrize("bus, why", [
    (Bus(404), "signers-missing"),                                   # nothing published: the dormant case
    (Bus(500), "fetch-failed"),
    (Bus(raise_=OSError("down")), "fetch-failed"),
    (published(name="tools"), "fetch-failed"),
    (Bus(200, {"name": "signers", "body": "not base64!", "signature": "x"}), "fetch-failed"),
    (published(data=b"x" * (64 * 1024 + 10)), "signers-invalid"),
    (published(sig=b"x" * 4097), "signers-invalid"),
])
def test_anything_else_is_a_reason_and_nothing_is_carried(bus, why):
    assert signerdocs.fetch(bus) == why


def test_the_request_is_written_whole_and_only_when_it_changed(tmp_path):
    req = tmp_path / "requests"
    assert signerdocs.drop(req, DOC, SIG) is True
    assert (req / "signers.toml").read_bytes() == DOC and (req / "signers.toml.sig").read_bytes() == SIG
    assert signerdocs.drop(req, DOC, SIG) is False
    assert signerdocs.drop(req, DOC + b"#", SIG) is True
    assert sorted(p.name for p in req.iterdir()) == ["signers.toml", "signers.toml.sig"]   # no .new left behind


# --- what SYSTEM did -------------------------------------------------------------------------------------------------

def test_the_applied_serial_is_read_from_systems_record(tmp_path):
    assert signerdocs.applied_serial(tmp_path) is None
    (tmp_path / "accepted-signers.json").write_text(json.dumps({"serial": 7, "sha256": "x", "signers": []}))
    assert signerdocs.applied_serial(tmp_path) == 7
    for bad in ({"serial": 0}, {"serial": "7"}, {"serial": True}, [], {"serial": 2 ** 53}):
        (tmp_path / "accepted-signers.json").write_text(json.dumps(bad))
        assert signerdocs.applied_serial(tmp_path) is None


def record(folder, *events):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "record.json").write_text(json.dumps({"n": len(events), "events": list(events)}), encoding="utf-8")


def test_each_outcome_is_taken_once_and_only_in_its_fixed_shape(tmp_path):
    record(tmp_path,
           {"n": 1, "type": "signers-pending", "serial": 7, "human": "operator", "wait_minutes": 1440},
           {"n": 2, "type": "signers-refused", "serial": 0, "reason": "too-large"},
           {"n": 3, "type": "signers-refused", "serial": 8, "reason": "Free Text"},          # not a code: dropped
           {"n": 4, "type": "signers-applied", "serial": 7, "extra": "ignored"},
           {"n": 5, "type": "something-else", "serial": 9},                                 # not an outcome
           {"n": 6, "type": "signers-pending", "serial": 9, "human": "op", "wait_minutes": 99999})
    got, high = signerdocs.outcomes_after(tmp_path, 0)
    assert got == [("signers-pending", {"serial": 7, "human": "operator", "wait_minutes": 1440}),
                   ("signers-refused", {"serial": 0, "reason": "too-large"}),
                   ("signers-applied", {"serial": 7})]
    assert high == 6
    assert signerdocs.outcomes_after(tmp_path, 6) == ([], 6)
    assert signerdocs.outcomes_after(tmp_path / "none", 3) == ([], 3)


def test_every_outcome_is_a_host_event_the_bus_takes():
    """The host event table (37920): each outcome's fields go out as an event, serial 0 included for a refusal."""
    for etype, fields in [("signers-pending", {"serial": 7, "human": "chris-breakglass", "wait_minutes": 0}),
                          ("signers-applied", {"serial": 1_000_000}),       # the bus's int (bus-dev 38028)
                          ("signers-cancelled", {"serial": 7, "human": "bob"}),
                          ("signers-contested", {"serial": 7, "human": "bob"}),
                          ("signers-refused", {"serial": 0, "reason": "signature-invalid"})]:
        e = hostevents.make(etype, **fields)
        assert e is not None and {k: e[k] for k in fields} == fields
        assert hostevents.validate_batch(hostevents.body("host-box1-host", [e]), "host-box1-host") is None
        assert etype in hostevents.SECURITY


def test_the_status_carries_the_applied_serial_only_when_there_is_one():
    from test_signer_fingerprints import facts
    assert "signers_serial" not in hoststatus.build_v2(facts())
    snap = hoststatus.build_v2(facts(signers_serial=7))
    assert snap["signers_serial"] == 7
    assert "signers_serial" in hoststatus.NEWER_FIELDS and "signers_serial" not in hoststatus.without_newer(snap)


# --- the host's tick -------------------------------------------------------------------------------------------------

@pytest.fixture
def host_fixture(tmp_path, shared_bus):
    """A host as test_host builds one."""
    from conftest import HOST_A, FakeVault
    from workerhost.config import Config
    from workerhost.host import Host
    cfg = Config(host_name="alpha", agent_prefix="host-alpha", poll_seconds=0, settle_seconds=0, workers_root=tmp_path / "w",
                 repos={"app-core": "acme/app-core"}, allowed_models=["claude-opus-5.5"],
                 home=tmp_path / "home", hosts=[{"agent_name": HOST_A.agent_name, "agent_id": HOST_A.agent_id}])
    return Host(cfg, bus=shared_bus.client(HOST_A), vault=FakeVault())


def test_the_tick_carries_the_document_and_logs_systems_outcomes_once(tmp_path, monkeypatch, request):
    h = request.getfixturevalue("host_fixture")
    folder = tmp_path / "engine-update" / "signers"
    monkeypatch.setattr(engineupdate, "folder", lambda: tmp_path / "engine-update")
    h.bus = published()
    h.signers_tick(force=True)
    req = h.cfg.state_dir / "requests"
    assert (req / "signers.toml").read_bytes() == DOC
    record(folder, {"n": 1, "type": "signers-pending", "serial": 7, "human": "operator", "wait_minutes": 1440})
    h.signers_tick()
    h.signers_tick()
    log = "".join(p.read_text(encoding="utf-8") for p in h.cfg.logs_dir.glob("host-*.log"))
    assert log.count("signers-pending serial=7 human=operator wait_minutes=1440") == 1
    assert log.count("signers-carried") == 1
    assert h.st.data["signers_n"] == 1


def test_with_nothing_published_and_no_record_the_tick_changes_nothing(tmp_path, monkeypatch, request):
    h = request.getfixturevalue("host_fixture")
    monkeypatch.setattr(engineupdate, "folder", lambda: tmp_path / "engine-update")
    h.bus = Bus(404)
    h.signers_tick(force=True)
    assert not (h.cfg.state_dir / "requests").exists()
    assert "signers_n" not in h.st.data
    log = "".join(p.read_text(encoding="utf-8") for p in h.cfg.logs_dir.glob("host-*.log"))
    assert "signers" not in log
