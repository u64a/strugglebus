"""Why a Copilot worker failed at once, read from its own logs (B-89; bus-dev #humans-work 30431, prox-manager 30435).

On 30 Nov 2026 the Surface's Copilot had no sign-in it could read. With no sign-in there is no model catalog, so every
model reads as "not available": each task was claimed, started, and failed with exit code 1 in five seconds, and
nothing said why. Now the host names it:

- "engine-sign-in": Copilot says it is not authenticated. The engine is unusable here until a sign-in succeeds, so the
  host claims no further Copilot task and its status says sign-in-needed.
- "engine-model": Copilot refused this one model, and nothing says it is not authenticated. Only this task failed; the
  engine stays usable (prox-manager 30435: one unsupported model must not mark the whole engine signed out).

Only Copilot's own words decide it, never a guess from the exit code or the run time. It is a HINT, not proof (prox-manager
#humans-work 30451): the worker's log is written by the worker's own process, so a worker could print these words. The
worst that does is stop this host taking Copilot tasks for GHCP_RETRY_SECONDS; it never grants anything, and a refused
model never blocks the engine at all.
"""
from __future__ import annotations

import re

# Copilot's own words for "not signed in" (1.0.117): what it tells the user when it has no sign-in to use.
# NOT these two, which Copilot logs in HEALTHY sessions too (seen on the DevBox and the test VM, 1-2 Dec 2026):
#   "no authenticated GitHub host available"            an INFO line about fetching managed-settings policy;
#   "Session was not created with authentication info"  a warning while loading the model catalog.
# Counting them made a refused model ("gpt-5.5" on the test VM, 2 Dec) read as signed out, and the host stopped taking
# Copilot tasks for GHCP_RETRY_SECONDS though Copilot worked (B-89, prox-manager 30435: one model must never do that).
AUTH_MARKERS = (
    "Saved sign-in could not be read from credential storage",
    "To authenticate, you can use any of the following methods",
)
MODEL_RE = re.compile(r'Model "([A-Za-z0-9._:-]{1,64})" is not available')


def classify(worker_log: str, copilot_log: str = "") -> tuple[str, str | None] | None:
    """Pure: ("engine-sign-in" or "engine-model", the refused model or None), or None when the logs say neither.
    `worker_log` is the end of the worker's own log; `copilot_log` the end of Copilot's process log for that run."""
    m = MODEL_RE.search(worker_log)
    model = m.group(1) if m else None
    text = worker_log + "\n" + copilot_log
    if any(marker in text for marker in AUTH_MARKERS):
        return "engine-sign-in", model
    if model:
        return "engine-model", model
    return None
