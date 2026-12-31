"""Polished 320x170 hierarchical menu-first LCD UI for Z0_NSword (网剑) v0.2.2."""

from __future__ import annotations

import argparse
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFont

from . import APP_DISPLAY_ZH, APP_NAME, __version__
from .card_menu import CardMenuMixin, NAV_LEFT, NAV_RIGHT
from .discovery import CATEGORIES, CATEGORY_SHORT, scan_lan
from .fb import Framebuffer
from .input import KeyboardInput
from .netinfo import get_primary_ip, list_interfaces
from .netconfig_ui import NetConfigUIMixin
from .plc_ui import PlcUIMixin
from .serial_ui import SerialUIMixin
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
from .http_ui import HttpUIMixin

W, H = 320, 170

# High-contrast dark "Crimson Forge / NetSword" palette
BG = (11, 14, 24)
HEADER_BG = (18, 22, 36)
TAB_BG = (15, 19, 32)
CARD_BG = (20, 27, 45)
ROW_BG = (19, 25, 42)
ROW_SEL = (46, 33, 52)
BORDER = (46, 58, 86)
ACCENT = (249, 115, 22)      # Electric orange
ACCENT_BG = (68, 34, 14)
CRIMSON = (239, 68, 68)      # Alert / Write danger red
CRIMSON_BG = (76, 20, 28)
GREEN = (16, 185, 129)
GREEN_BG = (14, 58, 46)
AMBER = (245, 158, 11)
AMBER_BG = (68, 48, 12)
SKY = (56, 189, 248)
TEXT = (241, 245, 249)
MUTED = (148, 163, 184)
DIM = (100, 116, 139)

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/netsword/fonts/DroidSansFallbackFull.ttf",
    str(Path(__file__).resolve().parent.parent / "assets" / "fonts" / "DroidSansFallbackFull.ttf"),
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/netsword/fonts/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

# Main Menu categories: (cat_title, [(screen_id, title, subtitle, badge)])
MENU_CATEGORIES: list[tuple[str, list[tuple[str, str, str, str]]]] = [
    ("网络侦测", [
        ("lan", "局域网侦测", "设备扫描 · 厂商识别 · 变更记录", "LAN"),
        ("wifi", "Wi-Fi 分析仪", "周边热点 · 信道拥挤 · 实时信号", "WiFi"),
        ("netconfig", "网络配置", "IP · 掩码 · 网关 · DNS · 常用方案", "NET"),
    ]),
    ("网络诊断", [
        ("ping", "Ping 测试", "ICMP/TCP 连续延迟与波形", "PING"),
        ("port", "端口扫描", "常用/自定义端口快速探测", "PORT"),
        ("trace", "路由追踪", "非root 逐跳路径与延迟", "TRAC"),
        ("dns", "DNS 查询", "A/AAAA/CNAME/MX/TXT 解析", "DNS"),
    ]),
    ("协议调试", [
        ("tcp", "TCP / UDP", "客户端收发与本机监听调试", "SOCK"),
        ("http", "HTTP 请求", "耗时分解 · TLS证书 · 收藏", "HTTP"),
        ("serial", "串口通讯", "UART 收发 · HEX · 快捷指令", "UART"),
    ]),
    ("工业协议", [
        ("modbus", "Modbus TCP", "FC01-16 点位读写与定时轮询", "MBUS"),
        ("s7", "西门子 S7", "DB/M/I/Q 点位读写与定时轮询", "S7"),
    ]),
]

SCREEN_TITLES: dict[str, str] = {
    "menu": f"{APP_DISPLAY_ZH} v{__version__[:3]}",
    "lan": "局域网侦测",
    "lan_detail": "设备详情",
    "wifi": "Wi-Fi 分析仪",
    "netconfig": "网络配置",
    "ping": "Ping 测试",
    "port": "端口扫描",
    "trace": "路由追踪",
    "dns": "DNS 查询",
    "tcp": "TCP / UDP",
    "http": "HTTP 请求",
    "serial": "串口通讯",
    "modbus": "Modbus TCP",
    "s7": "西门子 S7",
}


class FontPack:
    def __init__(self) -> None:
        font_path = None
        for p in FONT_CANDIDATES:
            if os.path.exists(p):
                font_path = p
                break
        if font_path:
            self.big = ImageFont.truetype(font_path, 15)
            self.title = ImageFont.truetype(font_path, 12)
            self.body = ImageFont.truetype(font_path, 11)
            self.small = ImageFont.truetype(font_path, 10)
            self.tiny = ImageFont.truetype(font_path, 9)
        else:
            d = ImageFont.load_default()
            self.big = self.title = self.body = self.small = self.tiny = d


def trunc(draw: ImageDraw.ImageDraw, text: str, font: Any, max_w: int) -> str:
    if not text:
        return ""
    from . import i18n
    text = i18n.tr(str(text))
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


class _TDraw:
    """ImageDraw proxy that translates Chinese UI text to English when lang == 'en'."""

    def __init__(self, draw: Any) -> None:
        self._d = draw

    def __getattr__(self, name: str) -> Any:
        return getattr(self._d, name)

    @property
    def _image(self):
        return self._d._image

    def text(self, xy, text, *args, **kwargs):
        from . import i18n
        return self._d.text(xy, i18n.tr(text), *args, **kwargs)

    def textlength(self, text, *args, **kwargs):
        from . import i18n
        return self._d.textlength(i18n.tr(text), *args, **kwargs)

    def multiline_text(self, xy, text, *args, **kwargs):
        from . import i18n
        return self._d.multiline_text(xy, i18n.tr(text), *args, **kwargs)


class NetSwordUI(CardMenuMixin, WifiUIMixin, PlcUIMixin, SerialUIMixin, NetConfigUIMixin, HttpUIMixin):
    def __init__(self, preview: bool = False, web_port: int = 8089) -> None:
        self.fonts = FontPack()
        self.preview = preview
        self.web_port = web_port
        self.store = Store()
        self.tcp_mgr = TcpUdpManager()
        self._lock = threading.Lock()

        # Hierarchical navigation stack (always starts on Main Menu)
        self.nav_stack: list[str] = ["menu"]
        self.menu_cat_idx = 0
        self.menu_item_idx = 0
        self.menu_deck_idx = 0  # 0 = animated logo card, 1..12 = tools

        # UI language (persisted in state.json)
        from . import i18n
        self.lang = "en" if self.store.state.get("lang") == "en" else "zh"
        i18n.set_lang(self.lang)

        # LAN Detective state (inner views: 0=概览, 1=设备, 2=记录)
        self.lan_view = 0
        self.ifaces: list[dict[str, Any]] = []
        self.iface_idx = 0
        self.devices: list[dict[str, Any]] = []
        self.scan_running = False
        self.scan_progress = 0.0
        self.scan_msg = "按 Enter 开始扫描局域网"
        self._scan_cancel = threading.Event()
        self.filter_options = ["全部", "新增"] + list(CATEGORIES)
        self.filter_idx = 0
        self.dev_idx = 0
        self.dev_scroll = 0
        self.rec_idx = 0

        # Wi-Fi Analyzer state
        self.wifi_view = 0
        self.wifi_idx = 0
        self.wifi_sort = "signal"
        self.wifi_band = "2.4 GHz"
        self.wifi_detail = False
        self.wifi_selected: dict[str, Any] = {}
        self.wifi = WifiAnalyzer(view_active=lambda: self.current_screen() == "wifi")

        # Ping
        self.ping_target = (self.store.get_history("ping") or ["192.168.1.1"])[0]
        self.ping_mode = "icmp"
        self.ping_tcp_port = 80
        self.ping_sess: PingSession | None = None

        # Port test
        self.port_host = (self.store.get_history("port") or ["192.168.1.1"])[0]
        self.port_preset_names = list(PORT_PRESETS.keys())
        self.port_preset_idx = 0
        self.port_spec = self.port_preset_names[0]
        self.port_running = False
        self.port_result: dict[str, Any] | None = None
        self.port_scroll = 0

        # TCP/UDP
        self.tcp_submode = 0  # 0: TCP客户端, 1: TCP监听, 2: UDP收发
        self.tcp_host = "127.0.0.1"
        self.listen_host = "*"
        self.tcp_port = 8080
        self.tcp_payload = "hello"
        self.tcp_hex = False
        self.tcp_crlf = True
        self.tcp_scroll = 0

        # HTTP
        self.http_method_idx = 0
        self.http_url = (self.store.get_history("http_url") or ["https://httpbin.org/get"])[0]
        self.http_fav_idx = 0
        self.http_running = False
        self.http_result: dict[str, Any] | None = None
        self.http_scroll = 0
        self._init_http_state()

        # DNS
        self.dns_name = (self.store.get_history("dns") or ["example.com"])[0]
        self.dns_type_list = list(DNS_TYPES.keys())
        self.dns_type_idx = 0
        self.dns_res_idx = 0
        self.dns_running = False
        self.dns_result: dict[str, Any] | None = None
        self.dns_scroll = 0

        # Traceroute
        self.trace_target = (self.store.get_history("trace") or ["223.5.5.5"])[0]
        self.trace_running = False
        self.trace_result: dict[str, Any] | None = None
        self.trace_scroll = 0

        # PLC (Modbus TCP + Siemens S7) & Serial state
        self._init_plc_state()
        self._init_serial_state()
        self._init_netconfig_state()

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

        # Ephemeral Web server (started only in live run)
        self.web_srv = EphemeralWebServer(
            get_state_cb=self.get_web_state,
            trigger_scan_cb=self.start_scan,
            store=self.store,
            tcp_mgr=self.tcp_mgr,
            port=self.web_port,
        )
        def on_listen_changed(host: str, port: int) -> None:
            self.listen_host = host
            self.tcp_port = port

        self.web_srv.listen_changed = on_listen_changed
        self.web_srv.wifi = self.wifi
        self.web_srv.serial_mgr = self.serial_mgr
        self.web_srv.netcfg = self.nc_mgr
        self.web_srv.http_wb = self.http_wb
        self.web_srv.lang_getter = lambda: self.lang
        self.web_srv.lang_setter = lambda lang: self.set_language(lang, persist=True)

        if not preview:
            self.refresh_interfaces()
            if self.store.scans:
                self.devices = list(self.store.scans[-1].get("devices", []))
                self.scan_msg = f"上次扫描: {self.store.scans[-1].get('timestamp', '')[-8:]} ({len(self.devices)}台)"

    # ------------------------------------------------------------------
    # Navigation stack
    # ------------------------------------------------------------------
    def current_screen(self) -> str:
        return self.nav_stack[-1] if self.nav_stack else "menu"

    def push_screen(self, screen: str) -> None:
        if self.current_screen() == screen:
            return
        self.nav_stack.append(screen)
        if screen == "tcp" and not self.preview:
            self.refresh_interfaces()
        if screen == "wifi":
            self.wifi_idx = 0
            self.wifi_view = 0
            self.wifi_detail = False
            if not self.preview:
                self.wifi.activate()
        elif screen == "serial" and not self.preview:
            self._refresh_serial_ports()
        elif screen == "netconfig":
            self.nc_enter()

    def pop_screen(self) -> bool:
        """Pop one step back. Returns True if popped, False if already on Main Menu."""
        if len(self.nav_stack) <= 1:
            self.toast("Hold Esc to exit" if getattr(self, "lang", "zh") == "en" else "长按 Esc 退出", 1.5)
            return False
        leaving = self.nav_stack.pop()
        if leaving == "modbus":
            self.mb_polling = False
        elif leaving == "s7":
            self.s7_polling = False
        elif leaving == "ping" and self.ping_sess and self.ping_sess.running:
            self.ping_sess.stop()
        elif leaving == "http":
            self.http_on_leave()
        return True

    def toast(self, msg: str, dur: float = 2.0) -> None:
        self._crash_toast = False
        self.toast_msg = msg
        self.toast_until = time.monotonic() + dur

    def refresh_interfaces(self) -> None:
        self.ifaces = list_interfaces()
        if self.iface_idx >= len(self.ifaces):
            self.iface_idx = 0

    def current_iface(self) -> dict[str, Any]:
        if self.ifaces:
            return self.ifaces[self.iface_idx % len(self.ifaces)]
        return {"iface": "eth0", "kind": "ethernet", "label": "有线", "ip": "", "prefix": 24, "subnet": "", "gateway": "", "dns": []}

    def get_web_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ifaces": list(self.ifaces),
                "iface_idx": self.iface_idx,
                "devices": list(self.devices),
                "scan_running": self.scan_running,
                "scan_progress": self.scan_progress,
                "scan_msg": self.scan_msg,
                "scans": list(self.store.scans[-10:]),
                "diff": self.store.diff_latest_vs_previous(),
                "http_favorites": self.store.get_http_favorites(),
                "version": __version__,
            }

    def start_scan(self, iface_name: str = "") -> None:
        with self._lock:
            if self.scan_running:
                return
            self.scan_running = True
            self.scan_progress = 0.02
            self.scan_msg = "正在初始化扫描..."
            self._scan_cancel.clear()

        if iface_name:
            for idx, item in enumerate(self.ifaces):
                if item.get("iface") == iface_name:
                    self.iface_idx = idx
                    break
        iface_info = dict(self.current_iface())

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
    def open_editor(self, label: str, initial: str, hist: str | list[str], cb: Callable[[str], None], allow_empty: bool = False) -> None:
        self.edit_allow_empty = allow_empty
        self.edit_active = True
        self.edit_label = label
        self.edit_buf = initial
        self.edit_cursor = len(initial)
        self.edit_history = self.store.get_history(hist) if isinstance(hist, str) else list(hist)
        self.edit_hist_idx = -1
        self.edit_cb = cb

    def handle_edit_event(self, kind: str, val: str) -> bool:
        """Returns False if user long-pressed Esc or Ctrl+Q to exit app."""
        if kind == "KEY" and val in ("ESC_LONG", "QUIT"):
            self.edit_active = False
            return False
        if kind == "CHAR":
            self.edit_buf = self.edit_buf[: self.edit_cursor] + val + self.edit_buf[self.edit_cursor :]
            self.edit_cursor += 1
            return True
        if val in ("ESC", "ESC_SHORT"):
            self.edit_active = False
            return True
        if val == "ENTER":
            txt = self.edit_buf.strip()
            cb = self.edit_cb
            self.edit_active = False
            if cb and (txt or getattr(self, "edit_allow_empty", False)):
                cb(txt)
            return True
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
        return True

    # ------------------------------------------------------------------
    # Key event handling (navigation mode)
    # ------------------------------------------------------------------
    def handle_key(self, key: str) -> bool:
        """Return False to exit app."""
        if key in ("QUIT", "ESC_LONG"):
            return False

        # Confirm modal intercepts keys first
        if self.confirm_active:
            if key in ("ESC", "ESC_SHORT", "BACK"):
                self.confirm_active = False
                self.confirm_cb = None
                self.toast("已取消")
            elif key == "ENTER":
                cb = self.confirm_cb
                self.confirm_active = False
                self.confirm_cb = None
                if cb:
                    cb()
            return True

        # Short-press Esc: pop one step back everywhere
        if key in ("ESC", "ESC_SHORT"):
            if self.http_leave_subview():
                return True
            if self.wifi_leave_detail():
                return True
            if self.netconfig_leave_subview():
                return True
            self.pop_screen()
            return True

        screen = self.current_screen()
        if screen == "menu":
            self._key_menu(key)
        elif screen == "lan":
            self._key_lan(key)
        elif screen == "lan_detail":
            self._key_lan_detail(key)
        elif screen == "wifi":
            if not self._key_wifi(key):
                self.pop_screen()
        elif screen == "ping":
            self._key_ping(key)
        elif screen == "port":
            self._key_port(key)
        elif screen == "tcp":
            self._key_tcp(key)
        elif screen == "http":
            self._key_http(key)
        elif screen == "dns":
            self._key_dns(key)
        elif screen == "trace":
            self._key_trace(key)
        elif screen == "serial":
            self._key_serial(key)
        elif screen == "modbus":
            self._key_modbus(key)
        elif screen == "s7":
            self._key_s7(key)
        elif screen == "netconfig":
            self._key_netconfig(key)
        return True

    def _key_lan(self, key: str) -> None:
        if key in ("1", "2", "3"):
            self.lan_view = int(key) - 1
            return
        if key in ("LEFT", "RIGHT", "TAB"):
            self.lan_view = (self.lan_view + (-1 if key == "LEFT" else 1)) % 3
            return
        if self.lan_view == 0:
            if key == "I":
                self.refresh_interfaces()
                if self.ifaces:
                    self.iface_idx = (self.iface_idx + 1) % len(self.ifaces)
                    self.toast(f"切换到 {self.current_iface().get('iface')}")
            elif key in ("ENTER", "R"):
                if self.scan_running:
                    self._scan_cancel.set()
                    self.toast("正在停止扫描...")
                else:
                    self.refresh_interfaces()
                    self.start_scan()
        elif self.lan_view == 1:
            devs = self.filtered_devices()
            if key == "S":
                self.filter_idx = (self.filter_idx + 1) % len(self.filter_options)
                self.dev_idx = 0
                self.dev_scroll = 0
            elif key == "UP" and devs:
                self.dev_idx = (self.dev_idx - 1) % len(devs)
            elif key == "DOWN" and devs:
                self.dev_idx = (self.dev_idx + 1) % len(devs)
            elif key == "ENTER" and devs:
                self.push_screen("lan_detail")
            elif key == "R":
                self.start_scan()
        else:
            self._key_records(key)

    def _key_lan_detail(self, key: str) -> None:
        devs = self.filtered_devices()
        if not devs or self.dev_idx >= len(devs):
            self.pop_screen()
            return
        dev = devs[self.dev_idx]
        ip = dev.get("ip", "")
        if key == "BACK":
            self.pop_screen()
        elif key == "P" and ip:
            self.ping_target = ip
            self.push_screen("ping")
            self._start_ping()
        elif key == "O" and ip:
            self.port_host = ip
            self.push_screen("port")
            self._start_port_scan()
        elif key == "H" and ip:
            scheme = "https" if 443 in dev.get("open_ports", []) else "http"
            self.http_url = f"{scheme}://{ip}/"
            self.push_screen("http")
            self._start_http()
        elif key == "M" and ip:
            self.mb_host = ip
            self._save_modbus_cfg()
            self.push_screen("modbus")
        elif key == "N":
            dkey = self.store.device_key(dev)
            def _save_note(txt: str) -> None:
                self.store.set_note(dkey, txt)
                dev["note"] = txt
                self.toast("已保存备注")
            self.open_editor("设备备注 (如: 客厅电视)", dev.get("note", ""), [], _save_note)

    def _key_records(self, key: str) -> None:
        scans = self.store.scans
        if key == "UP" and scans:
            self.rec_idx = (self.rec_idx - 1) % len(scans)
        elif key == "DOWN" and scans:
            self.rec_idx = (self.rec_idx + 1) % len(scans)
        elif key == "E":
            p = self.store.export_scan("json")
            self.toast(f"已导出: {p.name}")
        elif key == "S":
            p = self.store.export_scan("csv")
            self.toast(f"已导出: {p.name}")
        elif key == "ENTER" and scans:
            idx = len(scans) - 1 - self.rec_idx
            if 0 <= idx < len(scans):
                self.devices = list(scans[idx].get("devices", []))
                self.lan_view = 1
                self.dev_idx = 0
                self.toast("已加载该次扫描结果")

    def _key_ping(self, key: str) -> None:
        if key == "ENTER":
            if self.ping_sess and self.ping_sess.running:
                self.ping_sess.stop()
            else:
                self._start_ping()
        elif key == "T":
            self.open_editor("Ping 目标 IP/域名", self.ping_target, "ping", self._set_ping_target)
        elif key == "M":
            self.ping_mode = "tcp" if self.ping_mode == "icmp" else "icmp"
            self.toast(f"模式: {'TCP:' + str(self.ping_tcp_port) if self.ping_mode == 'tcp' else 'ICMP'}")
        elif key == "P" and self.ping_mode == "tcp":
            def _set_p(v: str) -> None:
                if v.isdigit():
                    self.ping_tcp_port = max(1, min(65535, int(v)))
            self.open_editor("TCP Ping 端口", str(self.ping_tcp_port), [], _set_p)

    def _key_port(self, key: str) -> None:
        if key == "ENTER":
            self._start_port_scan()
        elif key == "T":
            self.open_editor("目标 IP/域名", self.port_host, "port", lambda v: self._set_attr("port_host", "port", v))
        elif key == "M":
            self.port_preset_idx = (self.port_preset_idx + 1) % len(self.port_preset_names)
            self.port_spec = self.port_preset_names[self.port_preset_idx]
        elif key == "P":
            self.open_editor("端口范围 (如 22,80,443,502)", self.port_spec, [], lambda v: setattr(self, "port_spec", v))
        elif key == "UP":
            self.port_scroll = max(0, self.port_scroll - 1)
        elif key == "DOWN":
            self.port_scroll += 1

    def _key_tcp(self, key: str) -> None:
        if key == "M":
            self.tcp_submode = (self.tcp_submode + 1) % 3
        elif key == "B" or (key == "T" and self.tcp_submode == 1):
            from .listeners import listen_endpoint
            self.open_editor("* = 所有地址；可输入 IP 或 IP:端口",
                             listen_endpoint(self.listen_host, self.tcp_port),
                             ["*"], self._set_listen_endpoint, allow_empty=True)
        elif key == "T":
            from .listeners import listen_endpoint
            def set_remote(v: str) -> None:
                self._set_tcp_endpoint(v)
                if self.tcp_submode == 2:
                    self.tcp_mgr.set_udp_target("manual")
            self.open_editor("主机:端口 (如 192.168.1.10:8080)", listen_endpoint(self.tcp_host, self.tcp_port), "tcp_host", set_remote)
        elif key == "E":
            self.open_editor("发送内容", self.tcp_payload, [], lambda v: setattr(self, "tcp_payload", v))
        elif key == "H":
            self.tcp_hex = not self.tcp_hex
            self.toast("HEX模式" if self.tcp_hex else "文本模式")
        elif key == "ENTER":
            self._tcp_primary_action()
        elif key == "N" and self.tcp_submode in (1, 2):
            msg = self.tcp_mgr.cycle_tcp_target() if self.tcp_submode == 1 else self.tcp_mgr.cycle_udp_target()
            self.toast(msg)
        elif key == "S":
            if self.tcp_submode == 1:
                ok, msg = self.tcp_mgr.tcp_server_send(self.tcp_payload, is_hex=self.tcp_hex, crlf=self.tcp_crlf)
            elif self.tcp_submode == 2:
                st = self.tcp_mgr.status()
                if st["udp_listening"] and st["udp_target"] != "manual" and (
                        st["udp_last_peer"] or st["udp_target"] != "last"):
                    ok, msg = self.tcp_mgr.udp_reply(self.tcp_payload, is_hex=self.tcp_hex, crlf=self.tcp_crlf)
                else:
                    ok, msg = self.tcp_mgr.udp_send(self.tcp_host, self.tcp_port, self.tcp_payload, self.tcp_hex, self.tcp_crlf)
            else:
                ok, msg = self.tcp_mgr.tcp_send(self.tcp_payload, self.tcp_hex, self.tcp_crlf)
            self.toast(msg)
        elif key == "D":
            self.tcp_mgr.close_all()
            self.toast("已断开所有连接")
        elif key == "UP":
            self.tcp_scroll += 1
        elif key == "DOWN":
            self.tcp_scroll = max(0, self.tcp_scroll - 1)

    def _key_dns(self, key: str) -> None:
        if key == "ENTER":
            self._start_dns()
        elif key == "T":
            self.open_editor("查询域名", self.dns_name, "dns", lambda v: self._set_attr("dns_name", "dns", v))
        elif key == "M":
            self.dns_type_idx = (self.dns_type_idx + 1) % len(self.dns_type_list)
        elif key == "S":
            self.dns_res_idx = (self.dns_res_idx + 1) % len(DNS_RESOLVERS)
        elif key == "UP":
            self.dns_scroll = max(0, self.dns_scroll - 1)
        elif key == "DOWN":
            self.dns_scroll += 1

    def _key_trace(self, key: str) -> None:
        if key == "ENTER":
            self._start_trace()
        elif key == "T":
            self.open_editor("追踪目标 IP/域名", self.trace_target, "trace", lambda v: self._set_attr("trace_target", "trace", v))
        elif key == "UP":
            self.trace_scroll = max(0, self.trace_scroll - 1)
        elif key == "DOWN":
            self.trace_scroll += 1

    # ------------------------------------------------------------------
    # Tool runners
    # ------------------------------------------------------------------
    def _set_attr(self, attr: str, hist_key: str, val: str) -> None:
        setattr(self, attr, val)
        self.store.add_history(hist_key, val)

    def _set_ping_target(self, val: str) -> None:
        self.ping_target = val
        self.store.add_history("ping", val)

    def _set_listen_endpoint(self, val: str) -> None:
        from .listeners import normalize_listen_host
        v = val.strip()
        host, port = v, self.tcp_port
        try:
            if v.isdigit() and int(v) <= 65535:
                # A bare numeric value specifies only the listening port.
                if not 1024 <= int(v) <= 65535:
                    raise ValueError("非root模式仅允许监听 1024-65535")
                host, port = self.listen_host, int(v)
            elif v.count(":") == 1 or (v.startswith("[") and "]:" in v):
                host, p = v.rsplit(":", 1)
                if not p.strip().isdigit() or not 1024 <= int(p.strip()) <= 65535:
                    raise ValueError("非root模式仅允许监听 1024-65535")
                port = int(p.strip())
            host = normalize_listen_host(host)
        except ValueError as e:
            self.toast(str(e), 3.0)
            return
        self.listen_host = host
        self.tcp_port = port
        st = self.tcp_mgr.status()
        if (self.tcp_submode == 1 and st["server_listening"]) or (self.tcp_submode == 2 and st["udp_listening"]):
            self.toast("已保存，重新启动监听后生效", 3.0)

    def _set_tcp_endpoint(self, val: str) -> None:
        val = val.strip()
        if val.count(":") > 1 and not (val.startswith("[") and "]:" in val):
            self.tcp_host = val[1:-1] if val.startswith("[") and val.endswith("]") else val
        elif ":" in val:
            h, p = val.rsplit(":", 1)
            h = h.strip()
            if h.startswith("[") and h.endswith("]"):
                h = h[1:-1]
            self.tcp_host = h or self.tcp_host
            if p.strip().isdigit():
                self.tcp_port = max(1, min(65535, int(p.strip())))
        else:
            self.tcp_host = val.strip()
        self.store.add_history("tcp_host", self.tcp_host)

    def _start_ping(self) -> None:
        if self.ping_sess and self.ping_sess.running:
            self.ping_sess.stop()
        self.store.add_history("ping", self.ping_target)
        self.ping_sess = PingSession(self.ping_target, mode=self.ping_mode, tcp_port=self.ping_tcp_port)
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
            if st["client_connected"]:
                self.tcp_mgr.tcp_disconnect()
                self.toast("已断开 TCP")
            else:
                _, msg = self.tcp_mgr.tcp_connect(self.tcp_host, self.tcp_port)
                self.toast(msg)
        elif self.tcp_submode == 1:
            if st["server_listening"]:
                self.tcp_mgr.tcp_stop_server()
                self.toast("已停止监听")
            else:
                if not self.preview:
                    self.refresh_interfaces()
                _, msg = self.tcp_mgr.tcp_listen(max(1024, self.tcp_port), self.listen_host)
                self.toast(msg)
        else:
            if st["udp_listening"]:
                self.tcp_mgr.udp_stop()
                self.toast("已停止 UDP 监听")
            else:
                if not self.preview:
                    self.refresh_interfaces()
                _, msg = self.tcp_mgr.udp_listen(max(1024, self.tcp_port), self.listen_host)
                self.toast(msg)

    def _start_dns(self) -> None:
        if self.dns_running:
            return
        self.dns_running = True
        self.dns_scroll = 0
        qtype = self.dns_type_list[self.dns_type_idx]
        _, resolver = DNS_RESOLVERS[self.dns_res_idx]
        self.store.add_history("dns", self.dns_name)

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
            res = run_traceroute(self.trace_target)
            with self._lock:
                self.trace_result = res
                self.trace_running = False

        threading.Thread(target=_w, daemon=True).start()

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def render(self, esc_progress: float = 0.0, deck_offset: float = 0.0,
               phase: float | None = None) -> Image.Image:
        img = Image.new("RGB", (W, H), BG)
        draw = ImageDraw.Draw(img)
        from . import i18n
        i18n.set_lang(getattr(self, "lang", "zh"))
        if self.lang == "en":
            draw = _TDraw(draw)
        screen = self.current_screen()

        if screen == "menu":
            self._draw_card_menu(draw, offset=deck_offset, phase=phase)
        else:
            self._draw_feature_header(draw, screen)
            if screen == "lan":
                self._draw_lan(draw)
            elif screen == "lan_detail":
                self._draw_device_detail(draw)
            elif screen == "wifi":
                self._draw_wifi(draw)
            elif screen == "ping":
                self._draw_tool_ping(draw)
            elif screen == "port":
                self._draw_tool_port(draw)
            elif screen == "tcp":
                self._draw_tool_tcp(draw)
            elif screen == "http":
                self._draw_tool_http(draw)
            elif screen == "dns":
                self._draw_tool_dns(draw)
            elif screen == "trace":
                self._draw_tool_trace(draw)
            elif screen == "serial":
                self._draw_serial(draw)
            elif screen == "modbus":
                self._draw_modbus(draw)
            elif screen == "s7":
                self._draw_s7(draw)
            elif screen == "netconfig":
                self._draw_netconfig(draw)
            self._draw_footer(draw, self._footer_for(screen))

        if self.edit_active:
            self._draw_editor_modal(draw)
        elif self.confirm_active:
            self._draw_confirm_modal(draw)

        crash_toast = getattr(self, "_crash_toast", False) and time.monotonic() < self.toast_until
        if (screen != "menu" or crash_toast) and self.toast_msg and time.monotonic() < self.toast_until:
            self._draw_toast(draw, self.toast_msg)

        if esc_progress > 0.01:
            self._draw_esc_hold(draw, esc_progress)

        return img

    def _draw_feature_header(self, draw: ImageDraw.ImageDraw, screen: str) -> None:
        draw.rectangle((0, 0, W, 19), fill=HEADER_BG)
        draw.line((0, 19, W, 19), fill=BORDER)
        title = SCREEN_TITLES.get(screen, screen)
        draw.text((6, 3), f"< {title}", font=self.fonts.title, fill=ACCENT)

        # Right status badge per feature
        if screen == "modbus":
            txt = "只读锁" if self.mb_readonly else "可写"
            bg, fg = (GREEN_BG, GREEN) if self.mb_readonly else (CRIMSON_BG, CRIMSON)
            tw = int(draw.textlength(txt, font=self.fonts.tiny)) + 8
            pill(draw, W - tw - 5, 3, txt, self.fonts.tiny, bg, fg, px=4, h=13)
            if self.mb_polling:
                pill(draw, W - tw - 43, 3, "轮询", self.fonts.tiny, ACCENT_BG, ACCENT, px=4, h=13)
        elif screen == "s7":
            txt = "只读锁" if self.s7_readonly else "可写"
            bg, fg = (GREEN_BG, GREEN) if self.s7_readonly else (CRIMSON_BG, CRIMSON)
            tw = int(draw.textlength(txt, font=self.fonts.tiny)) + 8
            pill(draw, W - tw - 5, 3, txt, self.fonts.tiny, bg, fg, px=4, h=13)
            if self.s7_polling:
                pill(draw, W - tw - 43, 3, "轮询", self.fonts.tiny, ACCENT_BG, ACCENT, px=4, h=13)
        elif screen == "serial":
            opened = self.serial_mgr.is_open
            txt = "已打开" if opened else "未打开"
            bg, fg = (GREEN_BG, GREEN) if opened else (ROW_BG, MUTED)
            tw = int(draw.textlength(txt, font=self.fonts.tiny)) + 8
            pill(draw, W - tw - 5, 3, txt, self.fonts.tiny, bg, fg, px=4, h=13)
        else:
            iface = self.current_iface()
            ip = iface.get("ip") or get_primary_ip()
            if ip:
                iw = int(draw.textlength(ip, font=self.fonts.tiny))
                draw.text((W - iw - 6, 4), ip, font=self.fonts.tiny, fill=MUTED)

    def _footer_for(self, screen: str) -> str:
        if screen == "lan":
            if self.lan_view == 0:
                return "Enter扫描  I切网卡  ←→切视图  Esc返回"
            if self.lan_view == 1:
                return "↑↓选  Enter详情  S筛选  R重扫  Esc返回"
            return "E导JSON  S导CSV  Enter加载  Esc返回"
        if screen == "lan_detail":
            return "P:Ping O:端口 H:HTTP M:Modbus N:备注 Esc返回"
        if screen == "wifi":
            return "←→切屏  S排序  M频段  R重扫  Esc返回"
        if screen == "ping":
            return "Enter启停  T目标  M模式  P端口  Esc返回"
        if screen == "port":
            return "Enter扫描  T目标  M预设  P端口  Esc返回"
        if screen == "tcp":
            if self.tcp_submode == 1:
                return "Enter启停 T地址 N对象 S回复 E内容 Esc"
            if self.tcp_submode == 2:
                return "Enter启停 B监听 T目标 N对象 S发 E内容"
            return "Enter连/听  S发  T地址  E内容  H:HEX  Esc"
        if screen == "http":
            return self._http_footer()
        if screen == "dns":
            return "Enter查询  T域名  M类型  S服务器  Esc返回"
        if screen == "trace":
            return "Enter追踪  T目标  ↑↓滚屏  Esc返回"
        if screen == "serial":
            return "Enter开关 I口 B波特 M格 H:HEX S发 T编 Esc"
        if screen == "modbus":
            if self.mb_view == 0:
                return "Enter读 R轮询 W写 L锁 I:IP N增 D删 Esc"
            return "Enter读 W写 M:FC A地址 T型 B序 L锁 Esc"
        if screen == "s7":
            if self.s7_view == 0:
                return "Enter读 R轮询 W写 L锁 I:IP M型 N增 Esc"
            return "Enter读 W写 A地址 T型 M型 G槽 L锁 Esc"
        if screen == "netconfig":
            return self._nc_footer()
        return "Esc返回  长按Esc退出"

    def _draw_footer(self, draw: ImageDraw.ImageDraw, hint: str) -> None:
        draw.rectangle((0, 154, W, H), fill=HEADER_BG)
        draw.line((0, 154, W, 154), fill=BORDER)
        draw.text((6, 157), trunc(draw, hint, self.fonts.tiny, W - 12), font=self.fonts.tiny, fill=MUTED)

    def _draw_esc_hold(self, draw: ImageDraw.ImageDraw, progress: float) -> None:
        p = max(0.0, min(1.0, progress))
        draw.rectangle((0, 151, W, H), fill=CRIMSON_BG)
        draw.rectangle((0, 151, int(W * p), H), fill=CRIMSON)
        msg = "继续按住 Esc 退出..."
        mw = draw.textlength(msg, font=self.fonts.small)
        draw.text(((W - mw) / 2, 154), msg, font=self.fonts.small, fill=TEXT)

    # ------------------------------------------------------------------
    # LAN Detective (概览 / 设备 / 记录 + 设备详情)
    # ------------------------------------------------------------------
    def _draw_lan(self, draw: ImageDraw.ImageDraw) -> None:
        # Sub-tabs at y=22..36
        labels = ("1 概览", "2 设备", "3 记录")
        for i, name in enumerate(labels):
            x = 6 + i * 64
            active = self.lan_view == i
            draw.rounded_rectangle((x, 22, x + 60, 36), radius=3, fill=ACCENT_BG if active else ROW_BG, outline=ACCENT if active else BORDER)
            tw = draw.textlength(name, font=self.fonts.small)
            draw.text((x + (60 - tw) / 2, 23), name, font=self.fonts.small, fill=ACCENT if active else MUTED)
        cnt_s = f"{len(self.devices)}台"
        cw = draw.textlength(cnt_s, font=self.fonts.tiny)
        draw.text((W - cw - 8, 24), cnt_s, font=self.fonts.tiny, fill=MUTED)

        if self.lan_view == 0:
            self._draw_overview(draw)
        elif self.lan_view == 1:
            self._draw_devices(draw)
        else:
            self._draw_records(draw)

    def _draw_overview(self, draw: ImageDraw.ImageDraw) -> None:
        iface = self.current_iface()
        draw.rounded_rectangle((6, 40, W - 6, 86), radius=4, fill=CARD_BG, outline=BORDER)
        draw.text((12, 43), f"{iface.get('label', '网卡')} {iface.get('iface', '-')}", font=self.fonts.body, fill=SKY)
        gw = iface.get("gateway") or "-"
        draw.text((104, 44), f"网关 {gw}", font=self.fonts.small, fill=MUTED)
        sub = iface.get("subnet") or "未获取到网段"
        draw.text((12, 58), f"网段: {sub}   本机: {iface.get('ip') or '-'}", font=self.fonts.small, fill=TEXT)
        draw.text((12, 72), trunc(draw, self.scan_msg, self.fonts.tiny, W - 24), font=self.fonts.tiny, fill=ACCENT if self.scan_running else GREEN)

        # Progress bar
        draw.rounded_rectangle((6, 90, W - 6, 97), radius=3, fill=ROW_BG, outline=BORDER)
        pw = int((W - 14) * max(0.0, min(1.0, self.scan_progress)))
        if pw > 2:
            draw.rounded_rectangle((7, 91, 7 + pw, 96), radius=2, fill=ACCENT)

        # Category counts grid
        counts: dict[str, int] = {}
        new_n = 0
        for d in self.devices:
            cat = d.get("category", "未知")
            counts[cat] = counts.get(cat, 0) + 1
            if d.get("is_new"):
                new_n += 1
        pills_data = [
            ("总计", len(self.devices), ACCENT),
            ("新增", new_n, CRIMSON if new_n else MUTED),
            ("电脑", counts.get("电脑", 0), SKY),
            ("手机", counts.get("手机/平板", 0), GREEN),
            ("IoT", counts.get("IoT", 0), AMBER),
            ("路由", counts.get("路由器/网关", 0), TEXT),
            ("NAS", counts.get("NAS/服务器", 0), SKY),
            ("监控", counts.get("摄像头", 0), MUTED),
        ]
        for idx, (lbl, val, col) in enumerate(pills_data):
            r, c = divmod(idx, 4)
            x = 6 + c * 78
            y = 102 + r * 24
            draw.rounded_rectangle((x, y, x + 74, y + 20), radius=3, fill=ROW_BG, outline=BORDER)
            draw.text((x + 5, y + 4), lbl, font=self.fonts.tiny, fill=MUTED)
            vs = str(val)
            vw = int(draw.textlength(vs, font=self.fonts.small))
            draw.text((x + 70 - vw, y + 4), vs, font=self.fonts.small, fill=col)

    def _draw_devices(self, draw: ImageDraw.ImageDraw) -> None:
        flt = self.filter_options[self.filter_idx]
        devs = self.filtered_devices()
        draw.text((6, 39), f"筛选[S]: {flt} ({len(devs)}台)", font=self.fonts.tiny, fill=SKY)
        if not devs:
            draw.text((12, 78), "暂无设备，请切换到概览按 Enter 扫描", font=self.fonts.small, fill=MUTED)
            return
        self.dev_idx = max(0, min(self.dev_idx, len(devs) - 1))
        visible = 4
        if self.dev_idx < self.dev_scroll:
            self.dev_scroll = self.dev_idx
        elif self.dev_idx >= self.dev_scroll + visible:
            self.dev_scroll = self.dev_idx - visible + 1

        for i in range(self.dev_scroll, min(len(devs), self.dev_scroll + visible)):
            d = devs[i]
            y = 52 + (i - self.dev_scroll) * 25
            sel = i == self.dev_idx
            is_new = bool(d.get("is_new"))
            draw.rounded_rectangle(
                (6, y, W - 6, y + 23),
                radius=3,
                fill=ROW_SEL if sel else (CRIMSON_BG if is_new else ROW_BG),
                outline=ACCENT if sel else (CRIMSON if is_new else BORDER),
            )
            ip = d.get("ip", "")
            short_cat = CATEGORY_SHORT.get(d.get("category", "未知"), "未知")
            cw = pill(draw, 9, y + 5, short_cat, self.fonts.tiny, ACCENT_BG if sel else CARD_BG, ACCENT if sel else SKY, px=3, h=13)
            draw.text((13 + cw, y + 2), ip, font=self.fonts.small, fill=TEXT)
            label = d.get("note") or d.get("hostname") or d.get("vendor") or "未知设备"
            draw.text((13 + cw, y + 12), trunc(draw, label, self.fonts.tiny, 180), font=self.fonts.tiny, fill=MUTED)
            if is_new:
                pill(draw, W - 36, y + 5, "新", self.fonts.tiny, CRIMSON, TEXT, px=4, h=13)
            elif d.get("rtt_ms") is not None:
                rt = f"{d['rtt_ms']:.0f}ms"
                rw = int(draw.textlength(rt, font=self.fonts.tiny))
                draw.text((W - 10 - rw, y + 6), rt, font=self.fonts.tiny, fill=GREEN)

    def _draw_device_detail(self, draw: ImageDraw.ImageDraw) -> None:
        devs = self.filtered_devices()
        if not devs or self.dev_idx >= len(devs):
            draw.text((12, 60), "设备不存在", font=self.fonts.body, fill=MUTED)
            return
        d = devs[self.dev_idx]
        draw.rounded_rectangle((6, 23, W - 6, 148), radius=5, fill=CARD_BG, outline=BORDER)
        ip = d.get("ip", "")
        cat = d.get("category", "未知")
        draw.text((12, 27), ip, font=self.fonts.title, fill=ACCENT)
        cw = pill(draw, 118, 28, cat, self.fonts.tiny, ACCENT_BG, ACCENT, px=4, h=13)
        if d.get("is_new"):
            pill(draw, 122 + cw, 28, "新设备", self.fonts.tiny, CRIMSON_BG, CRIMSON, px=4, h=13)
        ports = ",".join(str(p) for p in (d.get("open_ports") or [])[:8]) or "无"
        y = 44
        draw.text((12, y), trunc(draw, f"厂商: {d.get('vendor') or '未知'}", self.fonts.small, W - 24), font=self.fonts.small, fill=TEXT)
        y += 13
        draw.text((12, y), trunc(draw, f"MAC: {d.get('mac') or '-'}  名: {d.get('hostname') or '-'}", self.fonts.small, W - 24), font=self.fonts.small, fill=TEXT)
        y += 13
        if d.get("note"):
            draw.text((12, y), trunc(draw, f"备注: {d.get('note')}", self.fonts.small, W - 24), font=self.fonts.small, fill=SKY)
            y += 13
        reason_txt = f"依据: {d.get('reason') or '-'}"
        if draw.textlength(reason_txt, font=self.fonts.small) <= W - 24:
            draw.text((12, y), reason_txt, font=self.fonts.small, fill=MUTED)
            y += 14
        else:
            lo, hi = 1, len(reason_txt)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if draw.textlength(reason_txt[:mid], font=self.fonts.small) <= W - 24:
                    lo = mid
                else:
                    hi = mid - 1
            draw.text((12, y), reason_txt[:lo], font=self.fonts.small, fill=MUTED)
            y += 13
            draw.text((12, y), trunc(draw, reason_txt[lo:].lstrip(), self.fonts.small, W - 24), font=self.fonts.small, fill=MUTED)
            y += 14
        draw.text((12, y), trunc(draw, f"开放端口: {ports}", self.fonts.small, W - 24), font=self.fonts.small, fill=MUTED)
        y += 14
        draw.text((12, y), trunc(draw, f"发现服务: {', '.join((d.get('services') or [])[:2]) or '无'}", self.fonts.small, W - 24), font=self.fonts.small, fill=MUTED)
        draw.text((12, 134), "快捷键: [P]Ping  [O]端口  [H]HTTP  [M]Modbus  [N]备注", font=self.fonts.tiny, fill=SKY)

    def _draw_records(self, draw: ImageDraw.ImageDraw) -> None:
        diff = self.store.diff_latest_vs_previous()
        draw.rounded_rectangle((6, 40, W - 6, 76), radius=4, fill=CARD_BG, outline=BORDER)
        if diff["has_prev"]:
            add_n = len(diff["added"])
            off_n = len(diff["offline"])
            draw.text((12, 43), f"对比上次: 新增 +{add_n}  离线 -{off_n}  稳定 {diff['unchanged']}", font=self.fonts.small, fill=TEXT)
            summary = ""
            if diff["added"]:
                summary += "新:" + ",".join(d["ip"] for d in diff["added"][:2]) + " "
            if diff["offline"]:
                summary += "离:" + ",".join(d["ip"] for d in diff["offline"][:2])
            draw.text((12, 59), trunc(draw, summary or "无新增或离线变化", self.fonts.tiny, W - 24), font=self.fonts.tiny, fill=CRIMSON if add_n else GREEN)
        else:
            draw.text((12, 44), "完成2次扫描后自动对比设备变化", font=self.fonts.small, fill=MUTED)
            draw.text((12, 60), f"当前已保存记录: {len(self.store.scans)} 条", font=self.fonts.tiny, fill=DIM)

        scans_rev = list(reversed(self.store.scans))
        y = 81
        if not scans_rev:
            draw.text((12, 94), "暂无历史扫描记录", font=self.fonts.small, fill=MUTED)
        else:
            self.rec_idx = max(0, min(self.rec_idx, len(scans_rev) - 1))
            for i, sc in enumerate(scans_rev[:3]):
                sel = i == self.rec_idx
                draw.rounded_rectangle((6, y, W - 6, y + 20), radius=3, fill=ROW_SEL if sel else ROW_BG, outline=ACCENT if sel else BORDER)
                ts = sc.get("timestamp", "")[5:]
                txt = f"{ts}  {sc.get('iface', '')}  {sc.get('count', 0)}台 (+{sc.get('new_count', 0)})"
                draw.text((11, y + 4), trunc(draw, txt, self.fonts.small, W - 22), font=self.fonts.small, fill=TEXT)
                y += 23

    # ------------------------------------------------------------------
    # Classic Network Tools (dedicated full-screen layouts, y=22..151)
    # ------------------------------------------------------------------
    def _draw_tool_ping(self, draw: ImageDraw.ImageDraw) -> None:
        mode_s = f"TCP:{self.ping_tcp_port}" if self.ping_mode == "tcp" else "ICMP"
        draw.rounded_rectangle((6, 22, W - 6, 39), radius=3, fill=CARD_BG, outline=BORDER)
        draw.text((10, 25), trunc(draw, f"目标[T]: {self.ping_target}", self.fonts.small, 210), font=self.fonts.small, fill=TEXT)
        pill(draw, W - 62, 24, mode_s, self.fonts.tiny, ACCENT_BG, ACCENT, px=4, h=12)

        if not self.ping_sess:
            draw.text((12, 74), "按 [Enter] 开始连续 Ping   [T] 修改目标", font=self.fonts.small, fill=MUTED)
            return
        st = self.ping_sess.stats()
        st_col = GREEN if st["running"] else AMBER
        draw.text((8, 44), f"发:{st['sent']} 收:{st['received']} 丢包:{st['loss_pct']}%  {'运行中' if st['running'] else '已停止'}", font=self.fonts.small, fill=st_col)
        if st["avg_ms"] is not None:
            draw.text((8, 59), f"最小:{st['min_ms']}  平均:{st['avg_ms']}  最大:{st['max_ms']}  抖动:{st['jitter_ms']} ms", font=self.fonts.tiny, fill=SKY)

        # Sparkline chart (y=75..133)
        x0, y0, x1, y1 = 6, 75, W - 6, 134
        draw.rounded_rectangle((x0, y0, x1, y1), radius=4, fill=CARD_BG, outline=BORDER)
        rtts = st["rtts"][-42:]
        valid = [r for r in rtts if r is not None]
        if valid:
            rmax = max(max(valid), 10.0)
            bar_w = max(3, (x1 - x0 - 10) // max(len(rtts), 1))
            for i, r in enumerate(rtts):
                bx = x0 + 5 + i * bar_w
                if r is None:
                    draw.rectangle((bx, y1 - 8, bx + bar_w - 2, y1 - 3), fill=CRIMSON)
                else:
                    bh = max(3, int((r / rmax) * (y1 - y0 - 12)))
                    col = GREEN if r < 30 else (AMBER if r < 100 else CRIMSON)
                    draw.rectangle((bx, y1 - 3 - bh, bx + bar_w - 2, y1 - 3), fill=col)
        if st["lines"]:
            draw.text((8, 138), trunc(draw, st["lines"][-1], self.fonts.tiny, W - 16), font=self.fonts.tiny, fill=MUTED)

    def _draw_tool_port(self, draw: ImageDraw.ImageDraw) -> None:
        draw.rounded_rectangle((6, 22, W - 6, 40), radius=3, fill=CARD_BG, outline=BORDER)
        draw.text((10, 25), trunc(draw, f"目标[T]: {self.port_host}   范围[M/P]: {self.port_spec}", self.fonts.small, W - 20), font=self.fonts.small, fill=TEXT)
        if self.port_running:
            draw.text((12, 74), "正在并发探测端口...", font=self.fonts.body, fill=ACCENT)
            return
        if not self.port_result:
            draw.text((12, 74), "按 [Enter] 开始扫描   [M] 切预设   [P] 自定义", font=self.fonts.small, fill=MUTED)
            return
        res = self.port_result
        if not res.get("ok"):
            draw.text((12, 64), trunc(draw, res.get("error", "扫描失败"), self.fonts.small, W - 24), font=self.fonts.small, fill=CRIMSON)
            return
        open_list = res.get("open", [])
        draw.text((8, 44), f"开放 {len(open_list)}/{res.get('total', 0)} 个端口  耗时 {res.get('elapsed_ms', 0)} ms", font=self.fonts.small, fill=GREEN if open_list else AMBER)
        self.port_scroll = min(self.port_scroll, max(0, len(open_list) - 5))
        y = 60
        for item in open_list[self.port_scroll:self.port_scroll + 5]:
            banner = f" {item['banner'][:18]}" if item.get("banner") else ""
            line = f"{item['port']:>5}  {item['service']:<10} {item['rtt_ms']}ms{banner}"
            draw.text((8, y), trunc(draw, line, self.fonts.small, W - 16), font=self.fonts.small, fill=TEXT)
            y += 17

    def _draw_tool_tcp(self, draw: ImageDraw.ImageDraw) -> None:
        modes = ["TCP客户端", "TCP监听", "UDP收发"]
        st = self.tcp_mgr.status()
        draw.rounded_rectangle((6, 22, W - 6, 40), radius=3, fill=CARD_BG, outline=BORDER)
        from .listeners import listen_endpoint
        listening = self.tcp_submode in (1, 2)
        active = st["server_listening"] if self.tcp_submode == 1 else st["udp_listening"] if self.tcp_submode == 2 else False
        prefix = "tcp" if self.tcp_submode == 1 else "udp"
        bind_host = st.get(prefix + "_server_host", self.listen_host) if active else self.listen_host
        bind_port = st.get(prefix + "_server_port", self.tcp_port) if active else self.tcp_port
        if listening:
            header = f"[M] {modes[self.tcp_submode]} {listen_endpoint(bind_host, bind_port)}"
            if bind_host == "*":
                header += " (所有地址)"
        else:
            header = f"模式[M]: {modes[self.tcp_submode]}  {listen_endpoint(self.tcp_host, self.tcp_port)}"
        draw.text((10, 25), trunc(draw, header, self.fonts.small, W - 58), font=self.fonts.small, fill=SKY)
        conn_s = "在线" if (st["client_connected"] or st["server_listening"] or st["udp_listening"]) else "未连"
        pill(draw, W - 40, 24, conn_s, self.fonts.tiny, GREEN_BG if conn_s == "在线" else ROW_BG, GREEN if conn_s == "在线" else MUTED, px=4, h=12)

        log_top = 44
        if listening:
            if bind_host == "*":
                addresses = []
                for it in self.ifaces:
                    ip = it.get("ip")
                    if ip and not ip.startswith("127."):
                        addresses.append(f"{it.get('iface', '')} {ip}:{bind_port}")
                if addresses:
                    idx = int(time.monotonic() / 3) % len(addresses)
                    local = "本机: " + addresses[idx]
                    if len(addresses) > 1:
                        local += f" ({idx + 1}/{len(addresses)})"
                else:
                    local = "本机: 无网络连接"
            else:
                local = "本机: " + listen_endpoint(bind_host, bind_port)
            draw.text((10, 43), trunc(draw, local, self.fonts.tiny, W - 20), font=self.fonts.tiny, fill=GREEN)
            if self.tcp_submode == 1:
                peers = st["tcp_server_peers"]
                if peers:
                    selected = st["tcp_server_target"]
                    if selected == "*":
                        idx = int(time.monotonic() / 3) % len(peers)
                        peer_line = f"[N] 客户端数 {len(peers)} → 全部 | {peers[idx]}"
                    else:
                        peer_line = f"[N] 客户端数 {len(peers)} → {selected}"
                else:
                    peer_line = "[N] 暂无客户端连接"
            else:
                remote = listen_endpoint(self.tcp_host, self.tcp_port)
                target = st["udp_target"]
                if active and target != "manual" and st["udp_last_peer"]:
                    if target == "*":
                        dest = f"全部 ({len(st['udp_peers'])})"
                    elif target == "last":
                        dest = st["udp_last_peer"]
                    else:
                        dest = target
                    peer_line = f"[N] UDP 回复 → {dest}"
                elif active and target != "manual":
                    peer_line = f"[T] 指定目标 → {remote}"
                    if not st["udp_last_peer"]:
                        peer_line += " | 暂无来信"
                else:
                    peer_line = f"[T] 指定目标 → {remote}"
            draw.text((10, 56), trunc(draw, peer_line, self.fonts.tiny, W - 20), font=self.fonts.tiny, fill=SKY)
            log_top = 70
        draw.rounded_rectangle((6, log_top, W - 6, 131), radius=4, fill=ROW_BG, outline=BORDER)
        raw_logs = st.get("logs", [])
        count = 4 if listening else 5
        step = 14 if listening else 16
        self.tcp_scroll = max(0, min(self.tcp_scroll, max(0, len(raw_logs) - count)))
        end = len(raw_logs) - self.tcp_scroll
        logs = []
        for item in raw_logs[max(0, end - count):end]:
            if isinstance(item, dict):
                logs.append((str(item.get("dir", "")),
                             f"[{item.get('ts', '')}] {item.get('dir', '')} {item.get('peer', '')}: {item.get('text', '')}"))
            else:
                logs.append(("TX" if "TX" in str(item) else ("RX" if "RX" in str(item) else ""), str(item)))
        if not logs:
            if listening:
                draw.text((12, 78), "按 [Enter] 开始/停止监听", font=self.fonts.small, fill=MUTED)
            else:
                draw.text((12, 76), "按 [Enter] 连接/监听   [S] 发送   [E] 编辑", font=self.fonts.small, fill=MUTED)
        else:
            for i, (d, line) in enumerate(logs):
                col = SKY if d == "TX" else (GREEN if d == "RX" else MUTED)
                draw.text((10, log_top + 3 + i * step), trunc(draw, line, self.fonts.tiny, W - 20), font=self.fonts.tiny, fill=col)
        draw.rounded_rectangle((6, 135, W - 6, 150), radius=3, fill=CARD_BG, outline=BORDER)
        draw.text((10, 137), trunc(draw, f"发送({'HEX' if self.tcp_hex else 'TXT'}): {self.tcp_payload}", self.fonts.tiny, W - 20), font=self.fonts.tiny, fill=TEXT)

    def _draw_tool_dns(self, draw: ImageDraw.ImageDraw) -> None:
        qtype = self.dns_type_list[self.dns_type_idx]
        rname, _ = DNS_RESOLVERS[self.dns_res_idx]
        draw.rounded_rectangle((6, 22, W - 6, 40), radius=3, fill=CARD_BG, outline=BORDER)
        draw.text((10, 25), trunc(draw, f"{self.dns_name}  [{qtype}]  {rname}", self.fonts.small, W - 20), font=self.fonts.small, fill=TEXT)
        if self.dns_running:
            draw.text((12, 74), "正在解析 DNS...", font=self.fonts.body, fill=ACCENT)
            return
        if not self.dns_result:
            draw.text((12, 74), "按 [Enter] 查询   [T] 域名   [M] 类型   [S] DNS", font=self.fonts.small, fill=MUTED)
            return
        res = self.dns_result
        if not res.get("ok"):
            draw.text((12, 62), trunc(draw, res.get("error", "查询失败"), self.fonts.small, W - 24), font=self.fonts.small, fill=CRIMSON)
            return
        draw.text((8, 44), f"服务器 {res.get('resolver', '')}  耗时 {res.get('rtt_ms', 0)}ms  共{len(res.get('answers', []))}条", font=self.fonts.tiny, fill=GREEN)
        ans = res.get("answers", [])
        self.dns_scroll = min(self.dns_scroll, max(0, len(ans) - 5))
        for i, a in enumerate(ans[self.dns_scroll:self.dns_scroll + 5]):
            draw.text((8, 59 + i * 17), trunc(draw, f"{a.get('type', '')}  {a.get('value', '')} (TTL {a.get('ttl', '')})", self.fonts.small, W - 16), font=self.fonts.small, fill=TEXT)

    def _draw_tool_trace(self, draw: ImageDraw.ImageDraw) -> None:
        draw.rounded_rectangle((6, 22, W - 6, 40), radius=3, fill=CARD_BG, outline=BORDER)
        draw.text((10, 25), trunc(draw, f"目标[T]: {self.trace_target}", self.fonts.small, W - 20), font=self.fonts.small, fill=TEXT)
        if self.trace_running:
            draw.text((12, 74), "正在追踪路由（约需数秒）...", font=self.fonts.body, fill=ACCENT)
            return
        if not self.trace_result:
            draw.text((12, 74), "按 [Enter] 开始非root路由追踪", font=self.fonts.small, fill=MUTED)
            return
        res = self.trace_result
        if not res.get("ok"):
            draw.text((12, 62), trunc(draw, res.get("error", "追踪失败"), self.fonts.small, W - 24), font=self.fonts.small, fill=CRIMSON)
            return
        draw.text((8, 44), f"目标 {res.get('target_ip', '')} · 方式 {res.get('method', '')}", font=self.fonts.tiny, fill=SKY)
        hops = res.get("hops", [])
        self.trace_scroll = min(self.trace_scroll, max(0, len(hops) - 5))
        for i, h in enumerate(hops[self.trace_scroll:self.trace_scroll + 5]):
            rtt_s = f"{h['rtt_ms']}ms" if h.get("rtt_ms") is not None else "*"
            col = TEXT if h["ip"] != "*" else DIM
            draw.text((8, 59 + i * 17), f"{h['hop']:>2}  {h['ip']:<16} {rtt_s}", font=self.fonts.small, fill=col)

    def _draw_editor_modal(self, draw: ImageDraw.ImageDraw) -> None:
        draw.rounded_rectangle((14, 34, W - 14, 134), radius=6, fill=(16, 22, 38), outline=ACCENT, width=2)
        draw.text((22, 41), trunc(draw, self.edit_label, self.fonts.small, W - 44), font=self.fonts.small, fill=ACCENT)
        draw.rounded_rectangle((22, 60, W - 22, 88), radius=4, fill=(8, 12, 20), outline=BORDER)
        shown = self.edit_buf[: self.edit_cursor] + "|" + self.edit_buf[self.edit_cursor :]
        if draw.textlength(shown, font=self.fonts.body) > W - 56:
            shown = "…" + shown[-28:]
        draw.text((28, 67), shown, font=self.fonts.body, fill=TEXT)
        draw.text((22, 97), "↑/↓ 选历史   Enter 确认   Esc 取消", font=self.fonts.tiny, fill=MUTED)
        draw.text((22, 113), "复杂点位表/长网址可用手机网页端 :8089 编辑", font=self.fonts.tiny, fill=DIM)

    def _draw_toast(self, draw: ImageDraw.ImageDraw, msg: str) -> None:
        tw = min(W - 24, int(draw.textlength(msg, font=self.fonts.small) + 0.999) + 18)
        x0 = (W - tw) // 2
        draw.rounded_rectangle((x0, 128, x0 + tw, 148), radius=5, fill=(28, 36, 56), outline=ACCENT)
        draw.text((x0 + 8, 132), trunc(draw, msg, self.fonts.small, tw - 16), font=self.fonts.small, fill=TEXT)

    # ------------------------------------------------------------------
    # Sample data for headless screenshot previews
    # ------------------------------------------------------------------
    def load_sample_data(self) -> None:
        self.ifaces = [
            {"iface": "eth0", "kind": "ethernet", "label": "有线", "ip": "192.168.1.88", "prefix": 24, "subnet": "192.168.1.0/24", "gateway": "192.168.1.1", "dns": ["223.5.5.5"]},
            {"iface": "wlan0", "kind": "wifi", "label": "无线", "ip": "192.168.1.105", "prefix": 24, "subnet": "192.168.1.0/24", "gateway": "192.168.1.1", "dns": ["223.5.5.5"]},
        ]
        self.scan_msg = "完成: 6台 (新增2)"
        self.scan_progress = 1.0
        self.devices = [
            {"ip": "192.168.1.88", "mac": "aa:bb:cc:11:22:33", "vendor": "Cardputer Zero (本机)", "hostname": "cardputer-zero", "category": "本机", "reason": "当前设备本机接口", "rtt_ms": 0.2, "open_ports": [8089], "services": [], "is_new": False, "is_local": True, "note": ""},
            {"ip": "192.168.1.1", "mac": "50:c7:bf:12:34:56", "vendor": "TP-Link", "hostname": "OpenWrt-GW", "category": "路由器/网关", "reason": "本网段默认网关", "rtt_ms": 1.2, "open_ports": [53, 80, 443], "services": ["InternetGatewayDevice"], "is_new": False, "note": "主路由"},
            {"ip": "192.168.1.10", "mac": "00:1b:1b:44:55:66", "vendor": "Siemens", "hostname": "PLC-S7-1200", "category": "IoT", "reason": "开放工业端口(102/502)", "rtt_ms": 1.5, "open_ports": [102, 502], "services": [], "is_new": True, "note": "产线PLC"},
            {"ip": "192.168.1.12", "mac": "3c:22:fb:08:4d:e2", "vendor": "Apple", "hostname": "MacBook-Pro", "category": "电脑", "reason": "主机名/桌面协议", "rtt_ms": 3.5, "open_ports": [22, 445], "services": ["_smb._tcp.local"], "is_new": False, "note": ""},
            {"ip": "192.168.1.40", "mac": "00:11:32:aa:bb:cc", "vendor": "Synology", "hostname": "DS923-NAS", "category": "NAS/服务器", "reason": "NAS特征(Synology)", "rtt_ms": 1.8, "open_ports": [22, 80, 5000], "services": ["_smb._tcp.local"], "is_new": False, "note": ""},
            {"ip": "192.168.1.66", "mac": "24:6f:28:11:22:33", "vendor": "Espressif", "hostname": "esp32-sensor", "category": "IoT", "reason": "IoT厂商(Espressif)", "rtt_ms": 8.1, "open_ports": [80, 1883], "services": [], "is_new": True, "note": ""},
        ]
        self.store.scans = [
            {"timestamp": "2026-12-30 21:20:00", "iface": "eth0", "subnet": "192.168.1.0/24", "count": 5, "new_count": 0, "devices": self.devices[:-1]},
            {"timestamp": "2026-12-30 22:30:12", "iface": "eth0", "subnet": "192.168.1.0/24", "count": 6, "new_count": 2, "devices": self.devices},
        ]
        # Ping sample
        self.ping_target = "192.168.1.1"
        self.ping_sess = PingSession("192.168.1.1", mode="icmp")
        self.ping_sess.running = True
        self.ping_sess.sent = 20
        self.ping_sess.received = 19
        self.ping_sess.rtts = [2.1, 2.4, 1.9, 3.2, 2.8, 2.3, 4.5, 2.2, None, 2.6, 2.1, 3.0, 2.5, 2.2, 1.8, 2.9, 2.4, 2.3, 2.7, 2.1]
        self.ping_sess.lines = ["#20 2.1 ms"]
        # HTTP sample
        self.http_url = "https://httpbin.org/get"
        self.http_result = {
            "ok": True, "status": 200, "reason": "OK", "body_bytes": 318,
            "timings": {"dns_ms": 6.2, "connect_ms": 14.5, "tls_ms": 29.1, "ttfb_ms": 48.3, "total_ms": 98.1},
            "cert": {"issuer": "Amazon / DigiCert", "days_left": 142},
            "body_preview": '{\n  "args": {},\n  "headers": {\n    "Host": "httpbin.org"\n  }\n}',
        }
        # Modbus sample
        self.mb_host = "192.168.1.10"
        self.mb_port = 502
        self.mb_unit_id = 1
        self.mb_polling = True
        self.mb_points = [
            {"name": "运行状态", "fc": 1, "address": 0, "dtype": "BOOL"},
            {"name": "电机转速", "fc": 3, "address": 0, "dtype": "UINT16"},
            {"name": "炉膛温度", "fc": 3, "address": 2, "dtype": "FLOAT32"},
            {"name": "累计产量", "fc": 3, "address": 4, "dtype": "UINT32"},
            {"name": "故障码", "fc": 4, "address": 10, "dtype": "INT16"},
        ]
        self.mb_pt_results = [
            {"ok": True, "display": "ON", "raw": "1"},
            {"ok": True, "display": "1480", "raw": "05C8"},
            {"ok": True, "display": "68.5", "raw": "4289 0000"},
            {"ok": True, "display": "12450", "raw": "0000 30A2"},
            {"ok": True, "display": "0", "raw": "0000"},
        ]
        # S7 sample
        self.s7_host = "192.168.1.10"
        self.s7_model = "S7-1200/1500"
        self.s7_rack = 0
        self.s7_slot = 1
        self.s7_polling = True
        self.s7_points = [
            {"name": "启动位", "address": "DB1.DBX0.0", "dtype": "BOOL"},
            {"name": "设定频率", "address": "DB1.DBW2", "dtype": "INT"},
            {"name": "实时温度", "address": "DB1.DBD4", "dtype": "REAL"},
            {"name": "运行标志", "address": "MW10", "dtype": "WORD"},
        ]
        self.s7_pt_results = [
            {"ok": True, "display": "TRUE", "raw": "01"},
            {"ok": True, "display": "5000", "raw": "13 88"},
            {"ok": True, "display": "42.35", "raw": "42 29 66 66"},
            {"ok": True, "display": "257", "raw": "01 01"},
        ]
        # Serial sample
        self.serial_port = "/dev/ttyUSB0"
        self.serial_baud = 115200
        self.serial_mgr._fd = -1  # preview indicator only
        self.serial_mgr.rx_bytes = 128
        self.serial_mgr.tx_bytes = 24
        self.serial_mgr.logs = [
            {"ts": "22:30:01", "dir": "TX", "ascii": "AT", "hex": "41 54 0D 0A", "len": 4},
            {"ts": "22:30:01", "dir": "RX", "ascii": "OK", "hex": "4F 4B 0D 0A", "len": 4},
            {"ts": "22:30:03", "dir": "TX", "ascii": "AT+GMR", "hex": "41 54 2B 47 4D 52 0D 0A", "len": 8},
            {"ts": "22:30:03", "dir": "RX", "ascii": "ESP-IDF v5.2.1 ready", "hex": "45 53 50", "len": 20},
            {"ts": "22:30:05", "dir": "RX", "ascii": "TEMP=26.4C HUM=51%", "hex": "54 45 4D 50", "len": 18},
        ]

    # ------------------------------------------------------------------
    # Crash safety net
    # ------------------------------------------------------------------
    def _guard(self, fn: Callable[[], Any], default: Any) -> Any:
        """Run fn; on error log the traceback, toast, and go back to the main menu."""
        try:
            return fn()
        except Exception:
            import traceback
            tb = traceback.format_exc()
            try:
                self._write_crash_log(tb)
            except Exception:
                pass
            try:
                self._recover_from_crash()
            except Exception:
                self.nav_stack = ["menu"]
            return default

    def _write_crash_log(self, tb: str) -> None:
        from .storage import get_data_dir
        path = get_data_dir() / "crash.log"
        limit = 256 * 1024
        if path.exists() and path.stat().st_size > limit:
            old = path.with_name("crash.log.1")
            try:
                old.unlink()
            except FileNotFoundError:
                pass
            path.rename(old)
        screen = "?".join(self.nav_stack) if getattr(self, "nav_stack", None) else "?"
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"===== {time.strftime('%Y-%m-%d %H:%M:%S')} v{__version__} screen={screen} =====\n")
            f.write(tb.rstrip() + "\n")

    def _recover_from_crash(self) -> None:
        self.edit_active = False
        self.confirm_active = False
        self.http_view = "main"
        while len(self.nav_stack) > 1:
            self.pop_screen()
        self.nav_stack = ["menu"]
        msg = "Tool error, back to menu (crash.log)" if self.lang == "en" else "功能出错，已返回主菜单 (crash.log)"
        self.toast_msg = msg
        self.toast_until = time.monotonic() + 4.0
        self._crash_toast = True

    def _error_frame(self) -> Image.Image:
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        msg = "Render error" if self.lang == "en" else "界面绘制出错"
        d.text((20, 70), msg, font=self.fonts.body, fill=CRIMSON)
        return img

    def run(self, lifecycle=None) -> None:
        from .lifecycle import Lifecycle, ShutdownRequested, run_independent

        owns_lifecycle = lifecycle is None
        if lifecycle is None:
            lifecycle = Lifecycle()
            lifecycle.install()
        devices = {"fb": None, "kb": None}

        def cleanup() -> None:
            lifecycle.begin()

            def stop_tasks() -> None:
                self._closing = True
                self._scan_cancel.set()
                self.mb_polling = False
                self.s7_polling = False

            def stop_ping() -> None:
                if self.ping_sess:
                    self.ping_sess.stop()

            actions = [
                ("tasks", stop_tasks),
                ("web UI", self.web_srv.stop),
                ("TCP/UDP", self.tcp_mgr.close_all),
                ("HTTP server", self.http_wb.server.stop),
                ("ping", stop_ping),
                ("serial", self.serial_mgr.close),
                ("Wi-Fi", self.wifi.close),
                ("child processes", lifecycle.kill_children),
            ]
            if devices["kb"] is not None:
                actions.append(("keyboard", devices["kb"].close))
            if devices["fb"] is not None:
                actions.append(("framebuffer", devices["fb"].close))
            run_independent(actions)

        lifecycle.set_cleanup(cleanup)
        try:
            fb = Framebuffer("/dev/fb0")
            devices["fb"] = fb
            kb = KeyboardInput(long_press_s=0.75)
            devices["kb"] = kb
            self.web_srv.start()
            while True:
                self._plc_tick()
                fb.blit_pil(self._guard(lambda: self.render(esc_progress=kb.esc_hold_progress()), None)
                            or self._error_frame())
                logo_live = (self.current_screen() == "menu" and self._menu_index() == 0
                             and not self.edit_active)
                ev = kb.read_event(timeout=0.085 if logo_live else 0.14, text_mode=self.edit_active or self.body_edit_active)
                if ev is None:
                    continue
                kind, val = ev
                if self.edit_active:
                    if not self._guard(lambda: self.handle_edit_event(kind, val), True):
                        break
                elif self.body_edit_active:
                    if not self._guard(lambda: self.handle_body_event(kind, val), True):
                        break
                else:
                    if kind == "KEY":
                        was_menu = self.current_screen() == "menu" and not self.confirm_active
                        before = self._menu_index()
                        if not self._guard(lambda: self.handle_key(val), True):
                            break
                        if (was_menu and self.current_screen() == "menu"
                                and before != self._menu_index()
                                and val in NAV_LEFT + NAV_RIGHT):
                            self._animate_menu(fb, kb, -1 if val in NAV_LEFT else 1)
        except ShutdownRequested as e:
            lifecycle.exit_code = 128 + e.signum
        except BaseException:
            lifecycle.exit_code = 1
            raise
        finally:
            lifecycle.shutdown()
            if owns_lifecycle:
                lifecycle.restore()


def render_previews(out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ui = NetSwordUI(preview=True)
    ui.load_sample_data()
    ui.load_wifi_sample()

    # 1. Main Menu: Card #1 animated logo (ZH) + uniform CD rack
    ui.nav_stack = ["menu"]
    ui.set_language("zh", persist=False)
    ui._set_menu_index(0)
    ui.render(phase=0.22).save(out / "01_main_menu.png")

    # 1b. Main Menu: Card #1 logo in English
    ui.set_language("en", persist=False)
    ui.render(phase=0.22).save(out / "01b_main_menu_en.png")
    ui.set_language("zh", persist=False)

    # 2. Main Menu: Modbus TCP card (#12)
    ui._set_menu_index(11)
    ui.render().save(out / "02_menu_industrial.png")

    # 2b. Main Menu: Network Config card (#4)
    ui._set_menu_index(3)
    ui.render().save(out / "02b_menu_netconfig.png")

    # 3. LAN Overview
    ui.nav_stack = ["menu", "lan"]
    ui.lan_view = 0
    ui.render().save(out / "03_lan_overview.png")

    # 4. LAN Devices
    ui.lan_view = 1
    ui.dev_idx = 2  # highlight NEW Siemens PLC
    ui.render().save(out / "04_lan_devices.png")

    # 5. Device Detail
    ui.nav_stack = ["menu", "lan", "lan_detail"]
    ui.render().save(out / "05_device_detail.png")

    # 6. Wi-Fi Analyzer
    ui.nav_stack = ["menu", "wifi"]
    ui.wifi_view = 0
    ui.render().save(out / "06_wifi_analyzer.png")

    # 7. Wi-Fi Channels
    ui.wifi_view = 1
    ui.wifi_band = "2.4 GHz"
    ui.render().save(out / "07_wifi_channels.png")

    # 8. Ping
    ui.nav_stack = ["menu", "ping"]
    ui.render().save(out / "08_tool_ping.png")

    # 9. HTTP
    ui.nav_stack = ["menu", "http"]
    ui.render().save(out / "09_tool_http.png")

    # 10. Serial / UART
    ui.nav_stack = ["menu", "serial"]
    ui.render().save(out / "10_tool_serial.png")

    # 11. Modbus TCP
    ui.nav_stack = ["menu", "modbus"]
    ui.mb_view = 0
    ui.mb_pt_idx = 2
    ui.render().save(out / "11_modbus_tcp.png")

    # 13. Network config: target list
    ui.nav_stack = ["menu", "netconfig"]
    ui.nc_enter()
    ui.nc_idx = 1
    ui.render().save(out / "13_netconfig_list.png")

    # 14. Network config: editor (static, PLC direct)
    ui._nc_open_editor_for(ui.nc_targets[1])
    ui.nc_row = 2
    ui.render().save(out / "14_netconfig_editor.png")

    # 15. Network config: apply confirmation
    ui._nc_confirm_apply()
    ui.render().save(out / "15_netconfig_confirm.png")
    ui.confirm_active = False

    # 16. Network config: presets
    ui._nc_open_presets()
    ui.nc_preset_idx = 1
    ui.render().save(out / "16_netconfig_presets.png")

    # 12. Siemens S7
    ui.nav_stack = ["menu", "s7"]
    ui.s7_view = 0
    ui.s7_pt_idx = 2
    ui.render().save(out / "12_siemens_s7.png")

    # Cleanup preview sentinel
    ui.serial_mgr._fd = None


def main() -> None:
    ap = argparse.ArgumentParser(description="Z0_NSword (网剑) UI")
    ap.add_argument("--preview-dir", default="", help="Render 320x170 preview PNGs to directory and exit")
    ap.add_argument("--web-port", type=int, default=int(os.environ.get("NETSWORD_WEB_PORT", "8089")))
    args = ap.parse_args()
    if args.preview_dir:
        render_previews(args.preview_dir)
        return
    from .lifecycle import Lifecycle, ShutdownRequested
    import sys
    import traceback

    lifecycle = Lifecycle(hard_exit=True)
    ui = None
    try:
        lifecycle.install()
        ui = NetSwordUI(preview=False, web_port=args.web_port)
        ui.run(lifecycle=lifecycle)
    except ShutdownRequested as e:
        lifecycle.exit_code = 128 + e.signum
    except BaseException as e:
        lifecycle.exit_code = 1
        traceback.print_exc()
        if ui is not None:
            try:
                ui._write_crash_log(traceback.format_exc())
            except BaseException:
                pass
    finally:
        lifecycle.shutdown()
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except BaseException:
            pass
        # All application cleanup has run. Do not let any remaining library
        # thread keep the process, listening sockets, or devices alive.
        os._exit(lifecycle.exit_code)


if __name__ == "__main__":
    main()
