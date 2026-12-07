"""The console's themes against the shared contract, the mock-ups' maths and WCAG contrast."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path

import pytest

from strugglebus.console_themes import (
    FLUENT,
    PALETTES,
    THEME_CSS,
    THEME_GROUPS,
    THEMES,
    TOKEN_NAMES,
    chosen_theme,
    contrast,
    derive,
)

CONTRACT = Path(__file__).resolve().parents[2] / "contracts" / "themes" / "palettes.json"
CONTRACT_SHA256 = "9177e3ae29b6548bbfbdaa1ac32a23181724fbbf8c2740c95e290d0e305b5895"
#: Every palette's tokens as the mock-ups' own ``derive`` (JavaScript) makes them: the
#: SHA-256 of ``{id: {token: value}}``, ids and tokens sorted, compact JSON.
MOCKUP_DERIVE_SHA256 = "6289164bd73d3c1c85c585f169138d98a39807d01f1c23aa83122d112349bfce"

#: Text on surface pairs that must reach 4.5:1 in every theme.
TEXT_PAIRS = (
    ("--fg2", "--bg1"),
    ("--fg3", "--bg3"),
    ("--brand-fg", "--bg1"),
    ("--brand-fg", "--brand-bg2"),
    ("--on-brand", "--brand"),
    ("--ok-fg", "--ok-bg"),
    ("--warn-fg", "--warn-bg"),
    ("--bad-fg", "--bad-bg"),
)


def test_contract_is_pinned_and_is_what_the_bus_serves():
    raw = CONTRACT.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == CONTRACT_SHA256
    contract = json.loads(raw)
    assert set(contract) == {"v", "fluent", "palettes"}
    assert contract["v"] == 1
    assert contract["fluent"] == FLUENT
    assert list(contract["fluent"]) == ["fluent-light", "fluent-dark"]
    for tokens in contract["fluent"].values():
        assert tuple(tokens) == TOKEN_NAMES
    assert contract["palettes"] == [asdict(palette) for palette in PALETTES]
    assert len(contract["palettes"]) == 19


def test_derive_matches_the_mockups_script_exactly():
    derived = {
        palette.id: dict(sorted(derive(palette).items()))
        for palette in sorted(PALETTES, key=lambda palette: palette.id)
    }
    text = json.dumps(derived, separators=(",", ":"))
    assert hashlib.sha256(text.encode()).hexdigest() == MOCKUP_DERIVE_SHA256
    ethereal = next(palette for palette in PALETTES if palette.id == "ethereal")
    assert derive(ethereal)["--bg1"] == "#151727"
    assert derive(ethereal)["--brand-fg"] == "#928ed2"
    assert derive(ethereal)["--on-brand"] == "#060b1e"


@pytest.mark.parametrize("theme", THEMES, ids=lambda theme: theme.id)
@pytest.mark.parametrize(("text", "surface"), TEXT_PAIRS, ids=lambda name: name)
def test_every_theme_keeps_text_readable(theme, text, surface):
    ratio = contrast(theme.tokens[text], theme.tokens[surface])
    assert ratio >= 4.5, f"{theme.id}: {text} on {surface} is {ratio:.2f}:1"


def test_theme_css_defaults_to_the_device_setting_and_names_each_theme_once():
    assert len(THEMES) == 21
    assert [name for name, _ in THEME_GROUPS] == ["Fluent", "App themes, dark", "App themes, light"]
    assert sum(len(themes) for _, themes in THEME_GROUPS) == 21
    root, dark, *blocks = THEME_CSS.strip().split("\n")
    assert root.startswith(":root { --bg1: #ffffff;") and "color-scheme: light;" in root
    assert dark.startswith(
        "@media (prefers-color-scheme: dark) { :root:not([data-theme]) { --bg1: #292929;"
    )
    assert "color-scheme: dark;" in dark
    assert [re.match(r'\[data-theme="([a-z0-9-]+)"\] \{', block)[1] for block in blocks] == [
        theme.id for theme in THEMES
    ]
    for theme, block in zip(THEMES, blocks, strict=True):
        assert f"color-scheme: {'light' if theme.light else 'dark'};" in block
        for name in TOKEN_NAMES:
            assert f"{name}: {theme.tokens[name]};" in block


@pytest.mark.parametrize(
    "value",
    [None, "", "Nord", "nord ", '"><script>', "nord;--bg1:red", "fluent-light\n", "x" * 5000],
)
def test_only_a_listed_theme_is_ever_chosen(value):
    assert chosen_theme(value) is None


def test_a_listed_theme_is_chosen_as_itself():
    assert chosen_theme("nord") == "nord"
    assert chosen_theme("fluent-dark") == "fluent-dark"
