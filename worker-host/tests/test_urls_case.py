"""Repository addresses compare without regard to case (Chris, 30 Nov 2026: "those URLs should always convert to
lowercase"), under u64-security's conditions (#humans 29733), so the allow-list can't be widened by a spelling."""
from __future__ import annotations

import pytest

from workerhost import urls

FENCE = ["https://github.com/nzcypher819/"]


def test_one_folded_form_for_the_check_and_the_clone():
    """Condition 4: canonical() is what is checked and what is cloned."""
    assert urls.canonical("https://github.com/NZCypher819/Darkstar.git") == "https://github.com/nzcypher819/darkstar"
    assert urls.canonical("https://github.com/nzcypher819/darkstar") == "https://github.com/nzcypher819/darkstar"
    assert urls.repo_url("https://github.com/U64A/StruggleBus-Notes") == ("github.com", "u64a", "strugglebus-notes")


@pytest.mark.parametrize("url", [
    "https://github.com/nzcypherK19/x",      # KELVIN SIGN: Unicode folding would make it a "k"
    "https://github.com/İnc/x",              # LATIN CAPITAL I WITH DOT ABOVE: folds to "i" plus a combining dot
    "https://github.com/nzcypher819/répo",   # any non-ASCII letter
    "https://github.com/nzcypher%38%31%39/x",     # percent-encoding, refused before any folding
    "https://github.com/nzcypher819/x%2Fy",
    "https://github.cоm/nzcypher819/x",      # a Cyrillic "o" in the host
])
def test_non_ascii_and_percent_encoding_are_refused_before_folding(url):
    """Condition 1."""
    assert urls.repo_url(url) is None
    assert not urls.allowed(url, FENCE)


@pytest.mark.parametrize("url", [
    "HTTPS://github.com/nzcypher819/x",           # the scheme exactly (urlsplit would lower-case it)
    "Https://github.com/nzcypher819/x",
    "http://github.com/nzcypher819/x",
    "https://GitHub.com/nzcypher819/x",           # the host exactly lower-case, as before
    "https://user@github.com/nzcypher819/x",
    "https://github.com:443/nzcypher819/x",
    "https://github.com/nzcypher819/x?ref=main",
    "https://github.com/nzcypher819/x#frag",
    "https://github.com/nzcypher819/./x",
    "https://github.com/nzcypher819/../x",
    "https://github.com/./x",
])
def test_everything_else_is_exactly_as_strict(url):
    """Condition 2: refused, never stripped."""
    assert not urls.allowed(url, FENCE)


def test_the_signed_entry_is_folded_only_to_compare_never_rewritten():
    """Condition 5: the prefix as signed is passed in, and compared folded; nothing changes it."""
    signed = "https://github.com/NZCypher819/"
    assert urls.allowed("https://github.com/nzcypher819/x", [signed])
    assert signed == "https://github.com/NZCypher819/"
    assert urls.prefix_ok("https://github.com/NZCypher819/") and urls.prefix_ok("https://github.com/nzcypher819/")
    assert not urls.prefix_ok("https://github.com/nzcypherK19/")


def test_a_task_repo_is_resolved_to_the_folded_form_it_will_be_cloned_from():
    """Condition 4, through task validation: the returned URL is the clone URL."""
    from workerhost import validate

    class Ctx:
        repos = {}
        remotes = ["https://github.com/NZCypher819/"]

    class Policy:
        repos = ["https://github.com/nzcypher819/"]

    assert validate.resolve_repo("https://github.com/NZCypher819/Darkstar", Ctx(), Policy()) == \
        "https://github.com/nzcypher819/darkstar"
    with pytest.raises(validate.ShapeError):
        validate.resolve_repo("https://github.com/NZCypher819-evil/Darkstar", Ctx(), Policy())
