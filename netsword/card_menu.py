"""CD-rack main menu (left expanded card + uniform slanted cases) for the 320x170 LCD."""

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

HOME_COLOR = (244, 63, 94)
RACK_COLORS = [
    (56, 189, 248),    # 网络侦测
    (52, 211, 153),    # 网络诊断
    (167, 139, 250),   # 协议调试
    (245, 158, 11),    # 工业协议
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
            "cat": DeckFont(path, 10),
            "sub": DeckFont(path, 11),
        }

    def _dt(self, draw, x: float, y: float, text: str, font: str = "body",
            fill=TEXT, align: str = "left") -> None:
        """Draw text vertically centered on y, sharing a baseline across font runs."""
        from . import i18n
        f = self._df[font]
        text = i18n.tr(str(text))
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
        from . import i18n
        text = i18n.tr(str(text))
        f = self._df[font]
        if f.width(text) <= max_w:
            return text
        while text and f.width(text + "…") > max_w:
            text = text[:-1]
        return text + "…"


    # ----- navigation (13 cards: #1 logo + 12 tools) -----
    @staticmethod
    def _deck_cards():
        from .ui import MENU_CATEGORIES
        cards = [(-1, 0, "动态首页", ("home_logo", "Z0_NSword", "", "01"))]
        for ci, (cat, items) in enumerate(MENU_CATEGORIES):
            for ii, item in enumerate(items):
                cards.append((ci, ii, cat, item))
        return cards

    def _menu_index(self) -> int:
        return int(getattr(self, "menu_deck_idx", 0)) % 13

    def _set_menu_index(self, idx: int) -> None:
        cards = self._deck_cards()
        idx %= len(cards)
        self.menu_deck_idx = idx
        ci, ii, _, _ = cards[idx]
        if ci >= 0:
            self.menu_cat_idx, self.menu_item_idx = ci, ii

    def _menu_sid(self) -> str:
        return self._deck_cards()[self._menu_index()][3][0]

    def _category_first(self, group: int) -> int:
        """group 0 = logo card, 1..4 = tool categories. Returns deck index."""
        if group <= 0:
            return 0
        idx = 1
        from .ui import MENU_CATEGORIES
        for ci, (_, items) in enumerate(MENU_CATEGORIES):
            if ci == group - 1:
                return idx
            idx += len(items)
        return 0

    def _menu_group(self) -> int:
        return self._deck_cards()[self._menu_index()][0] + 1

    def toggle_language(self) -> str:
        from . import i18n
        new = "en" if self.lang == "zh" else "zh"
        self.set_language(new, persist=not self.preview)
        self.toast("Language: English" if new == "en" else "语言：中文", 1.5)
        return new

    def set_language(self, lang: str, persist: bool = True) -> str:
        from . import i18n
        lang = "en" if lang == "en" else "zh"
        self.lang = lang
        i18n.set_lang(lang)
        if persist:
            try:
                self.store.state["lang"] = lang
                self.store.save()
            except Exception:
                pass
        return lang

    def _key_menu(self, key: str) -> None:
        idx = self._menu_index()
        if key in ("1", "2", "3", "4"):
            self._set_menu_index(self._category_first(int(key)))
        elif key == "0":
            self._set_menu_index(0)
        elif key in NAV_LEFT:
            self._set_menu_index(idx - 1)
        elif key in NAV_RIGHT or key == "TAB":
            self._set_menu_index(idx + 1)
        elif key in ("UP", "F", "f"):
            self._set_menu_index(self._category_first((self._menu_group() - 1) % 5))
        elif key in ("DOWN", "X", "x"):
            self._set_menu_index(self._category_first((self._menu_group() + 1) % 5))
        elif key in ("ENTER", "SPACE"):
            if idx == 0:
                if key == "ENTER" or key == "SPACE":
                    self.toggle_language()
            else:
                self.push_screen(self._menu_sid())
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

    def _logo_phase(self, phase: float | None) -> float:
        if phase is not None:
            return float(phase) % 1.0
        if self.preview:
            return 0.22
        return (time.monotonic() / 4.8) % 1.0

    # ----- drawing helpers -----
    def _top_text(self, draw, x, y, text, font="body", fill=TEXT, align="left"):
        """Draw text with top-left y (mockup coordinates)."""
        f = self._df[font]
        text = str(text)
        tw = f.width(text)
        if align == "center":
            x -= tw / 2
        elif align == "right":
            x -= tw
        for run, ff in f.runs(text):
            draw.text((x, y), run, font=ff, fill=fill)
            x += ff.getlength(run)
        return tw

    def _draw_menu_bg(self, img) -> None:
        d = ImageDraw.Draw(img)
        for y in range(170):
            t = y / 170
            d.line([(0, y), (320, y)], fill=mix((10, 13, 22), (18, 22, 34), t))
        d.line([(0, 148), (320, 148)], fill=(42, 52, 76), width=1)
        for y in range(149, 170):
            t = (y - 149) / (170 - 149)
            d.line([(0, y), (320, y)], fill=mix((16, 20, 32), (8, 10, 16), t))

    def _menu_accent(self, ci: int):
        return HOME_COLOR if ci < 0 else RACK_COLORS[ci]

    def _deck_header(self, draw, idx: int) -> None:
        from . import i18n
        lang = self.lang
        cards = self._deck_cards()
        ci, _, cat, _ = cards[idx]
        col = self._menu_accent(ci)
        draw.rectangle((0, 0, 319, 18), fill=(14, 18, 29))
        draw.line((0, 18, 319, 18), fill=(34, 42, 62))
        brand = "网剑" if lang == "zh" else "Z0_NSword"
        self._top_text(draw, 6, 2, brand, "brand", (240, 244, 255))
        px = 38 if lang == "zh" else 6 + int(self._df["brand"].width(brand)) + 8
        label = i18n.cat_label(ci, lang)
        pw = int(self._df["cat"].width(label)) + 10
        draw.rounded_rectangle((px, 3, px + pw, 16), radius=4,
                               fill=mix((16, 20, 30), col, 0.25), outline=col)
        self._top_text(draw, px + 5, 3, label, "cat", col)

        pos = f"{idx+1:02d}/{len(cards):02d}"
        self._top_text(draw, 314, 3, pos, "cat", (210, 220, 240), "right")
        rx = 314 - self._df["cat"].width(pos) - 6
        web = f":{self.web_port}"
        web_on = bool(getattr(self.web_srv, "running", False)) or self.preview
        self._top_text(draw, rx, 3, web, "cat", (52, 211, 153) if web_on else DIM, "right")
        rx -= self._df["cat"].width(web) + 6
        it = self._deck_iface()
        ip = str(it.get("ip") or ("未联网" if lang == "zh" else "Offline"))
        left_end = px + pw + 5
        self._top_text(draw, rx, 3, self._dfit(ip, "cat", rx - left_end), "cat",
                       (138, 152, 180) if it else (245, 158, 11), "right")

    def _deck_footer(self, draw, idx: int) -> None:
        from . import i18n
        lang = self.lang
        cards = self._deck_cards()
        if self.toast_msg and time.monotonic() < self.toast_until:
            col = self._menu_accent(cards[idx][0])
            msg = i18n.tr(self.toast_msg, lang)
            msg = self._dfit(msg, "body", 220)
            tw = int(self._df["body"].width(msg))
            x0 = (320 - tw - 22) // 2
            draw.rounded_rectangle((x0, 153, x0 + tw + 22, 168), radius=5,
                                   fill=mix((11, 14, 22), col, 0.18), outline=mix((11, 14, 22), col, 0.75))
            self._dt(draw, 160, 160.5, msg, "body", TEXT, "center")
            return

        dx = 8
        for i, (ci, _, _, _) in enumerate(cards):
            col = self._menu_accent(ci)
            if i == idx:
                draw.rounded_rectangle((dx, 159, dx + 10, 163), radius=2, fill=col)
                dx += 13
            else:
                draw.ellipse((dx, 160, dx + 3, 163), fill=mix((25, 30, 44), col, 0.45))
                dx += 6
        if idx == 0:
            hints = (["←→翻卡 Enter切语言 长按Esc退", "←→翻卡 Enter切语言"] if lang == "zh"
                     else ["←→ Cards  Enter Language  Hold Esc Exit", "←→ Cards Enter Language"])
        else:
            hints = (["←→翻卡 ↑↓切组 Enter进入", "←→翻卡 Enter进入"] if lang == "zh"
                     else ["←→ Cards  ↑↓ Group  Enter Open", "←→ Cards  Enter Open"])
        avail = 316 - (dx + 6)
        chosen = next((h for h in hints if self._df["cat"].width(h) <= avail), hints[-1])
        self._top_text(draw, 315, 155, self._dfit(chosen, "cat", avail), "cat", (145, 158, 185), "right")

    def _draw_slanted_case(self, img, x_front, y_top, h, depth_w, slant_y, accent,
                           short_title, badge, dim=0.0) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        spine_w = 5
        base_face = mix((27, 33, 51), (18, 22, 35), dim)
        spine_col = mix(accent, (26, 30, 44), dim * 0.35)
        border_col = mix(accent, (62, 74, 100), 0.45 + dim * 0.25)
        d.polygon([
            (x_front - 4, y_top + 3),
            (x_front, y_top),
            (x_front, y_top + h),
            (x_front - 4, y_top + h + 2),
        ], fill=(0, 0, 0, 105))
        p_tl = (x_front + spine_w, y_top)
        p_tr = (x_front + spine_w + depth_w, y_top + slant_y)
        p_br = (x_front + spine_w + depth_w, y_top + h - slant_y)
        p_bl = (x_front + spine_w, y_top + h)
        d.polygon([p_tl, p_tr, p_br, p_bl], fill=base_face + (255,), outline=border_col + (255,))
        sheen_top = (x_front + spine_w + 2, y_top + 3)
        sheen_tr = (x_front + spine_w + int(depth_w * 0.58), y_top + int(slant_y * 0.58) + 2)
        sheen_bl = (x_front + spine_w + 2, y_top + int(h * 0.45))
        d.polygon([sheen_top, sheen_tr, sheen_bl], fill=(255, 255, 255, int(20 * (1 - dim * 0.4))))
        d.rectangle([x_front, y_top, x_front + spine_w, y_top + h], fill=spine_col + (255,))
        d.line([(x_front + spine_w, y_top + 1), (x_front + spine_w, y_top + h - 1)], fill=(255, 255, 255, 65))
        d.line([p_tl, p_tr], fill=mix(accent, (255, 255, 255), 0.25) + (255,), width=2)

        tx = x_front + spine_w + 3
        ty = y_top + 11
        txt_col = mix((232, 238, 252), (165, 176, 200), dim)
        chars = list(short_title[:4])
        # Latin labels: draw rotated? Mockup uses vertical stacked chars. For Latin,
        # stack letters vertically too, centered in the face.
        face_cx = x_front + spine_w + depth_w / 2 + 1
        step = 15 if len(chars) <= 4 else 12
        for ch in chars:
            if ord(ch) < 0x3000:
                self._top_text(d, face_cx, ty - 1, ch, "cat", txt_col, "center")
            else:
                self._top_text(d, tx, ty, ch, "cat", txt_col)
            ty += step
        bcol = mix(accent, (150, 162, 185), dim * 0.6)
        if ord(badge[:1] or "0") < 0x3000 and len(badge) >= 3:
            self._top_text(d, face_cx, y_top + h - 19, badge, "micro", bcol, "center")
        else:
            self._top_text(d, tx, y_top + h - 19, badge, "micro", bcol)

    def _draw_rack(self, img, idx: int, offset: float = 0.0) -> None:
        from . import i18n
        cards = self._deck_cards()
        n = len(cards)
        y_t, h, dw, sy = 24, 121, 18, 8
        xs = [190, 216, 242, 268, 294]
        dims = [0.04, 0.14, 0.24, 0.34, 0.44]
        shift = int(round(offset * 10))
        for k in range(len(xs) - 1, -1, -1):
            c_idx = (idx + 1 + k) % n
            ci, _, _, (sid, _, _, _) = cards[c_idx]
            short_t, badge = i18n.rack_label(sid, c_idx, self.lang)
            self._draw_slanted_case(img, xs[k] + shift, y_t, h, dw, sy,
                                    self._menu_accent(ci), short_t, badge, dim=dims[k])

    def _draw_sword_radar_logo(self, img, cx, cy, r, phase) -> None:
        """Animated version of the circular desktop emblem."""
        from .cyber_logo import draw_animated_circular_emblem
        draw_animated_circular_emblem(img, cx, cy, int(r), phase)

    def _draw_lang_pill(self, d, x1, y0, accent) -> None:
        active_zh = self.lang == "zh"
        bx = x1 - 62
        d.rounded_rectangle([bx, y0 + 12, x1 - 8, y0 + 27], radius=5, fill=(14, 18, 28, 255), outline=(72, 86, 118, 255))
        if active_zh:
            d.rounded_rectangle([bx + 1, y0 + 13, bx + 27, y0 + 26], radius=4, fill=accent + (255,))
        else:
            d.rounded_rectangle([bx + 26, y0 + 13, x1 - 9, y0 + 26], radius=4, fill=accent + (255,))
        self._top_text(d, bx + 7, y0 + 13, "中", "cat", (15, 18, 28) if active_zh else (140, 154, 182))
        self._top_text(d, bx + 32, y0 + 13, "EN", "cat", (140, 154, 182) if active_zh else (15, 18, 28))

    def _logo_lines(self):
        if self.lang == "zh":
            return "动态首页", "Z0_NSword", "网剑 · 口袋工具箱", [
                ("v0.2.10  12 项专业工具", (251, 146, 60)),
                ("Enter 切换中英文", (130, 220, 180)),
                ("←→ 翻阅右侧卡片", (145, 160, 190)),
            ]
        return "Home", "Z0_NSword", "NSword Pocket Toolbox", [
            ("v0.2.10  12 pro tools", (251, 146, 60)),
            ("Enter: language", (130, 220, 180)),
            ("←→  browse cards", (145, 160, 190)),
        ]

    def _tool_lines(self, sid: str):
        from . import i18n
        lang = self.lang
        lines = []
        if sid == "lan":
            if self.scan_running:
                lines.append(("正在扫描局域网…" if lang == "zh" else "Scanning LAN…", (56, 189, 248)))
            elif self.devices:
                new = sum(1 for dv in list(self.devices) if dv.get("is_new"))
                s = f"上次 {len(self.devices)} 台设备" if lang == "zh" else f"Last scan: {len(self.devices)} devices"
                lines.append((s, (125, 211, 252)))
                if new:
                    lines.append((f"新增 {new} 台" if lang == "zh" else f"{new} new / unknown", (251, 146, 60)))
            else:
                lines.append(("尚未扫描，进入后开始" if lang == "zh" else "Not scanned yet", (125, 211, 252)))
            lines.append(("厂商识别 · 新设备高亮" if lang == "zh" else "Vendors · new devices", (165, 180, 208)))
        elif sid == "wifi":
            n = len(self.wifi._aps)
            if n:
                lines.append((f"已发现 {n} 个热点" if lang == "zh" else f"{n} networks found", (125, 211, 252)))
            else:
                lines.append(("支持 2.4G / 5G 双频" if lang == "zh" else "2.4G / 5G dual band", (125, 211, 252)))
            lines.append(("信道拥挤 · 实时信号" if lang == "zh" else "Channels · signal", (165, 180, 208)))
        elif sid == "netconfig":
            it = self._deck_iface()
            if not it:
                lines.append(("未联网 · 可设静态 IP" if lang == "zh" else "Offline · static IP OK", (245, 190, 90)))
            else:
                lines.append((f"{it.get('iface', '')}  {it['ip']}/{it.get('prefix', 24)}", (125, 211, 252)))
            lines.append(("DHCP / 静态 · 网关" if lang == "zh" else "DHCP / static · GW", (165, 180, 208)))
            lines.append(("应用前二次确认" if lang == "zh" else "Confirm before apply", (52, 211, 153)))
        elif sid == "ping":
            lines.append((f"目标 {self.ping_target}" if lang == "zh" else f"Target {self.ping_target}", (125, 211, 252)))
            lines.append(("ICMP/TCP · 抖动丢包" if lang == "zh" else "ICMP/TCP · jitter", (165, 180, 208)))
        elif sid == "port":
            lines.append((f"目标 {self.port_host}" if lang == "zh" else f"Target {self.port_host}", (125, 211, 252)))
            lines.append(("常用端口 · 自定义范围" if lang == "zh" else "Presets · ranges", (165, 180, 208)))
        elif sid == "trace":
            lines.append((f"目标 {self.trace_target}" if lang == "zh" else f"Target {self.trace_target}", (125, 211, 252)))
            lines.append(("非 root 逐跳路径" if lang == "zh" else "Non-root hops", (165, 180, 208)))
        elif sid == "dns":
            lines.append((f"域名 {self.dns_name}" if lang == "zh" else f"Name {self.dns_name}", (125, 211, 252)))
            lines.append(("A / AAAA / MX / TXT" , (165, 180, 208)))
        elif sid == "tcp":
            lines.append((f"{self.tcp_host}:{self.tcp_port}", (125, 211, 252)))
            lines.append(("客户端 · 本机监听" if lang == "zh" else "Client · listen", (165, 180, 208)))
        elif sid == "http":
            method = self.http_methods[self.http_method_idx]
            lines.append((f"{method}  {self.http_url.split('://')[-1]}", (125, 211, 252)))
            lines.append(("耗时分解 · TLS 证书" if lang == "zh" else "Timing · TLS cert", (165, 180, 208)))
        elif sid == "serial":
            name = os.path.basename(str(self.serial_port)) or ("无串口" if lang == "zh" else "no port")
            opened = getattr(self.serial_mgr, "is_open", False)
            state = ("已打开" if opened else "未打开") if lang == "zh" else ("open" if opened else "closed")
            lines.append((f"{name} · {self.serial_baud}", (125, 211, 252)))
            lines.append((f"ASCII / HEX · {state}", (165, 180, 208)))
        elif sid == "modbus":
            lock = ("只读" if self.mb_readonly else "可写") if lang == "zh" else ("read-only" if self.mb_readonly else "writable")
            lines.append((f"端口 {self.mb_port} · FC01-16" if lang == "zh" else f"Port {self.mb_port} · FC01-16", (245, 190, 90)))
            lines.append(("支持4种字节序" if lang == "zh" else "4 byte orders", (180, 195, 220)))
            lines.append((("默认只读锁防误触" if self.mb_readonly else "已解锁 · 写入需确认") if lang == "zh" else ("Read-only lock on" if self.mb_readonly else "Writable · confirm"), (52, 211, 153)))
        elif sid == "s7":
            lock = ("只读" if self.s7_readonly else "可写") if lang == "zh" else ("read-only" if self.s7_readonly else "writable")
            lines.append((f"端口 {self.s7_port} · {self.s7_model}" if lang == "zh" else f"Port {self.s7_port} · {self.s7_model}", (245, 190, 90)))
            lines.append(("DB / M / I / Q 读写" if lang == "zh" else "DB / M / I / Q access", (180, 195, 220)))
            lines.append((("默认只读锁防误触" if self.s7_readonly else "已解锁 · 写入需确认") if lang == "zh" else ("Read-only lock on" if self.s7_readonly else "Writable · confirm"), (52, 211, 153)))
        return lines[:3]

    def _draw_left_card(self, img, idx: int, phase: float | None, offset: float = 0.0) -> None:
        from . import i18n
        from .ui import MENU_CATEGORIES
        cards = self._deck_cards()
        ci, _, cat, (sid, title, subtitle, badge) = cards[idx]
        accent = self._menu_accent(ci)
        lang = self.lang
        d = ImageDraw.Draw(img, "RGBA")
        x0, y0, x1, y1 = 10, 24, 184, 145
        shift = int(round(-offset * 8))
        x0 += shift
        x1 += shift
        d.rounded_rectangle([x0 - 1, y0 + 2, x1 + 3, y1 + 4], radius=10, fill=(0, 0, 0, 120))
        d.rounded_rectangle([x0, y0, x1, y1], radius=9, fill=(22, 28, 44, 255), outline=accent + (255,), width=2)
        d.rounded_rectangle([x0 + 2, y0 + 2, x1 - 2, y0 + 7], radius=3, fill=accent + (220,))

        if sid == "home_logo":
            tag, title, subtitle, lines = self._logo_lines()
        else:
            tag = i18n.cat_label(ci, lang)
            title = i18n.tool_title(sid, lang, title)
            subtitle = i18n.tool_subtitle(sid, lang, subtitle)
            lines = self._tool_lines(sid)

        tag_w = int(self._df["cat"].width(tag)) + 12
        d.rounded_rectangle([x0 + 8, y0 + 12, x0 + 8 + tag_w, y0 + 26], radius=4,
                            fill=mix((22, 28, 44), accent, 0.25) + (255,))
        self._top_text(d, x0 + 14, y0 + 12, tag, "cat", accent)
        if sid == "home_logo":
            self._draw_lang_pill(d, x1, y0, accent)

        if sid == "home_logo":
            size = 84
            if not getattr(self, "_drawing_home_static", False):
                self._draw_sword_radar_logo(img, x1 - 3 - size // 2, y0 + 73, size, self._logo_phase(phase))
            tx = x0 + 6
            self._top_text(d, tx, y0 + 29, title, "title_small", (246, 248, 255))
            muted = (165, 180, 208)
            version, tools = lines[0][0].split("  ", 1)
            if lang == "zh":
                entries = [
                    (subtitle, muted, "tiny"),
                    (version, lines[0][1], "cat"),
                    (tools, lines[0][1], "cat"),
                    (lines[1][0], lines[1][1], "cat"),
                    (lines[2][0], lines[2][1], "cat"),
                ]
            else:
                entries = [
                    ("NSword Pocket", muted, "cat"),
                    ("Toolbox", muted, "cat"),
                    (version + " " + tools, lines[0][1], "tiny"),
                    (lines[1][0], lines[1][1], "tiny"),
                    (lines[2][0].replace("  ", " "), lines[2][1], "tiny"),
                ]
            for i, (text, col, font) in enumerate(entries):
                self._top_text(d, tx, y0 + 48 + i * 14, text, font, col)
            return

        # Icon on the right side of the card.
        if sid == "modbus":
            rx, ry = x1 - 50, y0 + 76
            d.rounded_rectangle([rx, ry, rx + 40, ry + 40], radius=5, fill=(32, 38, 56, 255), outline=accent + (255,), width=2)
            for row in range(3):
                yy = ry + 7 + row * 11
                d.rectangle([rx + 6, yy, rx + 20, yy + 6], fill=(accent + (255,)) if row == 0 else (75, 88, 116, 255))
                d.ellipse([rx + 26, yy + 1, rx + 32, yy + 7], fill=(52, 211, 153, 255) if row < 2 else (244, 63, 94, 255))
        else:
            ic = icon(sid, tuple(accent), 36)
            img.paste(ic, (x1 - 44, y0 + 78), ic)
        text_max = (x1 - 47) - (x0 + 10)

        title_font = "title"
        if self._df[title_font].width(title) > x1 - x0 - 20:
            title_font = "title_small"
        self._top_text(d, x0 + 10, y0 + 34, self._dfit(title, title_font, x1 - x0 - 20), title_font, (246, 248, 255))
        sub_font = "sub" if self._df["sub"].width(subtitle) <= x1 - x0 - 18 else "cat"
        self._top_text(d, x0 + 10, y0 + 57, self._dfit(subtitle, sub_font, x1 - x0 - 18), sub_font, (165, 180, 208))
        ey = y0 + 76
        for i, (line, col) in enumerate(lines):
            # Lower lines share space with the icon on the right.
            limit = text_max if ey + 12 > y0 + 76 else (x1 - x0 - 16)
            self._top_text(d, x0 + 10, ey, self._dfit(line, "cat", limit), "cat", col)
            ey += 14

    def _draw_card_menu(self, draw, offset: float = 0.0, phase: float | None = None) -> None:
        self._deck_init()
        img = draw._image
        idx = self._menu_index()
        if idx == 0 and not offset:
            key = (self.lang, img.size, img.mode)
            cache = getattr(self, "_home_menu_cache", None)
            if cache is None or cache[0] != key:
                static = Image.new("RGB", img.size, BG)
                self._drawing_home_static = True
                try:
                    self._draw_menu_bg(static)
                    self._draw_rack(static, idx, 0.0)
                    self._draw_left_card(static, idx, 0.0, 0.0)
                finally:
                    self._drawing_home_static = False
                cache = (key, static)
                self._home_menu_cache = cache
            img.paste(cache[1])
            size = 84
            x1, y0 = 184, 24
            self._draw_sword_radar_logo(img, x1 - 3 - size // 2, y0 + 73, size, self._logo_phase(phase))
        else:
            self._draw_menu_bg(img)
            self._draw_rack(img, idx, offset)
            self._draw_left_card(img, idx, phase, offset)
        self._deck_header(draw, idx)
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
            if frame_start - start > 0.075:
                self._deck_anim_retry = frame_start + 5.0
                return
            fb.blit_pil(self.render(deck_offset=direction * (1.0 - progress)))
            now = time.monotonic()
            if now - frame_start > 0.035:
                self._deck_anim_retry = now + 5.0
                return
            target = start + (i + 1) * 0.026
            while time.monotonic() < target:
                if kb.has_pending(text_mode=self.edit_active):
                    return
                time.sleep(min(0.004, max(0.0, target - time.monotonic())))
