"""tools/make-release.py against a throwaway repository with its own bare "origin": the release.toml it writes is one
hosts accept, for the right commit and tree; serial, version and notes follow main; it refuses unmerged code and a
second release of the same commit; a real run pushes the release branch and asks for the PR."""
import datetime as dt
import importlib.util
import subprocess
from pathlib import Path

import pytest

from workerhost import update

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("make_release", ROOT / "tools" / "make-release.py")
make_release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(make_release)


def run(cwd, *args) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def commit(repo: Path, path: str, text: str, subject: str) -> str:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    run(repo, "add", path)
    run(repo, "commit", "-q", "-m", subject)
    return run(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    run(tmp_path, "init", "-q", "-b", "main", str(work))
    for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid"), ("core.autocrlf", "false"),
                       ("commit.gpgsign", "false")):
        run(work, "config", key, value)
    run(work, "remote", "add", "origin", str(origin))
    commit(work, "wh.py", "print('wh')\n", "wh entry point")
    commit(work, "workerhost/__init__.py", "", "the package")
    commit(work, "README.md", "# host\n", "readme")
    run(work, "push", "-q", "origin", "main")
    monkeypatch.setattr(make_release, "ROOT", work)
    return work


def push(repo):
    run(repo, "push", "-q", "origin", "main")


def released(out: str) -> update.Release:
    text = out.rsplit("\n# ", 1)[0]  # drop the trailing "# <n> files at ..." line (release.toml has comments too)
    return update.parse_release(text.encode("utf-8"))


def day_of(repo, sha) -> str:
    return dt.datetime.fromtimestamp(int(run(repo, "show", "-s", "--format=%ct", sha))).strftime("%Y.%m.%d")


def test_dry_run_prints_a_release_hosts_accept(repo, capsys):
    head = run(repo, "rev-parse", "HEAD")
    assert make_release.main(["--dry-run"]) == 0
    rel = released(capsys.readouterr().out)
    assert (rel.serial, rel.commit, rel.needs_install) == (1, head, False)
    assert rel.tree_sha256 == update.tree_sha256(update.read_tree("git", None, head, cwd=repo))
    assert rel.version == day_of(repo, head)
    assert rel.notes == "readme; the package; wh entry point"
    assert run(repo, "branch", "--show-current") == "main"  # a dry run makes no branch


def test_serial_and_same_day_version_follow_main(repo, capsys):
    first = run(repo, "rev-parse", "HEAD")
    prev = make_release.release_text(4, day_of(repo, first), first, "0" * 64, False, "earlier")
    commit(repo, "release.toml", prev, "release (signed)")
    new = commit(repo, "workerhost/host.py", "x = 1\n", "a fix (#12)")
    push(repo)
    assert make_release.main(["--dry-run", "--needs-install"]) == 0
    rel = released(capsys.readouterr().out)
    assert (rel.serial, rel.commit, rel.needs_install) == (5, new, True)
    assert rel.version == day_of(repo, new) + ".2"
    assert rel.notes == "a fix; release (signed)"  # only commits since the last release, PR numbers dropped


def test_after_the_days_second_release_comes_the_third_not_the_bare_day(repo, capsys):
    first = run(repo, "rev-parse", "HEAD")
    day = day_of(repo, first)
    commit(repo, "release.toml", make_release.release_text(5, f"{day}.2", first, "0" * 64, False, "n"), "release")
    commit(repo, "workerhost/host.py", "x = 2\n", "another fix")
    push(repo)
    assert make_release.main(["--dry-run"]) == 0
    assert released(capsys.readouterr().out).version == f"{day}.3"


def test_a_tag_with_the_version_also_moves_it_on(repo, capsys):
    head = run(repo, "rev-parse", "HEAD")
    run(repo, "tag", f"v{day_of(repo, head)}")
    assert make_release.main(["--dry-run"]) == 0
    assert released(capsys.readouterr().out).version == day_of(repo, head) + ".2"


def test_refuses_a_commit_that_is_not_on_main(repo):
    run(repo, "switch", "-q", "-c", "side")
    side = commit(repo, "workerhost/x.py", "y = 2\n", "unmerged work")
    with pytest.raises(SystemExit, match="not on origin/main"):
        make_release.main(["--dry-run", "--commit", side])


def test_refuses_a_second_release_of_the_same_commit(repo):
    first = run(repo, "rev-parse", "HEAD")
    commit(repo, "release.toml", make_release.release_text(1, "2026.01.01", first, "0" * 64, False, "n"), "release")
    push(repo)
    with pytest.raises(SystemExit, match="already names"):
        make_release.main(["--dry-run", "--commit", first])


def test_notes_keep_whole_subjects_within_300_characters(repo, capsys):
    for i in range(6):
        commit(repo, f"workerhost/m{i}.py", f"n = {i}\n", f"change {i} " + "x" * 70)
    push(repo)
    assert make_release.main(["--dry-run"]) == 0
    notes = released(capsys.readouterr().out).notes
    assert len(notes) <= 300
    assert notes.startswith("change 5 ") and all(s.startswith("change ") for s in notes.split("; "))
    assert notes.count("; ") == 2  # 79-character subjects: three make 241, a fourth would pass 300


def test_given_notes_are_made_safe_for_toml(repo, capsys):
    assert make_release.main(["--dry-run", "--notes", 'quote " back \\ tab\there']) == 0
    assert released(capsys.readouterr().out).notes == "quote   back   tab here"


def test_a_real_run_pushes_the_release_branch_and_asks_for_the_pr(repo, capsys, monkeypatch):
    asked = {}
    monkeypatch.setattr(make_release, "open_pr", lambda title, body: asked.update(title=title, body=body) or 0)
    head = run(repo, "rev-parse", "HEAD")
    assert make_release.main(["--notes", "first release"]) == 0
    out = capsys.readouterr().out
    rel = released(out)
    branch = f"release-{rel.version}"
    assert run(repo, "branch", "--show-current") == branch
    pushed = run(repo, "--git-dir", str(repo.parent / "origin.git"), "show", f"{branch}:release.toml")
    assert update.parse_release(pushed.encode("utf-8")) == rel
    assert asked["title"] == f"release {rel.version} (to be signed)"
    assert head in asked["body"] and rel.tree_sha256 in asked["body"] and "sign-config.ps1 -Pr" in asked["body"]


def test_the_bootstrap_hash_is_signed_in_and_hosts_still_accept_it(repo, capsys):
    """bootstrap_sha256 lets the App pin the bootstrap it ships against a signed value; hosts ignore the key."""
    import hashlib

    body = b"# bootstrap\nparam([string]$DataFile)\n"
    (repo / "tools").mkdir()
    (repo / "tools" / "bootstrap.ps1").write_bytes(body)
    run(repo, "add", "tools/bootstrap.ps1")
    run(repo, "commit", "-q", "-m", "bootstrap")
    push(repo)
    assert make_release.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert f'bootstrap_sha256 = "{hashlib.sha256(body).hexdigest()}"' in out
    # Who may Authenticode-sign that bootstrap (tools/sign-bootstrap.ps1), signed with the rest of the release.
    assert 'authenticode_thumbprints = ["3FF059FA28ED74ACB229CBA2E670CEA565015238"]' in out
    assert released(out).serial == 1  # parse_release accepts it


def test_without_a_bootstrap_there_is_no_hash_line(repo, capsys):
    assert make_release.main(["--dry-run"]) == 0
    assert "bootstrap_sha256" not in capsys.readouterr().out


def test_the_redirect_release_carries_moved_to_and_hosts_parse_it(repo, capsys):
    assert make_release.main(["--dry-run", "--moved-to", "https://github.com/u64a/strugglebus:worker-host"]) == 0
    rel = released(capsys.readouterr().out)
    assert rel.moved_to == ("https://github.com/u64a/strugglebus", "worker-host")


def test_a_bad_redirect_is_refused_before_anything_is_written(repo):
    with pytest.raises(SystemExit):
        make_release.main(["--dry-run", "--moved-to", "github.com/u64a/strugglebus:worker-host"])
    with pytest.raises(update.ReleaseError):  # parse_release refuses it, exactly as hosts would
        make_release.main(["--dry-run", "--moved-to", "https://github.com/u64a/strugglebus:../up"])


def test_code_in_a_folder_gets_the_same_tree_hash_as_at_the_top(repo, capsys, monkeypatch):
    """The monorepo layout: the host's files under worker-host/, its release.toml there too."""
    monkeypatch.setattr(make_release, "origin_url", lambda: "https://github.com/acme/mono")
    head = run(repo, "rev-parse", "HEAD")
    top = update.tree_sha256(update.read_tree("git", None, head, cwd=repo))
    for path in ("wh.py", "workerhost/__init__.py", "README.md"):
        target = repo / "worker-host" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((repo / path).read_bytes())
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "the monorepo layout")
    push(repo)
    assert make_release.main(["--dry-run", "--path", "worker-host"]) == 0
    assert released(capsys.readouterr().out).tree_sha256 == top


@pytest.fixture
def shared(repo, monkeypatch):
    """The shared-repository layout as it really runs: the host's files under worker-host/, another product beside
    them, and the tool itself running from worker-host/ (ROOT is the host's folder, not the repository's top)."""
    for path in ("wh.py", "workerhost/__init__.py", "README.md"):
        target = repo / "worker-host" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((repo / path).read_bytes())
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "the host moves into worker-host/")
    commit(repo, "bus/server.py", "x = 1\n", "a bus change")
    push(repo)
    monkeypatch.setattr(make_release, "ROOT", repo / "worker-host")
    # The test origin is a local folder; the real one is GitHub (origin_url is tested on its own below).
    monkeypatch.setattr(make_release, "origin_url", lambda: "https://github.com/acme/mono")
    return repo


def test_from_the_hosts_own_folder_the_tree_is_read_and_the_release_written_there(shared, capsys, monkeypatch):
    asked = {}
    monkeypatch.setattr(make_release, "open_pr", lambda title, body: asked.update(title=title, body=body) or 0)
    head = run(shared, "rev-parse", "HEAD")
    top_tree = update.tree_sha256(update.read_tree("git", None, head, cwd=shared))
    assert make_release.main(["--path", "worker-host"]) == 0
    rel = released(capsys.readouterr().out)
    assert rel.tree_sha256 == top_tree  # the same host files, wherever they sit
    assert rel.notes == "the host moves into worker-host/"  # the bus change touched another folder: not in the notes
    branch = run(shared, "branch", "--show-current")
    assert branch == f"worker-host-release-{rel.version}"
    origin = str(shared.parent / "origin.git")
    assert update.parse_release(run(shared, "--git-dir", origin, "show", f"{branch}:worker-host/release.toml")
                                .encode("utf-8")) == rel
    assert run(shared, "--git-dir", origin, "show", "--name-only", "--format=", branch) == "worker-host/release.toml"
    assert asked["title"].startswith("worker-host: release ")
    assert "-Path worker-host -Signers" in asked["body"] and "-FirstSerial" not in asked["body"]


def test_the_first_release_at_a_new_place_continues_the_old_numbering(shared, tmp_path, capsys, monkeypatch):
    asked = {}
    monkeypatch.setattr(make_release, "open_pr", lambda title, body: asked.update(body=body) or 0)
    head = run(shared, "rev-parse", "HEAD")
    old = tmp_path / "old-release.toml"
    old.write_text(make_release.release_text(7, day_of(shared, head), "a" * 40, "0" * 64, False, "old place",
                                             moved_to=("https://github.com/acme/mono", "worker-host")),
                   encoding="utf-8")
    assert make_release.main(["--path", "worker-host", "--continue-from", str(old), "--notes", "first here"]) == 0
    rel = released(capsys.readouterr().out)
    assert (rel.serial, rel.commit, rel.notes) == (8, head, "first here")
    assert rel.moved_to == ("https://github.com/acme/mono", "worker-host")  # it points at itself (self_redirect)
    assert rel.version == day_of(shared, head) + ".2"  # the old place's version counts for the same day
    assert "-Path worker-host -FirstSerial 8 -Signers" in asked["body"]


def test_continuing_is_refused_once_a_release_is_here_or_without_notes(shared, tmp_path):
    old = tmp_path / "old-release.toml"
    old.write_text("serial = 7\nversion = \"2026.01.01\"\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="needs --notes"):
        make_release.main(["--dry-run", "--path", "worker-host", "--continue-from", str(old)])
    with pytest.raises(SystemExit, match="no serial"):
        bad = tmp_path / "bad.toml"
        bad.write_text("version = \"x\"\n", encoding="utf-8")
        make_release.main(["--dry-run", "--path", "worker-host", "--continue-from", str(bad), "--notes", "n"])
    first = run(shared, "rev-parse", "HEAD")
    commit(shared, "worker-host/release.toml",
           make_release.release_text(8, "2026.01.02", first, "0" * 64, False, "here"), "release (signed)")
    commit(shared, "worker-host/workerhost/x.py", "y = 1\n", "a host fix")
    push(shared)
    with pytest.raises(SystemExit, match="only for the first release here"):
        make_release.main(["--dry-run", "--path", "worker-host", "--continue-from", str(old), "--notes", "n"])


def test_every_release_in_a_folder_points_at_its_own_place(shared, capsys):
    """A host records the redirect only from the release it installed: without its own, the next release sent the
    hosts back to their fleet repository (27 Nov, serial 8). So each one carries it, signed with the rest."""
    assert make_release.main(["--dry-run", "--path", "worker-host"]) == 0
    assert released(capsys.readouterr().out).moved_to == ("https://github.com/acme/mono", "worker-host")
    # An explicit --moved-to still wins (moving on again), and a release at the top level carries none.
    assert make_release.main(["--dry-run", "--path", "worker-host", "--moved-to", "https://example.org/a/b:host"]) == 0
    assert released(capsys.readouterr().out).moved_to == ("https://example.org/a/b", "host")


def test_without_an_https_origin_a_folder_release_asks_for_the_address(shared, monkeypatch):
    monkeypatch.setattr(make_release, "origin_url", lambda: "")
    with pytest.raises(SystemExit, match="give --moved-to"):
        make_release.main(["--dry-run", "--path", "worker-host"])


@pytest.mark.parametrize("remote, want", [
    ("https://github.com/u64a/strugglebus.git", "https://github.com/u64a/strugglebus"),
    ("https://github.com/u64a/strugglebus", "https://github.com/u64a/strugglebus"),
    ("git@github.com:u64a/strugglebus.git", "https://github.com/u64a/strugglebus"),
    ("https://GitHub.com/u64a/strugglebus/", "https://github.com/u64a/strugglebus"),
    ("C:/repos/origin.git", ""),
    ("https://github.com/only-owner", ""),
])
def test_origin_url_is_the_https_address(repo, remote, want):
    run(repo, "remote", "set-url", "origin", remote)
    assert make_release.origin_url() == want


def test_a_top_level_release_still_carries_no_redirect(repo, capsys):
    assert make_release.main(["--dry-run"]) == 0
    assert released(capsys.readouterr().out).moved_to is None


def test_a_failed_pr_is_a_failed_run(repo, monkeypatch, capsys):
    monkeypatch.setattr(make_release, "open_pr", lambda title, body: 1)
    assert make_release.main([]) == 1


def test_after_a_step_back_the_next_release_is_above_every_serial_ever_on_main(repo, capsys):
    """u64-security 32917.2: main restored to serial 26's signed pair after 27 was merged. The next release must be 28
    with a version no release has used: one more than main's CURRENT serial would sign 27 a third time, and a host
    already on 27 would refuse it as not newer."""
    first = run(repo, "rev-parse", "HEAD")
    day = day_of(repo, first)
    r26 = make_release.release_text(26, f"{day}.3", first, "0" * 64, False, "26")
    commit(repo, "release.toml", r26, "release 26")
    commit(repo, "release.toml", make_release.release_text(27, f"{day}.4", first, "1" * 64, False, "27"), "release 27")
    commit(repo, "release.toml", r26, "step back to 26")
    new = commit(repo, "workerhost/host.py", "x = 3\n", "a fix")
    push(repo)
    assert make_release.main(["--dry-run"]) == 0
    rel = released(capsys.readouterr().out)
    assert rel.serial == 28 and rel.commit == new
    assert rel.version not in (f"{day}.3", f"{day}.4")


def test_highest_serial_ignores_a_file_that_does_not_parse():
    assert make_release.highest_serial([{"serial": 26}, {"serial": 27}, {}, {"serial": "x"}]) == 27
    assert make_release.highest_serial([]) == 0


def test_a_shallow_clone_is_refused(repo, tmp_path):
    """u64-security 32929: the history is only as complete as the clone."""
    shallow = tmp_path / "shallow"
    run(tmp_path, "clone", "-q", "--depth", "1", f"file://{(tmp_path / 'origin.git').as_posix()}", str(shallow))
    head = run(shallow, "rev-parse", "HEAD")
    import pytest as _pytest
    old = make_release.ROOT
    make_release.ROOT = shallow
    try:
        with _pytest.raises(SystemExit, match="shallow"):
            make_release.release_history(head)
    finally:
        make_release.ROOT = old
