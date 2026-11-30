"""How much work a host takes, from its memory (workerhost/capacity.py; Chris 30 Nov 2026, bus-dev #humans-work 30365
and 30381, prox-manager 30376)."""
from dataclasses import replace

import pytest

from workerhost import capacity, hoststatus, resources
from workerhost.config import Resources

GB = resources.GB
KEYS = set(capacity.KEYS)


@pytest.mark.parametrize("gb,name,workers,reserve,floor,guard", [
    (8, "under-12gb", 1, 3, 2, 1.5),
    (16, "12-24gb", 2, 4, 3, 2),
    (32, "24-60gb", 2, 8, 6, 6),
    (64, "60-96gb", 6, 8, 6, 6),
    (128, "96gb-up", 12, 8, 6, 6),
])
def test_the_table_at_8_16_32_64_and_128_gb(gb, name, workers, reserve, floor, guard):
    row = capacity.profile(gb)
    assert (row.name, row.max_workers, row.worker_commit_gb, row.min_free_ram_gb, row.guard_free_gb) == (
        name, workers, reserve, floor, guard)


@pytest.mark.parametrize("gb", [8, 16, 32, 64, 128])
def test_every_row_admits_a_first_worker_on_its_own_machine_and_its_guard_never_sits_above_its_floor(gb):
    row = capacity.profile(gb)
    r = replace(Resources(), **{k: getattr(row, k) for k in capacity.KEYS})
    assert capacity.cannot_admit(r, gb, commit_limit_gb=gb + 2) is None
    assert row.guard_free_gb <= row.min_free_ram_gb
    if gb < 24:  # the new small rows: strictly below, so admitting a worker never trips the guard at once
        assert row.guard_free_gb < row.min_free_ram_gb


def test_a_key_the_config_does_not_set_takes_the_table():
    c = capacity.choose(Resources(), frozenset(), 16, 18.4)
    assert (c.resources.worker_commit_gb, c.resources.min_free_ram_gb, c.resources.guard_free_gb) == (4, 3, 2)
    assert c.chosen == {k: "table" for k in KEYS} and c.cannot_admit is None


def test_a_value_the_config_sets_is_kept_whatever_it_is():
    """The Surface: worker_commit_gb = 4 by hand, the rest at 6, on 16 GB. It admits, so nothing changes."""
    have = replace(Resources(), max_workers=2, worker_commit_gb=4, min_free_ram_gb=6, guard_free_gb=6)
    c = capacity.choose(have, frozenset(KEYS), 16, 18.0)
    assert c.resources == have and c.cannot_admit is None and c.chosen == {k: "config" for k in KEYS}


def test_values_the_installer_wrote_are_reported_as_the_table():
    have = replace(Resources(), profile="12-24gb", max_workers=2, worker_commit_gb=4, min_free_ram_gb=3,
                   guard_free_gb=2)
    c = capacity.choose(have, frozenset(KEYS | {"profile"}), 16, 18.4)
    assert c.chosen == {k: "table" for k in KEYS} and c.resources == have


def test_a_set_that_can_never_admit_is_reported_and_never_changed():
    """The test VM: the old installer's 8 and 6 on 16 GB. 8 + 6 = 14 > 16 - 3 = 13: it could never admit a first
    worker even when idle. Nothing is changed (bus-dev 30385, prox-manager 30384): the choice says why, and what
    would fit, for the host to report; the owner opts in."""
    have = replace(Resources(), max_workers=2, worker_commit_gb=8, min_free_ram_gb=6, guard_free_gb=6)
    c = capacity.choose(have, frozenset(KEYS), 16, 18.4)
    assert c.resources == have and c.chosen == {k: "config" for k in KEYS}
    assert c.cannot_admit == "ram"
    assert c.fits == {"max_workers": 2, "worker_commit_gb": 4, "min_free_ram_gb": 3, "guard_free_gb": 2}


def test_the_problem_says_what_would_fit():
    text = hoststatus.cannot_admit_text({"installed_gb": 16, "idle_gb": 3, "reserve_gb": 8, "floor_gb": 6, "fits_reserve_gb": 4,
                                         "fits_floor_gb": 3})
    assert text == ("By estimate, this machine cannot run a worker at its settings: 16 GB installed, about 3 GB "
                    "used by Windows at idle, 8 GB reserved per worker, 6 GB to stay free. Settings that fit: 4 GB "
                    "per worker, 3 GB free.")
    assert len(text) <= 256

@pytest.mark.parametrize("gb,commit_limit,reserve,floor,why", [
    (16, 18.4, 8, 6, "ram"),       # the VM at the old defaults
    (8, 9.9, 8, 6, "ram"),
    (20, 22.0, 8, 6, None),        # 14 <= 17: an owner's 8 and 6 on 20 GB are kept
    (16, 18.0, 4, 6, None),        # the Surface
    (32, 8.0, 4, 3, "commit"),     # plenty of RAM, but a commit limit too small for one reservation under 80%
])
def test_cannot_admit_is_stated_from_installed_memory_and_the_commit_limit(gb, commit_limit, reserve, floor, why):
    r = replace(Resources(), worker_commit_gb=reserve, min_free_ram_gb=floor)
    assert capacity.cannot_admit(r, gb, commit_limit) == why


def test_the_second_worker_is_refused_by_measured_headroom_not_by_the_count():
    """bus-dev 30371 and prox-manager 30376: on the 16 GB VM's real figures (13.3 GB free, 2.4 of 18.4 GB committed
    idle), the first worker is admitted; with that worker using 7 GB, the second is refused by the RAM rule while a
    slot is still free, and the refusal says so with the figures."""
    r = replace(Resources(), **{k: getattr(capacity.profile(16), k) for k in capacity.KEYS})
    idle = resources.Sample(commit_limit=int(18.4 * GB), committed=int(2.4 * GB), free_phys=int(13.3 * GB),
                            total_phys=16 * GB, free_disk=63 * GB)
    assert resources.check(idle, r, active=0) is None
    busy = replace(idle, committed=int(9.4 * GB), free_phys=int(6.3 * GB))       # the first worker took 7 GB
    verdict = resources.check(busy, r, active=1)
    assert r.max_workers == 2 and verdict == ("ram", {"ram_free_gb": 2.3, "limit": 3.0})
    text = hoststatus.memory_text({"rule": "ram", "free_gb": 6.3, "reserve_gb": 4.0, "floor_gb": 3.0})
    assert text == ("Not enough free memory for another worker: 6.3 GB free, 4 GB reserved per worker, "
                    "and 3 GB must stay free (2.3 GB would be left).")


def test_the_commit_refusal_reads_with_its_figures():
    text = hoststatus.memory_text({"rule": "commit", "commit_pct": 98.1, "limit_pct": 80, "committed_gb": 1.8,
                                   "commit_limit_gb": 9.87, "reserve_gb": 8})
    assert text == ("Another worker would take committed memory to 98% (80% allowed): 1.8 of 9.9 GB committed, "
                    "8 GB reserved per worker.")
    assert len(text) <= 256


def test_a_memory_refusal_without_its_figures_keeps_the_fixed_sentence():
    assert hoststatus.memory_text({"rule": "ram", "free_gb": 6.3}) is None


def test_an_old_snapshot_without_limits_is_unchanged_and_an_older_bus_never_sees_them():
    """prox-manager 30397: a host with no limits to report sends exactly what it sent before; limits are in
    NEWER_FIELDS (stripped for a bus before 0.2.78) and operator-only."""
    assert "limits" in hoststatus.NEWER_FIELDS and ("limits",) in hoststatus.ADMIN_ONLY
    snap = {"v": 2, "state": "online", "limits": {"max_workers": 2}}
    assert hoststatus.has_newer(snap) and "limits" not in hoststatus.without_newer(snap)
    assert hoststatus.limits_field(None) is None
