"""Tests for Z0_NSword v0.2.4: TCP crash fix, all-tool smoke test, crash safety net, HTTP client/server."""

import base64
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from netsword import i18n
from netsword import http_tool as ht
from netsword.tools import TcpUdpManager, run_http_request
from netsword.ui import NetSwordUI

TOOLS = ["lan", "wifi", "netconfig", "ping", "port", "trace", "dns", "tcp", "http", "serial", "modbus", "s7"]


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p if p >= 1024 else free_port()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="netsword-v024-")
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        i18n.set_lang("zh")
        self.env.stop()
        self.tmp.cleanup()

    def open_tool(self, sid, lang):
        ui = NetSwordUI(preview=True)
        ui.set_language(lang, persist=False)
        cards = ui._deck_cards()
        idx = [i for i, c in enumerate(cards) if c[3][0] == sid][0]
        ui._set_menu_index(idx)
        ui.handle_key("ENTER")
        self.assertEqual(ui.current_screen(), sid)
        return ui


class TcpRegressionTests(Base):
    def test_status_has_lcd_aliases(self):
        st = TcpUdpManager().status()
        for k in ("client_connected", "server_listening", "udp_listening", "tcp_connected"):
            self.assertIn(k, st)
            self.assertFalse(st[k])

    def test_tcp_page_opens_renders_and_keys_in_both_languages(self):
        for lang in ("zh", "en"):
            ui = self.open_tool("tcp", lang)
            for _ in range(3):
                ui.render()
            for key in ("M", "M", "H", "M", "UP", "DOWN"):
                self.assertTrue(ui.handle_key(key))
                ui.render()
            ui.tcp_mgr._log("RX", "192.168.2.10:5000", b"hello")
            ui.tcp_mgr._log("TX", "192.168.2.10:5000", "world")
            ui.render()
            ui.handle_key("ESC")
            self.assertEqual(ui.current_screen(), "menu")
            ui.tcp_mgr.close_all()

    def test_tcp_primary_action_keys_do_not_raise(self):
        ui = self.open_tool("tcp", "zh")
        ui.tcp_port = free_port()
        ui.tcp_submode = 1
        ui._tcp_primary_action()
        self.assertTrue(ui.tcp_mgr.status()["server_listening"])
        ui.render()
        ui._tcp_primary_action()
        self.assertFalse(ui.tcp_mgr.status()["server_listening"])
        ui.tcp_mgr.close_all()


class SmokeTests(Base):
    def test_every_tool_opens_in_zh_and_en(self):
        keys = ["M", "H", "B", "TAB", "O", "V", "S", "DOWN", "UP", "K", "J", "E", "P", "T",
                "N", "ENTER", "R", "L", "I", "G", "D", "A"]
        for lang in ("zh", "en"):
            for sid in TOOLS:
                with self.subTest(lang=lang, tool=sid):
                    ui = self.open_tool(sid, lang)
                    ui.render()
                    ui.render()
                    for k in keys:
                        self.assertTrue(ui.handle_key(k))
                        if ui.edit_active:
                            ui.handle_edit_event("KEY", "ESC_SHORT")
                        if ui.body_edit_active:
                            ui.handle_body_event("CHAR", "x")
                            ui.handle_body_event("KEY", "ENTER")
                            ui.handle_body_event("KEY", "TAB")
                        if ui.confirm_active:
                            ui.handle_key("ESC")
                        img = ui.render()
                        self.assertEqual(img.size, (320, 170))
                    for _ in range(6):
                        ui.handle_key("ESC")
                        ui.render()
                        if ui.current_screen() == "menu":
                            break
                    self.assertEqual(ui.current_screen(), "menu")
                    ui.tcp_mgr.close_all()
                    ui.http_wb.server.stop()

    def test_dns_query_thread_runs(self):
        ui = self.open_tool("dns", "zh")
        with patch("netsword.ui.run_dns_query", return_value={"ok": True, "answers": []}) as m:
            ui.handle_key("ENTER")
            time.sleep(0.2)
            self.assertTrue(m.called)
        self.assertFalse(ui.dns_running)
        self.assertIsNotNone(ui.dns_result)


class CrashSafetyTests(Base):
    def test_exception_in_tool_returns_to_menu_and_logs(self):
        ui = self.open_tool("tcp", "zh")
        with patch.object(NetSwordUI, "_draw_tool_tcp", side_effect=RuntimeError("boom")):
            img = ui._guard(lambda: ui.render(), None)
        self.assertIsNone(img)
        self.assertEqual(ui.current_screen(), "menu")
        self.assertIn("crash.log", ui.toast_msg)
        log = Path(self.tmp.name) / "netsword" / "crash.log"
        self.assertTrue(log.exists())
        self.assertIn("RuntimeError: boom", log.read_text())
        # menu still renders, with the error toast visible
        ui.render()

    def test_exception_in_key_handler_english_toast(self):
        ui = self.open_tool("ping", "en")
        with patch.object(NetSwordUI, "_key_ping", side_effect=ValueError("bad")):
            self.assertTrue(ui._guard(lambda: ui.handle_key("M"), True))
        self.assertEqual(ui.current_screen(), "menu")
        self.assertIn("Tool error", ui.toast_msg)

    def test_crash_log_rotates(self):
        ui = NetSwordUI(preview=True)
        log = Path(self.tmp.name) / "netsword" / "crash.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("x" * (256 * 1024 + 10))
        ui._write_crash_log("Traceback: test")
        self.assertTrue(log.with_name("crash.log.1").exists())
        self.assertIn("Traceback: test", log.read_text())


class HttpClientTests(Base):
    def test_presets_and_basic_auth(self):
        self.assertEqual(ht.preset_header(0), ("Content-Type", "application/json"))
        self.assertEqual(ht.preset_header(5, value="abc"), ("Authorization", "Bearer abc"))
        name, val = ht.preset_header(6, user="user", password="pass")
        self.assertEqual(name, "Authorization")
        self.assertEqual(val, "Basic " + base64.b64encode(b"user:pass").decode())
        self.assertEqual(val, "Basic dXNlcjpwYXNz")
        self.assertIsNone(ht.preset_header(11))
        self.assertEqual(len(ht.HEADER_PRESETS), 12)
        self.assertIn("0.2.10", ht.preset_header(7)[1])

    def test_header_list_editing_via_keys(self):
        ui = self.open_tool("http", "zh")
        ui.handle_key("H")
        self.assertEqual(ui.http_view, "headers")
        ui.handle_key("N")
        self.assertEqual(ui.http_view, "presets")
        ui.handle_key("ENTER")  # Content-Type json
        self.assertEqual(ui.http_wb.headers, [["Content-Type", "application/json"]])
        ui.handle_key("P")
        ui.http_preset_idx = 5  # bearer
        ui.handle_key("ENTER")
        self.assertTrue(ui.edit_active)
        ui.handle_edit_event("CHAR", "t")
        ui.handle_edit_event("CHAR", "k")
        ui.handle_edit_event("KEY", "ENTER")
        self.assertIn(["Authorization", "Bearer tk"], ui.http_wb.headers)
        ui.handle_key("N")
        ui.http_preset_idx = 6  # basic
        ui.handle_key("ENTER")
        for ch in "user":
            ui.handle_edit_event("CHAR", ch)
        ui.handle_edit_event("KEY", "ENTER")
        for ch in "pass":
            ui.handle_edit_event("CHAR", ch)
        ui.handle_edit_event("KEY", "ENTER")
        self.assertIn(["Authorization", "Basic dXNlcjpwYXNz"], ui.http_wb.headers)
        self.assertEqual(len(ui.http_wb.headers), 2)  # Authorization replaced
        ui.http_hdr_idx = 0
        ui.handle_key("D")
        self.assertEqual(len(ui.http_wb.headers), 1)
        ui.render()
        ui.handle_key("ESC")
        self.assertEqual(ui.http_view, "main")
        self.assertEqual(ui.current_screen(), "http")

    def test_body_editor_newline_finish_cancel_templates(self):
        ui = self.open_tool("http", "en")
        ui.handle_key("B")
        self.assertTrue(ui.body_edit_active)
        for ch in '{"a":':
            ui.handle_body_event("CHAR", ch)
        ui.handle_body_event("KEY", "ENTER")
        ui.handle_body_event("CHAR", "1")
        ui.handle_body_event("KEY", "UP")
        ui.handle_body_event("KEY", "DOWN")
        ui.render()
        ui.handle_body_event("KEY", "TAB")
        self.assertFalse(ui.body_edit_active)
        self.assertEqual(ui.http_wb.body, '{"a":\n1')
        ui.handle_key("B")
        ui.handle_body_event("CHAR", "z")
        ui.handle_body_event("KEY", "ESC_SHORT")
        self.assertEqual(ui.http_wb.body, '{"a":\n1')
        ui.http_wb.body = ""
        ui.http_wb.headers = []
        ui.handle_key("K")
        self.assertEqual(ui.http_wb.body, "{}")
        self.assertEqual(ui.http_wb.headers, [["Content-Type", "application/json"]])
        ui.handle_key("K")
        self.assertIn('"name"', ui.http_wb.body)
        ui.handle_key("J")
        self.assertIn("\n", ui.http_wb.body)
        ui.http_wb.body = "{bad"
        ui.handle_key("J")
        self.assertEqual(ui.http_wb.body, "{bad")
        self.assertEqual(ui.http_view, "main")

    def test_client_sends_custom_headers_body_and_methods(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        seen = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _all(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                body = self.rfile.read(n) if n else b""
                seen.append((self.command, self.headers.get("X-Test"), self.headers.get("Content-Type"), body))
                out = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _all

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            port = srv.server_address[1]
            for m in ("POST", "PUT", "PATCH", "DELETE"):
                res = run_http_request(f"http://127.0.0.1:{port}/x", method=m,
                                       headers_text="X-Test: yes\nContent-Type: application/json", body='{"a":1}')
                self.assertTrue(res["ok"], res)
            self.assertEqual([s[0] for s in seen], ["POST", "PUT", "PATCH", "DELETE"])
            for s in seen:
                self.assertEqual(s[1], "yes")
                self.assertEqual(s[3], b'{"a":1}')
        finally:
            srv.shutdown()
            srv.server_close()

    def test_favorites_store_headers_and_body(self):
        ui = self.open_tool("http", "zh")
        ui.http_method_idx = ui.http_methods.index("PUT")
        ui.http_url = "http://127.0.0.1:18080/a"
        ui.http_wb.headers = [["X-API-Key", "k1"]]
        ui.http_wb.body = "hello"
        ui.handle_key("A")
        fav = ui.store.get_http_favorites()[0]
        self.assertEqual(fav["method"], "PUT")
        self.assertEqual(fav["headers"], "X-API-Key: k1")
        self.assertEqual(fav["body"], "hello")
        ui.http_wb.headers = []
        ui.http_wb.body = ""
        ui.http_fav_idx = -1
        ui.handle_key("S")
        self.assertEqual(ui.http_wb.headers, [["X-API-Key", "k1"]])
        self.assertEqual(ui.http_wb.body, "hello")
        self.assertEqual(ui.http_methods[ui.http_method_idx], "PUT")

    def test_tab_switches_modes_and_esc_steps_back(self):
        ui = self.open_tool("http", "zh")
        ui.handle_key("TAB")
        self.assertEqual(ui.http_mode, 1)
        ui.handle_key("O")
        self.assertEqual(ui.http_view, "srv_resp")
        ui.handle_key("DOWN")
        ui.handle_key("ENTER")
        self.assertEqual(ui.http_view, "srv_headers")
        ui.handle_key("ESC")
        self.assertEqual(ui.http_view, "srv_resp")
        ui.handle_key("ESC")
        self.assertEqual(ui.http_view, "main")
        ui.handle_key("ESC")
        self.assertEqual(ui.current_screen(), "menu")


class HttpServerTests(Base):
    def req(self, url, data=None, method=None, headers=None):
        r = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_port_validation(self):
        self.assertFalse(ht.validate_server_port(80)[0])
        self.assertFalse(ht.validate_server_port(8089)[0])
        self.assertFalse(ht.validate_server_port(70000)[0])
        self.assertFalse(ht.validate_server_port("abc")[0])
        self.assertTrue(ht.validate_server_port(8080)[0])
        srv = ht.HttpTestServer()
        self.assertFalse(srv.start(8089)[0])
        self.assertFalse(srv.running)

    def test_server_custom_response_log_echo_and_stop(self):
        srv = ht.HttpTestServer()
        port = free_port()
        srv.set_config(status=201, headers="Content-Type: application/json\nX-Powered: NSword", body='{"hello":"world"}')
        ok, msg = srv.start(port)
        self.assertTrue(ok, msg)
        try:
            st, hd, body = self.req(f"http://127.0.0.1:{port}/api?q=1")
            self.assertEqual(st, 201)
            self.assertEqual(hd.get("X-Powered"), "NSword")
            self.assertEqual(body, b'{"hello":"world"}')
            st, hd, body = self.req(f"http://127.0.0.1:{port}/submit", data=b'{"a":1}', method="POST",
                                    headers={"Content-Type": "application/json"})
            self.assertEqual(st, 201)
            logs = srv.get_logs()
            self.assertEqual(len(logs), 2)
            self.assertEqual(logs[1]["method"], "POST")
            self.assertEqual(logs[1]["path"], "/submit")
            self.assertEqual(logs[1]["body"], '{"a":1}')
            self.assertEqual(logs[1]["size"], 7)
            self.assertEqual(logs[1]["client"], "127.0.0.1")
            self.assertTrue(any(h[0].lower() == "content-type" for h in logs[1]["headers"]))
            srv.set_config(status=404)
            self.assertEqual(self.req(f"http://127.0.0.1:{port}/")[0], 404)
            srv.set_config(status=204)
            st, hd, body = self.req(f"http://127.0.0.1:{port}/")
            self.assertEqual((st, body), (204, b""))
            srv.set_config(echo=True)
            st, hd, body = self.req(f"http://127.0.0.1:{port}/echo", data=b"ping", method="PUT")
            self.assertEqual(st, 200)
            data = json.loads(body)
            self.assertEqual(data["method"], "PUT")
            self.assertEqual(data["path"], "/echo")
            self.assertEqual(data["body"], "ping")
            self.assertTrue(srv.urls()[-1].endswith(f":{port}"))
            self.assertFalse(srv.set_config(port=port + 1 if port < 65535 else port - 1)[0])
        finally:
            srv.stop()
        self.assertFalse(srv.running)
        with self.assertRaises(Exception):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2)

    def test_leaving_http_tool_stops_server(self):
        ui = self.open_tool("http", "zh")
        port = free_port()
        ui.http_wb.server.start(port)
        self.assertTrue(ui.http_wb.server.running)
        ui.handle_key("TAB")
        ui.render()
        ui.handle_key("ESC")
        self.assertEqual(ui.current_screen(), "menu")
        self.assertFalse(ui.http_wb.server.running)

    def test_server_log_detail_on_device(self):
        ui = self.open_tool("http", "en")
        port = free_port()
        ui.http_wb.server.start(port)
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/hello", timeout=3).read()
            ui.handle_key("TAB")
            ui.handle_key("ENTER")
            self.assertEqual(ui.http_view, "logdetail")
            ui.render()
            ui.handle_key("ESC")
            self.assertEqual(ui.http_view, "main")
        finally:
            ui.http_wb.server.stop()


class WebHttpTests(Base):
    def test_web_http_state_and_server_api(self):
        from netsword.web import EphemeralWebServer
        ui = NetSwordUI(preview=True)
        port = free_port()
        web = EphemeralWebServer(ui.get_web_state, ui.start_scan, ui.store, ui.tcp_mgr, port=port)
        web.http_wb = ui.http_wb
        self.assertTrue(web.start())
        time.sleep(0.2)
        base = f"http://127.0.0.1:{port}"

        def post(path, obj):
            r = urllib.request.Request(base + path, data=json.dumps(obj).encode(), method="POST",
                                       headers={"Content-Type": "application/json"})
            return json.loads(urllib.request.urlopen(r, timeout=5).read())

        try:
            st = json.loads(urllib.request.urlopen(base + "/api/http/state", timeout=5).read())
            self.assertTrue(st["ok"])
            self.assertEqual(len(st["presets"]), 12)
            self.assertIn("PUT", st["methods"])
            post("/api/http/client", {"method": "PUT", "url": "http://x/", "headers": "A: b", "body": "{}"})
            self.assertEqual(ui.http_wb.method, "PUT")
            self.assertEqual(ui.http_wb.headers, [["A", "b"]])
            self.assertEqual(post("/api/http/basic", {"user": "user", "password": "pass"})["value"], "Basic dXNlcjpwYXNz")
            sp = free_port()
            self.assertTrue(post("/api/http/server/config", {"port": sp, "status": 201, "echo": True})["ok"])
            self.assertFalse(post("/api/http/server/config", {"port": 8089})["ok"])
            self.assertTrue(post("/api/http/server/start", {})["ok"])
            body = urllib.request.urlopen(f"http://127.0.0.1:{sp}/from-web", timeout=3).read()
            self.assertEqual(json.loads(body)["path"], "/from-web")
            st = json.loads(urllib.request.urlopen(base + "/api/http/state", timeout=5).read())
            self.assertTrue(st["server"]["running"])
            self.assertEqual(st["logs"][0]["path"], "/from-web")
            self.assertEqual(st["client"]["method"], "PUT")
            post("/api/http/server/stop", {})
            self.assertFalse(ui.http_wb.server.running)
            html = urllib.request.urlopen(base + "/", timeout=5).read().decode()
            self.assertIn("hsToggle", html)
            self.assertIn("v0.2.10", html)
        finally:
            ui.http_wb.server.stop()
            web.stop()


if __name__ == "__main__":
    unittest.main()
