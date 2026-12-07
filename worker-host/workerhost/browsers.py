"""A web browser started inside a worker's job (u64-security 37527/37538, sbworkerhost-project 37530/37533).

A Chromium-based browser starting on a fresh profile probes whether the Windows account has a blank password, with a
failed logon. Playwright's Edge, launched once per screenshot, locked the DevBox's host account out four times on
7 Dec 2026. The preamble forbids browsers on the host; this is the host's own signal that a worker started one
anyway, from the processes in that worker's job object, which a child can't break away from.

It warns only: the event `browser-started` names the worker and a fixed code, never a URL, command line or profile
path. Stopping the browser is a later choice (u64-security 37538, point 4).

Two known limits (u64-security 37582), both covered by the SIEM's failed-logon rules on the host account (100960,
100961), which see every launch whatever this watch misses:
1. A browser that starts and exits between two ticks (a quick headless screenshot can take a second or two) is
   never in the job when the host looks, so it isn't seen.
2. `done` is keyed by process ID, so a later browser that reuses an ID already looked at in the same task is missed.

Pure logic: the host passes in how to read a process's image path and loaded modules (winapi), so it's testable
anywhere.
"""
from __future__ import annotations

import ntpath
from collections.abc import Callable, Iterable

# Image file names (lower case) of the browsers a worker might start, and the code each is reported as.
IMAGES = {
    "msedge.exe": "msedge",
    "chrome.exe": "chrome",
    "chromium.exe": "chromium",
    "chrome-headless-shell.exe": "chrome-headless-shell",
    "headless_shell.exe": "chrome-headless-shell",
    "firefox.exe": "firefox",
}
# A Chromium-based browser loads its own *_elf.dll early, whatever its .exe is called: a renamed copy is still caught.
ELF_MODULES = frozenset({"chrome_elf.dll", "msedge_elf.dll"})
OTHER_CHROMIUM = "other-chromium"
CODES = frozenset(IMAGES.values()) | {OTHER_CHROMIUM}

MAX_TRIES = 3          # ticks a process is looked at (unreadable, or no browser module yet) before it's let go
MAX_NEW_PER_CHECK = 64  # new processes looked at in one check; the rest wait for the next tick


class BrowserWatch:
    """One worker's watch: each process is looked at once, and each code is reported once per task."""

    def __init__(self) -> None:
        self.done: set[int] = set()
        self.tries: dict[int, int] = {}
        self.reported: set[str] = set()

    def check(self, pids: Iterable[int], image_of: Callable[[int], str],
              modules_of: Callable[[int], set[str] | None]) -> list[str]:
        """The codes newly seen in this worker's processes (usually none). `image_of(pid)` gives a process's image
        path, "" if it can't be read; `modules_of(pid)` its loaded modules' file names in lower case, None if they
        can't be read yet."""
        found: list[str] = []
        looked = 0
        waiting = [pid for pid in pids if pid not in self.done]
        # Processes never looked at first, then those waiting for another look, so retries can't starve new ones.
        ordered = [pid for pid in waiting if pid not in self.tries] + [pid for pid in waiting if pid in self.tries]
        for pid in ordered:
            if looked >= MAX_NEW_PER_CHECK:
                break
            looked += 1
            image = image_of(pid)
            if not image:
                self._retry(pid)
                continue
            code = IMAGES.get(ntpath.basename(image).lower())
            if code is None:
                # Not a browser by name: by its modules, read on up to MAX_TRIES ticks, since a process caught while
                # it is still starting shows only ntdll and its own image (found by the real Windows test).
                modules = modules_of(pid)
                if not modules or not modules & ELF_MODULES:
                    self._retry(pid)
                    continue
                code = OTHER_CHROMIUM
            self.done.add(pid)
            self.tries.pop(pid, None)
            if code is not None and code not in self.reported:
                self.reported.add(code)
                found.append(code)
        return found

    def _retry(self, pid: int) -> None:
        n = self.tries.get(pid, 0) + 1
        if n >= MAX_TRIES:
            self.done.add(pid)
            self.tries.pop(pid, None)
        else:
            self.tries[pid] = n
