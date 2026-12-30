"""Cyberpunk energy-sword logo with a HUD reticle, shared by the LCD menu and app icons."""

from __future__ import annotations

import math

from functools import lru_cache

from PIL import Image, ImageDraw

CYAN = (0, 240, 255)
BLUE = (40, 120, 255)
MAGENTA = (255, 42, 109)
ORANGE = (255, 140, 40)
GUNMETAL = (34, 42, 60)
TITANIUM = (92, 108, 136)


def _rot(cx, cy, x, y, ang):
    c, s = math.cos(ang), math.sin(ang)
    return (cx + x * c - y * s, cy + x * s + y * c)


def draw_cyber_sword(base, cx, cy, length, angle_deg=0.0, glow=True) -> None:
    sword = _sword_layer(tuple(base.size), round(cx, 2), round(cy, 2), round(length, 2), round(angle_deg, 2), glow)
    base.paste(sword, (0, 0), sword)


@lru_cache(maxsize=16)
def _sword_layer(size, cx, cy, length, angle_deg, glow):
    base = Image.new("RGBA", size, (0, 0, 0, 0))
    _draw_cyber_sword(base, cx, cy, length, angle_deg, glow)
    return base


def _draw_cyber_sword(base, cx, cy, length, angle_deg=0.0, glow=True) -> None:
    """Draw a cyberpunk energy blade centered at (cx, cy).

    length is the full sword length in pixels; angle_deg rotates clockwise from vertical.
    """
    ss = 3
    W, H = base.size
    layer = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    ang = math.radians(angle_deg)
    L = length * ss
    CX, CY = cx * ss, cy * ss

    def P(x, y):
        return _rot(CX, CY, x * L, y * L, ang)

    def poly(pts, fill=None, outline=None, width=1.0):
        d.polygon([P(x, y) for x, y in pts], fill=fill, outline=outline, width=max(1, int(width * ss)))

    def line(pts, fill, width):
        d.line([P(x, y) for x, y in pts], fill=fill, width=max(1, int(round(width * ss))), joint="curve")

    if glow:
        halo = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        hd = ImageDraw.Draw(halo)
        for w, a in ((0.10, 35), (0.06, 55), (0.03, 80)):
            hd.polygon([_rot(CX, CY, x * L, y * L, ang) for x, y in
                        ((0, -0.52 - w / 3), (0.078 + w, -0.40), (0.078 + w, 0.10),
                         (-0.078 - w, 0.10), (-0.078 - w, -0.40))],
                       fill=CYAN + (a,))
        layer.alpha_composite(halo)
        d = ImageDraw.Draw(layer)

    hull = [(0, -0.50), (0.070, -0.405), (0.078, -0.36), (0.078, 0.10),
            (-0.078, 0.10), (-0.078, -0.36), (-0.070, -0.405)]
    poly(hull, fill=(70, 86, 118, 255), outline=(170, 190, 225, 255), width=0.6)

    line([(0, -0.485), (0.060, -0.398), (0.066, -0.36), (0.066, 0.095)], CYAN + (255,), 1.5)
    line([(0, -0.485), (-0.060, -0.398), (-0.066, -0.36), (-0.066, 0.095)], CYAN + (255,), 1.5)

    poly([(0, -0.44), (0.040, -0.37), (0.040, 0.09), (-0.040, 0.09), (-0.040, -0.37)],
         fill=(22, 28, 46, 255))

    line([(0, -0.43), (0, 0.085)], MAGENTA + (255,), 2.0)
    line([(0, -0.43), (0, -0.20)], (255, 190, 215, 255), 0.6)
    for i, yy in enumerate((-0.32, -0.22, -0.12, -0.02, 0.06)):
        side = 1 if i % 2 == 0 else -1
        line([(0, yy), (side * 0.030, yy), (side * 0.030, yy + 0.035)], ORANGE + (235,), 0.7)
        nx, ny = P(side * 0.030, yy + 0.035)
        rr = 0.010 * L
        d.ellipse((nx - rr, ny - rr, nx + rr, ny + rr), fill=CYAN + (255,))

    guard = [(-0.20, 0.10), (-0.12, 0.10), (-0.05, 0.15), (0.05, 0.15), (0.12, 0.10),
             (0.20, 0.10), (0.15, 0.19), (0.05, 0.20), (-0.05, 0.20), (-0.15, 0.19)]
    poly(guard, fill=(58, 68, 96, 255), outline=CYAN + (255,), width=0.7)
    for side in (-1, 1):
        line([(side * 0.17, 0.125), (side * 0.135, 0.17)], MAGENTA + (255,), 1.0)
        line([(side * 0.12, 0.13), (side * 0.095, 0.165)], ORANGE + (230,), 0.8)
    ex, ey = P(0, 0.165)
    er = 0.022 * L
    d.ellipse((ex - er, ey - er, ex + er, ey + er), fill=CYAN + (255,))

    poly([(-0.035, 0.20), (0.035, 0.20), (0.030, 0.40), (-0.030, 0.40)],
         fill=(28, 34, 50, 255), outline=(110, 128, 160, 255), width=0.5)
    for yy in (0.245, 0.29, 0.335):
        line([(-0.030, yy), (0.030, yy)], CYAN + (210,), 0.7)

    hexpts = []
    for k in range(6):
        a = math.radians(60 * k - 30)
        hexpts.append((0.058 * math.cos(a), 0.445 + 0.058 * math.sin(a)))
    poly(hexpts, fill=(30, 36, 54, 255), outline=MAGENTA + (255,), width=0.8)
    px, py = P(0, 0.445)
    pr = 0.026 * L
    d.ellipse((px - pr, py - pr, px + pr, py + pr), fill=CYAN + (255,))

    layer = layer.resize((W, H), Image.Resampling.LANCZOS)
    base.paste(layer, (0, 0), layer)


def draw_hud_reticle(base, cx, cy, r, phase=0.22, blips=True) -> None:
    static = _hud_static(tuple(base.size), round(cx, 2), round(cy, 2), round(r, 2))
    base.paste(static, (0, 0), static)
    _hud_dynamic(base, cx, cy, r, phase, blips)


@lru_cache(maxsize=16)
def _hud_static(size, cx, cy, r):
    base = Image.new("RGBA", size, (0, 0, 0, 0))
    _draw_hud_static(base, cx, cy, r)
    return base


def _draw_hud_static(base, cx, cy, r) -> None:
    """Segmented HUD ring with tick marks, rotating scanner arc and data blips."""
    ss = 3
    W, H = base.size
    layer = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    CX, CY, R = cx * ss, cy * ss, r * ss

    def arc(rr, a0, a1, col, w):
        d.arc((CX - rr, CY - rr, CX + rr, CY + rr), a0, a1, fill=col, width=max(1, int(round(w * ss))))

    arc(R, 0, 360, CYAN + (60,), 0.6)
    for a0 in (200, 290, 20, 110):
        arc(R, a0, a0 + 60, CYAN + (225,), 1.4)
    for a0 in (225, 315, 45, 135):
        arc(R * 1.12, a0 - 12, a0 + 12, MAGENTA + (200,), 1.2)
    for k in range(36):
        a = math.radians(k * 10)
        inner = R * (0.90 if k % 3 == 0 else 0.94)
        outer = R * 0.985
        col = CYAN + (170 if k % 3 == 0 else 90,)
        d.line((CX + inner * math.cos(a), CY + inner * math.sin(a),
                CX + outer * math.cos(a), CY + outer * math.sin(a)), fill=col, width=max(1, int(0.6 * ss)))
    hexpts = []
    for k in range(6):
        a = math.radians(60 * k - 30)
        hexpts.append((CX + R * 0.62 * math.cos(a), CY + R * 0.62 * math.sin(a)))
    d.polygon(hexpts, outline=BLUE + (100,))

    layer = layer.resize((W, H), Image.Resampling.LANCZOS)
    base.paste(layer, (0, 0), layer)


def _hud_dynamic(base, cx, cy, r, phase=0.22, blips=True) -> None:
    ss = 3
    W, H = base.size
    layer = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    CX, CY, R = cx * ss, cy * ss, r * ss

    def arc(rr, a0, a1, col, w):
        d.arc((CX - rr, CY - rr, CX + rr, CY + rr), a0, a1, fill=col, width=max(1, int(round(w * ss))))

    ang = -90 + phase * 360
    arc(R * 0.80, ang - 50, ang, MAGENTA + (210,), 1.6)
    a = math.radians(ang)
    d.line((CX, CY, CX + R * 0.80 * math.cos(a), CY + R * 0.80 * math.sin(a)), fill=ORANGE + (220,), width=max(1, int(0.8 * ss)))

    if blips:
        for (bx, by, col, ph) in ((0.55, -0.50, (52, 211, 153), 0.0), (-0.62, 0.38, CYAN, 0.5), (0.66, 0.42, MAGENTA, 0.25)):
            p = 0.5 + 0.5 * math.sin((phase + ph) * math.tau * 2)
            x, y = CX + bx * R, CY + by * R
            gr = (2.2 + 1.6 * p) * ss
            d.ellipse((x - gr, y - gr, x + gr, y + gr), fill=col + (int(50 + 80 * p),))
            br = (1.1 + 0.4 * p) * ss
            d.ellipse((x - br, y - br, x + br, y + br), fill=col + (255,))

    layer = layer.resize((W, H), Image.Resampling.LANCZOS)
    base.paste(layer, (0, 0), layer)
