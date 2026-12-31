#!/usr/bin/env python3
"""Generate cyberpunk energy-sword icons for Z0_NSword (256x256 store + 90x90 desktop)."""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from netsword.cyber_logo import draw_circular_emblem  # noqa: E402

CYAN = (0, 240, 255)
MAGENTA = (255, 42, 109)


def make_icon(size: int, include_label: bool = False) -> Image.Image:
    # Supersample 4x for crisp anti-aliased edges.
    S = 1024 if size > 128 else size * 8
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

    small = size <= 128
    emblem = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cx = cy = S / 2
    draw_circular_emblem(emblem, cx, cy, S * (0.397 if small else 0.390), small=small)
    img.alpha_composite(emblem)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    (ROOT / "assets").mkdir(parents=True, exist_ok=True)
    make_icon(256, include_label=False).save(ROOT / "assets" / "store_icon_256.png")
    make_icon(90, include_label=False).save(ROOT / "assets" / "netsword.png")
    print("Generated assets/store_icon_256.png and assets/netsword.png")


if __name__ == "__main__":
    main()
