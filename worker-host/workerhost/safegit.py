"""Every git the host runs in (or for) a worker's clone, hardened (B-98, u64-security 31186).

A worker controls its clone's .git/config and .gitattributes, and, because workers run as the host's own account
(docs/design.md, "Honest limit"), the account's global ~/.gitconfig too. Plain git honours them: core.fsmonitor in
the repository config runs a command on `git status`; a clean filter named in .gitattributes and defined in config
runs on status; hooks run on switch and fetch. A worker gains no credential that way (it already has them all), but
the command would run as the HOST: outside the worker's kill-on-close Job Object, at a moment no task chose.

So, before any git in a clone, its .git/config is read against an allowlist (no include, no command-bearing key), and
every call gets an environment with no system or global config, no inherited GIT_*, hooks pointed nowhere, fsmonitor
and the untracked cache off, only https, and an explicit credential helper. The environment form (GIT_CONFIG_COUNT)
also reaches the git that gh starts.
"""
from __future__ import annotations

import os
import re
import secrets
import subprocess
import tempfile
from pathlib import Path

UNSAFE = "unsafe-config"


class UnsafeClone(OSError):
    """A clone whose git configuration the host won't run git under. An OSError, so a caller that only knows to catch
    OSError fails closed (the clone is held as git-failed) rather than running git."""

    def __init__(self, key: str):
        super().__init__(f"{UNSAFE}: {key}")
        self.key = key  # the offending section.name, never its value (a value may be a command line)


# (section, subsection required?, name): what `git clone`, `gh repo clone`, `git switch -c --track`, `gh pr create` and
# ordinary worker git write, and nothing that names a program, a path to run, a hook, a filter or a driver.
_PLAIN = {
    "core": {"repositoryformatversion", "filemode", "bare", "logallrefupdates", "symlinks", "ignorecase", "autocrlf",
             "precomposeunicode", "longpaths"},
    "user": {"name", "email"},
    "extensions": {"objectformat"},
    "lfs": {"repositoryformatversion"},  # data only; the lfs filter itself would be filter.lfs.*, which is refused
    "pull": {"rebase", "ff"},
    "push": {"default", "autosetupremote"},
    "commit": {"gpgsign"},  # data only: the program it would run is gpg.program, which is refused
}
_SUB = {
    "remote": {"url", "fetch", "pushurl", "prune", "tagopt", "gh-resolved"},
    "branch": {"remote", "merge", "pushremote", "rebase", "gh-merge-base"},
}
_HEADER = re.compile(r'^\[\s*([A-Za-z0-9.-]+)\s*(?:"((?:[^"\\\n]|\\.)*)")?\s*\]\s*(?:[#;].*)?$')
_KEY = re.compile(r"^([A-Za-z][A-Za-z0-9-]*)\s*(?:=.*)?$")


def _git_dir(clone: Path) -> Path:
    git = Path(clone) / ".git"
    if not git.is_dir():
        # A .git FILE points elsewhere (worktree, submodule, gitdir: anything): never followed.
        raise UnsafeClone("gitdir-link" if git.exists() else "not-a-clone")
    if (git / "commondir").exists():
        raise UnsafeClone("commondir")
    return git


def check(clone: Path) -> None:
    """Raise UnsafeClone unless the clone's own config holds only allowlisted keys. A line it can't parse, a
    continuation, include/includeIf, or any other key refuses. Missing config: refused too (git would fall back to
    nothing a clone needs)."""
    try:
        text = (_git_dir(clone) / "config").read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise UnsafeClone("config-encoding") from None
    except FileNotFoundError:
        raise UnsafeClone("no-config") from None
    section, sub = None, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.endswith("\\"):
            raise UnsafeClone("continuation")
        if line.startswith("["):
            m = _HEADER.match(line)
            if not m:
                raise UnsafeClone("header")
            section, sub = m.group(1).lower(), m.group(2)
            if "." in section:  # the old [section.subsection] form
                section, _, sub = section.partition(".")
            if section in ("include", "includeif"):
                raise UnsafeClone(section)
            continue
        m = _KEY.match(line)
        if not m or section is None:
            raise UnsafeClone("line")
        name = m.group(1).lower()
        allowed = _SUB.get(section) if sub is not None else _PLAIN.get(section)
        if not allowed or name not in allowed:
            raise UnsafeClone(f"{section}.{name}")


# Tests only (their origins are local bare repositories): never set by configuration, as the bootstrap's $GitTestAllow.
TEST_PROTOCOLS: tuple[str, ...] = ()

def unsafe_key(clone: Path) -> str | None:
    """The offending key (section.name, or one word) when the clone is refused, else None. For the host's own log
    only: it is the worker's text."""
    try:
        check(clone)
    except UnsafeClone as e:
        return e.key
    return None


# What the clone-unsafe-config event may say: one of these words, chosen here, never anything from the clone
# (u64-security 31244's list). A key, section, subsection, value or path is the worker's own text, so none reaches the
# bus or the SIEM; the host's own log keeps the exact key for an operator.
CATEGORIES = ("fsmonitor", "hook", "filter-or-driver", "include", "credential-or-ssh", "program", "gitdir-link",
              "unparseable", "unknown")
_BY_KEY = {"core.fsmonitor": "fsmonitor", "core.hookspath": "hook", "uploadpack.packobjectshook": "hook",
           "core.sshcommand": "credential-or-ssh", "core.askpass": "credential-or-ssh",
           "core.editor": "program", "core.pager": "program", "core.gitproxy": "program", "gpg.program": "program",
           "sequence.editor": "program", "include": "include", "includeif": "include",
           "gitdir-link": "gitdir-link", "commondir": "gitdir-link"}
_BY_SECTION = {"filter": "filter-or-driver", "diff": "filter-or-driver", "merge": "filter-or-driver",
               "credential": "credential-or-ssh", "alias": "program", "gpg": "program"}
_UNPARSEABLE = {"header", "line", "continuation", "config-encoding", "no-config", "not-a-clone"}


def category(key: str | None) -> str:
    """The fixed category for a refused key (UnsafeClone.key): always one of CATEGORIES."""
    key = (key or "").lower()
    if key in _BY_KEY:
        return _BY_KEY[key]
    if key in _UNPARSEABLE:
        return "unparseable"
    section, _, name = key.partition(".")
    if name == "askpass":
        return "credential-or-ssh"
    return _BY_SECTION.get(section, "unknown")


_NO_HOOKS = str(Path(tempfile.gettempdir()) / f"sb-no-hooks-{secrets.token_hex(8)}")  # never created

# The machine's system config (Git for Windows: C:\Program Files\Git\etc\gitconfig) is not read, but a few of its
# settings decide how git sees files and talks TLS, and clones were checked out under them: core.autocrlf=true above
# all (without it every CRLF working file reads as modified, and clones would be held as "uncommitted", issue #28's
# shape), and http.sslBackend=schannel (the Windows certificate store, for a LAN remote's own CA). Only these keys
# are carried over, read once from that config (git config --get reads; it never runs anything) and written to a file
# of the host's own that stands in for the system level, so a clone's own setting still wins.
SYSTEM_KEYS = ("core.autocrlf", "core.eol", "core.symlinks", "core.longpaths", "http.sslbackend",
               "http.schannelcheckrevoke", "http.schannelusesslcainfo")
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_system_file: str | None = None


def _system_config(git_exe: str) -> str:
    """The stand-in system config: SYSTEM_KEYS with the machine's values, nothing else. Made once per process."""
    global _system_file
    if _system_file is None:
        lines: dict[str, list[str]] = {}
        quiet = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        quiet.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_COUNT": "0"})
        for key in SYSTEM_KEYS:
            try:
                r = subprocess.run([git_exe, "config", "--system", "--get", key], capture_output=True, timeout=20,
                                   stdin=subprocess.DEVNULL, env=quiet, cwd=tempfile.gettempdir())
            except (OSError, subprocess.TimeoutExpired):
                continue
            value = r.stdout.decode("utf-8", "replace").strip()
            if r.returncode == 0 and _SAFE_VALUE.fullmatch(value):  # true, input, schannel, ...: never a path or command
                section, name = key.split(".", 1)
                lines.setdefault(section, []).append(f"\t{name} = {value}")
        text = "".join(f"[{s}]\n" + "\n".join(v) + "\n" for s, v in lines.items())
        path = Path(tempfile.gettempdir()) / f"sb-git-system-{secrets.token_hex(8)}.gitconfig"
        path.write_text(text, encoding="utf-8")
        _system_file = str(path)
    return _system_file


def env(gh_exe: str | None = None, base: dict | None = None, git_exe: str = "git") -> dict[str, str]:
    """The environment for git in a worker clone (and for gh, whose own git calls inherit it). No GIT_* from the
    host's environment (a worker's leftovers, or the GitHub token's helper variables, which this replaces)."""
    src = os.environ if base is None else base
    out = {k: v for k, v in src.items() if not k.upper().startswith("GIT_")}
    pairs = [("core.fsmonitor", "false"), ("core.untrackedCache", "false"), ("core.hooksPath", _NO_HOOKS),
             ("protocol.allow", "never"), ("protocol.https.allow", "always"), ("core.askPass", ""),
             *((f"protocol.{p}.allow", "always") for p in TEST_PROTOCOLS),
             # Credentials: nothing from any config file; Git for Windows' own manager (admin-installed) in general,
             # and for github.com only gh's helper, as `gh auth setup-git` and the bootstrap set it.
             ("credential.helper", ""), ("credential.helper", "manager")]
    if gh_exe:
        gh = gh_exe.replace("\\", "/")
        pairs += [("credential.https://github.com.helper", ""),
                  ("credential.https://github.com.helper", f'!"{gh}" auth git-credential')]
    out.update({"GIT_CONFIG_SYSTEM": _system_config(git_exe), "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": str(len(pairs))})
    for i, (k, v) in enumerate(pairs):
        out[f"GIT_CONFIG_KEY_{i}"], out[f"GIT_CONFIG_VALUE_{i}"] = k, v
    return out


def run(git_exe: str, clone: Path, *args: str, timeout: float = 300, gh_exe: str | None = None,
        checked: bool = True) -> subprocess.CompletedProcess:
    """git -C <clone> <args>, hardened. `checked`: refuse (UnsafeClone) unless check() passes first; False only for a
    clone the host has just made itself and nothing has run in yet."""
    if checked:
        check(clone)
    return subprocess.run([git_exe, "-C", str(clone), *args], capture_output=True, timeout=timeout,
                          stdin=subprocess.DEVNULL, env=env(gh_exe, git_exe=git_exe))
