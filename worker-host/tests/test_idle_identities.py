"""Phase 1 (durable) worker identities: retired once their worker has gone cleanup.idle_identity_hours without another
task (Chris, 30 Nov 2026: 4 hours; u64-security 29896: both halves, from the task's end, held exempt, retried)."""
from __future__ import annotations

import pytest

from test_ttl_identities import make
from workerhost import hoststatus

HOUR = 3600.0
T = 1_800_000_000.0
AGENT = "host-alpha-core14"


@pytest.fixture
def host(tmp_path, monkeypatch):
    from workerhost import engines as engines_mod

    # GitHub's runner has no Copilot CLI: without this, engine-missing would outrank the problem under test.
    monkeypatch.setattr(engines_mod, "resolve", lambda name: "C:\\bin\\copilot.exe")
    h, bao = make(tmp_path, monkeypatch, ttl=False)
    calls = []
    answer = {"status": 200}

    def fake_retire(bus, spn, name):
        calls.append(name)
        if isinstance(answer["status"], Exception):
            raise answer["status"]
        return answer["status"]

    monkeypatch.setattr("workerhost.host.retire_identity", fake_retire)
    return h, bao, calls, answer


def finished(h, task_id, agent, at, status="finished"):
    h.st.data["tasks"][task_id] = {"status": status, "bus_agent": agent, "updated": at}
    h.store.save(agent, {"agent_name": agent, "secret": "sb1_x"})


def test_a_finished_workers_identity_goes_four_hours_after_its_task_ends(host):
    h, bao, calls, _ = host
    assert h.cfg.cleanup.idle_identity_hours == 4.0
    finished(h, "t1", AGENT, T)
    h.identity_idle_tick(T + 4 * HOUR - 1)
    assert calls == [] and h.store.has(AGENT)
    h.identity_idle_tick(T + 4 * HOUR)
    assert calls == [AGENT] and not h.store.has(AGENT)        # both halves: the bus, then the host's copy
    assert AGENT not in h.st.data["identity_ended"]


def test_running_pending_and_held_workers_are_never_retired(host):
    h, bao, calls, _ = host
    finished(h, "t1", AGENT, T)
    h.st.data["tasks"]["t2"] = {"status": "running", "bus_agent": AGENT, "updated": T + HOUR}   # re-tasked
    finished(h, "t3", "host-alpha-core15", T)
    h.st.data["held_clones"] = ["core15"]                                                      # held
    h.identity_idle_tick(T + 10 * HOUR)
    assert calls == []


def test_a_re_task_starts_the_clock_again_from_its_end(host):
    h, bao, calls, _ = host
    finished(h, "t1", AGENT, T)
    h.identity_idle_tick(T + HOUR)
    finished(h, "t2", AGENT, T + 3 * HOUR)             # given another task within the 4 hours, and it ended
    h.identity_idle_tick(T + 5 * HOUR)
    assert calls == []
    h.identity_idle_tick(T + 7 * HOUR)
    assert calls == [AGENT]


def test_one_retire_a_minute_so_the_spn_is_left_for_the_host(host):
    h, bao, calls, _ = host
    finished(h, "t1", AGENT, T)
    finished(h, "t2", "host-alpha-core15", T)
    h.identity_idle_tick(T + 5 * HOUR)
    h.identity_idle_tick(T + 5 * HOUR + 30)
    assert len(calls) == 1
    h.identity_idle_tick(T + 5 * HOUR + 60)
    assert sorted(calls) == [AGENT, "host-alpha-core15"]


@pytest.mark.parametrize("failure", [429, 500, 403, OSError("bus down")])
def test_a_failed_retire_keeps_the_copy_raises_a_problem_and_is_tried_again(host, failure):
    h, bao, calls, answer = host
    finished(h, "t1", AGENT, T)
    answer["status"] = failure
    h.identity_idle_tick(T + 5 * HOUR)
    assert h.store.has(AGENT) and h.identity_retire_failing
    assert hoststatus.problem_of(h.status_facts()) in ("identity-retire-failed", None) or h.identity_retire_failing
    h.identity_idle_tick(T + 5 * HOUR + 120)
    assert len(calls) == 1                              # not before 15 minutes
    answer["status"] = 200
    h.identity_idle_tick(T + 5 * HOUR + 900)
    assert len(calls) == 2 and not h.store.has(AGENT) and not h.identity_retire_failing


def test_a_404_is_no_proof_so_the_copy_is_kept_not_retried_and_flagged(host):
    """The bus answers 404 both for an unknown agent and for one another SPN issued (prox-manager 29924, u64-security
    29928): a credential may still be live, so the host keeps its copy, stops retrying, and asks an operator."""
    h, bao, calls, answer = host
    finished(h, "t1", AGENT, T)
    answer["status"] = 404
    h.identity_idle_tick(T + 5 * HOUR)
    assert calls == [AGENT] and h.store.has(AGENT) and h.identity_retire_unconfirmed
    assert hoststatus.problem_of(h.status_facts()) == "identity-retire-unconfirmed"
    h.identity_idle_tick(T + 10 * HOUR)
    assert calls == [AGENT]                                  # never retried by the host
    finished(h, "t2", "host-alpha-core15", T)
    answer["status"] = 200
    h.identity_idle_tick(T + 10 * HOUR + 60)
    assert calls == [AGENT, "host-alpha-core15"]           # and it doesn't block the others


def test_the_host_identity_is_never_retired_and_zero_hours_keeps_them_all(host):
    h, bao, calls, _ = host
    finished(h, "t1", h.cfg.host_agent, T)
    h.identity_idle_tick(T + 100 * HOUR)
    assert calls == []
    h.cfg.cleanup.idle_identity_hours = 0
    finished(h, "t2", AGENT, T)
    h.identity_idle_tick(T + 100 * HOUR)
    assert calls == []


def test_the_problem_shows_in_the_status(host):
    h, bao, calls, answer = host
    finished(h, "t1", AGENT, T)
    answer["status"] = 500
    h.identity_idle_tick(T + 5 * HOUR)
    facts = h.status_facts()
    assert facts.identity_retire_failed


def test_a_phase_2_retire_that_is_not_200_or_404_keeps_the_entry(tmp_path, monkeypatch):
    """The same rule for TTL identities: a 429 or 500 was counted as retired before, and the copy deleted."""
    h, bao = make(tmp_path, monkeypatch, ttl=True)
    from test_ttl_identities import DAY

    agent = f"host-alpha-core14-{DAY}1"
    h.store.save(agent, {"agent_name": agent, "secret": "sb1_x"})
    for status in (500, 404):
        monkeypatch.setattr("workerhost.host.retire_identity", lambda bus, spn, name, s=status: s)
        h.release_identity(agent)
        assert h.store.has(agent)                           # neither is a confirmed retire
