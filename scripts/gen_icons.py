#!/usr/bin/env python3
"""Generate cyberpunk energy-sword icons for Z0_NSword (256x256 store + 90x90 desktop)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from netsword.cyber_logo import draw_cyber_sword, draw_hud_reticle, draw_network_graph  # noqa: E402

FONT_PATH = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
CYAN = (0, 240, 255)
MAGENTA = (255, 42, 109)


def make_icon(size: int, include_label: bool = True) -> Image.Image:
    # Supersample 4x for crisp anti-aliased edges.
    S = size * 4
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # Dark cyber-navy rounded square with vertical gradient.
    bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bg)
    for y in range(S):
        t = y / S
        col = (int(6 + 10 * t), int(12 + 14 * t), int(28 + 22 * t), 255)
        bd.line((0, y, S, y), fill=col)
    mask = Image.new("L", (S, S), 0)
    pad = int(S * 0.03)
    rad = int(S * 0.22)
    ImageDraw.Draw(mask).rounded_rectangle((pad, pad, S - pad, S - pad), radius=rad, fill=255)
    img.paste(bg, (0, 0), mask)
    d = ImageDraw.Draw(img, "RGBA")

    # Subtle grid lines clipped to the rounded square.
    grid = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    step = S // 12
    for k in range(0, S + 1, step):
        gd.line((k, 0, k, S), fill=CYAN + (26,), width=max(1, S // 512))
        gd.line((0, k, S, k), fill=CYAN + (26,), width=max(1, S // 512))
    img.paste(grid, (0, 0), Image.composite(grid.split()[3], Image.new("L", (S, S), 0), mask))

    # Neon border.
    d.rounded_rectangle((pad + 3, pad + 3, S - pad - 3, S - pad - 3), radius=rad - 3,
                        outline=CYAN + (200,), width=max(3, S // 90))
    d.rounded_rectangle((pad + S // 64, pad + S // 64, S - pad - S // 64, S - pad - S // 64), radius=rad - 6,
                        outline=MAGENTA + (90,), width=max(2, S // 200))

    cx = S // 2
    cy = int(S * (0.37 if include_label else 0.50))
    r_outer = int(S * (0.255 if include_label else 0.37))

    draw_network_graph(img, cx, cy, r_outer, phase=0.22, animate=False,
                       layout="store" if include_label else "desktop")
    # Leave room around the desktop HUD ring so its network nodes stay readable.
    draw_hud_reticle(img, cx, cy, r_outer if include_label else int(r_outer * 0.74), phase=0.22)
    draw_cyber_sword(img, cx, cy, r_outer * (2.45 if include_label else 1.95), -35.0)

    if include_label:
        d = ImageDraw.Draw(img, "RGBA")
        font_sz = int(S * 0.12)
        font = ImageFont.truetype(str(FONT_PATH), font_sz) if FONT_PATH.exists() else ImageFont.load_default()
        label = "Z0_NSword"
        tw = d.textlength(label, font=font)
        ty = int(S * 0.79)
        # thin neon underline accent
        d.line(((S - tw) / 2, ty + font_sz * 1.25, (S + tw) / 2, ty + font_sz * 1.25), fill=CYAN + (200,), width=max(2, S // 160))
        d.text(((S - tw) / 2, ty), label, font=font, fill=(236, 246, 255, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    (ROOT / "assets").mkdir(parents=True, exist_ok=True)
    make_icon(256, include_label=True).save(ROOT / "assets" / "store_icon_256.png")
    make_icon(90, include_label=False).save(ROOT / "assets" / "netsword.png")
    print("Generated assets/store_icon_256.png and assets/netsword.png")


if __name__ == "__main__":
    main()
