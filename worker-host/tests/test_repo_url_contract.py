"""contracts/repo-urls: the repository-address rules both the App and the worker host are held to (lower-case
compare, Chris 30 Nov 2026; u64-security's conditions, #humans 29733)."""
from __future__ import annotations

import json

import pytest

import vectors
from workerhost import urls

CASES = json.loads(vectors.path("repo-urls", "repo-url-cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES["canonical"], ids=lambda c: c["url"])
def test_each_address_has_the_one_folded_form_or_is_refused(case):
    assert urls.canonical(case["url"]) == case["canonical"]


@pytest.mark.parametrize("case", CASES["under"], ids=lambda c: f'{c["url"]} under {c["prefix"]}')
def test_each_address_is_under_a_prefix_or_not(case):
    assert urls.url_matches(case["url"], case["prefix"]) is case["ok"]
