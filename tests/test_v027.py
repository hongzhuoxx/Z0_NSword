"""Tests for Cardputer Zero symbol input and default wildcard listeners."""

import builtins
import errno
import io
import json
import os
import socket
import struct
import tempfile
import time
import unittest
import urllib.request
from unittest.mock import patch

from netsword import i18n
from netsword.http_tool import HttpTestServer
from netsword.input import CHAR_MAP, EVENT_FMT, KeyboardInput
from netsword.listeners import normalize_listen_host, open_listener
from netsword.netconfig_ui import NC_ROWS
from netsword.tools import TcpUdpManager
from netsword.ui import NetSwordUI
from netsword.web import _load_html

SYMBOLS = {
    "!": 26, "@": 27, "#": 39, "$": 40, "%": 41, "^": 43, "&": 51,
    "*": 52, "(": 53, ")": 94, "~": 55, "`": 69, "_": 70, "-": 71,
    "+": 72, "=": 73, "[": 74, "]": 75, "{": 76, "}": 77,
    ";": 79, ":": 80, "'": 81, '"': 82, "<": 83, ">": 85,
    ",": 90, ".": 91, "/": 92, "?": 93,
}
SYMBOLS[chr(92)] = 86
SYMBOLS["|"] = 89
LOWER = {pair[0]: code for code, pair in CHAR_MAP.items() if pair[0].isalnum() or pair[0] == " "}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def has_ipv6():
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


class V027Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="netsword-v027-")
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": self.tmp.name})
        self.env.start()
        self.closed = []
        self.ui = NetSwordUI(preview=True)
        self.kb = self.keyboard(internal=True)

    def tearDown(self):
        self.kb.close()
        for w in self.closed:
            try:
                os.close(w)
            except OSError:
                pass
        self.ui.tcp_mgr.close_all()
        self.ui.http_wb.server.stop()
        i18n.set_lang("zh")
        self.env.stop()
        self.tmp.cleanup()

    def keyboard(self, internal):
        rd, wr = os.pipe()
        os.set_blocking(rd, False)
        self.closed.append(wr)
        real_open = builtins.open

        def fake_open(path, *args, **kwargs):
            if str(path) == "/sys/class/input/event7/device/name":
                return io.StringIO("tca8418c" if internal else "USB Keyboard")
            return real_open(path, *args, **kwargs)

        with patch("netsword.input.glob.glob", return_value=["/dev/input/event7"]), \
             patch("netsword.input.os.open", return_value=rd), \
             patch("builtins.open", side_effect=fake_open):
            kb = KeyboardInput()
        kb.test_writer = wr
        return kb

    def send(self, kb, code, value=1):
        os.write(kb.test_writer, struct.pack(EVENT_FMT, 0, 0, 1, code, value))
        return kb.read_event(timeout=0, text_mode=True)

    def type_text(self, text, commit=True):
        self.assertTrue(self.ui.edit_active)
        while self.ui.edit_buf:
            self.ui.edit_cursor = len(self.ui.edit_buf)
            self.ui.handle_edit_event("KEY", "BACKSPACE")
        for ch in text:
            code = SYMBOLS.get(ch, LOWER.get(ch))
            self.assertIsNotNone(code, ch)
            ev = self.send(self.kb, code)
            self.assertEqual(ev, ("CHAR", ch))
            self.ui.handle_edit_event(*ev)
        self.assertEqual(self.ui.edit_buf, text)
        if commit:
            ev = self.send(self.kb, 28)
            self.ui.handle_edit_event(*ev)

    def screen(self, name):
        self.ui.nav_stack = ["menu", name]

    def test_internal_and_external_keyboard_mappings(self):
        for ch, code in SYMBOLS.items():
            self.assertEqual(self.send(self.kb, code), ("CHAR", ch))
        self.assertEqual(self.send(self.kb, 91, value=2), ("CHAR", "."))
        self.assertIsNone(self.send(self.kb, 91, value=0))
        ext = self.keyboard(internal=False)
        try:
            for code, ch in ((52, "."), (51, ","), (53, "/"), (26, "["), (80, "2"), (83, "."), (98, "/")):
                self.assertEqual(self.send(ext, code), ("CHAR", ch))
            self.assertEqual(self.send(self.kb, 52), ("CHAR", "*"))
        finally:
            ext.close()

    def test_dot_in_every_device_address_field(self):
        ui = self.ui
        ip = "192.168.2.22"
        for screen, key, attr, suffix in (
            ("ping", "T", "ping_target", ""),
            ("port", "T", "port_host", ""),
            ("trace", "T", "trace_target", ""),
            ("dns", "T", "dns_name", ""),
            ("tcp", "T", "tcp_host", ""),
            ("modbus", "I", "mb_host", ":502"),
            ("s7", "I", "s7_host", ":102"),
        ):
            with self.subTest(screen=screen):
                self.screen(screen)
                ui.handle_key(key)
                self.type_text(ip + suffix)
                self.assertEqual(getattr(ui, attr), ip)

        self.screen("http")
        ui.http_view = "main"
        ui.handle_key("T")
        self.type_text("http://192.168.2.22:8080/a")
        self.assertEqual(ui.http_url, "http://192.168.2.22:8080/a")

        ui.nc_form = {"mode": "manual", "ip": "", "mask": "", "gateway": "", "dns": ""}
        for field, value in (
            ("ip", "192.168.2.22"),
            ("mask", "255.255.255.0"),
            ("gateway", "192.168.2.1"),
            ("dns", "223.5.5.5, 114.114.114.114"),
        ):
            with self.subTest(field=field):
                ui.nc_row = [r[0] for r in NC_ROWS].index(field)
                ui._key_nc_editor("ENTER")
                self.type_text(value)
                self.assertIn(value.split(",")[0], ui.nc_form[field])

    def test_device_tcp_and_udp_listener_input(self):
        ui = self.ui
        self.assertEqual(ui.listen_host, "*")
        self.assertEqual(ui.tcp_host, "127.0.0.1")
        self.screen("tcp")
        port = free_port()
        ui.tcp_port = port
        with patch("netsword.i18n.tr", wraps=i18n.tr):
            for mode in (1, 2):
                ui.tcp_submode = mode
                ui.ifaces = [{"iface": "wlan0", "ip": "192.168.2.22"}]
                ui.render()
                ui.handle_key("T" if mode == 1 else "B")
                self.assertEqual(ui.edit_buf, f"*:{port}")
                self.type_text(f"127.0.0.1:{port}")
                self.assertEqual(ui.listen_host, "127.0.0.1")
                ui.handle_key("ENTER")
                sock = ui.tcp_mgr._tcp_server if mode == 1 else ui.tcp_mgr._udp_server
                self.assertEqual(sock.getsockname()[0], "127.0.0.1")
                ui.handle_key("ENTER")
                for value in ("*", "0.0.0.0", ""):
                    ui.handle_key("B")
                    self.type_text(value)
                    self.assertEqual(ui.listen_host, "*")
                    ui.handle_key("ENTER")
                    sock = ui.tcp_mgr._tcp_server if mode == 1 else ui.tcp_mgr._udp_server
                    self.assertIsNotNone(sock)
                    self.assertIn(sock.getsockname()[0], ("::", "0.0.0.0"))
                    ui.handle_key("ENTER")
                    st = ui.tcp_mgr.status()
                    self.assertFalse(st["server_listening"] or st["udp_listening"])

        ui.tcp_submode = 2
        ui.handle_key("T")
        self.type_text(f"10.0.0.5:{port}")
        self.assertEqual(ui.tcp_host, "10.0.0.5")
        self.assertEqual(ui.listen_host, "*")

        ui.tcp_submode = 1
        ui.handle_key("T")
        self.type_text(f"[::1]:{port}")
        self.assertEqual((ui.listen_host, ui.tcp_port), ("::1", port))
        ui.handle_key("T")
        self.type_text("999.1.1.1")
        self.assertEqual(ui.listen_host, "::1")
        ui.handle_key("T")
        self.type_text(":8081")
        self.assertEqual((ui.listen_host, ui.tcp_port), ("*", 8081))

    def test_listener_page_displays_default_and_local_addresses(self):
        from PIL import ImageDraw
        ui = self.ui
        self.screen("tcp")
        ui.ifaces = [{"iface": "wlan0", "ip": "192.168.2.22"}]
        original = ImageDraw.ImageDraw.text
        for lang, expected in (("zh", "所有地址"), ("en", "all addresses")):
            ui.set_language(lang, persist=False)
            for mode in (1, 2):
                ui.tcp_submode = mode
                drawn = []

                def capture(draw, xy, text, *args, **kwargs):
                    drawn.append(str(text))
                    return original(draw, xy, text, *args, **kwargs)

                with patch.object(ImageDraw.ImageDraw, "text", capture):
                    ui.render()
                joined = " ".join(drawn)
                # Translation may occur when the completed frame is rendered;
                # verify the translated strings as well.
                translated = " ".join(i18n.tr(x, lang) for x in drawn)
                self.assertIn("*:8080", translated)
                self.assertIn(expected, translated)
                self.assertIn(f"wlan0 192.168.2.22:8080", translated)

    def test_default_tcp_udp_accept_ipv4_and_ipv6(self):
        mgr = TcpUdpManager()
        try:
            for args in ((), ("*",), ("0.0.0.0",), ("",), ("::",)):
                port = free_port()
                ok, msg = mgr.tcp_listen(port, *args)
                self.assertTrue(ok, msg)
                ok, msg = mgr.udp_listen(port, *args)
                self.assertTrue(ok, msg)
                self.assertEqual(mgr.status()["tcp_server_host"], "*")
                hosts = ["127.0.0.1"] + (["::1"] if has_ipv6() else [])
                for host in hosts:
                    with socket.create_connection((host, port), timeout=1):
                        pass
                    family = socket.AF_INET6 if ":" in host else socket.AF_INET
                    with socket.socket(family, socket.SOCK_DGRAM) as udp:
                        udp.sendto(b"ping", (host, port))
                deadline = time.time() + 2
                while time.time() < deadline:
                    n = sum(1 for x in mgr.status()["logs"] if x.get("dir") == "RX")
                    if n >= len(hosts):
                        break
                    time.sleep(.02)
                self.assertGreaterEqual(n, len(hosts))
                mgr.tcp_stop_server()
                mgr.udp_stop()
                mgr.logs.clear()
        finally:
            mgr.close_all()

    def test_invalid_address_and_ipv4_fallback(self):
        mgr = TcpUdpManager()
        try:
            port = free_port()
            self.assertTrue(mgr.tcp_listen(port, "127.0.0.1")[0])
            self.assertFalse(mgr.tcp_listen(port, "not-an-ip")[0])
            self.assertTrue(mgr.status()["server_listening"])
            other = TcpUdpManager()
            try:
                self.assertFalse(other.tcp_listen(port, "127.0.0.1")[0])
            finally:
                other.close_all()
            self.assertFalse(mgr.udp_listen(80)[0])
        finally:
            mgr.close_all()

        real_socket = socket.socket

        def no_ipv6(family=socket.AF_INET, *args, **kwargs):
            if family == socket.AF_INET6:
                raise OSError(errno.EAFNOSUPPORT, "IPv6 disabled")
            return real_socket(family, *args, **kwargs)

        with patch("socket.socket", side_effect=no_ipv6):
            for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
                with open_listener("*", 0, kind) as s:
                    self.assertEqual(s.getsockname()[0], "0.0.0.0")
            srv = HttpTestServer()
            try:
                ok, msg = srv.start(free_port())
                self.assertTrue(ok, msg)
                self.assertEqual(srv._srv.server_address[0], "0.0.0.0")
            finally:
                srv.stop()

        for bad in ("256.0.0.1", "192.168..1", "example.com"):
            with self.assertRaises(ValueError):
                normalize_listen_host(bad)

    def test_http_default_all_addresses(self):
        srv = HttpTestServer()
        port = free_port()
        try:
            ok, msg = srv.start(port)
            self.assertTrue(ok, msg)
            self.assertIn(srv._srv.server_address[0], ("::", "0.0.0.0"))
            urls = [f"http://127.0.0.1:{port}/"]
            if has_ipv6():
                urls.append(f"http://[::1]:{port}/")
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for url in urls:
                with opener.open(url, timeout=2) as r:
                    self.assertEqual(r.status, 200)
        finally:
            srv.stop()

    def test_web_listener_api(self):
        ui = self.ui
        port = free_port()
        web = ui.web_srv
        web.port = port
        self.assertTrue(web.start())
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def post(action, **kwargs):
            p = int(kwargs.pop("port"))
            body = dict(action=action, port=p, **kwargs)
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/tcp",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
            with opener.open(req, timeout=3) as r:
                return json.loads(r.read())

        try:
            for action, stop in (("listen", "stop_server"), ("udp_listen", "udp_stop")):
                for extra in ({}, {"bind_host": "*"}, {"bind_host": "0.0.0.0"}, {"bind_host": ""}):
                    p = free_port()
                    d = post(action, port=p, **extra)
                    self.assertTrue(d["ok"], d)
                    self.assertEqual(ui.listen_host, "*")
                    self.assertIn("local_ips", d["status"])
                    post(stop, port=p)
            p = free_port()
            d = post("listen", port=p, bind_host="127.0.0.1")
            self.assertTrue(d["ok"], d)
            self.assertEqual(ui.listen_host, "127.0.0.1")
            self.assertEqual(ui.tcp_mgr._tcp_server.getsockname()[0], "127.0.0.1")
            self.assertFalse(post("listen", port=p, bind_host="999.0.0.1")["ok"])
        finally:
            web.stop()

    def test_web_address_fields_are_unrestricted_text(self):
        import re
        html = _load_html().decode("utf-8")
        tags = {m.group(1): m.group(0) for m in re.finditer(r'<input\b[^>]*\bid="([^"]+)"[^>]*>', html)}
        for field in ("tcpListenHost", "tcpHost", "pingTarget", "portHost", "dnsName",
                      "traceTarget", "mbHost", "s7Host", "ncIp", "ncMask", "ncGw", "ncDns", "httpUrl"):
            with self.subTest(field=field):
                self.assertIn(field, tags)
                tag = tags[field]
                self.assertNotRegex(tag, r'pattern=|onkeydown=|onkeypress=|inputmode="numeric"')
                types = re.findall(r'type="([^"]+)"', tag)
                self.assertTrue(not types or types == ["text"])
        self.assertIn('value="*"', tags["tcpListenHost"])


if __name__ == "__main__":
    unittest.main()
