"""B-98 (u64-security 31186): no git the host runs in a worker's clone may run a command the worker planted.

Each attack is planted for real and must leave no canary file. Where it can be shown, the same plant is first proven
to fire under plain git, so a pass means the hardening stopped it and not that the plant was inert."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from conftest import git
from workerhost import cleanup, launcher, safegit


def canary_script(tmp_path: Path) -> tuple[Path, Path]:
    """A shell script (git for Windows runs hooks and fsmonitor through its sh) that creates the canary."""
    canary = tmp_path / "RAN-AS-HOST"
    script = tmp_path / "plant.sh"
    script.write_text(f"#!/bin/sh\necho ran >> '{canary.as_posix()}'\nexit 1\n", newline="\n")
    script.chmod(0o755)
    return script, canary


def plain_status(clone: Path, env: dict | None = None) -> None:
    subprocess.run(["git", "-C", str(clone), "status", "--porcelain=v1"], capture_output=True, env=env)


# --- the allowlist: a planted key means no git at all ------------------------------------------------------------

@pytest.mark.parametrize("key", ["core.fsmonitor", "core.hooksPath", "core.sshCommand", "core.editor", "core.pager",
                                 "diff.x.textconv", "merge.x.driver", "credential.helper", "alias.st",
                                 "gpg.program", "uploadpack.packObjectsHook", "core.gitProxy"])
def test_a_command_bearing_key_refuses_every_git(remote_and_clone, tmp_path, key):
    _, clone = remote_and_clone
    script, canary = canary_script(tmp_path)
    git(clone, "config", key, script.as_posix())
    with pytest.raises(safegit.UnsafeClone) as e:
        safegit.check(clone)
    assert e.value.key == key.lower().rsplit(".", 1)[0].split(".")[0] + "." + key.lower().rsplit(".", 1)[1]
    assert cleanup.hold_reason(clone) == safegit.UNSAFE
    assert cleanup.may_delete(clone, in_use=False).reason == safegit.UNSAFE
    with pytest.raises(launcher.LaunchError) as le:
        launcher.prepare_clone(clone.parent, clone.name, str(remote_and_clone[0]), "work", "gh", "git")
    assert le.value.reason == safegit.UNSAFE
    assert not canary.exists()


def test_fsmonitor_really_runs_under_plain_git_and_never_under_the_host(remote_and_clone, tmp_path):
    """u64-security's proof (git 2.47.3), reproduced here: plain `git status` runs a planted fsmonitor."""
    _, clone = remote_and_clone
    script, canary = canary_script(tmp_path)
    git(clone, "config", "core.fsmonitor", script.as_posix())
    plain_status(clone)
    if not canary.exists():
        pytest.skip("this git doesn't run a hook-style fsmonitor; the refusal below still holds")
    canary.unlink()
    assert cleanup.hold_reason(clone) == safegit.UNSAFE
    with pytest.raises(safegit.UnsafeClone):
        cleanup.uncommitted(clone)
    assert not canary.exists()


def test_a_clean_filter_named_in_gitattributes_never_runs(remote_and_clone, tmp_path):
    _, clone = remote_and_clone
    script, canary = canary_script(tmp_path)
    git(clone, "config", "filter.x.clean", script.as_posix())
    (clone / ".gitattributes").write_text("README.md filter=x\n")
    (clone / "README.md").write_text("changed\n")
    assert cleanup.hold_reason(clone) == safegit.UNSAFE
    assert not canary.exists()


@pytest.mark.parametrize("section", ["include", 'includeIf "gitdir:**"'])
def test_an_include_is_refused_whatever_it_points_at(remote_and_clone, tmp_path, section):
    _, clone = remote_and_clone
    other = tmp_path / "other.gitconfig"
    other.write_text("[user]\n\tname = x\n")
    cfg = clone / ".git" / "config"
    cfg.write_text(cfg.read_text() + f"[{section}]\n\tpath = {other.as_posix()}\n")
    with pytest.raises(safegit.UnsafeClone) as e:
        safegit.check(clone)
    assert e.value.key in ("include", "includeif")


@pytest.mark.parametrize("text, why", [
    ("[core]\n\tbare = false \\\n\tfsmonitor = x\n", "continuation"),
    ("[core] fsmonitor = x\n", "header"),
    ("fsmonitor = x\n", "line"),
    ("[core.fsmonitor]\n", None),  # an empty old-style section is harmless: no key in it
])
def test_odd_syntax_is_refused_not_guessed(tmp_path, text, why):
    clone = tmp_path / "c"
    (clone / ".git").mkdir(parents=True)
    (clone / ".git" / "config").write_text(text)
    if why is None:
        safegit.check(clone)
        return
    with pytest.raises(safegit.UnsafeClone) as e:
        safegit.check(clone)
    assert e.value.key == why


def test_a_gitdir_link_or_commondir_is_never_followed(tmp_path):
    link = tmp_path / "linked"
    link.mkdir()
    (link / ".git").write_text("gitdir: C:/somewhere/else\n")
    with pytest.raises(safegit.UnsafeClone) as e:
        safegit.check(link)
    assert e.value.key == "gitdir-link"
    shared = tmp_path / "shared"
    (shared / ".git").mkdir(parents=True)
    (shared / ".git" / "config").write_text("[core]\n\tbare = false\n")
    (shared / ".git" / "commondir").write_text("../elsewhere\n")
    with pytest.raises(safegit.UnsafeClone):
        safegit.check(shared)


def test_an_ordinary_clone_passes(remote_and_clone):
    """What git clone, git switch --track and gh write, plus a worker's own user and pull settings."""
    _, clone = remote_and_clone
    for k, v in (("pull.rebase", "false"), ("push.autoSetupRemote", "true"), ("branch.work.gh-merge-base", "main"),
                 ("remote.origin.gh-resolved", "base")):
        git(clone, "config", k, v)
    safegit.check(clone)
    assert cleanup.hold_reason(clone) is None


# --- belt and braces: the account's global config and inherited GIT_* are never read ----------------------------

def test_a_planted_global_config_never_reaches_the_hosts_git(remote_and_clone, tmp_path, monkeypatch):
    """Workers run as the host's account, so ~/.gitconfig is theirs to write too."""
    _, clone = remote_and_clone
    script, canary = canary_script(tmp_path)
    planted = tmp_path / "global.gitconfig"
    planted.write_text(f"[core]\n\tfsmonitor = {script.as_posix()}\n")
    plain_status(clone, env={**os.environ, "GIT_CONFIG_GLOBAL": str(planted)})
    fired = canary.exists()
    if fired:
        canary.unlink()
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(planted))
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.fsmonitor'='" + script.as_posix() + "'")
    assert cleanup.uncommitted(clone) == []
    assert not canary.exists(), "the hardened environment must ignore the global config and inherited GIT_*"
    if not fired:
        pytest.skip("this git didn't fire the plant even unhardened; the assertion above still held")


def test_a_hook_planted_in_the_clone_never_runs_when_the_host_switches_branch(remote_and_clone, tmp_path,
                                                                           monkeypatch):
    origin, clone = remote_and_clone
    monkeypatch.setattr(launcher, "_origin_matches", lambda url, full: True)  # a local origin, as test_cleanup does
    script, canary = canary_script(tmp_path)
    hook = clone / ".git" / "hooks" / "post-checkout"
    hook.write_text(script.read_text(), newline="\n")
    hook.chmod(0o755)
    # The worker's own git: its hook fires (proves the plant; the hook's exit 1 fails that switch, which is fine).
    subprocess.run(["git", "-C", str(clone), "switch", "-q", "main"], capture_output=True)
    fired = canary.exists()
    if fired:
        canary.unlink()
    url = git(clone, "remote", "get-url", "origin")  # exactly as the clone has it
    launcher.prepare_clone(clone.parent, clone.name, url, "work", "gh", "git", require_clean=False)
    assert git(clone, "symbolic-ref", "--short", "HEAD") == "work"
    assert not canary.exists()


def test_the_stand_in_system_config_carries_only_plain_values_of_the_listed_keys(monkeypatch):
    """Not the machine's system config: only SYSTEM_KEYS, and only a plain word for each (never a path or command).
    The machine's own core.autocrlf is what keeps CRLF working files from reading as modified."""
    answers = {"core.autocrlf": "true", "http.sslbackend": "schannel", "core.longpaths": "C:/evil/path",
               "core.eol": "lf\n[core]\n\tfsmonitor = x"}
    asked = []

    def fake(cmd, **kw):
        asked.append(cmd[-1])
        assert kw["env"]["GIT_CONFIG_GLOBAL"] == os.devnull and "GIT_CONFIG_SYSTEM" not in kw["env"]
        value = answers.get(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0 if value else 1, (value or "").encode(), b"")

    monkeypatch.setattr(safegit, "_system_file", None)
    monkeypatch.setattr(safegit.subprocess, "run", fake)
    text = Path(safegit._system_config("git")).read_text(encoding="utf-8")
    assert asked == list(safegit.SYSTEM_KEYS)
    assert text == "[core]\n\tautocrlf = true\n[http]\n\tsslbackend = schannel\n"


@pytest.mark.parametrize("key, want", [
    ("core.fsmonitor", "fsmonitor"), ("core.hookspath", "hook"), ("uploadpack.packobjectshook", "hook"),
    ("filter.clean", "filter-or-driver"), ("diff.textconv", "filter-or-driver"), ("merge.driver", "filter-or-driver"),
    ("include", "include"), ("includeif", "include"),
    ("credential.helper", "credential-or-ssh"), ("core.sshcommand", "credential-or-ssh"),
    ("core.askpass", "credential-or-ssh"), ("http.askpass", "credential-or-ssh"),
    ("core.editor", "program"), ("core.pager", "program"), ("gpg.program", "program"), ("alias.st", "program"),
    ("gitdir-link", "gitdir-link"), ("commondir", "gitdir-link"),
    ("header", "unparseable"), ("line", "unparseable"), ("continuation", "unparseable"), ("no-config", "unparseable"),
    ("evil.key", "unknown"), ("", "unknown"), (None, "unknown"),
])
def test_every_refusal_maps_to_one_fixed_category(key, want):
    """u64-security 31244's list: the event says only one of these words."""
    assert safegit.category(key) == want and want in safegit.CATEGORIES


def test_a_planted_evil_key_is_reported_as_unknown_and_neither_word_leaves_the_host(remote_and_clone):
    """u64-security 31244: `[evil] key = x` gives reason unknown, with neither word in what the bus would get."""
    _, clone = remote_and_clone
    cfg = clone / ".git" / "config"
    cfg.write_text(cfg.read_text() + "[evil]\n\tkey = x\n")
    key = safegit.unsafe_key(clone)
    assert key == "evil.key" and safegit.category(key) == "unknown"
    from workerhost import hostevents
    event = hostevents.Tap(hostevents.Queue.__new__(hostevents.Queue))._event(
        "clone-unsafe-config", {"worker": "core14", "reason": safegit.category(key), "key": key})
    text = __import__("json").dumps(event)
    assert "evil" not in text and '"key"' not in text and event["reason"] == "unknown"


def test_the_environment_drops_inherited_git_variables_and_pins_the_rest():
    env = safegit.env("C:\\Program Files\\GitHub CLI\\gh.exe",
                      base={"PATH": "x", "GIT_DIR": "C:/evil", "git_exec_path": "C:/evil", "GH_TOKEN": "t"})
    assert "GIT_DIR" not in env and "git_exec_path" not in env and env["GH_TOKEN"] == "t" and env["PATH"] == "x"
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull and "sb-git-system-" in env["GIT_CONFIG_SYSTEM"]
    pairs = {(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(int(env["GIT_CONFIG_COUNT"]))}
    assert ("core.fsmonitor", "false") in pairs and ("protocol.allow", "never") in pairs
    assert ("credential.https://github.com.helper", '!"C:/Program Files/GitHub CLI/gh.exe" auth git-credential') in pairs
    hooks = dict(pairs)["core.hooksPath"]
    assert not Path(hooks).exists()


# --- B-103: one commit identity per project, set by the host -------------------------------------------------------

@pytest.mark.parametrize("project, name, email", [
    ("darkstar", "darkstar worker", "darkstar@workers.invalid"),
    ("", "worker-host worker", "worker-host@workers.invalid"),
    ("Evil Name <x@y>", "worker-host worker", "worker-host@workers.invalid"),   # never anything but the fleet's form
])
def test_the_commit_identity_comes_from_the_project_name(project, name, email):
    assert launcher.commit_identity(project) == (name, email)


def test_the_host_sets_the_projects_identity_in_the_clone_over_whatever_was_there(remote_and_clone):
    _, clone = remote_and_clone
    git(clone, "config", "user.name", "the owner's real name")
    git(clone, "config", "user.email", "someone@example.com")
    launcher.set_commit_identity(clone, "darkstar", "git")
    assert git(clone, "config", "--local", "user.name") == "darkstar worker"
    assert git(clone, "config", "--local", "user.email") == "darkstar@workers.invalid"
    safegit.check(clone)                    # both keys stay on the allowlist: the clone is never held for them
