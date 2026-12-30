#!/usr/bin/env python3
"""Generate distinct Crimson/Orange/Silver icons for Z0_NetSword (256x256 store + 90x90 desktop)."""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT_PATH = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")


def make_icon(size: int, include_label: bool = True) -> Image.Image:
    # Supersample 2x for crisp anti-aliasing
    S = size * 2
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Rounded square background with rich dark crimson-slate gradient feel
    pad = int(S * 0.04)
    rad = int(S * 0.22)
    d.rounded_rectangle((pad, pad, S - pad, S - pad), radius=rad, fill=(18, 16, 28, 255))
    # Subtle inner border in electric orange/crimson
    d.rounded_rectangle((pad + 4, pad + 4, S - pad - 4, S - pad - 4), radius=rad - 4, outline=(239, 68, 68, 210), width=max(3, S // 64))

    # Emblem center (shifted slightly up when label is present so ZERO overlap)
    cx = S // 2
    cy = int(S * (0.43 if include_label else 0.50))
    r_outer = int(S * (0.29 if include_label else 0.34))

    # Radar rings
    d.ellipse((cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer), fill=(36, 18, 30, 255), outline=(249, 115, 22, 230), width=max(3, S // 64))
    r_mid = int(r_outer * 0.64)
    d.ellipse((cx - r_mid, cy - r_mid, cx + r_mid, cy + r_mid), outline=(239, 68, 68, 150), width=max(2, S // 96))
    r_in = int(r_outer * 0.30)
    d.ellipse((cx - r_in, cy - r_in, cx + r_in, cy + r_in), outline=(249, 115, 22, 130), width=max(2, S // 96))

    # Crosshair lines
    d.line((cx - r_outer + 6, cy, cx + r_outer - 6, cy), fill=(239, 68, 68, 90), width=max(2, S // 128))
    d.line((cx, cy - r_outer + 6, cx, cy + r_outer - 6), fill=(239, 68, 68, 90), width=max(2, S // 128))

    # Radar sweep sector (warm amber translucent)
    d.pieslice((cx - r_outer + 4, cy - r_outer + 4, cx + r_outer - 4, cy + r_outer - 4), start=300, end=355, fill=(249, 115, 22, 75))

    # Stylized diagonal NetSword blade (silver-white + crimson guard) pointing upper-right
    ang = math.radians(-45)
    cos_a, sin_a = math.cos(ang), math.sin(ang)
    def rot(px: float, py: float) -> tuple[float, float]:
        return (cx + px * cos_a - py * sin_a, cy + px * sin_a + py * cos_a)

    # Blade polygon (tip at +r_outer*0.92, base at -r_outer*0.35)
    bl_tip = rot(r_outer * 0.92, 0)
    bl_top = rot(r_outer * 0.62, -r_outer * 0.11)
    bl_bot = rot(r_outer * 0.62, r_outer * 0.11)
    bl_base_t = rot(-r_outer * 0.28, -r_outer * 0.08)
    bl_base_b = rot(-r_outer * 0.28, r_outer * 0.08)
    d.polygon([bl_tip, bl_top, bl_base_t, bl_base_b, bl_bot], fill=(241, 245, 249, 255))
    # Blade spine highlight
    d.line([rot(-r_outer * 0.26, 0), bl_tip], fill=(249, 115, 22, 220), width=max(2, S // 100))

    # Crossguard (electric orange)
    g1 = rot(-r_outer * 0.26, -r_outer * 0.28)
    g2 = rot(-r_outer * 0.38, -r_outer * 0.28)
    g3 = rot(-r_outer * 0.38, r_outer * 0.28)
    g4 = rot(-r_outer * 0.26, r_outer * 0.28)
    d.polygon([g1, g2, g3, g4], fill=(249, 115, 22, 255))

    # Handle + pommel
    h1 = rot(-r_outer * 0.38, -r_outer * 0.07)
    h2 = rot(-r_outer * 0.70, -r_outer * 0.07)
    h3 = rot(-r_outer * 0.70, r_outer * 0.07)
    h4 = rot(-r_outer * 0.38, r_outer * 0.07)
    d.polygon([h1, h2, h3, h4], fill=(239, 68, 68, 255))
    pm = rot(-r_outer * 0.75, 0)
    pr = r_outer * 0.11
    d.ellipse((pm[0] - pr, pm[1] - pr, pm[0] + pr, pm[1] + pr), fill=(249, 115, 22, 255))

    # Two radar target blips (cleanly outside blade)
    for bx, by, col in [
        (cx - int(r_outer * 0.52), cy - int(r_outer * 0.35), (56, 189, 248, 255)),
        (cx + int(r_outer * 0.45), cy + int(r_outer * 0.42), (16, 185, 129, 255)),
    ]:
        br = max(4, S // 42)
        d.ellipse((bx - br, by - br, bx + br, by + br), fill=col)

    if include_label:
        font_sz = int(S * 0.125)
        font = ImageFont.truetype(str(FONT_PATH), font_sz) if FONT_PATH.exists() else ImageFont.load_default()
        label = "NetSword"
        tw = d.textlength(label, font=font)
        ty = int(S * 0.78)
        d.text(((S - tw) / 2, ty), label, font=font, fill=(248, 250, 252, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    (ROOT / "assets").mkdir(parents=True, exist_ok=True)
    store_icon = make_icon(256, include_label=True)
    store_icon.save(ROOT / "assets" / "store_icon_256.png")
    desk_icon = make_icon(90, include_label=False)
    desk_icon.save(ROOT / "assets" / "netsword.png")
    print("Generated assets/store_icon_256.png and assets/netsword.png")


if __name__ == "__main__":
    main()
