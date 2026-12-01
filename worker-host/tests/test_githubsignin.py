"""sign-in-github-token (B-01 piece 2, B-89): a fine-grained GitHub token the App seals to the host, kept in the host's
own store, and given to gh, git and Copilot by environment. It's what lets a Copilot worker authenticate under the
host task's logon, which can't read a sign-in made at the desktop (#humans-work 30521, 30543).

The crypto is the real CNG (workerhost/cng.py); the store in the pure tests is a stand-in with the same calls."""
from __future__ import annotations

import datetime as dt
import json
import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="CNG is Windows only")

from test_claudesignin import AGENT, NONCE, FakeStore, host  # noqa: E402,F401
from workerhost import claudesignin, githubsignin, hoststatus, sealed  # noqa: E402

TOKEN = "example_fine_grained_token_for_tests_only_" + "abcdefghijklmnopqrstuvwxyz0123456789" + "_end"
TODAY = dt.date(2026, 11, 30)


def sealed_for(store, agent=AGENT, nonce=NONCE, token=TOKEN, info=sealed.GITHUB_INFO):
    _, public = claudesignin.ensure_key(store)
    return sealed.seal(token, public, agent, nonce, info=info)


def test_the_shared_vector_both_ways():
    """contracts/sealed-signin/vector-github.json: the App must reproduce this epk and ct from the same inputs."""
    import vectors
    from workerhost import cng

    v = json.loads(vectors.path("sealed-signin", "vector-github.json").read_bytes())
    scalar, public = bytes.fromhex(v["host_scalar_hex"]), bytes.fromhex(v["host_public_hex"])
    assert v["verb"] == "sign-in-github-token" and v["info"].encode("ascii") == sealed.GITHUB_INFO
    assert cng.x25519_public(scalar) == public
    epk, ct = sealed.seal(v["plaintext"], public, v["agent"], v["nonce"], ephemeral=bytes.fromhex(v["ephemeral_scalar_hex"]),
                          iv=bytes.fromhex(v["iv_hex"]), info=sealed.GITHUB_INFO)
    assert (epk, ct) == (v["epk"], v["ct"])
    assert sealed.open_sealed(epk, ct, scalar, public, v["agent"], v["nonce"], info=sealed.GITHUB_INFO) == v["plaintext"]
    assert githubsignin.TOKEN_RE.fullmatch(v["plaintext"])


def test_the_verb_picks_the_info_so_a_claude_token_never_opens_as_a_github_one():
    """u64-security 29919: the info text comes from the VERB, never a field. A token sealed for sign-in-claude, sent as
    sign-in-github-token, doesn't open (and the reverse)."""
    store = FakeStore()
    epk, ct = sealed_for(store, info=sealed.INFO)
    with pytest.raises(sealed.SealError):
        githubsignin.receive(store, epk, ct, AGENT, NONCE, TODAY)
    epk, ct = sealed_for(store)
    with pytest.raises(sealed.SealError):
        claudesignin.receive(store, epk, ct, AGENT, NONCE, TODAY)
    assert githubsignin.token(store) is None and claudesignin.token(store) is None


def test_a_token_sealed_to_this_host_for_this_command_is_kept_with_its_date():
    store = FakeStore()
    epk, ct = sealed_for(store)
    githubsignin.receive(store, epk, ct, AGENT, NONCE, TODAY)
    assert githubsignin.token(store) == TOKEN and githubsignin.since(store) == "2026-11-30"


@pytest.mark.parametrize("agent,nonce", [("host-other-host", NONCE), (AGENT, "f" * 32)])
def test_a_token_for_another_host_or_command_is_refused(agent, nonce):
    store = FakeStore()
    epk, ct = sealed_for(store, agent=agent, nonce=nonce)
    with pytest.raises(sealed.SealError):
        githubsignin.receive(store, epk, ct, AGENT, NONCE, TODAY)
    assert githubsignin.token(store) is None


def test_something_that_is_not_a_token_is_refused_even_when_it_opens():
    store = FakeStore()
    epk, ct = sealed_for(store, token="not a token; rm -rf /")
    with pytest.raises(sealed.SealError):
        githubsignin.receive(store, epk, ct, AGENT, NONCE, TODAY)


@pytest.mark.parametrize("header,date", [
    ("2026-12-30 10:00:00 UTC", "2026-12-30"), ("2026-12-30 10:00:00 +1100", "2026-12-30"),
    (None, None), ("", None), ("never", None), ("2026-13-40 00:00:00 UTC", None),
])
def test_githubs_expiry_header_is_read_as_a_date(header, date):
    assert githubsignin.parse_expiry(header) == date


@pytest.mark.parametrize("expires,state", [
    (None, None), ("2026-12-31", None), ("2026-12-14", "expiring"), ("2026-11-30", "expiring"), ("2026-11-29", "expired"),
])
def test_expiring_within_14_days_and_expired(expires, state):
    assert githubsignin.state(expires, TODAY) == state


def test_the_environment_gives_gh_git_and_copilot_the_token_and_resets_any_stored_helper():
    env = githubsignin.github_env(TOKEN, "C:\\Program Files\\GitHub CLI\\gh.exe")
    assert env["GH_TOKEN"] == TOKEN and env["COPILOT_GITHUB_TOKEN"] == TOKEN
    assert env["GIT_CONFIG_KEY_0"] == "credential.helper" and env["GIT_CONFIG_VALUE_0"] == ""
    assert env["GIT_CONFIG_VALUE_1"] == '!"C:/Program Files/GitHub CLI/gh.exe" auth git-credential'
    assert env["GH_PROMPT_DISABLED"] == "1" and env["GIT_TERMINAL_PROMPT"] == "0"


def test_the_status_carries_the_dates_admin_only_warns_then_flags_and_never_the_token():
    def snap(expires, state):
        # A usable engine, so engine-missing (which outranks it) isn't what's reported.
        return hoststatus.build_v2(hoststatus.Facts(
            host="h", agent=AGENT, version="v", serial=1, started_at=0, interval_s=60, reported_state="idle",
            account="x", dedicated=True, engines=[{"name": "ghcp", "usable": True, "installed": True}], busy=0,
            max_workers=1, claiming=0, held_clones=0, outbox=0, fleet={}, listed_in_fleet=True,
            github_token_since="2026-11-30", github_token_expires=expires, github_token_state=state))

    s = snap("2026-12-31", None)
    assert s["github_token_since"] == "2026-11-30" and s["github_token_expires"] == "2026-12-31"
    assert "github-token-expiring" not in s["warnings"] and s["problem"] is None
    assert "github-token-expiring" in snap("2026-12-10", "expiring")["warnings"]
    assert snap("2026-11-29", "expired")["problem"]["code"] == "github-token-expired"
    dev = hoststatus.for_device(s)
    assert "github_token_since" not in dev and "github_token_expires" not in dev
    assert TOKEN not in json.dumps(s)


def test_a_sign_in_github_token_command_keeps_it_sets_the_environment_and_logs_only_that_it_did(host, monkeypatch):
    h, lines = host
    for name in githubsignin.github_env("x", "x"):
        monkeypatch.delenv(name, raising=False)
    _, public = claudesignin.ensure_key(h.signin_store)  # the real DPAPI store, as this test's user
    try:
        epk, ct = sealed.seal(TOKEN, public, h.cfg.host_agent, NONCE, info=sealed.GITHUB_INFO)
        h.run_command("sign-in-github-token", NONCE, {"epk": epk, "ct": ct})
        assert githubsignin.token(h.signin_store) == TOKEN
        assert h.signins.status() == {"nonce": NONCE, "tool": "github-token", "state": "done"}
        assert os.environ["COPILOT_GITHUB_TOKEN"] == TOKEN and os.environ["GH_TOKEN"] == TOKEN
        assert [e for e, _ in lines] == ["github-token-stored", "sign-in-requested", "sign-in-done"]
        assert TOKEN not in json.dumps(lines)
        facts = h.github_signin_facts()
        assert facts["github_token_since"] == dt.date.today().isoformat() and TOKEN not in json.dumps(facts)
    finally:
        h.signin_store.delete(githubsignin.TOKEN_NAME) if hasattr(h.signin_store, "delete") else None
        for name in githubsignin.github_env("x", "x"):
            os.environ.pop(name, None)


def test_a_github_token_that_will_not_open_is_sign_in_failed_decrypt(host):
    h, lines = host
    _, public = claudesignin.ensure_key(h.signin_store)
    epk, ct = sealed.seal(TOKEN, public, h.cfg.host_agent, NONCE)        # sealed with the Claude info text
    h.run_command("sign-in-github-token", NONCE, {"epk": epk, "ct": ct})
    assert githubsignin.token(h.signin_store) is None
    assert h.signins.status() == {"nonce": NONCE, "tool": "github-token", "state": "failed", "reason": "decrypt"}


def stored_token(h, expires=None):
    _, public = claudesignin.ensure_key(h.signin_store)
    epk, ct = sealed.seal(TOKEN, public, h.cfg.host_agent, NONCE, info=sealed.GITHUB_INFO)
    githubsignin.receive(h.signin_store, epk, ct, h.cfg.host_agent, NONCE, TODAY)
    if expires:
        githubsignin.set_expires(h.signin_store, expires)


def test_the_daily_check_reads_the_expiry_once_a_day_and_records_a_change(host, monkeypatch):
    h, lines = host
    stored_token(h)
    asked = []
    monkeypatch.setattr(githubsignin, "fetch_expiry", lambda tok: asked.append(tok) or "2026-12-30")
    try:
        h.github_expiry_checked = 0.0
        h.github_token_tick(1_000_000.0)
        assert asked == [TOKEN] and githubsignin.expires(h.signin_store) == "2026-12-30"
        assert ("github-token-expiry", {"expires": "2026-12-30"}) in lines
        h.github_token_tick(1_000_000.0 + 3600)                     # within the day: not asked again
        assert asked == [TOKEN]
        h.github_token_tick(1_000_000.0 + 86400)                    # a day on: asked; no change, so no new line
        assert len(asked) == 2 and [e for e, _ in lines].count("github-token-expiry") == 1
    finally:
        for name in githubsignin.github_env("x", "x"):
            os.environ.pop(name, None)


def test_a_failed_check_keeps_the_last_date_and_logs_only_the_error_kind(host, monkeypatch):
    h, lines = host
    stored_token(h, expires="2026-12-30")

    def fail(tok):
        raise OSError("network")

    monkeypatch.setattr(githubsignin, "fetch_expiry", fail)
    try:
        h.github_expiry_checked = 0.0
        h.github_token_tick(1_000_000.0)
        assert githubsignin.expires(h.signin_store) == "2026-12-30"
        assert ("github-token-check-failed", {"error": "OSError"}) in lines and TOKEN not in json.dumps(lines)
    finally:
        for name in githubsignin.github_env("x", "x"):
            os.environ.pop(name, None)


def test_with_no_token_the_check_asks_nothing_and_clears_the_environment(host, monkeypatch):
    h, lines = host
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "left-over")
    monkeypatch.setattr(githubsignin, "fetch_expiry", lambda tok: pytest.fail("no token, no call"))
    h.github_expiry_checked = 0.0
    h.github_token_tick(1_000_000.0)
    assert "COPILOT_GITHUB_TOKEN" not in os.environ


def copilot_signed_in(h, nonce="c" * 32):
    """What a successful sign-in-copilot leaves behind: a finished Copilot attempt, read on the host's next tick."""
    from workerhost import signin
    a = signin.Attempt("copilot", nonce, 0.0)
    a.state = "done"
    h.signins.current = a
    h.copilot_signed_in_again()


def test_a_copilot_device_sign_in_wins_and_the_token_leaves_the_environment(host, monkeypatch):
    """B-93 (u64-security 30751/30758): Copilot takes COPILOT_GITHUB_TOKEN, GH_TOKEN and GITHUB_TOKEN over its own
    stored sign-in, so once it is device-signed-in here the host exports none of them; the token stays stored."""
    h, lines = host
    stored_token(h)
    monkeypatch.setattr(githubsignin, "fetch_expiry", lambda tok: None)   # never GitHub from a test
    try:
        h.apply_github_env()
        assert os.environ["GH_TOKEN"] == TOKEN and h.copilot_auth() == "token"
        copilot_signed_in(h)
        for name in ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
            assert name not in os.environ
        assert h.github_env() == {} and githubsignin.token(h.signin_store) == TOKEN
        assert h.copilot_auth() == "device" and ("copilot-auth", {"auth": "device"}) in lines
        copilot_signed_in(h)                                   # the same attempt, read again on later ticks
        assert [e for e, _ in lines].count("copilot-auth") == 1
        h.github_expiry_checked = 0.0
        h.github_token_tick(1_000_000.0)                       # the daily check doesn't put it back
        assert "GH_TOKEN" not in os.environ
    finally:
        for name in githubsignin.github_env("x", "x"):
            os.environ.pop(name, None)


def test_a_token_sent_after_a_device_sign_in_is_kept_but_not_used(host):
    h, lines = host
    copilot_signed_in(h)
    _, public = claudesignin.ensure_key(h.signin_store)
    try:
        epk, ct = sealed.seal(TOKEN, public, h.cfg.host_agent, NONCE, info=sealed.GITHUB_INFO)
        h.run_command("sign-in-github-token", NONCE, {"epk": epk, "ct": ct})
        assert githubsignin.token(h.signin_store) == TOKEN
        assert "COPILOT_GITHUB_TOKEN" not in os.environ and "GH_TOKEN" not in os.environ
        assert h.copilot_auth() == "device"
    finally:
        for name in githubsignin.github_env("x", "x"):
            os.environ.pop(name, None)


def test_with_neither_copilot_auth_is_none(host):
    h, _ = host
    assert h.copilot_auth() == "none" and h.github_signin_facts().get("copilot_auth") == "none"


@pytest.mark.parametrize("value,kept", [("device", True), ("token", True), ("none", True), ("other", False), (None, False)])
def test_the_status_carries_copilot_auth_admin_only_and_offers_it_as_a_newer_field(value, kept):
    s = hoststatus.build_v2(hoststatus.Facts(
        host="h", agent=AGENT, version="v", serial=1, started_at=0, interval_s=60, reported_state="idle",
        account="x", dedicated=True, engines=[{"name": "ghcp", "usable": True, "installed": True}], busy=0,
        max_workers=1, claiming=0, held_clones=0, outbox=0, fleet={}, listed_in_fleet=True, copilot_auth=value))
    assert (s.get("copilot_auth") == value) if kept else ("copilot_auth" not in s)
    assert "copilot_auth" not in hoststatus.for_device(s)
    assert "copilot_auth" in hoststatus.NEWER_FIELDS


def test_a_copilot_worker_that_succeeds_with_no_token_records_copilots_own_sign_in(host):
    """The DevBox (bus-dev 30763): signed in when it was built, not by sign-in-copilot. A Copilot worker that finishes
    with no token here proves that sign-in, so a token sent later is kept and not used."""
    h, lines = host
    h.copilot_worked_without_token()
    assert h.copilot_auth() == "device" and ("copilot-auth", {"auth": "device"}) in lines
    h.copilot_worked_without_token()
    assert [e for e, _ in lines].count("copilot-auth") == 1


def test_with_a_token_stored_a_copilot_success_proves_nothing_about_its_own_sign_in(host):
    h, lines = host
    stored_token(h)
    try:
        h.copilot_worked_without_token()
        assert h.copilot_auth() == "token" and "copilot-auth" not in [e for e, _ in lines]
    finally:
        for name in githubsignin.github_env("x", "x"):
            os.environ.pop(name, None)


def test_a_freshly_started_host_runs_the_daily_check_without_error(host, monkeypatch):
    """Serial 23 shipped without a starting value: every loop logged github-token-error (AttributeError,
    github_expiry_checked), about once a second, on every host. The tests above had set it by hand."""
    h, lines = host
    assert "github_expiry_checked" not in vars(h)            # nothing set by hand: the class default
    monkeypatch.setattr(githubsignin, "fetch_expiry", lambda tok: pytest.fail("no token, no call"))
    h.github_token_tick(1_000_000.0)
    assert h.github_expiry_checked == 1_000_000.0
    h.github_token_tick(1_000_000.0 + 60)                    # the next loop: nothing, until a day has passed
    assert h.github_expiry_checked == 1_000_000.0
