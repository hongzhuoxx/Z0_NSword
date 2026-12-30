"""Polished 320x170 native LCD UI for Z0_NetSword (网剑) on Cardputer Zero."""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFont

from . import APP_DISPLAY_ZH, APP_NAME, __version__
from .discovery import CATEGORIES, CATEGORY_SHORT, scan_lan
from .fb import Framebuffer
from .input import KeyboardInput
from .netinfo import get_primary_ip, list_interfaces
from .storage import Store
from .tools import (
    DNS_RESOLVERS,
    DNS_TYPES,
    PORT_PRESETS,
    PingSession,
    TcpUdpManager,
    run_dns_query,
    run_http_request,
    run_traceroute,
    scan_ports,
)
from .web import EphemeralWebServer
from .wifi import WifiAnalyzer
from .wifi_ui import WifiUIMixin

W, H = 320, 170

# High-contrast dark "Crimson Forge / NetSword" palette (distinct from ClashAP)
BG = (11, 14, 24)
HEADER_BG = (18, 22, 36)
TAB_BG = (15, 19, 32)
CARD_BG = (20, 27, 45)
ROW_BG = (19, 25, 42)
ROW_SEL = (46, 33, 52)
BORDER = (46, 58, 86)
ACCENT = (249, 115, 22)      # Electric orange
ACCENT_BG = (68, 34, 14)
CRIMSON = (239, 68, 68)      # New / Alert red
CRIMSON_BG = (76, 20, 28)
GREEN = (16, 185, 129)
GREEN_BG = (12, 56, 44)
SKY = (56, 189, 248)
SKY_BG = (14, 48, 72)
AMBER = (245, 158, 11)
SLATE_BG = (36, 46, 68)
TEXT = (241, 245, 249)
MUTED = (148, 163, 184)
DIM = (100, 116, 139)

CAT_COLORS = {
    "本机": (250, 204, 21),
    "路由器/网关": ACCENT,
    "电脑": SKY,
    "手机/平板": GREEN,
    "IoT": AMBER,
    "摄像头": CRIMSON,
    "NAS/服务器": (168, 85, 247),
    "打印机": (45, 212, 191),
    "未知": MUTED,
}

TOOL_MENU = [
    ("1", "Ping 延迟与曲线", "ICMP / TCP-Ping 实时测速与抖动"),
    ("2", "端口测试", "单端口/范围/预设 + Banner识别"),
    ("3", "TCP / UDP 工具", "客户端收发 / 非root端口监听"),
    ("4", "HTTP 请求工具", "GET/POST/HEAD 耗时拆分与TLS证书"),
    ("5", "DNS 查询", "A/AAAA/CNAME/MX/TXT/PTR 解析"),
    ("6", "路由追踪", "无root逐跳追踪延迟"),
    ("7", "Wi-Fi 分析仪", "附近热点 / 信道拥挤度 / 实时信号"),
]


def find_cjk_font() -> str | None:
    repo_root = Path(__file__).resolve().parent.parent
    candidates = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/netsword/fonts/DroidSansFallbackFull.ttf",
        str(repo_root / "assets" / "fonts" / "DroidSansFallbackFull.ttf"),
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        "/usr/share/netsword/fonts/DejaVuSans.ttf",
        str(repo_root / "assets" / "fonts" / "DejaVuSans.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


class FontPack:
    def __init__(self) -> None:
        path = find_cjk_font()
        if path:
            self.title = ImageFont.truetype(path, 12)
            self.body = ImageFont.truetype(path, 11)
            self.small = ImageFont.truetype(path, 10)
            self.tiny = ImageFont.truetype(path, 9)
            self.big = ImageFont.truetype(path, 17)
        else:
            d = ImageFont.load_default()
            self.title = d
            self.body = d
            self.small = d
            self.tiny = d
            self.big = d


def trunc(draw: ImageDraw.ImageDraw, text: str, font: Any, max_w: int) -> str:
    if draw.textlength(text, font=font) <= max_w:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid] + ell, font=font) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ell


def wrap_detail(draw: ImageDraw.ImageDraw, text: str, font: Any, max_w: int, max_lines: int = 2) -> list[str]:
    if draw.textlength(text, font=font) <= max_w:
        return [text]
    out: list[str] = []
    rest = text
    while rest and len(out) < max_lines - 1:
        lo, hi = 1, len(rest)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if draw.textlength(rest[:mid], font=font) <= max_w:
                lo = mid
            else:
                hi = mid - 1
        out.append(rest[:lo])
        rest = rest[lo:].lstrip()
    if rest:
        out.append(trunc(draw, rest, font, max_w))
    return out


def pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: Any,
    bg: tuple[int, int, int],
    fg: tuple[int, int, int],
    px: int = 4,
    h: int = 13,
) -> int:
    tw = int(draw.textlength(text, font=font))
    w = tw + px * 2
    draw.rounded_rectangle((x, y, x + w, y + h), radius=3, fill=bg)
    draw.text((x + px, y + 1), text, font=font, fill=fg)
    return w


class NetSwordUI(WifiUIMixin):
    def __init__(self, preview: bool = False, web_port: int = 8089) -> None:
        self.fonts = FontPack()
        self.preview = preview
        self.web_port = web_port
        self.store = Store()
        self.tcp_mgr = TcpUdpManager()
        self._lock = threading.Lock()

        # Navigation state
        self.tab = 0  # 0: 概览, 1: 设备, 2: 工具, 3: 记录
        self.ifaces: list[dict[str, Any]] = []
        self.iface_idx = 0
        self.devices: list[dict[str, Any]] = []
        self.scan_running = False
        self.scan_progress = 0.0
        self.scan_msg = "按 Enter 开始扫描局域网"
        self._scan_cancel = threading.Event()

        # Devices tab
        self.filter_options = ["全部", "新增"] + list(CATEGORIES)
        self.filter_idx = 0
        self.dev_idx = 0
        self.dev_scroll = 0
        self.detail_open = False

        # Tools tab
        self.tool_menu_idx = 0
        self.active_tool: int | None = None  # 0..6
        self.wifi_view = 0
        self.wifi_idx = 0
        self.wifi_sort = "signal"
        self.wifi_band = "2.4 GHz"
        self.wifi_detail = False
        self.wifi_selected: dict[str, Any] = {}
        self.wifi = WifiAnalyzer(view_active=lambda: self.tab == 2 and self.active_tool == 6)

        # Tool 0: Ping
        self.ping_target = (self.store.get_history("ping") or ["192.168.1.1"])[0]
        self.ping_mode = "icmp"
        self.ping_tcp_port = 80
        self.ping_sess: PingSession | None = None

        # Tool 1: Port test
        self.port_host = (self.store.get_history("port") or ["192.168.1.1"])[0]
        self.port_preset_names = list(PORT_PRESETS.keys())
        self.port_preset_idx = 0
        self.port_spec = self.port_preset_names[0]
        self.port_running = False
        self.port_result: dict[str, Any] | None = None
        self.port_scroll = 0

        # Tool 2: TCP/UDP
        self.tcp_submode = 0  # 0: TCP客户端, 1: TCP监听, 2: UDP收发
        self.tcp_host = "127.0.0.1"
        self.tcp_port = 8080
        self.tcp_payload = "hello"
        self.tcp_hex = False
        self.tcp_crlf = True
        self.tcp_scroll = 0

        # Tool 3: HTTP
        self.http_methods = ["GET", "POST", "HEAD"]
        self.http_method_idx = 0
        self.http_url = (self.store.get_history("http_url") or ["https://httpbin.org/get"])[0]
        self.http_fav_idx = 0
        self.http_running = False
        self.http_result: dict[str, Any] | None = None
        self.http_scroll = 0

        # Tool 4: DNS
        self.dns_name = (self.store.get_history("dns") or ["example.com"])[0]
        self.dns_type_list = list(DNS_TYPES.keys())
        self.dns_type_idx = 0
        self.dns_res_idx = 0
        self.dns_running = False
        self.dns_result: dict[str, Any] | None = None
        self.dns_scroll = 0

        # Tool 5: Traceroute
        self.trace_target = (self.store.get_history("trace") or ["223.5.5.5"])[0]
        self.trace_running = False
        self.trace_result: dict[str, Any] | None = None
        self.trace_scroll = 0

        # Records tab
        self.rec_idx = 0

        # Inline text editor overlay
        self.edit_active = False
        self.edit_label = ""
        self.edit_buf = ""
        self.edit_cursor = 0
        self.edit_history: list[str] = []
        self.edit_hist_idx = -1
        self.edit_cb: Callable[[str], None] | None = None

        # Toast
        self.toast_msg = ""
        self.toast_until = 0.0

        # Web server (only started in live run)
        self.web_srv = EphemeralWebServer(
            get_state_cb=self.get_web_state,
            trigger_scan_cb=self.start_scan,
            store=self.store,
            tcp_mgr=self.tcp_mgr,
            port=self.web_port,
        )

        self.web_srv.wifi = self.wifi

        if not preview:
            self.refresh_interfaces()
            if self.store.scans:
                self.devices = list(self.store.scans[-1].get("devices", []))
                self.scan_msg = f"上次扫描: {self.store.scans[-1].get('timestamp', '')[-8:]} ({len(self.devices)}台)"

    def toast(self, msg: str, dur: float = 2.2) -> None:
        self.toast_msg = msg
        self.toast_until = time.monotonic() + dur

    def refresh_interfaces(self) -> None:
        self.ifaces = list_interfaces()
        if self.iface_idx >= len(self.ifaces):
            self.iface_idx = 0

    def current_iface(self) -> dict[str, Any]:
        if self.ifaces:
            return self.ifaces[self.iface_idx % len(self.ifaces)]
        return {"iface": "eth0", "kind": "ethernet", "label": "有线", "ip": "127.0.0.1", "prefix": 24, "subnet": "127.0.0.0/24", "gateway": "", "dns": []}

    def get_web_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ifaces": list(self.ifaces),
                "iface_idx": self.iface_idx,
                "devices": list(self.devices),
                "scan_running": self.scan_running,
                "scan_progress": self.scan_progress,
                "scan_msg": self.scan_msg,
            }

    def start_scan(self, iface_idx: int | None = None) -> None:
        if self.scan_running:
            return
        if iface_idx is not None and 0 <= iface_idx < len(self.ifaces):
            self.iface_idx = iface_idx
        self.refresh_interfaces()
        iface_info = self.current_iface()
        self.scan_running = True
        self.scan_progress = 0.02
        self.scan_msg = f"准备扫描 {iface_info.get('subnet', '')}..."
        self._scan_cancel.clear()

        def _worker() -> None:
            try:
                def _cb(pct: float, msg: str) -> None:
                    with self._lock:
                        self.scan_progress = pct
                        self.scan_msg = msg

                devs = scan_lan(iface_info, progress_cb=_cb, cancel_event=self._scan_cancel, store=self.store)
                if not self._scan_cancel.is_set():
                    rec = self.store.record_scan(iface_info.get("iface", ""), iface_info.get("subnet", ""), devs)
                    with self._lock:
                        self.devices = list(rec["devices"])
                        self.dev_idx = 0
                        self.dev_scroll = 0
                        self.scan_progress = 1.0
                        self.scan_msg = f"完成: {len(self.devices)}台 (新增{rec['new_count']})"
            except Exception as e:
                with self._lock:
                    self.scan_msg = f"扫描失败: {e}"
            finally:
                with self._lock:
                    self.scan_running = False

        threading.Thread(target=_worker, daemon=True).start()

    def filtered_devices(self) -> list[dict[str, Any]]:
        flt = self.filter_options[self.filter_idx]
        if flt == "全部":
            return self.devices
        if flt == "新增":
            return [d for d in self.devices if d.get("is_new")]
        return [d for d in self.devices if d.get("category") == flt]

    # ------------------------------------------------------------------
    # Inline text editor
    # ------------------------------------------------------------------
    def open_editor(self, label: str, initial: str, hist_key: str, cb: Callable[[str], None]) -> None:
        self.edit_active = True
        self.edit_label = label
        self.edit_buf = initial
        self.edit_cursor = len(initial)
        self.edit_history = self.store.get_history(hist_key)
        self.edit_hist_idx = -1
        self.edit_cb = cb

    def handle_edit_event(self, kind: str, val: str) -> None:
        if kind == "CHAR":
            self.edit_buf = self.edit_buf[: self.edit_cursor] + val + self.edit_buf[self.edit_cursor :]
            self.edit_cursor += 1
            return
        if val == "ESC":
            self.edit_active = False
            return
        if val == "ENTER":
            txt = self.edit_buf.strip()
            cb = self.edit_cb
            self.edit_active = False
            if cb and txt:
                cb(txt)
            return
        if val == "BACKSPACE":
            if self.edit_cursor > 0:
                self.edit_buf = self.edit_buf[: self.edit_cursor - 1] + self.edit_buf[self.edit_cursor :]
                self.edit_cursor -= 1
        elif val == "LEFT":
            self.edit_cursor = max(0, self.edit_cursor - 1)
        elif val == "RIGHT":
            self.edit_cursor = min(len(self.edit_buf), self.edit_cursor + 1)
        elif val == "UP" and self.edit_history:
            self.edit_hist_idx = min(len(self.edit_history) - 1, self.edit_hist_idx + 1)
            self.edit_buf = self.edit_history[self.edit_hist_idx]
            self.edit_cursor = len(self.edit_buf)
        elif val == "DOWN" and self.edit_history:
            self.edit_hist_idx = max(-1, self.edit_hist_idx - 1)
            self.edit_buf = self.edit_history[self.edit_hist_idx] if self.edit_hist_idx >= 0 else ""
            self.edit_cursor = len(self.edit_buf)

    # ------------------------------------------------------------------
    # Key event handling (navigation mode)
    # ------------------------------------------------------------------
    def handle_key(self, key: str) -> bool:
        """Return False to exit app."""
        if key == "QUIT":
            return False

        # Global ESC behavior: close detail/subtool first, exit only from top-level
        if key == "ESC":
            if self.wifi_leave_detail():
                return True
            if self.tab == 1 and self.detail_open:
                self.detail_open = False
                return True
            if self.tab == 2 and self.active_tool is not None:
                if self.ping_sess and self.ping_sess.running:
                    self.ping_sess.stop()
                self.active_tool = None
                return True
            return False

        # Global tab switching when not inside a sub-view
        in_subview = (self.tab == 1 and self.detail_open) or (self.tab == 2 and self.active_tool is not None)
        if not in_subview:
            if key in ("1", "2", "3", "4") and not (self.tab == 2 and self.active_tool is None):
                self.tab = int(key) - 1
                return True
            if key == "LEFT":
                self.tab = (self.tab - 1) % 4
                return True
            if key == "RIGHT":
                self.tab = (self.tab + 1) % 4
                return True

        if self.tab == 0:
            self._key_overview(key)
        elif self.tab == 1:
            self._key_devices(key)
        elif self.tab == 2:
            self._key_tools(key)
        elif self.tab == 3:
            self._key_records(key)
        return True

    def _key_overview(self, key: str) -> None:
        if key in ("I", "SPACE", "UP", "DOWN"):
            if len(self.ifaces) > 1:
                self.iface_idx = (self.iface_idx + 1) % len(self.ifaces)
                self.toast(f"切换网卡: {self.current_iface()['iface']}")
            else:
                self.refresh_interfaces()
        elif key in ("ENTER", "R"):
            self.start_scan()

    def _key_devices(self, key: str) -> None:
        devs = self.filtered_devices()
        if self.detail_open:
            if not devs:
                self.detail_open = False
                return
            d = devs[min(self.dev_idx, len(devs) - 1)]
            ip = d.get("ip", "")
            if key == "P":
                self.ping_target = ip
                self.detail_open = False
                self.tab = 2
                self.active_tool = 0
                self._start_ping()
            elif key == "O":
                self.port_host = ip
                self.detail_open = False
                self.tab = 2
                self.active_tool = 1
                self._start_port_scan()
            elif key == "H":
                self.http_url = f"http://{ip}/"
                self.detail_open = False
                self.tab = 2
                self.active_tool = 3
                self._start_http()
            elif key == "BACK":
                self.detail_open = False
            return

        if key in ("TAB", "S"):
            self.filter_idx = (self.filter_idx + 1) % len(self.filter_options)
            self.dev_idx = 0
            self.dev_scroll = 0
        elif key == "UP" and devs:
            self.dev_idx = (self.dev_idx - 1) % len(devs)
        elif key == "DOWN" and devs:
            self.dev_idx = (self.dev_idx + 1) % len(devs)
        elif key == "ENTER" and devs:
            self.detail_open = True
        elif key == "R":
            self.start_scan()

    def _key_tools(self, key: str) -> None:
        if self.active_tool is None:
            if key in ("1", "2", "3", "4", "5", "6", "7"):
                self._open_tool(int(key) - 1)
                return
            if key == "UP":
                self.tool_menu_idx = (self.tool_menu_idx - 1) % len(TOOL_MENU)
            elif key == "DOWN":
                self.tool_menu_idx = (self.tool_menu_idx + 1) % len(TOOL_MENU)
            elif key == "ENTER":
                self._open_tool(self.tool_menu_idx)
            return

        if self.active_tool == 6 and self._key_wifi(key):
            return

        if key == "BACK":
            if self.ping_sess and self.ping_sess.running:
                self.ping_sess.stop()
            self.active_tool = None
            return

        t = self.active_tool
        if t == 0:  # Ping
            if key == "ENTER":
                if self.ping_sess and self.ping_sess.running:
                    self.ping_sess.stop()
                    self.toast("已停止Ping")
                else:
                    self._start_ping()
            elif key == "M":
                self.ping_mode = "tcp" if self.ping_mode == "icmp" else "icmp"
                self.toast(f"模式: {self.ping_mode.upper()}")
            elif key == "E":
                self.open_editor("Ping 目标 (IP/域名)", self.ping_target, "ping", self._set_ping_target)
        elif t == 1:  # Port
            if key == "ENTER":
                self._start_port_scan()
            elif key == "M":
                self.port_preset_idx = (self.port_preset_idx + 1) % len(self.port_preset_names)
                self.port_spec = self.port_preset_names[self.port_preset_idx]
            elif key == "E":
                self.open_editor("端口测试目标", self.port_host, "port", lambda v: self._set_attr("port_host", "port", v))
            elif key == "S":
                self.open_editor("端口/范围 (如 80,443 或 80-90)", self.port_spec, "tcp_port", lambda v: setattr(self, "port_spec", v))
            elif key == "UP":
                self.port_scroll = max(0, self.port_scroll - 1)
            elif key == "DOWN":
                self.port_scroll += 1
        elif t == 2:  # TCP/UDP
            if key == "M":
                self.tcp_submode = (self.tcp_submode + 1) % 3
            elif key == "H":
                self.tcp_hex = not self.tcp_hex
                self.toast("发送格式: " + ("HEX" if self.tcp_hex else "TEXT"))
            elif key == "E":
                self.open_editor("目标IP:端口", f"{self.tcp_host}:{self.tcp_port}", "tcp_host", self._set_tcp_endpoint)
            elif key == "S":
                self.open_editor("发送内容", self.tcp_payload, "tcp_host", lambda v: setattr(self, "tcp_payload", v))
            elif key == "ENTER":
                self._tcp_primary_action()
            elif key == "D":
                self.tcp_mgr.tcp_disconnect()
                self.tcp_mgr.tcp_stop_server()
                self.tcp_mgr.udp_stop_server()
                self.toast("已断开/停止监听")
        elif t == 3:  # HTTP
            if key == "ENTER":
                self._start_http()
            elif key == "M":
                self.http_method_idx = (self.http_method_idx + 1) % len(self.http_methods)
            elif key == "E":
                self.open_editor("HTTP URL", self.http_url, "http_url", lambda v: self._set_attr("http_url", "http_url", v))
            elif key == "S":
                favs = self.store.get_http_favorites()
                if favs:
                    f = favs[self.http_fav_idx % len(favs)]
                    self.http_fav_idx += 1
                    self.http_url = f.get("url", self.http_url)
                    if f.get("method") in self.http_methods:
                        self.http_method_idx = self.http_methods.index(f["method"])
                    self.toast(f"收藏: {f.get('name', '')}")
            elif key == "UP":
                self.http_scroll = max(0, self.http_scroll - 1)
            elif key == "DOWN":
                self.http_scroll += 1
        elif t == 4:  # DNS
            if key == "ENTER":
                self._start_dns()
            elif key == "M":
                self.dns_type_idx = (self.dns_type_idx + 1) % len(self.dns_type_list)
            elif key == "S":
                self.dns_res_idx = (self.dns_res_idx + 1) % len(DNS_RESOLVERS)
            elif key == "E":
                self.open_editor("查询域名/IP", self.dns_name, "dns", lambda v: self._set_attr("dns_name", "dns", v))
            elif key == "UP":
                self.dns_scroll = max(0, self.dns_scroll - 1)
            elif key == "DOWN":
                self.dns_scroll += 1
        elif t == 5:  # Traceroute
            if key == "ENTER":
                self._start_trace()
            elif key == "E":
                self.open_editor("路由追踪目标", self.trace_target, "trace", lambda v: self._set_attr("trace_target", "trace", v))
            elif key == "UP":
                self.trace_scroll = max(0, self.trace_scroll - 1)
            elif key == "DOWN":
                self.trace_scroll += 1

    def _key_records(self, key: str) -> None:
        if key == "E":
            p = self.store.export_scan("json")
            self.toast(f"已导出 {p.name}")
        elif key == "S":
            p = self.store.export_scan("csv")
            self.toast(f"已导出 {p.name}")
        elif key == "UP" and self.store.scans:
            self.rec_idx = max(0, self.rec_idx - 1)
        elif key == "DOWN" and self.store.scans:
            self.rec_idx = min(len(self.store.scans) - 1, self.rec_idx + 1)
        elif key == "ENTER" and self.store.scans:
            sc = list(reversed(self.store.scans))[self.rec_idx]
            self.devices = list(sc.get("devices", []))
            self.tab = 1
            self.toast(f"已加载 {sc.get('timestamp', '')[-8:]}")

    # Tool runners
    def _set_attr(self, attr: str, hist_key: str, val: str) -> None:
        setattr(self, attr, val)
        self.store.add_history(hist_key, val)

    def _set_ping_target(self, val: str) -> None:
        self.ping_target = val
        self.store.add_history("ping", val)

    def _set_tcp_endpoint(self, val: str) -> None:
        if ":" in val:
            h, p = val.rsplit(":", 1)
            if h:
                self.tcp_host = h
            if p.isdigit():
                self.tcp_port = int(p)
        else:
            self.tcp_host = val
        self.store.add_history("tcp_host", f"{self.tcp_host}:{self.tcp_port}")

    def _start_ping(self) -> None:
        if self.ping_sess and self.ping_sess.running:
            self.ping_sess.stop()
        self.store.add_history("ping", self.ping_target)
        self.ping_sess = PingSession(self.ping_target, mode=self.ping_mode, tcp_port=self.ping_tcp_port, count=0)
        self.ping_sess.start()

    def _start_port_scan(self) -> None:
        if self.port_running:
            return
        self.port_running = True
        self.port_scroll = 0
        self.store.add_history("port", self.port_host)

        def _w() -> None:
            res = scan_ports(self.port_host, self.port_spec)
            with self._lock:
                self.port_result = res
                self.port_running = False

        threading.Thread(target=_w, daemon=True).start()

    def _tcp_primary_action(self) -> None:
        st = self.tcp_mgr.status()
        if self.tcp_submode == 0:
            if not st["tcp_connected"]:
                ok, msg = self.tcp_mgr.tcp_connect(self.tcp_host, self.tcp_port)
                self.toast(msg)
            else:
                ok, msg = self.tcp_mgr.tcp_send(self.tcp_payload, is_hex=self.tcp_hex, crlf=self.tcp_crlf)
                self.toast(msg)
        elif self.tcp_submode == 1:
            if not st["tcp_server_port"]:
                ok, msg = self.tcp_mgr.tcp_listen(self.tcp_port)
                self.toast(msg)
            else:
                ok, msg = self.tcp_mgr.tcp_server_broadcast(self.tcp_payload, is_hex=self.tcp_hex, crlf=self.tcp_crlf)
                self.toast(msg)
        else:
            ok, msg = self.tcp_mgr.udp_send(self.tcp_host, self.tcp_port, self.tcp_payload, is_hex=self.tcp_hex, crlf=self.tcp_crlf)
            self.toast(msg)

    def _start_http(self) -> None:
        if self.http_running:
            return
        self.http_running = True
        self.http_scroll = 0
        self.store.add_history("http_url", self.http_url)
        method = self.http_methods[self.http_method_idx]

        def _w() -> None:
            res = run_http_request(self.http_url, method=method)
            with self._lock:
                self.http_result = res
                self.http_running = False

        threading.Thread(target=_w, daemon=True).start()

    def _start_dns(self) -> None:
        if self.dns_running:
            return
        self.dns_running = True
        self.dns_scroll = 0
        self.store.add_history("dns", self.dns_name)
        qtype = self.dns_type_list[self.dns_type_idx]
        resolver = DNS_RESOLVERS[self.dns_res_idx][1]

        def _w() -> None:
            res = run_dns_query(self.dns_name, qtype_str=qtype, resolver=resolver)
            with self._lock:
                self.dns_result = res
                self.dns_running = False

        threading.Thread(target=_w, daemon=True).start()

    def _start_trace(self) -> None:
        if self.trace_running:
            return
        self.trace_running = True
        self.trace_scroll = 0
        self.store.add_history("trace", self.trace_target)

        def _w() -> None:
            res = run_traceroute(self.trace_target, max_hops=14)
            with self._lock:
                self.trace_result = res
                self.trace_running = False

        threading.Thread(target=_w, daemon=True).start()

    # ------------------------------------------------------------------
    # Rendering (320 x 170)
    # ------------------------------------------------------------------
    def render(self) -> Image.Image:
        img = Image.new("RGB", (W, H), BG)
        draw = ImageDraw.Draw(img)
        self._draw_header(draw)

        if self.tab == 0:
            self._draw_overview(draw)
        elif self.tab == 1:
            if self.detail_open:
                self._draw_device_detail(draw)
            else:
                self._draw_devices(draw)
        elif self.tab == 2:
            if self.active_tool is None:
                self._draw_tool_menu(draw)
            else:
                self._draw_active_tool(draw, self.active_tool)
        elif self.tab == 3:
            self._draw_records(draw)

        self._draw_tabs(draw)
        if self.edit_active:
            self._draw_editor_modal(draw)
        if self.toast_msg and time.monotonic() < self.toast_until:
            self._draw_toast(draw, self.toast_msg)
        return img

    def _draw_header(self, draw: ImageDraw.ImageDraw) -> None:
        draw.rectangle((0, 0, W, 18), fill=HEADER_BG)
        draw.line((0, 18, W, 18), fill=BORDER)
        draw.text((6, 2), APP_NAME, font=self.fonts.title, fill=ACCENT)
        title_w = draw.textlength(APP_NAME, font=self.fonts.title)
        draw.text((6 + title_w + 8, 3), APP_DISPLAY_ZH, font=self.fonts.small, fill=MUTED)
        if self.scan_running:
            pill(draw, 226, 2, f"扫描 {int(self.scan_progress*100)}%", self.fonts.tiny, ACCENT_BG, ACCENT, px=5, h=13)
        elif self.web_srv.running or self.preview:
            pill(draw, 232, 2, f"Web :{self.web_port}", self.fonts.tiny, GREEN_BG, GREEN, px=5, h=13)

    def _draw_tabs(self, draw: ImageDraw.ImageDraw) -> None:
        y0 = H - 19
        draw.rectangle((0, y0, W, H), fill=TAB_BG)
        draw.line((0, y0, W, y0), fill=BORDER)
        labels = ["1概览", "2设备", "3工具", "4记录"]
        tw = W // 4
        for i, lbl in enumerate(labels):
            x0 = i * tw
            active = i == self.tab
            if active:
                draw.rectangle((x0, y0, x0 + tw - 1, H), fill=(26, 32, 52))
                draw.rectangle((x0 + 4, y0, x0 + tw - 5, y0 + 2), fill=ACCENT)
            w_txt = draw.textlength(lbl, font=self.fonts.small)
            draw.text((x0 + (tw - w_txt) / 2, y0 + 4), lbl, font=self.fonts.small, fill=TEXT if active else MUTED)

    def _draw_overview(self, draw: ImageDraw.ImageDraw) -> None:
        inf = self.current_iface()
        # Top info card
        draw.rounded_rectangle((6, 22, W - 6, 75), radius=5, fill=CARD_BG, outline=BORDER)
        w1 = pill(draw, 11, 26, f"{inf.get('label','网卡')} {inf.get('iface','')}", self.fonts.tiny, ACCENT_BG, ACCENT, px=5, h=13)
        ip_str = f"{inf.get('ip','-')}/{inf.get('prefix',24)}"
        draw.text((16 + w1, 26), trunc(draw, ip_str, self.fonts.body, 195 - w1), font=self.fonts.body, fill=TEXT)
        if len(self.ifaces) > 1:
            draw.text((W - 56, 27), "[I]切换", font=self.fonts.tiny, fill=DIM)

        gw = inf.get("gateway") or "-"
        dns_list = inf.get("dns") or []
        dns_str = dns_list[0] if dns_list else "-"
        draw.text((11, 43), f"网关 {gw}", font=self.fonts.small, fill=MUTED)
        draw.text((165, 43), f"DNS {dns_str}", font=self.fonts.small, fill=MUTED)

        web_url = f"http://{inf.get('ip','127.0.0.1')}:{self.web_port}"
        draw.text((11, 58), trunc(draw, f"网页端 {web_url}", self.fonts.small, W - 24), font=self.fonts.small, fill=SKY)

        # Scan bar / button
        draw.rounded_rectangle((6, 79, W - 6, 97), radius=4, fill=ROW_SEL if not self.scan_running else CARD_BG, outline=ACCENT if not self.scan_running else BORDER)
        if self.scan_running:
            bw = int((W - 16) * max(0.04, min(1.0, self.scan_progress)))
            draw.rounded_rectangle((8, 81, 8 + bw, 95), radius=3, fill=ACCENT_BG)
            draw.text((12, 82), trunc(draw, self.scan_msg, self.fonts.small, W - 26), font=self.fonts.small, fill=ACCENT)
        else:
            draw.text((12, 82), trunc(draw, f"[Enter] 扫描网段 · {self.scan_msg}", self.fonts.small, W - 26), font=self.fonts.small, fill=TEXT)

        # 4x2 category counts grid
        counts = {c: 0 for c in CATEGORIES}
        new_cnt = 0
        for d in self.devices:
            c = d.get("category", "未知")
            counts[c] = counts.get(c, 0) + 1
            if d.get("is_new"):
                new_cnt += 1

        cells = [
            ("路由", counts["路由器/网关"], ACCENT),
            ("电脑", counts["电脑"], SKY),
            ("手机", counts["手机/平板"], GREEN),
            ("IoT", counts["IoT"], AMBER),
            ("摄像", counts["摄像头"], CRIMSON),
            ("NAS", counts["NAS/服务器"], (168, 85, 247)),
            ("打印", counts["打印机"], (45, 212, 191)),
            ("新增" if new_cnt else "未知", new_cnt if new_cnt else counts["未知"], CRIMSON if new_cnt else MUTED),
        ]
        cw = (W - 12 - 9) // 4
        for idx, (lbl, cnt, col) in enumerate(cells):
            r = idx // 4
            c_idx = idx % 4
            x = 6 + c_idx * (cw + 3)
            y = 102 + r * 23
            draw.rounded_rectangle((x, y, x + cw, y + 20), radius=4, fill=CARD_BG, outline=CRIMSON if (lbl == "新增" and cnt > 0) else BORDER)
            draw.text((x + 5, y + 4), lbl, font=self.fonts.small, fill=MUTED)
            num_s = str(cnt)
            nw = draw.textlength(num_s, font=self.fonts.body)
            draw.text((x + cw - nw - 6, y + 3), num_s, font=self.fonts.body, fill=col)

    def _draw_devices(self, draw: ImageDraw.ImageDraw) -> None:
        devs = self.filtered_devices()
        flt = self.filter_options[self.filter_idx]
        # Filter bar
        draw.rectangle((0, 19, W, 35), fill=(15, 20, 34))
        draw.text((6, 21), f"筛选: {flt} ({len(devs)})", font=self.fonts.small, fill=ACCENT)
        draw.text((W - 118, 22), "[S]筛选 [Enter]详情", font=self.fonts.tiny, fill=DIM)

        if not devs:
            draw.text((74, 82), "暂无设备，按 R 开始扫描", font=self.fonts.body, fill=MUTED)
            return

        if self.dev_idx >= len(devs):
            self.dev_idx = len(devs) - 1
        visible = 5
        if self.dev_idx < self.dev_scroll:
            self.dev_scroll = self.dev_idx
        elif self.dev_idx >= self.dev_scroll + visible:
            self.dev_scroll = self.dev_idx - visible + 1

        y = 38
        for i in range(self.dev_scroll, min(len(devs), self.dev_scroll + visible)):
            d = devs[i]
            sel = i == self.dev_idx
            is_new = bool(d.get("is_new"))
            bg = ROW_SEL if sel else (CRIMSON_BG if is_new else ROW_BG)
            out = ACCENT if sel else (CRIMSON if is_new else BORDER)
            draw.rounded_rectangle((5, y, W - 5, y + 20), radius=4, fill=bg, outline=out)

            cat_s = CATEGORY_SHORT.get(d.get("category", "未知"), "未知")
            cat_col = CAT_COLORS.get(d.get("category", "未知"), MUTED)
            pw = pill(draw, 8, y + 3, cat_s, self.fonts.tiny, SLATE_BG, cat_col, px=4, h=13)
            ip_x = 12 + pw
            draw.text((ip_x, y + 4), d.get("ip", ""), font=self.fonts.small, fill=TEXT)

            # Name / Vendor
            label = d.get("note") or d.get("hostname") or d.get("vendor") or "-"
            name_x = ip_x + 78
            right_reserved = 64 if is_new else 40
            draw.text((name_x, y + 4), trunc(draw, label, self.fonts.small, max(20, W - name_x - right_reserved)), font=self.fonts.small, fill=MUTED)

            if is_new:
                pill(draw, W - 62, y + 3, "NEW", self.fonts.tiny, CRIMSON, TEXT, px=3, h=13)
            rtt = d.get("rtt_ms")
            rtt_s = f"{rtt:.0f}ms" if isinstance(rtt, (int, float)) else "-"
            rw = draw.textlength(rtt_s, font=self.fonts.tiny)
            draw.text((W - 8 - rw, y + 5), rtt_s, font=self.fonts.tiny, fill=GREEN if rtt is not None else DIM)
            y += 22

    def _draw_device_detail(self, draw: ImageDraw.ImageDraw) -> None:
        devs = self.filtered_devices()
        if not devs:
            self.detail_open = False
            return
        d = devs[min(self.dev_idx, len(devs) - 1)]
        draw.rounded_rectangle((6, 22, W - 6, 128), radius=5, fill=CARD_BG, outline=BORDER)

        ip_s = d.get("ip", "")
        draw.text((12, 26), ip_s, font=self.fonts.title, fill=ACCENT)
        if d.get("is_new"):
            pill(draw, 120, 26, "新增/陌生", self.fonts.tiny, CRIMSON, TEXT, px=4, h=13)
        cat = d.get("category", "未知")
        pill(draw, W - 82, 26, CATEGORY_SHORT.get(cat, cat), self.fonts.tiny, SLATE_BG, CAT_COLORS.get(cat, TEXT), px=5, h=13)

        mac = d.get("mac") or "未获取到MAC"
        vendor = d.get("vendor") or "未知厂商"
        hn = d.get("hostname") or "-"
        note = f" [{d['note']}]" if d.get("note") else ""
        reason = d.get("reason") or "-"
        ports = ", ".join(str(p) for p in d.get("open_ports", [])) or "无"
        svcs = "; ".join(d.get("services", [])) or "无mDNS/UPnP广播"
        width = W - 24

        mac_text = f"MAC: {mac}  ({vendor})"
        reason_lines = wrap_detail(draw, f"依据: {reason}", self.fonts.small, width, 2)
        separate_vendor = draw.textlength(mac_text, font=self.fonts.small) > width

        lines: list[tuple[str, Any, Any]] = []
        if separate_vendor:
            lines.append((f"MAC: {mac}", self.fonts.small, TEXT))
            lines.append((f"厂商: {vendor}", self.fonts.small, TEXT))
        else:
            lines.append((mac_text, self.fonts.small, TEXT))
        lines.append((f"主机名: {hn}{note}", self.fonts.small, MUTED))
        for line in reason_lines:
            lines.append((line, self.fonts.small, SKY))
        if len(lines) <= 3:
            lines.append((f"端口: {ports}", self.fonts.small, GREEN))
            lines.append((f"服务: {svcs}", self.fonts.tiny, DIM))
            positions = [44, 60, 76, 92, 108]
        elif len(lines) == 4 and not separate_vendor:
            lines.append((f"端口: {ports}", self.fonts.small, GREEN))
            lines.append((f"服务: {svcs}", self.fonts.tiny, DIM))
            positions = [43, 57, 71, 85, 99, 113]
        else:
            lines.append((f"端口: {ports}   服务: {svcs}", self.fonts.tiny, GREEN))
            if len(lines) == 5:
                positions = [44, 60, 76, 92, 108]
            else:
                positions = [43, 57, 71, 85, 99, 113]
        for (text, font, color), y in zip(lines, positions):
            draw.text((12, y), trunc(draw, text, font, width), font=font, fill=color)

        # Quick jump bar
        draw.rounded_rectangle((6, 131, W - 6, 148), radius=4, fill=ROW_BG, outline=BORDER)
        draw.text((12, 134), "[P]Ping   [O]端口扫描   [H]HTTP   [Esc]返回", font=self.fonts.small, fill=ACCENT)

    def _draw_tool_menu(self, draw: ImageDraw.ImageDraw) -> None:
        y = 21
        for i, (num, title, desc) in enumerate(TOOL_MENU):
            sel = i == self.tool_menu_idx
            draw.rounded_rectangle((6, y, W - 6, y + 16), radius=3, fill=ROW_SEL if sel else ROW_BG, outline=ACCENT if sel else BORDER)
            pill(draw, 10, y + 2, num, self.fonts.tiny, ACCENT if sel else SLATE_BG, (10, 12, 18) if sel else ACCENT, px=5, h=12)
            draw.text((32, y + 1), title, font=self.fonts.small, fill=TEXT)
            draw.text((136, y + 2), trunc(draw, desc, self.fonts.tiny, W - 146), font=self.fonts.tiny, fill=MUTED)
            y += 18

    def _draw_active_tool(self, draw: ImageDraw.ImageDraw, t: int) -> None:
        if t == 0:
            self._draw_tool_ping(draw)
        elif t == 1:
            self._draw_tool_port(draw)
        elif t == 2:
            self._draw_tool_tcp(draw)
        elif t == 3:
            self._draw_tool_http(draw)
        elif t == 4:
            self._draw_tool_dns(draw)
        elif t == 5:
            self._draw_tool_trace(draw)
        elif t == 6:
            self._draw_wifi(draw)

    def _draw_tool_ping(self, draw: ImageDraw.ImageDraw) -> None:
        st = self.ping_sess.stats() if self.ping_sess else {
            "running": False, "sent": 0, "received": 0, "loss_pct": 0.0,
            "min_ms": 0.0, "avg_ms": 0.0, "max_ms": 0.0, "jitter_ms": 0.0, "rtts": [], "lines": []
        }
        draw.text((6, 22), trunc(draw, f"Ping: {self.ping_target}", self.fonts.body, 170), font=self.fonts.body, fill=ACCENT)
        pill(draw, 180, 22, self.ping_mode.upper(), self.fonts.tiny, SKY_BG, SKY, px=4, h=13)
        pill(draw, 222, 22, "运行中" if st["running"] else "已停止", self.fonts.tiny, GREEN_BG if st["running"] else SLATE_BG, GREEN if st["running"] else MUTED, px=4, h=13)
        draw.text((274, 23), "[E]改", font=self.fonts.tiny, fill=DIM)

        draw.text((6, 39), f"发:{st['sent']} 收:{st['received']} 丢包:{st['loss_pct']}%  抖动:{st['jitter_ms']}ms", font=self.fonts.small, fill=TEXT)
        draw.text((6, 53), f"最小 {st['min_ms']}  均值 {st['avg_ms']}  最大 {st['max_ms']} ms", font=self.fonts.small, fill=MUTED)

        # Sparkline box
        gx0, gy0, gx1, gy1 = 6, 70, W - 6, 126
        draw.rounded_rectangle((gx0, gy0, gx1, gy1), radius=4, fill=CARD_BG, outline=BORDER)
        rtts = st.get("rtts", [])[-34:]
        valid = [v for v in rtts if v is not None]
        if rtts:
            ymax = max(10.0, max(valid) * 1.2) if valid else 100.0
            step = (gx1 - gx0 - 12) / max(1, len(rtts) - 1) if len(rtts) > 1 else 0
            pts: list[tuple[float, float]] = []
            for idx, val in enumerate(rtts):
                px = gx0 + 6 + idx * step
                if val is None:
                    draw.line((px, gy0 + 4, px, gy1 - 4), fill=CRIMSON, width=2)
                else:
                    py = gy1 - 5 - (val / ymax) * (gy1 - gy0 - 12)
                    pts.append((px, py))
                    draw.ellipse((px - 1.5, py - 1.5, px + 1.5, py + 1.5), fill=ACCENT)
            if len(pts) >= 2:
                draw.line(pts, fill=ACCENT, width=2)
            draw.text((gx1 - 48, gy0 + 2), f"{ymax:.0f}ms", font=self.fonts.tiny, fill=DIM)
        else:
            draw.text((88, 92), "按 Enter 开始持续 Ping", font=self.fonts.small, fill=DIM)

        last_line = st["lines"][-1] if st.get("lines") else "[Enter]开始/停 [M]切TCP [E]改目标 [Esc]返回"
        draw.text((6, 132), trunc(draw, last_line, self.fonts.small, W - 12), font=self.fonts.small, fill=SKY)

    def _draw_tool_port(self, draw: ImageDraw.ImageDraw) -> None:
        draw.text((6, 22), trunc(draw, f"端口: {self.port_host}", self.fonts.body, 155), font=self.fonts.body, fill=ACCENT)
        pill(draw, 166, 22, self.port_spec[:10], self.fonts.tiny, SKY_BG, SKY, px=4, h=13)
        draw.text((236, 23), "[M]预设 [E]IP", font=self.fonts.tiny, fill=DIM)

        if self.port_running:
            draw.text((92, 78), "端口扫描中，请稍候...", font=self.fonts.body, fill=ACCENT)
            return
        res = self.port_result
        if not res:
            draw.text((54, 72), "按 Enter 开始扫描 · [S]自定义端口", font=self.fonts.small, fill=MUTED)
            return
        if res.get("error"):
            draw.text((12, 72), trunc(draw, res["error"], self.fonts.small, W - 24), font=self.fonts.small, fill=CRIMSON)
            return

        draw.text((6, 39), f"开放:{res['open_count']}  关闭:{res['closed_count']}  无响应:{res['timeout_count']}", font=self.fonts.small, fill=GREEN)
        rows = res.get("results", [])
        # Show open ports first on small screen
        rows_sorted = sorted(rows, key=lambda r: (0 if r["state"] == "开放" else (1 if r["state"] == "关闭" else 2), r["port"]))
        self.port_scroll = min(self.port_scroll, max(0, len(rows_sorted) - 5))
        y = 56
        for r in rows_sorted[self.port_scroll : self.port_scroll + 5]:
            col = GREEN if r["state"] == "开放" else (MUTED if r["state"] == "关闭" else DIM)
            line = f"{r['port']:<5} {r['state']} {r['service']} {r['banner']}".strip()
            draw.text((8, y), trunc(draw, line, self.fonts.small, W - 16), font=self.fonts.small, fill=col)
            y += 17

    def _draw_tool_tcp(self, draw: ImageDraw.ImageDraw) -> None:
        modes = ["TCP客户端", "TCP监听", "UDP收发"]
        st = self.tcp_mgr.status()
        pill(draw, 6, 22, modes[self.tcp_submode], self.fonts.tiny, ACCENT_BG, ACCENT, px=5, h=13)
        draw.text((76, 22), trunc(draw, f"{self.tcp_host}:{self.tcp_port}", self.fonts.small, 145), font=self.fonts.small, fill=TEXT)
        pill(draw, 228, 22, "HEX" if self.tcp_hex else "TXT", self.fonts.tiny, SLATE_BG, SKY, px=4, h=13)
        draw.text((264, 23), "[M]模式", font=self.fonts.tiny, fill=DIM)

        state_s = f"已连:{st['tcp_peer']}" if st["tcp_connected"] else (f"监听:{st['tcp_server_port']}({len(st['tcp_server_peers'])})" if st["tcp_server_port"] else "未连接")
        draw.text((6, 38), trunc(draw, f"状态: {state_s}  发: {self.tcp_payload}", self.fonts.tiny, W - 12), font=self.fonts.tiny, fill=MUTED)

        draw.rounded_rectangle((6, 52, W - 6, 130), radius=4, fill=CARD_BG, outline=BORDER)
        logs = st.get("logs", [])[-4:]
        if not logs:
            draw.text((14, 82), "[Enter]连接/发送  [E]改地址  [S]改数据", font=self.fonts.small, fill=DIM)
        else:
            y = 56
            for lg in logs:
                col = GREEN if lg["dir"] == "RX" else (SKY if lg["dir"] == "TX" else (CRIMSON if lg["dir"] == "ERR" else MUTED))
                txt = lg["hex"] if (self.tcp_hex and lg["hex"]) else lg["text"]
                draw.text((10, y), trunc(draw, f"[{lg['dir']}] {txt}", self.fonts.small, W - 20), font=self.fonts.small, fill=col)
                y += 18
        draw.text((6, 134), "[Enter]执行 [E]地址 [S]内容 [H]HEX [D]断开", font=self.fonts.tiny, fill=DIM)

    def _draw_tool_http(self, draw: ImageDraw.ImageDraw) -> None:
        m = self.http_methods[self.http_method_idx]
        pill(draw, 6, 22, m, self.fonts.tiny, ACCENT_BG, ACCENT, px=5, h=13)
        draw.text((46, 22), trunc(draw, self.http_url, self.fonts.small, 210), font=self.fonts.small, fill=TEXT)
        draw.text((262, 23), "[E]改", font=self.fonts.tiny, fill=DIM)

        if self.http_running:
            draw.text((100, 78), "HTTP 请求中...", font=self.fonts.body, fill=ACCENT)
            return
        res = self.http_result
        if not res:
            draw.text((24, 72), "[Enter]发送 [M]方法 [S]收藏 [E]改URL", font=self.fonts.small, fill=MUTED)
            return
        if not res.get("ok"):
            draw.text((10, 56), trunc(draw, res.get("error", "请求失败"), self.fonts.small, W - 20), font=self.fonts.small, fill=CRIMSON)
            return

        t = res.get("timings", {})
        st_col = GREEN if 200 <= res["status"] < 300 else (AMBER if res["status"] < 400 else CRIMSON)
        draw.text((6, 38), f"HTTP {res['status']} {res['reason']} ({res['body_bytes']}B)", font=self.fonts.small, fill=st_col)
        draw.text((6, 52), f"DNS {t.get('dns_ms',0)} | 连 {t.get('connect_ms',0)} | TLS {t.get('tls_ms',0)} | 首 {t.get('ttfb_ms',0)} | 总 {t.get('total_ms',0)}ms", font=self.fonts.tiny, fill=SKY)

        y = 66
        cert = res.get("cert") or {}
        if cert.get("issuer"):
            draw.text((6, y), trunc(draw, f"证书: {cert['issuer']} (剩{cert.get('days_left','?')}天)", self.fonts.tiny, W - 12), font=self.fonts.tiny, fill=AMBER)
            y += 14

        lines = (res.get("body_preview") or "").splitlines() or ["(空响应体)"]
        self.http_scroll = min(self.http_scroll, max(0, len(lines) - 4))
        draw.rounded_rectangle((6, y, W - 6, 146), radius=4, fill=CARD_BG, outline=BORDER)
        ly = y + 3
        for ln in lines[self.http_scroll : self.http_scroll + 4]:
            if ly + 12 > 145:
                break
            draw.text((10, ly), trunc(draw, ln, self.fonts.tiny, W - 20), font=self.fonts.tiny, fill=MUTED)
            ly += 14

    def _draw_tool_dns(self, draw: ImageDraw.ImageDraw) -> None:
        qt = self.dns_type_list[self.dns_type_idx]
        r_lbl, r_ip = DNS_RESOLVERS[self.dns_res_idx]
        pill(draw, 6, 22, qt, self.fonts.tiny, ACCENT_BG, ACCENT, px=5, h=13)
        draw.text((48, 22), trunc(draw, self.dns_name, self.fonts.small, 160), font=self.fonts.small, fill=TEXT)
        draw.text((212, 23), trunc(draw, f"@{r_ip or r_lbl}", self.fonts.tiny, 100), font=self.fonts.tiny, fill=SKY)

        if self.dns_running:
            draw.text((104, 78), "DNS 查询中...", font=self.fonts.body, fill=ACCENT)
            return
        res = self.dns_result
        if not res:
            draw.text((20, 74), "[Enter]查询 [M]记录类型 [S]DNS源 [E]域名", font=self.fonts.small, fill=MUTED)
            return
        if res.get("error"):
            draw.text((10, 58), trunc(draw, res["error"], self.fonts.small, W - 20), font=self.fonts.small, fill=CRIMSON)
            return

        draw.text((6, 39), f"{res['rcode']} · {res['resolver']} · {res['rtt_ms']}ms", font=self.fonts.tiny, fill=GREEN)
        recs = res.get("records", [])
        if not recs:
            draw.text((10, 62), "无匹配记录", font=self.fonts.small, fill=MUTED)
            return
        self.dns_scroll = min(self.dns_scroll, max(0, len(recs) - 5))
        y = 54
        for r in recs[self.dns_scroll : self.dns_scroll + 5]:
            draw.text((8, y), trunc(draw, f"{r['type']} ({r['ttl']}s) {r['value']}", self.fonts.small, W - 16), font=self.fonts.small, fill=TEXT)
            y += 17

    def _draw_tool_trace(self, draw: ImageDraw.ImageDraw) -> None:
        draw.text((6, 22), trunc(draw, f"路由追踪: {self.trace_target}", self.fonts.body, 220), font=self.fonts.body, fill=ACCENT)
        draw.text((232, 23), "[E]目标 [Enter]", font=self.fonts.tiny, fill=DIM)

        if self.trace_running:
            draw.text((76, 78), "逐跳追踪中，请稍候...", font=self.fonts.body, fill=ACCENT)
            return
        res = self.trace_result
        if not res:
            draw.text((54, 74), "按 Enter 开始无root路由追踪", font=self.fonts.small, fill=MUTED)
            return
        if not res.get("ok"):
            draw.text((10, 58), trunc(draw, res.get("error", "追踪失败"), self.fonts.small, W - 20), font=self.fonts.small, fill=CRIMSON)
            return

        draw.text((6, 39), f"目标 {res.get('target_ip','')} · 方式 {res.get('method','')}", font=self.fonts.tiny, fill=SKY)
        hops = res.get("hops", [])
        self.trace_scroll = min(self.trace_scroll, max(0, len(hops) - 5))
        y = 54
        for h in hops[self.trace_scroll : self.trace_scroll + 5]:
            rtt_s = f"{h['rtt_ms']}ms" if h.get("rtt_ms") is not None else "*"
            col = TEXT if h["ip"] != "*" else DIM
            draw.text((8, y), f"{h['hop']:>2}  {h['ip']:<16} {rtt_s}", font=self.fonts.small, fill=col)
            y += 17

    def _draw_records(self, draw: ImageDraw.ImageDraw) -> None:
        diff = self.store.diff_latest_vs_previous()
        draw.rounded_rectangle((6, 22, W - 6, 60), radius=5, fill=CARD_BG, outline=BORDER)
        if diff["has_prev"]:
            add_n = len(diff["added"])
            off_n = len(diff["offline"])
            draw.text((12, 25), f"对比上次: 新增 +{add_n}  离线 -{off_n}  稳定 {diff['unchanged']}", font=self.fonts.small, fill=TEXT)
            summary = ""
            if diff["added"]:
                summary += "新:" + ",".join(d["ip"] for d in diff["added"][:2]) + " "
            if diff["offline"]:
                summary += "离:" + ",".join(d["ip"] for d in diff["offline"][:2])
            draw.text((12, 42), trunc(draw, summary or "无新增或离线变化", self.fonts.tiny, W - 24), font=self.fonts.tiny, fill=CRIMSON if add_n else GREEN)
        else:
            draw.text((12, 28), "尚无历史对比（完成2次扫描后自动对比）", font=self.fonts.small, fill=MUTED)
            draw.text((12, 44), f"当前已保存记录: {len(self.store.scans)} 条", font=self.fonts.tiny, fill=DIM)

        # History list
        scans_rev = list(reversed(self.store.scans))
        y = 65
        if not scans_rev:
            draw.text((86, 88), "暂无扫描历史记录", font=self.fonts.small, fill=DIM)
        else:
            for i, sc in enumerate(scans_rev[:3]):
                sel = i == self.rec_idx
                draw.rounded_rectangle((6, y, W - 6, y + 19), radius=4, fill=ROW_SEL if sel else ROW_BG, outline=ACCENT if sel else BORDER)
                ts = sc.get("timestamp", "")[5:16]
                line = f"{ts}  {sc.get('iface','')}  {sc.get('count',0)}台 (+{sc.get('new_count',0)})"
                draw.text((12, y + 3), trunc(draw, line, self.fonts.small, W - 24), font=self.fonts.small, fill=TEXT)
                y += 21

        draw.rounded_rectangle((6, 130, W - 6, 148), radius=4, fill=ROW_BG, outline=BORDER)
        draw.text((12, 133), "[E]导出JSON  [S]导出CSV  [Enter]加载历史", font=self.fonts.small, fill=ACCENT)

    def _draw_editor_modal(self, draw: ImageDraw.ImageDraw) -> None:
        draw.rounded_rectangle((14, 38, W - 14, 132), radius=6, fill=(16, 22, 38), outline=ACCENT, width=2)
        draw.text((22, 45), self.edit_label, font=self.fonts.small, fill=ACCENT)
        draw.rounded_rectangle((22, 64, W - 22, 92), radius=4, fill=(8, 12, 20), outline=BORDER)
        shown = self.edit_buf[: self.edit_cursor] + "|" + self.edit_buf[self.edit_cursor :]
        if draw.textlength(shown, font=self.fonts.body) > W - 56:
            shown = "…" + shown[-28:]
        draw.text((28, 71), shown, font=self.fonts.body, fill=TEXT)
        draw.text((22, 100), "↑/↓ 选历史   Enter 确认   Esc 取消", font=self.fonts.tiny, fill=MUTED)
        draw.text((22, 114), "长网址推荐用手机打开网页端输入", font=self.fonts.tiny, fill=DIM)

    def _draw_toast(self, draw: ImageDraw.ImageDraw, msg: str) -> None:
        tw = min(W - 24, int(draw.textlength(msg, font=self.fonts.small)) + 16)
        x0 = (W - tw) // 2
        draw.rounded_rectangle((x0, 126, x0 + tw, 146), radius=5, fill=(28, 36, 56), outline=ACCENT)
        draw.text((x0 + 8, 130), trunc(draw, msg, self.fonts.small, tw - 16), font=self.fonts.small, fill=TEXT)

    # ------------------------------------------------------------------
    # Sample data for headless screenshot previews
    # ------------------------------------------------------------------
    def load_sample_data(self) -> None:
        self.ifaces = [
            {"iface": "eth0", "kind": "ethernet", "label": "有线", "ip": "192.168.1.88", "prefix": 24, "subnet": "192.168.1.0/24", "gateway": "192.168.1.1", "dns": ["223.5.5.5"]},
            {"iface": "wlan0", "kind": "wifi", "label": "无线", "ip": "192.168.1.105", "prefix": 24, "subnet": "192.168.1.0/24", "gateway": "192.168.1.1", "dns": ["223.5.5.5"]},
        ]
        self.scan_msg = "完成: 9台 (新增2)"
        self.devices = [
            {"ip": "192.168.1.1", "mac": "50:c7:bf:12:34:56", "vendor": "TP-Link", "hostname": "OpenWrt-GW", "category": "路由器/网关", "reason": "本网段默认网关", "rtt_ms": 1.2, "open_ports": [53, 80, 443], "services": ["urn:schemas-upnp-org:device:InternetGatewayDevice"], "is_new": False, "note": "主路由"},
            {"ip": "192.168.1.12", "mac": "3c:22:fb:08:4d:e2", "vendor": "Apple", "hostname": "MacBook-Pro", "category": "电脑", "reason": "主机名/桌面协议", "rtt_ms": 3.5, "open_ports": [22, 445, 548], "services": ["_smb._tcp.local", "_ssh._tcp.local"], "is_new": False, "note": ""},
            {"ip": "192.168.1.25", "mac": "a4:83:e7:99:1a:02", "vendor": "Apple", "hostname": "iPhone-16", "category": "手机/平板", "reason": "iOS同步端口(62078)", "rtt_ms": 6.4, "open_ports": [62078], "services": ["_airplay._tcp.local"], "is_new": False, "note": ""},
            {"ip": "192.168.1.40", "mac": "00:11:32:aa:bb:cc", "vendor": "Synology", "hostname": "DS923-NAS", "category": "NAS/服务器", "reason": "NAS特征(Synology)", "rtt_ms": 1.8, "open_ports": [22, 80, 445, 5000, 5001], "services": ["_smb._tcp.local"], "is_new": False, "note": ""},
            {"ip": "192.168.1.66", "mac": "24:6f:28:11:22:33", "vendor": "Espressif", "hostname": "esp32-sensor", "category": "IoT", "reason": "IoT厂商(Espressif)", "rtt_ms": 8.1, "open_ports": [80, 1883], "services": ["_esphomelib._tcp.local"], "is_new": True, "note": ""},
            {"ip": "192.168.1.72", "mac": "10:e1:77:44:55:66", "vendor": "Commscope", "hostname": "Bambu-P2S", "category": "IoT", "reason": "智能家居/ESP协议特征", "rtt_ms": 4.9, "open_ports": [80, 8883], "services": [], "is_new": False, "note": "3D打印机"},
            {"ip": "192.168.1.80", "mac": "44:19:b6:77:88:99", "vendor": "Hikvision", "hostname": "IPC-Door", "category": "摄像头", "reason": "开放RTSP(554)", "rtt_ms": 2.4, "open_ports": [80, 554, 8000], "services": [], "is_new": False, "note": ""},
            {"ip": "192.168.1.95", "mac": "00:1b:a9:33:22:11", "vendor": "Brother", "hostname": "HL-L2350", "category": "打印机", "reason": "打印端口/IPP服务", "rtt_ms": 5.2, "open_ports": [80, 631, 9100], "services": ["_ipp._tcp.local"], "is_new": False, "note": ""},
            {"ip": "192.168.1.119", "mac": "da:a1:19:88:77:66", "vendor": "随机MAC（隐私地址）", "hostname": "", "category": "手机/平板", "reason": "随机隐私MAC(常见于手机/平板)", "rtt_ms": 11.3, "open_ports": [], "services": [], "is_new": True, "note": ""},
        ]
        # Populate sample scans for Records tab
        self.store.scans = [
            {"timestamp": "2026-12-30 14:20:00", "iface": "eth0", "subnet": "192.168.1.0/24", "count": 8, "new_count": 0, "devices": self.devices[:-2] + [{"ip": "192.168.1.102", "mac": "88:c3:97:11:22:33", "vendor": "Xiaomi", "hostname": "Mi-Pad", "category": "手机/平板"}]},
            {"timestamp": "2026-12-30 15:40:12", "iface": "eth0", "subnet": "192.168.1.0/24", "count": 9, "new_count": 2, "devices": self.devices},
        ]
        # Sample Ping session stats
        self.ping_target = "192.168.1.1"
        self.ping_sess = PingSession("192.168.1.1", mode="icmp")
        self.ping_sess.running = True
        self.ping_sess.sent = 20
        self.ping_sess.received = 19
        self.ping_sess.rtts = [2.1, 2.4, 1.9, 3.2, 2.8, 2.3, 4.5, 2.2, None, 2.6, 2.1, 3.0, 2.5, 2.2, 1.8, 2.9, 2.4, 2.3, 2.7, 2.1]
        self.ping_sess.lines = ["#20 2.1 ms"]
        # Sample HTTP result
        self.http_url = "https://httpbin.org/get"
        self.http_result = {
            "ok": True, "status": 200, "reason": "OK", "body_bytes": 318,
            "timings": {"dns_ms": 6.2, "connect_ms": 14.5, "tls_ms": 29.1, "ttfb_ms": 48.3, "total_ms": 98.1},
            "cert": {"issuer": "Amazon / DigiCert", "days_left": 142},
            "body_preview": '{\n  "args": {},\n  "headers": {\n    "Host": "httpbin.org",\n    "User-Agent": "Z0_NetSword/0.1.4"\n  }\n}',
        }

    def run(self) -> None:
        fb = Framebuffer("/dev/fb0")
        kb = KeyboardInput()
        self.web_srv.start()
        try:
            while True:
                fb.blit_pil(self.render())
                ev = kb.read_event(timeout=0.18, text_mode=self.edit_active)
                if ev is None:
                    continue
                kind, val = ev
                if self.edit_active:
                    self.handle_edit_event(kind, val)
                else:
                    if kind == "KEY":
                        if not self.handle_key(val):
                            break
        finally:
            self._scan_cancel.set()
            if self.ping_sess and self.ping_sess.running:
                self.ping_sess.stop()
            self.wifi.close()
            self.tcp_mgr.close_all()
            self.web_srv.stop()
            kb.close()
            fb.close()


def render_previews(out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ui = NetSwordUI(preview=True)
    ui.load_sample_data()

    # 1. Overview
    ui.tab = 0
    ui.render().save(out / "01_overview.png")
    # 2. Devices list
    ui.tab = 1
    ui.detail_open = False
    ui.dev_idx = 4  # highlight NEW Espressif device
    ui.render().save(out / "02_devices.png")
    # 3. Device detail
    ui.detail_open = True
    ui.render().save(out / "03_device_detail.png")
    # 4. Tools submenu
    ui.detail_open = False
    ui.tab = 2
    ui.active_tool = None
    ui.render().save(out / "04_tools_menu.png")
    # 5. Ping sparkline
    ui.active_tool = 0
    ui.render().save(out / "05_tool_ping.png")
    # 6. HTTP tool
    ui.active_tool = 3
    ui.render().save(out / "06_tool_http.png")
    # 7. Records & diff
    ui.active_tool = None
    ui.tab = 3
    ui.render().save(out / "07_records.png")
    # 8-10. Wi-Fi analyzer
    ui.load_wifi_sample()
    ui.tab = 2
    ui.active_tool = 6
    ui.wifi_view = 0
    ui.render().save(out / "08_wifi_analyzer.png")
    ui.wifi_view = 1
    ui.wifi_band = "2.4 GHz"
    ui.render().save(out / "09_wifi_channels.png")
    ui.wifi_view = 2
    ui.render().save(out / "10_wifi_signal.png")


def main() -> None:
    ap = argparse.ArgumentParser(description="Z0_NetSword (网剑) UI")
    ap.add_argument("--preview-dir", default="", help="Render 320x170 preview PNGs to directory and exit")
    ap.add_argument("--web-port", type=int, default=int(os.environ.get("NETSWORD_WEB_PORT", "8089")))
    args = ap.parse_args()
    if args.preview_dir:
        render_previews(args.preview_dir)
        return
    NetSwordUI(preview=False, web_port=args.web_port).run()


if __name__ == "__main__":
    main()
