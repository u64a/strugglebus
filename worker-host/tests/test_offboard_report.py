"""B-30 part 2b: the host's own unsaved-work report (workerhost/offboard.py), the "host-reported" half that the
administrator's removal reads instead of running git in a worker's repository (u64-security 35610)."""
from __future__ import annotations

import json
import re

from conftest import git
from workerhost import cleanup, offboard


def test_a_clean_clone_reports_its_branch_and_head_and_nothing_unsaved(remote_and_clone):
    _, clone = remote_and_clone
    s = offboard.folder_summary(clone)
    assert s == {"folder": "core14", "remote": "", "branch": "work", "head": git(clone, "rev-parse", "HEAD"),
                 "unpushed": [], "unpushed_count": 0, "uncommitted": 0}   # a local origin isn't an https address


def test_unsaved_work_is_counted_and_never_named(remote_and_clone):
    _, clone = remote_and_clone
    (clone / "secret-plan.txt").write_text("the content\n")
    (clone / "README.md").write_text("changed\n")
    for i in range(3):
        (clone / f"c{i}.txt").write_text(f"{i}\n")
        git(clone, "add", f"c{i}.txt")
        git(clone, "commit", "-q", "-m", f"local {i}")
    (clone / "c0.txt").write_text("changed again\n")
    s = offboard.folder_summary(clone)
    assert (s["unpushed_count"], len(s["unpushed"]), s["uncommitted"]) == (3, 3, 3)
    assert all(re.fullmatch(r"[0-9a-f]{40}", i) for i in s["unpushed"])
    text = json.dumps(s)
    for leak in ("secret-plan", "README", "c0.txt", "the content", "local 0"):
        assert leak not in text


def test_at_most_32_ids_but_the_whole_count(remote_and_clone, monkeypatch):
    _, clone = remote_and_clone
    monkeypatch.setattr(cleanup, "unpushed", lambda *a, **k: "\n".join(f"{i:040x}" for i in range(40)))
    s = offboard.folder_summary(clone)
    assert (len(s["unpushed"]), s["unpushed_count"]) == (32, 40)


def test_a_remote_with_credentials_is_never_written(remote_and_clone):
    _, clone = remote_and_clone
    for url, want in (("https://github.com/u64a/strugglebus", "https://github.com/u64a/strugglebus"),
                      ("https://user:pw@github.com/u64a/x", ""),
                      ("https://x-access-token@github.com/u64a/x", ""),
                      ("git@github.com:u64a/x.git", ""), ("file:///C:/Windows", "")):
        git(clone, "remote", "set-url", "origin", url)
        assert offboard.folder_summary(clone)["remote"] == want, url


def test_a_clone_that_cant_be_checked_is_listed_unchecked(remote_and_clone):
    _, clone = remote_and_clone
    with open(clone / ".git" / "config", "a", encoding="utf-8") as f:
        f.write("[core]\n\tfsmonitor = evil.exe\n")       # refused by safegit before git runs
    assert offboard.folder_summary(clone) == {"folder": "core14", "unchecked": True}


def test_the_report_is_written_atomically_and_reads_back(remote_and_clone, tmp_path):
    _, clone = remote_and_clone
    (clone.parent / "stray").mkdir()                       # no .git: not listed (the removal's own read finds it)
    state = tmp_path / "state"
    report = offboard.write_report(clone.parent, state)
    on_disk = json.loads((state / "offboard-unsaved.json").read_text(encoding="utf-8"))
    assert on_disk == report
    assert (report["v"], report["truncated"], [f["folder"] for f in report["folders"]]) == (1, False, ["core14"])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", report["written_at"])


def test_a_name_the_removal_cant_take_or_too_many_clones_marks_it_truncated(remote_and_clone, monkeypatch, tmp_path):
    _, clone = remote_and_clone
    odd = clone.parent / "has space"
    (odd / ".git").mkdir(parents=True)
    assert offboard.build_report(clone.parent)["truncated"] is True
    monkeypatch.setattr(offboard, "MAX_FOLDERS", 0)
    odd.joinpath(".git").rmdir()
    odd.rmdir()
    assert offboard.build_report(clone.parent)["truncated"] is True


REMOTES = [("https://github.com/u64a/strugglebus", True), ("https://github.com/u64a/strugglebus.git", True),
           ("https://git.example.org:8443/a/b~c_d", True), ("https://GitHub.com/u64a/x", False),
           ("https://github.com/u64a/x/", False), ("https://github.com//x", False), ("https://-bad.com/a", False),
           ("https://user:pw@github.com/a", False), ("http://github.com/a", False),
           ("https://github.com/" + "a" * 240, False)]


def test_a_remote_is_written_only_in_the_buss_own_form(remote_and_clone):
    """The App's import takes only the bus's form and refuses the whole file otherwise (sbworkerhost-project 35889)."""
    _, clone = remote_and_clone
    for url, ok in REMOTES:
        git(clone, "remote", "set-url", "origin", url)
        assert offboard.folder_summary(clone)["remote"] == (url if ok else ""), url
