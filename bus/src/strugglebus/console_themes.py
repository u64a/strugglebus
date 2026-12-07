"""The console's themes: SOP-0006's Fluent light and dark, and the Windows App's palettes.

The data here is the same as ``contracts/themes/palettes.json`` (a test holds the two
together). ``derive`` makes a palette's colour tokens exactly as the App's
``Themes.Derive`` does. ``THEME_CSS`` is built once, at import, and served as part of
the console's one stylesheet. A theme is chosen by name from ``THEME_IDS``; nothing a
browser sends ever reaches the CSS or the HTML as given.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

Rgb = tuple[int, int, int]

#: The cookie that remembers a chosen theme. Not a secret: it only names one of THEME_IDS.
THEME_COOKIE = "sb_theme"
THEME_COOKIE_SECONDS = 365 * 24 * 60 * 60

TOKEN_NAMES = (
    "--bg1", "--bg2", "--bg3", "--fg1", "--fg2", "--fg3", "--stroke1", "--stroke2",
    "--brand", "--brand-bg2", "--brand-fg", "--on-brand",
    "--ok-fg", "--ok-bg", "--warn-fg", "--warn-bg", "--bad-fg", "--bad-bg",
)


@dataclass(frozen=True, slots=True)
class Palette:
    id: str
    name: str
    light: bool
    background: str
    foreground: str
    accent: str
    ok: str
    warn: str
    bad: str


def _fluent(values: str) -> dict[str, str]:
    return dict(zip(TOKEN_NAMES, values.split(), strict=True))


#: SOP-0006's Fluent 2 tokens, as the mock-ups give them.
FLUENT: dict[str, dict[str, str]] = {
    "fluent-light": _fluent(
        "#ffffff #fafafa #f5f5f5 #242424 #424242 #616161 #d1d1d1 #e0e0e0 "
        "#0f6cbd #ebf3fc #0f6cbd #ffffff #0e700e #f1faf1 #bc4b09 #fff9f5 #b10e1c #fdf3f4"
    ),
    "fluent-dark": _fluent(
        "#292929 #1f1f1f #141414 #ffffff #d6d6d6 #adadad #666666 #3d3d3d "
        "#115ea3 #082338 #479ef5 #ffffff #54b054 #052505 #faa06b #411200 #dc626d #3b0509"
    ),
}
FLUENT_NAMES = {"fluent-light": "Fluent light", "fluent-dark": "Fluent dark"}

#: The Windows App's palettes (Themes.cs), in its order.
PALETTES: tuple[Palette, ...] = tuple(Palette(*row) for row in (
    ("retro-82", "Retro 82", False, "#05182e", "#f6dcac", "#faa968", "#028391", "#e97b3c", "#f85525"),
    ("tokyo-night", "Tokyo Night", False, "#1a1b26", "#a9b1d6", "#7aa2f7", "#9ece6a", "#e0af68", "#f7768e"),
    ("catppuccin", "Catppuccin", False, "#1e1e2e", "#cdd6f4", "#89b4fa", "#a6e3a1", "#f9e2af", "#f38ba8"),
    ("everforest", "Everforest", False, "#2d353b", "#d3c6aa", "#7fbbb3", "#a7c080", "#dbbc7f", "#e67e80"),
    ("gruvbox", "Gruvbox", False, "#282828", "#d4be98", "#7daea3", "#a9b665", "#d8a657", "#ea6962"),
    ("kanagawa", "Kanagawa", False, "#1f1f28", "#dcd7ba", "#7e9cd8", "#76946a", "#c0a36e", "#c34043"),
    ("nord", "Nord", False, "#2e3440", "#d8dee9", "#81a1c1", "#a3be8c", "#ebcb8b", "#bf616a"),
    ("osaka-jade", "Osaka Jade", False, "#111c18", "#c1c497", "#509475", "#549e6a", "#d2689c", "#ff5345"),
    ("ristretto", "Ristretto", False, "#2c2525", "#e6d9db", "#f38d70", "#adda78", "#f9cc6c", "#fd6883"),
    ("matte-black", "Matte Black", False, "#121212", "#bebebe", "#e68e0d", "#ffc107", "#e68e0d", "#d35f5f"),
    ("ethereal", "Ethereal", False, "#060b1e", "#ffcead", "#7d82d9", "#92a593", "#e9bb4f", "#ed5b5a"),
    ("hackerman", "Hackerman", False, "#0b0c16", "#ddf7ff", "#82fb9c", "#4fe88f", "#50f7d4", "#50f872"),
    ("lumon", "Lumon", False, "#16242d", "#d6e2ee", "#8bc9eb", "#5e95bc", "#6fa4c9", "#4d86b0"),
    ("miasma", "Miasma", False, "#222222", "#c2c2b0", "#78824b", "#5f875f", "#b36d43", "#685742"),
    ("vantablack", "Vantablack", False, "#000000", "#ffffff", "#8d8d8d", "#b6b6b6", "#cecece", "#a4a4a4"),
    ("catppuccin-latte", "Catppuccin Latte", True, "#eff1f5", "#4c4f69", "#1e66f5", "#40a02b", "#df8e1d", "#d20f39"),
    ("flexoki-light", "Flexoki Light", True, "#fffcf0", "#100f0f", "#205ea6", "#879a39", "#d0a215", "#d14d41"),
    ("rose-pine", "Rose Pine", True, "#faf4ed", "#575279", "#56949f", "#286983", "#ea9d34", "#b4637a"),
    ("white", "White", True, "#ffffff", "#000000", "#6e6e6e", "#3a3a3a", "#4a4a4a", "#2a2a2a"),
))


def _hex(value: str) -> Rgb:
    number = int(value[1:], 16)
    return ((number >> 16) & 255, (number >> 8) & 255, number & 255)


def _css(colour: Rgb) -> str:
    return "#" + "".join(f"{channel:02x}" for channel in colour)


def _round(value: float) -> int:
    # JavaScript's Math.round, which the mock-ups use: halves go up, not to even.
    return math.floor(value + 0.5)


def _mix(a: Rgb, b: Rgb, t: float) -> Rgb:
    return (
        _round(a[0] * t + b[0] * (1 - t)),
        _round(a[1] * t + b[1] * (1 - t)),
        _round(a[2] * t + b[2] * (1 - t)),
    )


def _luminance(colour: Rgb) -> float:
    def linear(channel: int) -> float:
        value = channel / 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    return 0.2126 * linear(colour[0]) + 0.7152 * linear(colour[1]) + 0.0722 * linear(colour[2])


def _contrast(a: Rgb, b: Rgb) -> float:
    x, y = _luminance(a), _luminance(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


def contrast(a: str, b: str) -> float:
    """The WCAG contrast ratio of two ``#rrggbb`` colours."""

    return _contrast(_hex(a), _hex(b))


def derive(palette: Palette) -> dict[str, str]:
    """A palette's colour tokens, made as the App's ``Themes.Derive`` makes them."""

    light = palette.light
    bg, fg, accent = _hex(palette.background), _hex(palette.foreground), _hex(palette.accent)
    ok, warn, bad = _hex(palette.ok), _hex(palette.warn), _hex(palette.bad)
    bg1 = bg if light else _mix(fg, bg, 0.06)
    bg2 = _mix(fg, bg, 0.02) if light else _mix(fg, bg, 0.03)
    bg3 = _mix(fg, bg, 0.05) if light else bg

    def readable(start: Rgb, begin: float, on: Sequence[Rgb]) -> Rgb:
        amount = begin
        while amount < 1:
            colour = _mix(fg, start, amount)
            if all(_contrast(colour, surface) >= 4.5 for surface in on):
                return colour
            amount += 0.04
        return fg

    def on_fill(fill: Rgb) -> Rgb:
        own = bg if _contrast(bg, fill) >= _contrast(fg, fill) else fg
        if _contrast(own, fill) >= 4.5:
            return own
        return sorted(
            (own, (0, 0, 0), (255, 255, 255)), key=lambda colour: -_contrast(colour, fill),
        )[0]

    def tint(colour: Rgb) -> Rgb:
        return _mix(colour, bg1, 0.16)

    brand_bg2 = _mix(accent, bg1, 0.18)
    surfaces = (bg1, bg2, bg3)
    return {
        "--bg1": _css(bg1), "--bg2": _css(bg2), "--bg3": _css(bg3), "--fg1": _css(fg),
        "--fg2": _css(readable(bg, 0.72, surfaces)),
        "--fg3": _css(readable(bg, 0.6, surfaces)),
        "--stroke1": _css(_mix(fg, bg, 0.3)), "--stroke2": _css(_mix(fg, bg, 0.14)),
        "--brand": _css(accent), "--on-brand": _css(on_fill(accent)),
        "--brand-bg2": _css(brand_bg2),
        "--brand-fg": _css(readable(accent, 0, (bg1, bg2, brand_bg2))),
        "--ok-fg": _css(readable(ok, 0, (tint(ok), bg1))), "--ok-bg": _css(tint(ok)),
        "--warn-fg": _css(readable(warn, 0, (tint(warn), bg1))), "--warn-bg": _css(tint(warn)),
        "--bad-fg": _css(readable(bad, 0, (tint(bad), bg1))), "--bad-bg": _css(tint(bad)),
    }


@dataclass(frozen=True, slots=True)
class Theme:
    id: str
    name: str
    light: bool
    tokens: dict[str, str]


THEMES: tuple[Theme, ...] = (
    Theme("fluent-light", FLUENT_NAMES["fluent-light"], True, FLUENT["fluent-light"]),
    Theme("fluent-dark", FLUENT_NAMES["fluent-dark"], False, FLUENT["fluent-dark"]),
    *(Theme(palette.id, palette.name, palette.light, derive(palette)) for palette in PALETTES),
)
THEME_IDS = frozenset(theme.id for theme in THEMES)

#: The Theme menu's groups, in order.
THEME_GROUPS: tuple[tuple[str, tuple[Theme, ...]], ...] = (
    ("Fluent", THEMES[:2]),
    ("App themes, dark", tuple(theme for theme in THEMES[2:] if not theme.light)),
    ("App themes, light", tuple(theme for theme in THEMES[2:] if theme.light)),
)


def chosen_theme(value: str | None) -> str | None:
    """The theme a cookie or form names, or None (the default) for anything not on the list."""

    return value if value in THEME_IDS else None


def _declarations(theme: Theme) -> str:
    shadow, pane = (
        ("0 0 2px rgba(0,0,0,.12),0 2px 4px rgba(0,0,0,.14)",
         "0 0 8px rgba(0,0,0,.12),0 32px 64px rgba(0,0,0,.14)")
        if theme.light else
        ("0 0 2px rgba(0,0,0,.4),0 2px 4px rgba(0,0,0,.5)",
         "0 0 8px rgba(0,0,0,.5),0 32px 64px rgba(0,0,0,.6)")
    )
    tokens = " ".join(f"{name}: {theme.tokens[name]};" for name in TOKEN_NAMES)
    return (
        f"{tokens} --shadow: {shadow}; --shadow-pane: {pane}; "
        f"color-scheme: {'light' if theme.light else 'dark'};"
    )


def theme_css() -> str:
    """Every theme as CSS: Fluent by the device's setting by default, then one block per theme."""

    by_id = {theme.id: theme for theme in THEMES}
    blocks = [
        f":root {{ {_declarations(by_id['fluent-light'])} }}",
        "@media (prefers-color-scheme: dark) { :root:not([data-theme]) "
        f"{{ {_declarations(by_id['fluent-dark'])} }} }}",
    ]
    blocks.extend(
        f'[data-theme="{theme.id}"] {{ {_declarations(theme)} }}' for theme in THEMES
    )
    return "\n".join(blocks) + "\n"


THEME_CSS = theme_css()
