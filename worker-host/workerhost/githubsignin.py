"""GitHub signed in by a fine-grained token the App seals to this host (B-01 piece 2; #humans 29913, 29917, 29919).

Proven on the test VM (#humans 29887): one fine-grained token, scoped to the fleet's repositories, covers `gh`, git
and Copilot CLI, from the environment alone, with no device code and nothing stored in the profile.

- **Sealed** exactly as the Claude token (workerhost/sealed.py), to the same host key, with its own HKDF info
  (sealed.GITHUB_INFO). The host picks the info from the VERB it executes, never from a field in the document
  (u64-security 29919).
- **Kept** in the account's own DPAPI store as `github-token`, with the date it arrived and, once GitHub says, the
  date it expires. Never the profile, never a log: the status gets the dates only.
- **Used** by environment (github_env): `GH_TOKEN` and `COPILOT_GITHUB_TOKEN`, and git through `gh auth
  git-credential` (which reads GH_TOKEN), set by git's own environment configuration, after resetting any stored
  credential helper. Never on a command line.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.request

from . import claudesignin, sealed

TOKEN_NAME = "github-token"
EXPIRING_DAYS = 14
TOKEN_RE = re.compile(r"[A-Za-z0-9_]{20,255}")   # github_pat_…, ghp_…: word characters only
EXPIRY_HEADER = "github-authentication-token-expiration"


def receive(store, epk: str, ct: str, agent: str, nonce: str, today: dt.date) -> None:
    """Open a GitHub token sealed to this host for this command, and keep it. Raises sealed.SealError."""
    if not store.has(claudesignin.KEY_NAME):
        raise sealed.SealError("no key")
    private, public = claudesignin.ensure_key(store)
    token = sealed.open_sealed(epk, ct, private, public, agent, nonce, info=sealed.GITHUB_INFO).strip()
    if not TOKEN_RE.fullmatch(token):
        raise sealed.SealError("not a token")
    store.save(TOKEN_NAME, {"token": token, "since": today.isoformat()})


def _record(store) -> dict:
    return store.load(TOKEN_NAME) if store.has(TOKEN_NAME) else {}


def token(store) -> str | None:
    """The stored token, for the environment only. Never logged."""
    value = _record(store).get("token")
    return value if isinstance(value, str) and TOKEN_RE.fullmatch(value) else None


def since(store) -> str | None:
    value = _record(store).get("since")
    return value if isinstance(value, str) else None


def expires(store) -> str | None:
    value = _record(store).get("expires")
    return value if isinstance(value, str) else None


def set_expires(store, date: str | None) -> None:
    rec = _record(store)
    if rec and rec.get("expires") != date:
        rec["expires"] = date
        store.save(TOKEN_NAME, rec)


def parse_expiry(header: str | None) -> str | None:
    """GitHub's `github-authentication-token-expiration` ("2026-12-30 10:00:00 UTC", or with an offset), as the
    date (YYYY-MM-DD); None when there is none (a token with no expiry) or it doesn't parse."""
    m = re.match(r"^\s*(\d{4}-\d{2}-\d{2})[ T]", header or "")
    if not m:
        return None
    try:
        dt.date.fromisoformat(m.group(1))
    except ValueError:
        return None
    return m.group(1)


def fetch_expiry(tok: str, opener=urllib.request.urlopen) -> str | None:
    """One signed-in call (GET /user) to read the token's expiry from GitHub's response header. Raises OSError."""
    req = urllib.request.Request("https://api.github.com/user", headers={
        "Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "User-Agent": "strugglebus-worker-host"})
    with opener(req, timeout=30) as resp:
        return parse_expiry(resp.headers.get(EXPIRY_HEADER))


def state(expires_on: str | None, today: dt.date) -> str | None:
    """'expired', 'expiring' (within EXPIRING_DAYS), or None."""
    if not expires_on:
        return None
    left = (dt.date.fromisoformat(expires_on) - today).days
    return "expired" if left < 0 else "expiring" if left <= EXPIRING_DAYS else None


def github_env(tok: str, gh_exe: str) -> dict[str, str]:
    """What gh, git and Copilot need to use the token, and nothing stored: git's environment configuration resets any
    credential helper (a profile's, or Git for Windows' manager) and uses `gh auth git-credential`, which reads
    GH_TOKEN. Never on a command line."""
    gh = gh_exe.replace("\\", "/")
    return {
        "GH_TOKEN": tok, "COPILOT_GITHUB_TOKEN": tok, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": "",
        "GIT_CONFIG_KEY_1": "credential.https://github.com.helper", "GIT_CONFIG_VALUE_1": f'!"{gh}" auth git-credential',
    }
