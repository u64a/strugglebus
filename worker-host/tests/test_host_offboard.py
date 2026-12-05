"""B-30 part 2b: the host's own half of being removed (docs/host-offboarding.md section 3 step 3): the signed
`offboard` command, one field (`record`), drained only, then permanently offboarding; its unsaved-work report, its
identities retired (unconfirmed never counted as retired), its own KV deleted, the four sign-outs, and the
host-offboarded event (u64-security 35690, bus-dev 35691)."""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import secrets
import time
import uuid

import pytest

import sksigner
import vectors
from test_host_commands import host, stamp  # noqa: F401 - the host fixture
from workerhost import claudesignin, commands, githubsignin, hostevents, offboard, signing

RECORD = "3f2c9a1e-5b7d-4c8e-9a10-2b3c4d5e6f70"
KEYGEN = next((k for k in signing.KEYGEN_CANDIDATES if os.path.isfile(k)), None)


@pytest.fixture(autouse=True)
def never_the_real_sign_outs(monkeypatch):
    """The real Copilot sign-out deletes credentials from the vault of whoever runs it: in a test, that's a person's.
    Every test here gets fakes unless it passes its own, and an unpatched call fails loudly."""
    def refuse(*a, **k):
        raise AssertionError("a test reached a real sign-out")
    monkeypatch.setattr(offboard, "sign_out_copilot", refuse)
    monkeypatch.setattr(offboard, "sign_out_gh", refuse)
    monkeypatch.setattr(offboard, "sign_out_claude_file", refuse)


# --- the contract: the App's document, signed at test time with a hardware-shaped key ---------------------------------

COMPOSED = json.loads(vectors.path("host-command", "offboard-composed.json").read_text(encoding="utf-8"))


@pytest.mark.skipif(KEYGEN is None, reason="no ssh-keygen")
def test_the_document_the_app_writes_is_accepted_and_reads_back_as_its_inputs(tmp_path):
    case = COMPOSED["cases"][0]
    raw = vectors.path("host-command", case["document"]).read_bytes()
    doc = json.loads(raw)
    issued = dt.datetime.strptime(case["issued_at"], "%Y-%m-%dT%H:%M:%SZ")
    expires = (issued + dt.timedelta(seconds=COMPOSED["lifetime_seconds"])).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert doc == {"v": 1, "type": "sb-host-command", "host": case["host"], "verb": "offboard", "nonce": case["nonce"],
                   "issued_at": case["issued_at"], "expires_at": expires, "record": case["record"]}
    assert list(doc)[-1] == "record" and raw == json.dumps(doc, separators=(",", ":")).encode("ascii")
    key = sksigner.SkKey(secrets.token_bytes(32))                 # in memory only: nobody holds it afterwards
    signers = tmp_path / "allowed_signers"
    signers.write_text(key.signer_line("owner", commands.NS_COMMAND) + "\n", encoding="ascii")
    now = dt.datetime.strptime(COMPOSED["now"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
    cmd = commands.check(raw, key.sign(raw, commands.NS_COMMAND), host=COMPOSED["this_host"], now=now,
                         nonces=commands.NonceStore(tmp_path / "nonces.json"),
                         verify=commands.verifier(signers, KEYGEN, tmp_path / "tmp"))
    assert (cmd.verb, dict(cmd.extra)) == ("offboard", {"record": case["record"]})


def _check(fields: dict, tmp_path):
    now = time.time()
    doc = {"v": 1, "type": "sb-host-command", "host": "host-alpha-host", "verb": "offboard",
           "nonce": secrets.token_hex(16), "issued_at": stamp(now - 5), "expires_at": stamp(now + 295), **fields}
    ok = lambda d, s: type("V", (), {"ok": True, "fingerprint": "SHA256:t", "reason": ""})()   # noqa: E731
    try:
        commands.check(json.dumps(doc).encode(), b"sig", host="host-alpha-host", now=now,
                       nonces=commands.NonceStore(tmp_path / "nonces.json"), verify=ok)
        return "accept"
    except commands.Refused as e:
        return e.reason


@pytest.mark.parametrize("fields, result", [
    ({"record": RECORD}, "accept"),
    ({}, "bad-document"),                                         # record is required
    ({"record": RECORD.upper()}, "bad-document"),                  # the bus's form: lower-case
    ({"record": "../../etc"}, "bad-document"),
    ({"record": RECORD, "path": "C:\\Windows"}, "unknown-field"),  # nothing but record (u64-security 35690.1)
    ({"record": RECORD, "agents": ["a"]}, "unknown-field"),
    ({"record": RECORD, "run": "x.exe"}, "unknown-field"),
])
def test_the_verb_takes_one_field_and_nothing_else(fields, result, tmp_path):
    assert _check(fields, tmp_path) == result


# --- the host carrying it out --------------------------------------------------------------------------------------

def offboard_message(host, record=RECORD):
    now = time.time()
    doc = json.dumps({"v": 1, "type": "sb-host-command", "host": host.cfg.host_agent, "verb": "offboard",
                      "nonce": secrets.token_hex(16), "issued_at": stamp(now - 5), "expires_at": stamp(now + 295),
                      "record": record}, separators=(",", ":")).encode()
    return {"seq": 4000 + secrets.randbelow(1000), "kind": "question", "agent_name": "human:operator",
            "agent_id": "op", "body": "signed host command; see metadata",
            "metadata": {"sb_host_command": {"doc": base64.b64encode(doc).decode(), "sig": "armored"}}}


def verb_message(host, verb):
    now = time.time()
    doc = json.dumps({"v": 1, "type": "sb-host-command", "host": host.cfg.host_agent, "verb": verb,
                      "nonce": secrets.token_hex(16), "issued_at": stamp(now - 5), "expires_at": stamp(now + 295)},
                     separators=(",", ":")).encode()
    return {"seq": 5000 + secrets.randbelow(1000), "kind": "question", "agent_name": "human:operator",
            "agent_id": "op", "body": "signed host command; see metadata",
            "metadata": {"sb_host_command": {"doc": base64.b64encode(doc).decode(), "sig": "armored"}}}


class Log:
    def __init__(self, inner):
        self.inner, self.lines = inner, []

    def __call__(self, name, **fields):
        self.lines.append((name, fields))
        self.inner(name, **fields)

    def __getattr__(self, attr):
        return getattr(self.inner, attr)


def test_it_refuses_unless_the_host_is_paused_with_nothing_running(host):
    host.handle(offboard_message(host))
    assert host.st.data["last_command"]["reason"] == "not-drained" and not host.st.data.get("offboarding")
    host.st.data["paused"] = True
    host.runs["t1"] = object()
    host.handle(offboard_message(host))
    assert host.st.data["last_command"]["reason"] == "not-drained" and not host.st.data.get("offboarding")
    host.runs.clear()
    host.pending["t2"] = object()
    host.handle(offboard_message(host))
    assert host.st.data["last_command"]["reason"] == "not-drained"


def _ready(host, monkeypatch, retire=None, sign_outs=None):
    host.st.data["paused"] = True
    host.store.save_spn("spn-secret")
    host.store.save(claudesignin.TOKEN_NAME, {"token": "t", "since": "2026-12-01"})
    host.store.save(githubsignin.TOKEN_NAME, {"token": "t" * 20, "since": "2026-12-01"})
    host.store.save("host-alpha-core14", {"secret": "s"})
    host.store.save("host-alpha-core15", {"secret": "s"})
    host.store.save(host.cfg.host_agent, {"secret": "host's own"})
    retire = retire or {"host-alpha-core14": True, "host-alpha-core15": False}

    def fake_retire(agent):
        if retire[agent]:
            host.store.remove(agent)
        return retire[agent]
    monkeypatch.setattr(host, "retire_identity_now", fake_retire)
    monkeypatch.setattr(host, "offboard_agents", lambda: sorted(retire))
    outs = sign_outs or {"gh": True, "copilot": False, "claude_file": True}
    monkeypatch.setattr(offboard, "sign_out_gh", lambda *a, **k: outs["gh"])
    monkeypatch.setattr(offboard, "sign_out_copilot", lambda *a, **k: outs["copilot"])
    monkeypatch.setattr(offboard, "sign_out_claude_file", lambda *a, **k: outs["claude_file"])
    host.log = Log(host.log)


def _run_to_done(host):
    t = time.time()
    for _ in range(20):
        t += offboard.__dict__.get("GAP", 10)
        host.offboard_tick(t)
        if host.st.data["offboarding"]["phase"] == "done":
            return
    raise AssertionError(host.st.data["offboarding"])


def test_the_host_tidies_itself_in_order_and_reports_counts_only(host, monkeypatch, remote_and_clone):
    _ready(host, monkeypatch)
    host.cfg.workers_root = remote_and_clone[1].parent
    (remote_and_clone[1] / "new.txt").write_text("unsaved\n")
    host.handle(offboard_message(host))
    o = host.st.data["offboarding"]
    assert host.st.data["last_command"]["result"] == "done" and o["record"] == RECORD and o["phase"] == "agents"
    report = json.loads((host.cfg.state_dir / "offboard-unsaved.json").read_text(encoding="utf-8"))
    assert [f["folder"] for f in report["folders"]] == ["core14"] and report["folders"][0]["uncommitted"] == 1
    _run_to_done(host)
    o = host.st.data["offboarding"]
    assert (o["retired"], o["unconfirmed"], o["kv_deleted"]) == (1, ["host-alpha-core15"], 4)
    assert (o["signed_out"], o["sign_out_failed"]) == (3, "copilot")
    assert not host.store.has("host-alpha-core15") and not host.store.has_spn()
    assert not host.store.has(claudesignin.TOKEN_NAME) and not host.store.has(githubsignin.TOKEN_NAME)
    assert host.store.has(host.cfg.host_agent)            # its own agent stays: it still reports; the App retires it
    done = [f for name, f in host.log.lines if name == "host-offboarded"]
    assert done == [{"record": RECORD, "unsaved_folders": 1, "unchecked_folders": 0, "agents_retired": 1,
                     "agents_unconfirmed": 1, "kv_deleted": 4, "signed_out": 3, "sign_outs": 4,
                     "sign_out_failed": "copilot"}]
    event = hostevents.make("host-offboarded", **done[0])
    assert set(event) - {"id", "type", "at"} == set(done[0]) and hostevents.event_problem(event) is None
    host.offboard_tick(time.time() + 999)                 # done is done: nothing more happens
    assert [n for n, _ in host.log.lines].count("host-offboarded") == 1


def test_a_retire_that_raises_is_unconfirmed_never_lost(host, monkeypatch):
    """u64-security 35788: an agent taken off the list before its retire returned would be neither retired nor
    unconfirmed, its copy kept and the count short."""
    _ready(host, monkeypatch)

    def retire(agent):
        if agent == "host-alpha-core15":
            raise RuntimeError("a bad store entry")
        host.store.remove(agent)
        return True
    monkeypatch.setattr(host, "retire_identity_now", retire)
    host.handle(offboard_message(host))
    _run_to_done(host)
    o = host.st.data["offboarding"]
    assert (o["retired"], o["unconfirmed"], o["agents"]) == (1, ["host-alpha-core15"], [])
    assert not host.store.has("host-alpha-core15")               # its copy went in the kv step
    done = [f for name, f in host.log.lines if name == "host-offboarded"]
    assert done[0]["agents_unconfirmed"] == 1 and done[0]["kv_deleted"] == 4
    assert ("offboard-retire-error", {"error": "RuntimeError"}) in host.log.lines


def test_retires_are_paced_for_the_spns_rate(host, monkeypatch):
    _ready(host, monkeypatch, retire={"host-alpha-core14": True, "host-alpha-core15": True})
    host.handle(offboard_message(host))
    t = time.time()
    host.offboard_tick(t)                                 # one retire
    host.offboard_tick(t + 1)                             # too soon: none
    assert host.st.data["offboarding"]["retired"] == 1
    host.offboard_tick(t + 8)
    assert host.st.data["offboarding"]["retired"] == 2


def test_once_offboarding_it_never_goes_back(host, monkeypatch):
    _ready(host, monkeypatch)
    host.handle(offboard_message(host))
    for verb, reason in (("resume", "offboarding"), ("update", "offboarding"), ("sign-in-gh", "offboarding"),
                         ("sign-in-copilot", "offboarding")):
        host.handle(verb_message(host, verb))
        assert host.st.data["last_command"]["reason"] == reason, verb
    host.handle(offboard_message(host, str(uuid.uuid4())))
    assert host.st.data["last_command"]["reason"] == "already-offboarding"
    host.handle_control({"cmd": "resume"})
    assert host.st.data["paused"] is True
    assert host.update_check() is None
    _run_to_done(host)
    host.handle(verb_message(host, "resume"))
    assert host.st.data["paused"] is True and host.st.data["last_command"]["reason"] == "offboarding"


def test_its_agents_are_the_identities_it_minted_and_still_holds(host):
    d = host.st.data
    d["tasks"] = {"t1": {"bus_agent": "host-alpha-core14"}, "t2": {"bus_agent": host.cfg.host_agent}, "t3": {}}
    d["identity_ended"] = {"host-alpha-core15": 1}
    d["identity_retire_unconfirmed"] = {"host-alpha-gone": 1}
    for a in ("host-alpha-core14", "host-alpha-core15", host.cfg.host_agent):
        host.store.save(a, {"secret": "s"})
    assert host.offboard_agents() == ["host-alpha-core14", "host-alpha-core15"]


# --- the sign-outs (offboard.py), with fakes, and the credential API on a throwaway target of the test's own ---------

def test_copilots_sign_out_deletes_only_its_own_targets_and_reads_back(monkeypatch):
    from workerhost import offboard as real
    monkeypatch.undo()                                    # this test calls the real function, with fake vault calls
    vault = {"copilot-cli/https://github.com:someone", "https://github.com:someone.copilot-cli",
             "https://github.com:other_user:github.copilot-cli", "gh:github.com:someone", "git:https://github.com",
             "copilot-cli-but-not/https://example.com:x"}
    gone = []
    assert real.sign_out_copilot(lambda: sorted(vault - set(gone)), gone.append) is True
    assert sorted(gone) == ["copilot-cli/https://github.com:someone", "https://github.com:other_user:github.copilot-cli",
                            "https://github.com:someone.copilot-cli"]
    stuck = real.sign_out_copilot(lambda: sorted(vault), lambda t: None)    # a delete that doesn't take
    assert stuck is False


def test_ghs_sign_out_reads_back(monkeypatch):
    from workerhost import offboard as real
    monkeypatch.undo()
    state = {"in": 2}

    def run(cmd, **k):
        if cmd[1:3] == ["auth", "logout"]:
            state["in"] = max(0, state["in"] - 1)
        return type("R", (), {"returncode": 0 if (cmd[1:3] == ["auth", "status"] and state["in"]) else 1})()
    assert real.sign_out_gh("gh", {}, run=run) is True and state["in"] == 0


def test_the_four_sign_outs_count_in_order():
    assert offboard.sign_out_result({"gh": True, "copilot": True, "claude": True, "github-token": True}) == (4, None)
    assert offboard.sign_out_result({"gh": False, "copilot": False, "claude": True, "github-token": True}) == (2, "gh")
    assert offboard.sign_out_result({}) == (0, "gh")


@pytest.mark.skipif(os.name != "nt", reason="Windows Credential Manager")
def test_the_credential_calls_on_a_throwaway_target_of_the_tests_own(monkeypatch):
    import ctypes
    from workerhost import offboard as real
    monkeypatch.undo()
    target = f"sbworkerhost-test/{uuid.uuid4()}"
    ctypes_mod, wintypes, advapi, CREDENTIAL = real._advapi()
    blob = ctypes.create_string_buffer(b"not-a-secret")
    cred = CREDENTIAL(Type=real.CRED_TYPE_GENERIC, TargetName=target, CredentialBlobSize=len(b"not-a-secret"),
                      CredentialBlob=ctypes.cast(blob, ctypes.c_void_p), Persist=2, UserName="test")
    assert advapi.CredWriteW(ctypes.byref(cred), 0)
    try:
        assert target in real.credential_targets("sbworkerhost-test/*")
    finally:
        real.delete_credential(target)
    assert target not in real.credential_targets("sbworkerhost-test/*")
    real.delete_credential(target)                       # already gone: not an error


def test_unsaved_counts():
    report = {"folders": [{"folder": "a", "unpushed_count": 1, "uncommitted": 0}, {"folder": "b", "unchecked": True},
                          {"folder": "c", "unpushed_count": 0, "uncommitted": 0}, {"folder": "d", "uncommitted": 3}]}
    assert offboard.unsaved_counts(report) == (2, 1)
