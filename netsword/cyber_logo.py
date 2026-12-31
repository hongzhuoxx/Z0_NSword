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


# ---- network graph (LAN topology) behind the sword ---------------------------
# Node positions in units of the HUD radius, relative to the ring centre.
NET_NODES = [
    (-1.22, -0.62, CYAN, 1.0),
    (-1.34, 0.28, (52, 211, 153), 0.9),
    (-0.92, 1.02, CYAN, 0.8),
    (1.22, -0.62, MAGENTA, 1.0),
    (1.34, 0.28, CYAN, 0.9),
    (0.92, 1.02, (52, 211, 153), 0.8),
    (0.0, -1.27, MAGENTA, 0.9),
    (-0.62, -1.22, CYAN, 0.7),
    (0.62, -1.22, CYAN, 0.7),
]
NET_LINKS = [(0, 1), (1, 2), (3, 4), (4, 5), (6, 7), (6, 8), (7, 0), (8, 3), (2, 5),
             (0, 6), (3, 6)]


def draw_network_graph(base, cx, cy, r, phase=0.22, animate=True, scale=1.0) -> None:
    """Glowing node-link network around the HUD ring; pulses travel along links."""
    ss = 3
    W, H = base.size
    layer = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    R = r * ss * scale
    CX, CY = cx * ss, cy * ss

    def P(i):
        x, y, _, _ = NET_NODES[i]
        return CX + x * R, CY + y * R

    for a, b in NET_LINKS:
        d.line((*P(a), *P(b)), fill=CYAN + (235,), width=max(1, int(round(1.7 * ss * scale))))
    # spokes from outer nodes toward the ring (circuit traces into the core)
    for i in (0, 1, 3, 4, 6):
        x, y = P(i)
        vx, vy = x - CX, y - CY
        n = math.hypot(vx, vy) or 1
        d.line((x, y, CX + vx / n * R * 1.0, CY + vy / n * R * 1.0), fill=MAGENTA + (170,),
               width=max(1, int(round(1.0 * ss * scale))))

    if animate:
        for k, (a, b) in enumerate(NET_LINKS):
            t = (phase * 2 + k * 0.37) % 1.0
            (x0, y0), (x1, y1) = P(a), P(b)
            px, py = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
            pr = 1.9 * ss * scale
            d.ellipse((px - pr, py - pr, px + pr, py + pr), fill=(255, 255, 255, 230))

    for i, (x, y, col, sz) in enumerate(NET_NODES):
        px, py = P(i)
        pulse = 0.5 + 0.5 * math.sin((phase + i * 0.13) * math.tau) if animate else 0.6
        gr = (6.4 + 1.6 * pulse) * ss * sz * scale
        d.ellipse((px - gr, py - gr, px + gr, py + gr), fill=col + (int(45 + 40 * pulse),))
        nr = 4.2 * ss * sz * scale
        d.ellipse((px - nr, py - nr, px + nr, py + nr), fill=(10, 16, 30, 255), outline=col + (255,),
                  width=max(1, int(round(1.0 * ss * scale))))
        cr = 1.6 * ss * sz * scale
        d.ellipse((px - cr, py - cr, px + cr, py + cr), fill=col + (255,))

    layer = layer.resize((W, H), Image.Resampling.LANCZOS)
    base.paste(layer, (0, 0), layer)


def draw_wifi_arcs(base, cx, cy, r, phase=0.22) -> None:
    """Small Wi-Fi signal symbols (dot + upward arcs) beside the ring."""
    ss = 3
    W, H = base.size
    layer = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    R = r * ss
    for sx in (-1, 1):
        ox, oy = cx * ss + sx * R * 1.30, cy * ss + R * 0.98
        for k, rr in enumerate((0.13, 0.25, 0.37)):
            rad = rr * R
            d.arc((ox - rad, oy - rad, ox + rad, oy + rad), 215, 325, fill=CYAN + (235 - 35 * k,),
                  width=max(1, int(1.3 * ss)))
        dot = 2.0 * ss
        d.ellipse((ox - dot, oy - dot, ox + dot, oy + dot), fill=MAGENTA + (255,))
    layer = layer.resize((W, H), Image.Resampling.LANCZOS)
    base.paste(layer, (0, 0), layer)
