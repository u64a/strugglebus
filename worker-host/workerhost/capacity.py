"""How much work a host takes, from its memory (Chris, 30 Nov 2026: "we need to make sure small hosts can function").

Until 30 Nov every installed host reserved 8 GB per worker and kept 6 GB free, so it needed about 14 GB free to admit
its first task: a 16 GB machine never could (the test VM refused every task; the Surface worked only because its
config.toml had been edited by hand to 4). Now the reservation, the free-memory floors and the worker count come from
the machine's memory as one coherent set (TABLE). The installer writes them. The host keeps every value config.toml
sets and takes the table only for a key it doesn't set; when the configured set could never admit a first worker on
the machine, it says so, with the settings that would fit, and changes nothing (bus-dev #humans-work 30385).

Two facts shape the numbers: worker_commit_gb only decides admission (the worker's Job Object has no memory cap, so a
worker may use more), and the guard never stops a worker (it posts `pressure` and takes no new task). So each guard
floor sits below its admission floor, or a host would trip its guard the moment it admitted a task. The commit
ceilings (80% to admit, 85% for the guard) are the same everywhere and never come from this table.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .config import Resources

KEYS = ("max_workers", "worker_commit_gb", "min_free_ram_gb", "guard_free_gb")


@dataclass(frozen=True)
class Profile:
    name: str
    below_gb: float | None      # the profile applies to machines with less memory than this (None: no upper bound)
    max_workers: int
    worker_commit_gb: float
    min_free_ram_gb: float
    guard_free_gb: float


# Smallest first. The first row whose below_gb is above the machine's memory applies.
TABLE = (
    Profile("under-12gb", 12, 1, 3.0, 2.0, 1.5),
    Profile("12-24gb", 24, 2, 4.0, 3.0, 2.0),
    Profile("24-60gb", 60, 2, 8.0, 6.0, 6.0),
    Profile("60-96gb", 96, 6, 8.0, 6.0, 6.0),
    Profile("96gb-up", None, 12, 8.0, 6.0, 6.0),
)
def profile(memory_gb: float, table: tuple[Profile, ...] = TABLE) -> Profile:
    """Pure: the row for a machine with this much memory (installed, or visible to Windows, in GB)."""
    for row in table:
        if row.below_gb is None or memory_gb < row.below_gb:
            return row
    return table[-1]


IDLE_ALLOWANCE_GB = 3.0   # Windows and the host at idle: measured 2.7 GB on the 16 GB VM, 4.2 GB on the Surface


@dataclass(frozen=True)
class Choice:
    resources: Resources
    profile: str
    chosen: dict              # key -> "table" or "config": where each value came from (bus-dev 30371, 30385)
    cannot_admit: str | None  # "ram" or "commit" when these limits could never admit a first worker here; else None
    fits: dict                # the table's values for this machine: the settings that would fit, for the message


def cannot_admit(r: Resources, memory_gb: float, commit_limit_gb: float) -> str | None:
    """Pure: why these limits could never admit even a first worker on this machine at idle, or None. The facts are
    the installed memory and the commit limit, both read at start, and the stated idle allowance:
    - "ram":    worker_commit_gb + min_free_ram_gb > memory_gb - IDLE_ALLOWANCE_GB
    - "commit": (IDLE_ALLOWANCE_GB + worker_commit_gb) / commit_limit_gb * 100 > max_commit_pct
    It is reported only: nothing is changed on it, because the allowance is an estimate (prox-manager 30384)."""
    if r.worker_commit_gb + r.min_free_ram_gb > memory_gb - IDLE_ALLOWANCE_GB:
        return "ram"
    if commit_limit_gb > 0 and (IDLE_ALLOWANCE_GB + r.worker_commit_gb) / commit_limit_gb * 100 > r.max_commit_pct:
        return "commit"
    return None


def choose(current: Resources, given: set[str] | frozenset[str], memory_gb: float,
           commit_limit_gb: float = 0.0) -> Choice:
    """Pure: the limits to use, and where each came from (provenance, never inferred intent: prox-manager 30376).
    - A key config.toml doesn't set takes this machine's table value: "table".
    - A key it sets is kept, whatever it is: "config" ("table" when the installer wrote it: its [resources] profile
      names this machine's row and the value is that row's).
    - No configured value is ever replaced (bus-dev 30385). When the set could never admit a first worker here even
      at idle, Choice.cannot_admit says why and Choice.fits gives the settings that would, for the host to report;
      the owner opts in (a config.toml edit, approved, until limits can be set from the App)."""
    row = profile(memory_gb)
    changes, chosen = {}, {}
    for key in KEYS:
        if key not in given:
            chosen[key] = "table"
            changes[key] = getattr(row, key)
        else:
            installed = getattr(current, "profile", "") == row.name and getattr(current, key) == getattr(row, key)
            chosen[key] = "table" if installed else "config"
    r = replace(current, **changes) if changes else current
    fits = {k: getattr(row, k) for k in KEYS}
    return Choice(r, row.name, chosen, cannot_admit(r, memory_gb, commit_limit_gb), fits)