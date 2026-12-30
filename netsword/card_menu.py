"""Horizontal stacked-card main menu for the 320x170 LCD."""

from __future__ import annotations

import math
import os
import time
from functools import lru_cache
from typing import Any

from PIL import Image, ImageDraw, ImageFont

BG = (9, 12, 21)
HEADER = (16, 20, 33)
TEXT = (241, 245, 249)
MUTED = (164, 176, 196)
DIM = (100, 116, 139)

CAT_COLORS = [
    (56, 189, 248),    # 网络侦测
    (52, 211, 153),    # 网络诊断
    (192, 132, 252),   # 协议调试
    (251, 146, 60),    # 工业协议
]

# sid -> short side label (one character per line), description
SIDE_LABELS = {
    "lan": "扫描",
    "wifi": "无线",
    "netconfig": "配置",
    "ping": "延迟",
    "port": "端口",
    "trace": "路由",
    "dns": "域名",
    "tcp": "收发",
    "http": "网页",
    "serial": "串口",
    "modbus": "读写",
    "s7": "西门子",
}

DESCRIPTIONS = {
    "lan": "设备扫描 · 厂商识别 · 变更记录",
    "wifi": "周边热点 · 信道拥挤 · 实时信号",
    "netconfig": "IP · 掩码 · 网关 · DNS",
    "ping": "ICMP/TCP 延迟与丢包检测",
    "port": "常用端口与自定义范围探测",
    "trace": "逐跳查看网络路径与延迟",
    "dns": "查询 A / AAAA / MX 等记录",
    "tcp": "TCP/UDP 客户端与本机监听",
    "http": "请求耗时 · TLS 证书 · 收藏",
    "serial": "ASCII / HEX 收发与快捷指令",
    "modbus": "FC01-16 点位读写",
    "s7": "DB/M/I/Q 点位读写",
}

NAV_LEFT = ("LEFT", "Z", "z")
NAV_RIGHT = ("RIGHT", "C", "c")


def mix(a, b, t: float):
    return tuple(int(round(a[i] * (1 - t) + b[i] * t)) for i in range(3))


def _is_fallback_char(ch: str) -> bool:
    o = ord(ch)
    return o < 0x3000 and not (0x2010 <= o <= 0x2027 and ch in "–—‘’“”…")


class DeckFont:
    """A CJK font with a Latin fallback for the bundled DroidSansFallback font."""

    def __init__(self, path: str | None, size: int, bold: bool = False):
        self.latin = None
        self.path = path
        if not path:
            self.font = ImageFont.load_default()
            return
        actual = path
        if bold and path.endswith("NotoSansCJK-Regular.ttc"):
            candidate = path.replace("-Regular.ttc", "-Bold.ttc")
            if os.path.exists(candidate):
                actual = candidate
        index = 0
        if "NotoSansCJK" in actual:
            index = 2
        try:
            self.font = ImageFont.truetype(actual, size, index=index)
        except OSError:
            self.font = ImageFont.truetype(path, size)
        self.fake_bold = bold and actual == path
        if "DroidSansFallback" in path:
            from pathlib import Path
            for p in (
                "/usr/share/netsword/fonts/DejaVuSans.ttf",
                str(Path(__file__).resolve().parent.parent / "assets" / "fonts" / "DejaVuSans.ttf"),
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            ):
                if os.path.exists(p):
                    self.latin = ImageFont.truetype(p, size)
                    break

    def runs(self, text: str):
        if self.latin is None:
            return [(text, self.font)]
        out = []
        for ch in text:
            f = self.latin if _is_fallback_char(ch) else self.font
            if out and out[-1][1] is f:
                out[-1] = (out[-1][0] + ch, f)
            else:
                out.append((ch, f))
        return out

    def width(self, text: str) -> float:
        return sum(f.getlength(s) for s, f in self.runs(text))


def _draw_icon(sid: str, color, size: int) -> Image.Image:
    """Draw a custom icon on a 32x32 design grid, supersampled for smooth edges."""
    scale = 4
    n = size * scale
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    k = n / 32.0
    c = tuple(color) + (255,)
    soft = tuple(color) + (90,)

    def p(x, y):
        return (x * k, y * k)

    def box(x0, y0, x1, y1):
        return (x0 * k, y0 * k, x1 * k, y1 * k)

    def w(v=2.0):
        return max(1, int(round(v * k)))

    def line(pts, width=2.0, fill=c):
        d.line([p(x, y) for x, y in pts], fill=fill, width=w(width), joint="curve")
        r = width * k / 2
        for x, y in (pts[0], pts[-1]):
            d.ellipse((x*k-r, y*k-r, x*k+r, y*k+r), fill=fill)

    def circle(x, y, r, fill=None, outline=c, width=2.0):
        d.ellipse(box(x-r, y-r, x+r, y+r), fill=fill, outline=outline, width=w(width))

    def rect(x0, y0, x1, y1, fill=None, radius=2, width=2.0):
        d.rounded_rectangle(box(x0, y0, x1, y1), radius=radius*k, fill=fill, outline=c, width=w(width))

    def arc(x, y, r, a0, a1, width=2.2, fill=c):
        d.arc(box(x-r, y-r, x+r, y+r), a0, a1, fill=fill, width=w(width))

    if sid == "lan":
        circle(16, 16, 13, width=1.8)
        circle(16, 16, 7.5, outline=soft, width=1.8)
        d.pieslice(box(3.5, 3.5, 28.5, 28.5), -90, -30, fill=soft)
        line([(16, 16), (26, 6)], 2)
        circle(16, 16, 2.2, fill=c, outline=None)
        circle(10, 11, 1.8, fill=c, outline=None)
        circle(21, 22, 1.8, fill=c, outline=None)
    elif sid == "wifi":
        arc(16, 26, 21, 222, 318, 2.4)
        arc(16, 26, 14.5, 222, 318, 2.4)
        arc(16, 26, 8, 222, 318, 2.4)
        circle(16, 25, 2.5, fill=c, outline=None)
    elif sid == "netconfig":
        for y, x in ((7, 10), (16, 22), (25, 13)):
            line([(3, y), (29, y)], 1.8, soft)
            line([(3, y), (x-3, y)], 1.8)
            line([(x+3, y), (29, y)], 1.8)
            d.rounded_rectangle(box(x-2.5, y-4, x+2.5, y+4), radius=1.5*k, fill=c)
    elif sid == "ping":
        line([(2, 17), (8, 17), (11, 11), (15, 27), (20, 5), (24, 17), (30, 17)], 2.3)
    elif sid == "port":
        rect(3, 7, 29, 25, radius=3)
        # Three network sockets
        for x in (6.5, 14, 21.5):
            d.polygon([p(x, 11), p(x+4.5, 11), p(x+4.5, 17), p(x+3.3, 17),
                       p(x+3.3, 19.5), p(x+1.2, 19.5), p(x+1.2, 17), p(x, 17)], fill=c)
        for x in (8, 16, 24):
            circle(x, 3.5, 1.1, fill=c, outline=None)
    elif sid == "trace":
        line([(6, 25), (6, 16), (16, 16), (16, 7), (26, 7)], 1.8, soft)
        circle(6, 25, 3.5, width=2)
        circle(16, 16, 3.5, fill=c, outline=None)
        circle(26, 7, 3.5, width=2)
        line([(6, 21), (6, 16), (12, 16)], 1.8)
        line([(20, 16), (20, 7)], 1.8, soft)
        line([(16, 12), (16, 7), (22, 7)], 1.8)
    elif sid == "dns":
        circle(16, 16, 13, width=1.9)
        d.ellipse(box(10, 3, 22, 29), outline=c, width=w(1.7))
        line([(3.5, 16), (28.5, 16)], 1.7)
        line([(6, 9), (26, 9)], 1.4)
        line([(6, 23), (26, 23)], 1.4)
    elif sid == "tcp":
        line([(4, 10), (28, 10)], 2.3)
        line([(22, 4), (28, 10), (22, 16)], 2.3)
        line([(28, 22), (4, 22)], 2.3)
        line([(10, 16), (4, 22), (10, 28)], 2.3)
    elif sid == "http":
        # Curly braces
        left = [(12, 4), (9, 4), (7.5, 5.5), (7.5, 13), (6.5, 15), (4, 16),
                (6.5, 17), (7.5, 19), (7.5, 26.5), (9, 28), (12, 28)]
        line(left, 2.1)
        line([(32-x, y) for x, y in left], 2.1)
        line([(18.5, 8), (13.5, 24)], 2.1)
    elif sid == "serial":
        d.polygon([p(2.5, 8), p(29.5, 8), p(26, 24), p(6, 24)], outline=c, width=w(2))
        for x in (8, 12, 16, 20, 24):
            circle(x, 13, 1.25, fill=c, outline=None)
        for x in (10, 14, 18, 22):
            circle(x, 19, 1.25, fill=c, outline=None)
    elif sid == "modbus":
        for i, y in enumerate((3, 12.5, 22)):
            rect(3, y, 29, y+6.5, radius=1.5, width=1.7)
            d.rectangle(box(5, y+1.7, 10, y+4.8), fill=c)
            for j, x in enumerate((14, 19, 24)):
                if (i + j) % 3 != 1:
                    d.rectangle(box(x, y+2.2, x+2.2, y+4.3), fill=c)
                else:
                    d.rectangle(box(x, y+2.2, x+2.2, y+4.3), fill=soft)
    elif sid == "s7":
        rect(6, 3, 26, 29, radius=2)
        line([(6, 9), (26, 9)], 1.6)
        line([(6, 23), (26, 23)], 1.6)
        for x in (10, 16, 22):
            circle(x, 6, 0.9, fill=c, outline=None)
            d.rectangle(box(x-1, 25, x+1, 27), fill=c)
        # S7 lettering drawn geometrically
        line([(14.5, 12), (10.5, 12), (10, 13.5), (10.5, 15.5), (14, 16.5),
              (14.5, 18.5), (14, 20), (10, 20)], 1.4)
        line([(18, 12), (23, 12), (19.5, 20)], 1.4)
        line([(2.5, 12), (6, 12)], 1.6)
        line([(26, 12), (29.5, 12)], 1.6)
        line([(2.5, 20), (6, 20)], 1.6)
        line([(26, 20), (29.5, 20)], 1.6)
    return im.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def icon(sid: str, color: tuple, size: int) -> Image.Image:
    return _draw_icon(sid, color, size)


class CardMenuMixin:
    def _deck_init(self) -> None:
        if hasattr(self, "_df"):
            return
        from .ui import FONT_CANDIDATES
        path = next((p for p in FONT_CANDIDATES if os.path.exists(p)), None)
        self._df = {
            "brand": DeckFont(path, 12, True),
            "title": DeckFont(path, 17, True),
            "title_small": DeckFont(path, 15, True),
            "body": DeckFont(path, 10),
            "tiny": DeckFont(path, 9),
            "side": DeckFont(path, 10),
            "micro": DeckFont(path, 8),
        }

    def _dt(self, draw, x: float, y: float, text: str, font: str = "body",
            fill=TEXT, align: str = "left") -> None:
        """Draw text vertically centered on y, sharing a baseline across font runs."""
        f = self._df[font]
        text = str(text)
        tw = f.width(text)
        if align == "center":
            x -= tw / 2
        elif align == "right":
            x -= tw
        try:
            ascent, descent = f.font.getmetrics()
            by = y + (ascent - descent) / 2
            if f.latin is not None:
                by = y + f.font.size * 0.36
            for run, ff in f.runs(text):
                draw.text((x, by), run, font=ff, fill=fill, anchor="ls")
                x += ff.getlength(run)
        except (ValueError, AttributeError):
            draw.text((x, y-5), text, font=f.font, fill=fill)

    def _dfit(self, text: str, font: str, max_w: float) -> str:
        text = str(text)
        f = self._df[font]
        if f.width(text) <= max_w:
            return text
        while text and f.width(text + "…") > max_w:
            text = text[:-1]
        return text + "…"

    # ----- navigation -----
    @staticmethod
    def _deck_cards():
        from .ui import MENU_CATEGORIES
        return [
            (ci, ii, cat, item)
            for ci, (cat, items) in enumerate(MENU_CATEGORIES)
            for ii, item in enumerate(items)
        ]

    def _menu_index(self) -> int:
        from .ui import MENU_CATEGORIES
        return sum(len(items) for _, items in MENU_CATEGORIES[:self.menu_cat_idx]) + self.menu_item_idx

    def _set_menu_index(self, idx: int) -> None:
        cards = self._deck_cards()
        ci, ii, _, _ = cards[idx % len(cards)]
        self.menu_cat_idx, self.menu_item_idx = ci, ii

    def _key_menu(self, key: str) -> None:
        from .ui import MENU_CATEGORIES
        if key in ("1", "2", "3", "4"):
            self.menu_cat_idx = int(key) - 1
            self.menu_item_idx = 0
        elif key in NAV_LEFT:
            self._set_menu_index(self._menu_index() - 1)
        elif key in NAV_RIGHT or key == "TAB":
            self._set_menu_index(self._menu_index() + 1)
        elif key in ("UP", "F", "f"):
            self.menu_cat_idx = (self.menu_cat_idx - 1) % len(MENU_CATEGORIES)
            self.menu_item_idx = 0
        elif key in ("DOWN", "X", "x"):
            self.menu_cat_idx = (self.menu_cat_idx + 1) % len(MENU_CATEGORIES)
            self.menu_item_idx = 0
        elif key == "ENTER":
            items = MENU_CATEGORIES[self.menu_cat_idx][1]
            self.push_screen(items[self.menu_item_idx][0])
        elif key == "R":
            self.refresh_interfaces()
            self.toast("已刷新网络接口")

    # ----- live state -----
    def _deck_iface(self) -> dict[str, Any]:
        cur = self.ifaces[self.iface_idx % len(self.ifaces)] if self.ifaces else {}
        if cur.get("ip"):
            return cur
        for it in self.ifaces:
            if it.get("ip"):
                return it
        return {}

    def _deck_context(self, sid: str) -> str:
        if sid == "lan":
            if self.scan_running:
                return "正在扫描局域网…"
            if self.devices:
                new = sum(1 for d in list(self.devices) if d.get("is_new"))
                s = f"上次扫描 {len(self.devices)} 台设备"
                return s + (f" · 新增 {new} 台" if new else "")
            if self.store.scans:
                return f"上次扫描 {len(self.store.scans[-1].get('devices', []))} 台设备"
            return "尚未扫描，进入后开始"
        if sid == "wifi":
            n = len(self.wifi._aps)
            if n:
                return f"已发现 {n} 个 Wi-Fi 热点"
            return "支持 2.4G / 5G 双频分析"
        if sid == "netconfig":
            it = self._deck_iface()
            if not it:
                return "未联网 · 可设置静态 IP"
            address = f"{it['ip']}/{it.get('prefix', 24)}"
            full = f"{it.get('iface', '')}  {address}"
            if hasattr(self, "_df") and self._df["tiny"].width(full) > 142:
                return address
            return full
        if sid == "ping":
            return f"目标 {self.ping_target}"
        if sid == "port":
            return f"目标 {self.port_host}"
        if sid == "trace":
            return f"目标 {self.trace_target}"
        if sid == "dns":
            return f"域名 {self.dns_name}"
        if sid == "tcp":
            return f"{self.tcp_host}:{self.tcp_port}"
        if sid == "http":
            method = self.http_methods[self.http_method_idx]
            return f"{method}  {self.http_url.split('://')[-1]}"
        if sid == "serial":
            name = os.path.basename(str(self.serial_port))
            state = "已打开" if getattr(self.serial_mgr, "is_open", False) else "未打开"
            return f"{name} · {self.serial_baud} · {state}"
        if sid == "modbus":
            lock = "只读" if self.mb_readonly else "可写"
            return f"{len(self.mb_points)} 个点位 · {lock}"
        if sid == "s7":
            lock = "只读" if self.s7_readonly else "可写"
            return f"{self.s7_model} · {lock}"
        return ""

    # ----- drawing -----
    def _deck_header(self, draw, idx: int) -> None:
        from . import APP_DISPLAY_ZH
        cards = self._deck_cards()
        ci, _, cat, _ = cards[idx]
        col = CAT_COLORS[ci]
        draw.rectangle((0, 0, 319, 17), fill=HEADER)
        draw.line((0, 17, 319, 17), fill=(39, 47, 68))
        self._dt(draw, 6, 8.5, APP_DISPLAY_ZH, "brand", (249, 115, 22))

        x = 35
        cw = self._df["tiny"].width(cat)
        draw.rounded_rectangle((x, 2, int(x + cw + 17), 14), radius=6, fill=mix(HEADER, col, 0.16))
        draw.ellipse((x + 5, 6, x + 9, 10), fill=col)
        self._dt(draw, x + 12, 8.5, cat, "tiny", col)

        pos = f"{idx+1:02d}/{len(cards):02d}"
        self._dt(draw, 314, 8.5, pos, "tiny", TEXT, "right")
        rx = 314 - self._df["tiny"].width(pos) - 7
        web = f":{self.web_port}"
        web_on = bool(getattr(self.web_srv, "running", False)) or self.preview
        self._dt(draw, rx, 8.5, web, "tiny", (52, 211, 153) if web_on else DIM, "right")
        rx -= self._df["tiny"].width(web) + 7
        it = self._deck_iface()
        ip = str(it.get("ip") or "未联网")
        left_end = x + cw + 17 + 5
        self._dt(draw, rx, 8.5, self._dfit(ip, "tiny", rx-left_end), "tiny",
                 MUTED if it else (245, 158, 11), "right")

    def _deck_footer(self, draw, idx: int) -> None:
        cards = self._deck_cards()
        draw.rectangle((0, 152, 319, 169), fill=HEADER)
        draw.line((0, 152, 319, 152), fill=(39, 47, 68))

        # Twelve compact dots grouped by category.
        widths = []
        for i in range(len(cards)):
            widths.append(7 if i == idx else 3)

        if self.toast_msg and time.monotonic() < self.toast_until:
            col = CAT_COLORS[cards[idx][0]]
            msg = self._dfit(self.toast_msg, "body", 220)
            tw = int(self._df["body"].width(msg))
            x0 = (320 - tw - 22) // 2
            draw.rounded_rectangle((x0, 154, x0 + tw + 22, 168), radius=5,
                                   fill=mix(HEADER, col, 0.18), outline=mix(HEADER, col, 0.75))
            self._dt(draw, 160, 161, msg, "body", TEXT, "center")
            return

        x = 5
        y = 161
        for i, (ci, _, _, _) in enumerate(cards):
            if i and cards[i-1][0] != ci:
                x += 2
            col = CAT_COLORS[ci]
            if i == idx:
                draw.rounded_rectangle((x, y-2, x+6, y+1), radius=1, fill=mix(col, (255, 255, 255), 0.25))
                x += 9
            else:
                draw.ellipse((x, y-1, x+2, y+1), fill=mix(HEADER, col, 0.65))
                x += 5

        avail = 316 - (x + 4)
        options = [
            "←→/ZC 选卡片  1-4/↑↓ 切分组  Enter 进入  长按Esc退出",
            "←→/ZC选卡  1-4/↑↓切组  Enter进入  长按Esc退出",
            "←→选卡 1-4/↑↓切组 Enter进入 长按Esc",
        ]
        chosen = next((h for h in options if self._df["tiny"].width(h) <= avail), options[-1])
        self._dt(draw, 315, 161, self._dfit(chosen, "tiny", avail), "tiny", (182, 193, 211), "right")

    @staticmethod
    def _deck_box(pos: float):
        """Return card bounds and height for a signed relative position."""
        # (outer distance from screen centre, inner distance from centre, height)
        # Inner distance is measured toward the opposite side; smaller means closer to centre.
        stops = [
            (0.0, 85.0, -85.0, 118.0),
            (1.0, 116.0, -10.0, 98.0),
            (2.0, 138.0, 30.0, 82.0),
            (3.0, 153.0, 65.0, 66.0),
            (4.0, 168.0, 100.0, 54.0),
        ]
        a = abs(pos)
        if a >= 4:
            outer, inner, h = stops[-1][1:]
        else:
            i = int(a)
            t = a - i
            s0, s1 = stops[i], stops[i+1]
            outer = s0[1] + (s1[1]-s0[1]) * t
            inner = s0[2] + (s1[2]-s0[2]) * t
            h = s0[3] + (s1[3]-s0[3]) * t
        cy = 84
        y0 = int(round(cy - h / 2))
        y1 = y0 + int(round(h)) - 1
        # Mirror around x=159.5. Half-open intervals [left, right).
        if pos >= 0:
            left = 160 + inner
            right = 160 + outer
        else:
            left = 160 - outer
            right = 160 - inner
        return int(round(left)), y0, int(round(right)) - 1, y1

    def _draw_center_card(self, idx: int) -> Image.Image:
        cards = self._deck_cards()
        ci, _, cat, (sid, title, _, badge) = cards[idx]
        col = CAT_COLORS[ci]
        cw, ch = 170, 118
        fill = (27, 35, 53)
        card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))

        # Slight vertical gradient inside the focused card.
        grad = Image.new("RGBA", (cw, ch))
        gd = ImageDraw.Draw(grad)
        top = mix(fill, col, 0.13)
        for y in range(ch):
            t = min(1.0, y / 65.0)
            gd.line((0, y, cw, y), fill=mix(top, fill, t) + (255,))
        mask = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, cw-1, ch-1), radius=8, fill=255)
        card.paste(grad, (0, 0), mask)
        d = ImageDraw.Draw(card)
        d.rounded_rectangle((0, 0, cw-1, ch-1), radius=8, outline=col + (255,), width=2)

        # Subtle accent bar centered along the top inside edge.
        d.rounded_rectangle((65, 4, 104, 5), radius=1, fill=mix(col, (255, 255, 255), 0.2) + (255,))

        # Category pill and feature badge.
        tag_w = int(math.ceil(self._df["tiny"].width(cat))) + 12
        d.rounded_rectangle((9, 9, 9 + tag_w, 22), radius=6, fill=mix(fill, col, 0.20) + (255,))
        self._dt(d, 9 + tag_w/2, 15.5, cat, "tiny", col, "center")

        fixed = {"modbus": str(self.mb_port), "s7": str(self.s7_port), "serial": "UART"}
        fb = fixed.get(sid, badge)
        self._dt(d, cw-10, 15.5, fb, "tiny", (190, 201, 218), "right")

        # Icon tile above the title would take too much vertical room; use an
        # icon-and-title row for shorter titles, otherwise stack centrally.
        title_font = "title"
        tw = self._df[title_font].width(title)
        icon_size = 29

        # Centered icon tile + title stacked gives every card the same rhythm.
        # Combine icon and title horizontally when both fit comfortably.
        if tw + icon_size + 8 + 8 <= cw - 16:
            group = 36 + 8 + tw
            gx = (cw - group) / 2
            ix = int(round(gx))
            d.rounded_rectangle((ix, 29, ix+35, 64), radius=8,
                                fill=mix(fill, col, 0.13)+(255,),
                                outline=mix(fill, col, 0.38)+(255,))
            ic = icon(sid, tuple(col), icon_size)
            card.alpha_composite(ic, (ix + 4, 33))
            self._dt(d, ix + 44, 46.5, title, title_font, TEXT)
        else:
            # Two-part layout with slightly smaller icon.
            icon_size = 27
            if tw + 30 + 6 > cw - 14:
                title_font = "title_small"
                tw = self._df[title_font].width(title)
            group = 30 + 6 + tw
            gx = (cw-group)/2
            ix = int(round(gx))
            d.rounded_rectangle((ix, 30, ix+29, 62), radius=7,
                                fill=mix(fill, col, 0.13)+(255,),
                                outline=mix(fill, col, 0.38)+(255,))
            card.alpha_composite(icon(sid, tuple(col), icon_size), (ix+2, 33))
            self._dt(d, ix+36, 46.5, self._dfit(title, title_font, cw-14-36), title_font, TEXT)

        d.line((12, 72, cw-13, 72), fill=mix(fill, (148, 163, 184), 0.20)+(255,))
        desc = self._dfit(DESCRIPTIONS.get(sid, ""), "body", cw-18)
        self._dt(d, cw/2, 84, desc, "body", (203, 213, 225), "center")

        ctx = self._deck_context(sid)
        cf = "body" if self._df["body"].width(ctx) <= cw-26 else "tiny"
        d.rounded_rectangle((9, 95, cw-10, 110), radius=5, fill=(16, 22, 36)+(255,))
        self._dt(d, cw/2, 102.5, self._dfit(ctx, cf, cw-28), cf, col, "center")
        return card

    def _draw_side_card(self, img: Image.Image, idx: int, pos: float, visible_override=None) -> None:
        cards = self._deck_cards()
        ci, _, _, (sid, _, _, _) = cards[idx]
        base_col = CAT_COLORS[ci]
        a = abs(pos)
        light = max(0.34, 1.0 - 0.20 * a)
        col = mix(BG, base_col, light)
        fill = mix(BG, (25, 32, 49), max(0.55, 1.0 - 0.12*a))
        border = mix(BG, mix((75, 88, 116), base_col, 0.35), max(0.45, 1.05-0.16*a))
        x0, y0, x1, y1 = self._deck_box(pos)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((x0, y0, x1, y1), radius=6, fill=fill, outline=border)

        side = -1 if pos < 0 else 1
        if side < 0:
            d.rounded_rectangle((x0+3, y0+9, x0+5, y1-9), radius=1, fill=col)
            outer = x0
        else:
            d.rounded_rectangle((x1-5, y0+9, x1-3, y1-9), radius=1, fill=col)
            outer = x1

        # Determine the visible width from the next card closer to the centre.
        depth = int(round(a))
        if depth <= 1:
            vis = 31
        elif depth == 2:
            vis = 22
        else:
            vis = 15

        # Centre of the exposed area, excluding the stripe.
        inset = 7 + (vis - 7) / 2
        cx = int(round(outer + inset if side < 0 else outer - inset))

        if depth == 1:
            ic = icon(sid, tuple(col), 17)
            img.paste(ic, (cx-8, 49), ic)
            label = SIDE_LABELS.get(sid, "")
            for j, ch in enumerate(label):
                self._dt(d, cx, 78 + j*14, ch, "side", mix(BG, TEXT, 0.84), "center")
        elif depth == 2:
            ic = icon(sid, tuple(col), 13)
            img.paste(ic, (cx-6, 62), ic)
            label = SIDE_LABELS.get(sid, "")[:1]
            self._dt(d, cx, 91, label, "tiny", mix(BG, TEXT, 0.60), "center")
        else:
            # Outermost card: a small numeric cue.
            num = f"{idx+1}"
            self._dt(d, cx, 84, num, "micro", mix(BG, TEXT, 0.48), "center")

    def _draw_deck(self, img: Image.Image, offset: float = 0.0) -> None:
        self._deck_init()
        cards = self._deck_cards()
        n = len(cards)
        idx = self._menu_index() % n
        d = ImageDraw.Draw(img)
        col = CAT_COLORS[cards[idx][0]]

        draw_order = []
        for k in range(-4, 5):
            p = k + offset
            if k and abs(p) <= 3.5:
                draw_order.append((p, (idx+k) % n))
        draw_order.sort(key=lambda v: abs(v[0]), reverse=True)

        for p, card_idx in draw_order:
            if abs(p) < 0.65:
                # Outgoing focused card keeps its content while sliding behind.
                previous = self._draw_center_card(card_idx)
                img.paste(previous, (int(round(75 + p * 39)), 25), previous)
            else:
                self._draw_side_card(img, card_idx, p)

        # The expanded, focused card is always on top.
        x0 = 75 + int(round(offset * 60))
        x1 = x0 + 169
        y0, y1 = 25, 142
        for spread, amount in ((3, 0.10), (2, 0.18), (1, 0.30)):
            d.rounded_rectangle((x0-spread, y0-spread, x1+spread, y1+spread),
                                radius=8+spread, outline=mix(BG, col, amount))
        d.rounded_rectangle((x0+1, y1+1, x1-1, y1+3), radius=2, fill=(4, 6, 12))
        card = self._draw_center_card(idx)
        img.paste(card, (x0, y0), card)

    def _draw_card_menu(self, draw, offset: float = 0.0) -> None:
        self._deck_init()
        img = draw._image
        idx = self._menu_index()
        self._deck_header(draw, idx)
        self._draw_deck(img, offset)
        self._deck_footer(draw, idx)

    def _animate_menu(self, fb, kb, direction: int) -> None:
        """Three quick slide frames; the main loop draws the resting frame."""
        if time.monotonic() < getattr(self, "_deck_anim_retry", 0.0):
            return
        start = time.monotonic()
        for i, progress in enumerate((0.40, 0.68, 0.87)):
            if kb.has_pending(text_mode=self.edit_active):
                return
            frame_start = time.monotonic()
            if frame_start-start > 0.075:
                self._deck_anim_retry = frame_start + 5.0
                return
            fb.blit_pil(self.render(deck_offset=direction * (1.0-progress)))
            now = time.monotonic()
            if now-frame_start > 0.035:
                # Slow device: return immediately and pause animations briefly.
                self._deck_anim_retry = now + 5.0
                return
            target = start + (i+1) * 0.026
            while time.monotonic() < target:
                if kb.has_pending(text_mode=self.edit_active):
                    return
                time.sleep(min(0.004, max(0.0, target-time.monotonic())))
