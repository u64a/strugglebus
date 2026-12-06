"""Removing a host (B-30, docs/host-offboarding.md): the host's own half.

What the host knows about its unsaved work, written before anything is removed (state/offboard-unsaved.json, the
"host-reported" half; u64-security 35610). The administrator's removal never runs git in a worker's repository: it reads
this file, and the repositories' ref files, and nothing else. So this is where git runs: as the host's own account,
through safegit (the clone's config allowlisted first, a hardened environment), as every other git call here does.

Only what the bus's unsaved-work summary allows is written (u64-security 35408): the remote's address (https only,
never one carrying a user name or password), the branch, the HEAD commit, the unpushed commits (at most 32 ids, and
their count) and the COUNT of uncommitted files. Never a file name, a diff or any content. A clone that can't be
checked is listed as unchecked, so the removal counts it as possibly unsaved.
"""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from . import cleanup
from .state import atomic_write_json

REPORT_NAME = "offboard-unsaved.json"
MAX_FOLDERS = 256          # more than this and the report says truncated: the removal then treats it as missing
MAX_IDS = 32
FOLDER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# The bus's own form for a remote (bus/src/strugglebus/offboarding.py _REMOTES, https only here): lower-case host
# labels, an optional port, path segments with none empty and no trailing "/". Anything else isn't written: the App's
# import takes only this form, and the address is optional (sbworkerhost-project 35889).
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
REMOTE_RE = re.compile(rf"https://{_LABEL}(?:\.{_LABEL})*(?::[0-9]{{1,5}})?/[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)*")
REMOTE_MAX = 255
BRANCH_RE = re.compile(r"[A-Za-z0-9._/-]{1,200}")
ID_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _line(r: subprocess.CompletedProcess) -> str | None:
    if r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", "replace").strip()


def folder_summary(clone: Path, git_exe: str = "git") -> dict:
    """One clone's summary. Any git failure or refused config makes it {"folder", "unchecked": true}."""
    name = clone.name
    try:
        changes = cleanup.uncommitted(clone, git_exe)
        ahead = cleanup.unpushed(clone, git_exe)
        head = _line(cleanup._git(git_exe, clone, "rev-parse", "--verify", "-q", "HEAD"))
        branch = _line(cleanup._git(git_exe, clone, "symbolic-ref", "--short", "-q", "HEAD"))
        remote = _line(cleanup._git(git_exe, clone, "remote", "get-url", "origin"))
    except (OSError, subprocess.SubprocessError):
        return {"folder": name, "unchecked": True}
    if changes is None or ahead is None:
        return {"folder": name, "unchecked": True}
    ids = [i for i in ahead.split() if ID_RE.fullmatch(i)]
    return {
        "folder": name,
        "remote": remote if remote and len(remote) <= REMOTE_MAX and REMOTE_RE.fullmatch(remote) else "",
        "branch": branch if branch and BRANCH_RE.fullmatch(branch) else "",
        "head": head if head and ID_RE.fullmatch(head) else "",
        "unpushed": ids[:MAX_IDS],
        "unpushed_count": len(ids),
        "uncommitted": len(changes),
    }


def build_report(workers_root: Path, git_exe: str = "git", now: float | None = None) -> dict:
    """Every clone under the workers root, by name. Folders without .git aren't listed: the removal's own read finds
    them, and with no git there they count as possibly unsaved there."""
    clones, _strays = cleanup.worker_dirs(workers_root)
    named = sorted((c for c in clones if FOLDER_RE.fullmatch(c.name)), key=lambda c: c.name)
    odd = len(clones) - len(named)
    folders = [folder_summary(c, git_exe) for c in named[:MAX_FOLDERS]]
    return {
        "v": 1,
        "written_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now)),
        # a name the removal can't take, or more clones than it reads: it then treats the report as missing, so every
        # folder counts as possibly unsaved
        "truncated": odd > 0 or len(named) > MAX_FOLDERS,
        "folders": folders,
    }


def write_report(workers_root: Path, state_dir: Path, git_exe: str = "git") -> dict:
    """Build the report and write it atomically to state/offboard-unsaved.json; returns it."""
    report = build_report(workers_root, git_exe)
    atomic_write_json(state_dir / REPORT_NAME, report)
    return report


def unsaved_counts(report: dict) -> tuple[int, int]:
    """(folders with unsaved work, folders that couldn't be checked) in a report, for the host-offboarded event."""
    folders = report.get("folders") or []
    unchecked = sum(1 for f in folders if f.get("unchecked"))
    unsaved = sum(1 for f in folders if not f.get("unchecked") and (f.get("unpushed_count") or f.get("uncommitted")))
    return unsaved, unchecked


# --- signing out, as the host's own account -------------------------------------------------------------------------
# Four sign-ins: gh's, the Copilot CLI's, Claude's token and the stored GitHub token. The two tokens live in the host's
# store and go with its own KV; gh signs out by its own command; the Copilot CLI has no sign-out command, so its two
# generic credentials in this account's Windows Credential Manager vault are deleted, by their exact target forms.
SIGN_OUTS = ("gh", "copilot", "claude", "github-token")
COPILOT_TARGET_RE = re.compile(r"copilot-cli/https://github\.com:[A-Za-z0-9-]{1,39}"
                               r"|https://github\.com:[A-Za-z0-9_-]{1,64}(?::github)?\.copilot-cli")
CRED_TYPE_GENERIC = 1


def _advapi():
    import ctypes
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.c_void_p),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredEnumerateW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                      ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(CREDENTIAL)))]
    advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    advapi.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    return ctypes, wintypes, advapi, CREDENTIAL


def credential_targets(pattern: str | None = None) -> list[str]:
    """The target names of this account's generic credentials (never their secrets)."""
    ctypes, wintypes, advapi, CREDENTIAL = _advapi()
    count = wintypes.DWORD()
    creds = ctypes.POINTER(ctypes.POINTER(CREDENTIAL))()
    if not advapi.CredEnumerateW(pattern, 0, ctypes.byref(count), ctypes.byref(creds)):
        if ctypes.get_last_error() == 1168:   # ERROR_NOT_FOUND: none
            return []
        raise OSError(ctypes.get_last_error(), "CredEnumerateW")
    try:
        return [creds[i].contents.TargetName for i in range(count.value)
                if creds[i].contents.Type == CRED_TYPE_GENERIC and creds[i].contents.TargetName]
    finally:
        advapi.CredFree(creds)


def delete_credential(target: str) -> None:
    ctypes, _w, advapi, _c = _advapi()
    if not advapi.CredDeleteW(target, CRED_TYPE_GENERIC, 0) and ctypes.get_last_error() != 1168:
        raise OSError(ctypes.get_last_error(), "CredDeleteW")


def sign_out_copilot(list_targets=credential_targets, delete=delete_credential) -> bool:
    """The Copilot CLI's sign-in removed from this account's vault, read back: True when none of its targets is left.
    Only its exact target forms are touched (gh's own, git's, anything else stays)."""
    for target in [t for t in list_targets() if COPILOT_TARGET_RE.fullmatch(t)]:
        delete(target)
    return not any(COPILOT_TARGET_RE.fullmatch(t) for t in list_targets())


def sign_out_gh(gh_exe: str, env: dict, run=subprocess.run, attempts: int = 3) -> bool:
    """gh signed out of github.com (each account it holds there, one logout at a time), read back by `gh auth status`
    failing."""
    def signed_in() -> bool:
        r = run([gh_exe, "auth", "status", "--hostname", "github.com"], capture_output=True, timeout=60,
                stdin=subprocess.DEVNULL, env=env)
        return r.returncode == 0

    for _ in range(attempts):
        if not signed_in():
            return True
        run([gh_exe, "auth", "logout", "--hostname", "github.com"], capture_output=True, timeout=60,
            stdin=subprocess.DEVNULL, env=env)
    return not signed_in()


def sign_out_claude_file(profile: Path) -> bool:
    """Claude Code's own sign-in file in the profile, if one was ever made there (the host gives workers a token
    instead): deleted. True when it's gone."""
    creds = profile / ".claude" / ".credentials.json"
    try:
        creds.unlink(missing_ok=True)
    except OSError:
        return False
    return not creds.exists()


def sign_out_result(results: dict[str, bool]) -> tuple[int, str | None]:
    """(how many of the four are signed out, the first that isn't), in SIGN_OUTS' order."""
    failed = [name for name in SIGN_OUTS if not results.get(name)]
    return len(SIGN_OUTS) - len(failed), (failed[0] if failed else None)
