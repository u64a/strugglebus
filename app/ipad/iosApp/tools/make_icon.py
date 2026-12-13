"""Draws the iPad app's icon: a plain bus, side on, in the default dark theme's colours.

Run locally, then commit the PNG it writes:

    python -m pip install pillow==13.0.0
    python app/ipad/iosApp/tools/make_icon.py

Writes iosApp/Assets.xcassets/AppIcon.appiconset/AppIcon.png: 1024x1024, RGB with no alpha
channel (App Store icons must not be transparent). Shapes only, no fonts or borrowed artwork.
"""

from pathlib import Path

from PIL import Image, ImageDraw

# Retro 82, Themes.DEFAULT_DARK in shared/.../ui/theme/Palettes.kt: background and accent.
BACKGROUND = (0x05, 0x18, 0x2E)
ACCENT = (0xFA, 0xA9, 0x68)

SIZE = 1024
SCALE = 4  # drawn large and scaled down, for smooth edges

OUT = (
    Path(__file__).resolve().parent.parent
    / "iosApp" / "Assets.xcassets" / "AppIcon.appiconset" / "AppIcon.png"
)


def draw() -> Image.Image:
    s = SCALE
    image = Image.new("RGB", (SIZE * s, SIZE * s), BACKGROUND)
    d = ImageDraw.Draw(image)

    dy = -40  # the shapes below span y 300..804; this centres them

    def box(x0, y0, x1, y1):
        return (x0 * s, (y0 + dy) * s, x1 * s, (y1 + dy) * s)

    def circle(cx, cy, r, fill):
        d.ellipse(box(cx - r, cy - r, cx + r, cy + r), fill=fill)

    # Body.
    d.rounded_rectangle(box(176, 300, 848, 704), radius=88 * s, fill=ACCENT)

    # Windscreen at the front (right), then a row of side windows.
    d.rounded_rectangle(box(712, 360, 800, 520), radius=24 * s, fill=BACKGROUND)
    for x in (232, 360, 488):
        d.rounded_rectangle(box(x, 360, x + 100, 488), radius=24 * s, fill=BACKGROUND)

    # Door, just behind the windscreen.
    d.rounded_rectangle(box(616, 360, 680, 584), radius=18 * s, fill=BACKGROUND)

    # Wheels: cut out of the body, then a tyre and a hub.
    for cx in (336, 704):
        circle(cx, 704, 100, BACKGROUND)
        circle(cx, 704, 72, ACCENT)
        circle(cx, 704, 28, BACKGROUND)

    # Headlight.
    circle(818, 612, 14, BACKGROUND)

    return image.resize((SIZE, SIZE), Image.LANCZOS)


def main() -> None:
    icon = draw()
    assert icon.mode == "RGB" and icon.size == (SIZE, SIZE)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    icon.save(OUT, format="PNG", optimize=True)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
