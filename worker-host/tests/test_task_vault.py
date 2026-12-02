"""B-110: each task gets its own vault export, beside its bus-client copy, removed when it ends; the old shared exports
go (u64-security 33008: a shared export reused by later tasks let one worker change what the next one runs)."""
from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

from workerhost import cleanup, launcher
from workerhost.config import Cleanup
from workerhost.vault import long_path


def read_only_tree(folder: Path, depth: int = 1) -> Path:
    """A small export as vault.export leaves it: files read-only, one path `depth` folders deep."""
    deep = folder.joinpath(*(["d" * 40] * depth))
    os.makedirs(long_path(deep))  # with the long-path prefix, as a real export past 260 characters needs
    for p in (folder / "bus.py", deep / "aic.py"):
        with open(long_path(p), "w", encoding="utf-8") as fh:
            fh.write("x = 1\n")
        os.chmod(long_path(p), stat.S_IREAD)
    return folder


def test_the_task_folder_holds_its_export_and_goes_with_it(tmp_path):
    temp = tmp_path / "workers" / "tmp" / "w1-41"
    export = read_only_tree(launcher.client_dir_for(temp) / "vault" / ("c" * 40), depth=6)
    assert len(str(export.joinpath(*(["d" * 40] * 6)))) > 260  # past MAX_PATH, read-only files
    assert launcher.remove_client_copy(temp) and not launcher.client_dir_for(temp).exists()
    assert launcher.remove_client_copy(temp)  # nothing there: still True


def test_two_tasks_at_one_commit_never_share_an_export(tmp_path):
    root = tmp_path / "workers"
    a = launcher.client_dir_for(root / "tmp" / "w1-41") / "vault"
    b = launcher.client_dir_for(root / "tmp" / "w2-42") / "vault"
    assert a != b and a.parent.parent == b.parent.parent == root / "bin"


def test_leftover_task_folders_are_swept_unless_in_use(tmp_path, monkeypatch):
    monkeypatch.setenv("TEMP", str(tmp_path / "no-temp"))
    root = tmp_path / "workers"
    old = time.time() - 3 * 86400
    for name in ("w1-41", "w2-42", "busy-43"):
        read_only_tree(root / "bin" / name / "vault")
        os.utime(root / "bin" / name, (old, old))
    fresh = read_only_tree(root / "bin" / "w3-44" / "vault")
    report = cleanup.daily(root, tmp_path / "logs", tmp_path / "salvage", Cleanup(), in_use={"busy"})
    assert sorted(i for i in report["deleted"] if i.startswith("bin:")) == ["bin:w1-41", "bin:w2-42"]
    assert (root / "bin" / "busy-43").exists() and fresh.exists()
    assert all(s.name != "bin" for s in cleanup.worker_dirs(root)[1])  # never listed as a stray


def test_the_host_removes_the_old_shared_exports(tmp_path):
    from workerhost.host import Host

    legacy = read_only_tree(tmp_path / "home" / "vault-export" / ("c" * 40))
    h = object.__new__(Host)
    h.cfg = SimpleNamespace(export_dir=tmp_path / "home" / "vault-export", workers_root=tmp_path / "w",
                            logs_dir=tmp_path / "logs", salvage_dir=tmp_path / "s", cleanup=Cleanup(), git_exe="git",
                            gh_exe="gh")
    h.runs, h.pending, h.st = {}, {}, SimpleNamespace(data={}, save=lambda: None)
    h.finished_workers = lambda: set()
    logged = []
    h.log = lambda event, **f: logged.append((event, f))
    h.run_cleanup(budget=False)
    assert not legacy.parent.exists()
    assert ("cleanup", {"action": "deleted", "item": "vault-export"}) in logged


def test_a_brief_is_measured_against_the_longest_task_folder(tmp_path):
    from workerhost.host import Host

    h = object.__new__(Host)
    h.cfg = SimpleNamespace(workers_root=tmp_path / "w")
    client, export_root = h.longest_task_paths()
    folder = Path("bin") / ("w" * 31 + "-" + "9" * 16)
    assert client.endswith(str(folder / "workerhost" / "busclient.py"))
    assert export_root.endswith(str(folder / "vault"))
