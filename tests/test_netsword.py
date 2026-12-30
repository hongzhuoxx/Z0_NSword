"""Unit & localhost integration tests for Z0_NetSword."""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from netsword.discovery import classify_device, parse_ip_neigh, parse_proc_arp
from netsword.oui import is_randomized_mac, lookup_vendor, normalize_mac
from netsword.storage import Store
from netsword.tools import (
    TcpUdpManager,
    parse_payload,
    parse_port_spec,
    run_http_request,
    run_ping_once,
    run_traceroute,
    scan_ports,
)
from netsword.ui import NetSwordUI
from netsword.web import EphemeralWebServer


class TestNetSword(unittest.TestCase):
    def test_oui_and_randomized_mac(self) -> None:
        self.assertEqual(normalize_mac("3C-22-FB-08-4D-E2"), "3c:22:fb:08:4d:e2")
        self.assertEqual(lookup_vendor("3c:22:fb:08:4d:e2"), "Apple")
        self.assertEqual(lookup_vendor("24:6f:28:aa:bb:cc"), "Espressif")
        self.assertEqual(lookup_vendor("10:e1:77:01:02:03"), "Commscope")
        self.assertTrue(is_randomized_mac("da:a1:19:11:22:33"))
        self.assertEqual(lookup_vendor("da:a1:19:11:22:33"), "随机MAC（隐私地址）")

    def test_arp_and_neigh_parsing(self) -> None:
        neigh = (
            "192.168.1.1 dev eth0 lladdr 50:c7:bf:12:34:56 REACHABLE\n"
            "192.168.1.2 dev eth0 FAILED\n"
            "192.168.1.3 dev wlan0 lladdr 24:6f:28:11:22:33 STALE\n"
        )
        parsed = parse_ip_neigh(neigh, iface="eth0")
        self.assertEqual(parsed, {"192.168.1.1": "50:c7:bf:12:34:56"})

        arp = (
            "IP address       HW type     Flags       HW address            Mask     Device\n"
            "192.168.1.10     0x1         0x2         00:11:32:aa:bb:cc     *        eth0\n"
            "192.168.1.11     0x1         0x0         00:00:00:00:00:00     *        eth0\n"
        )
        self.assertEqual(parse_proc_arp(arp, iface="eth0"), {"192.168.1.10": "00:11:32:aa:bb:cc"})

    def test_device_classification(self) -> None:
        c, _ = classify_device("192.168.1.1", "50:c7:bf:00:00:01", "TP-Link", "", [53, 80], [], gateway_ip="192.168.1.1")
        self.assertEqual(c, "路由器/网关")
        c, _ = classify_device("192.168.1.20", "44:19:b6:00:00:02", "Hikvision", "", [80, 554], [])
        self.assertEqual(c, "摄像头")
        c, _ = classify_device("192.168.1.30", "00:11:32:00:00:03", "Synology", "DS923", [5000, 5001], [])
        self.assertEqual(c, "NAS/服务器")
        c, _ = classify_device("192.168.1.40", "24:6f:28:00:00:04", "Espressif", "esp32", [80], [])
        self.assertEqual(c, "IoT")
        c, _ = classify_device("192.168.1.50", "a4:83:e7:00:00:05", "Apple", "iPhone", [62078], [])
        self.assertEqual(c, "手机/平板")
        c, _ = classify_device("192.168.1.60", "00:1b:a9:00:00:06", "Brother", "", [9100], [])
        self.assertEqual(c, "打印机")

    def test_storage_diff_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st = Store(Path(td))
            s1 = st.record_scan("eth0", "192.168.1.0/24", [
                {"ip": "192.168.1.1", "mac": "aa:bb:cc:00:00:01", "vendor": "TP-Link", "hostname": "gw", "category": "路由器/网关", "open_ports": [80], "services": []},
                {"ip": "192.168.1.2", "mac": "aa:bb:cc:00:00:02", "vendor": "Apple", "hostname": "mac", "category": "电脑", "open_ports": [22], "services": []},
            ])
            self.assertEqual(s1["new_count"], 0)
            s2 = st.record_scan("eth0", "192.168.1.0/24", [
                {"ip": "192.168.1.1", "mac": "aa:bb:cc:00:00:01", "vendor": "TP-Link", "hostname": "gw", "category": "路由器/网关", "open_ports": [80], "services": []},
                {"ip": "192.168.1.9", "mac": "aa:bb:cc:00:00:09", "vendor": "Espressif", "hostname": "esp", "category": "IoT", "open_ports": [80], "services": []},
            ])
            self.assertEqual(s2["new_count"], 1)
            diff = st.diff_latest_vs_previous()
            self.assertTrue(diff["has_prev"])
            self.assertEqual(len(diff["added"]), 1)
            self.assertEqual(len(diff["offline"]), 1)
            p_json = st.export_scan("json", out_dir=Path(td))
            p_csv = st.export_scan("csv", out_dir=Path(td))
            self.assertTrue(p_json.exists() and p_csv.exists())

    def test_localhost_http_port_tcp_udp_ping_web(self) -> None:
        # Start a local test HTTP server on an ephemeral port
        class DummyHandler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                raw = json.dumps({"hello": "netsword", "ok": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = HTTPServer(("127.0.0.1", 0), DummyHandler)
        port = srv.server_port
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            # 1. Port scan localhost
            ps = scan_ports("127.0.0.1", f"{port}")
            self.assertEqual(ps["open_count"], 1)
            self.assertEqual(ps["results"][0]["state"], "开放")

            # 2. HTTP tool against localhost
            hr = run_http_request(f"http://127.0.0.1:{port}/test", method="GET")
            self.assertTrue(hr["ok"])
            self.assertEqual(hr["status"], 200)
            self.assertTrue(hr["is_json"])
            self.assertIn("netsword", hr["body_preview"])

            # 3. TCP-Ping against localhost
            pg = run_ping_once("127.0.0.1", count=2, mode="tcp", tcp_port=port)
            self.assertEqual(pg["received"], 2)
            self.assertEqual(pg["loss_pct"], 0.0)

            # 4. TCP client + server (>=1024) + UDP
            mgr = TcpUdpManager()
            try:
                ok_low, _ = mgr.tcp_listen(80)
                self.assertFalse(ok_low)  # non-root guard!
                # Pick free high port
                s_tmp = socket.socket()
                s_tmp.bind(("127.0.0.1", 0))
                free_p = s_tmp.getsockname()[1]
                s_tmp.close()
                ok_l, _ = mgr.tcp_listen(free_p)
                self.assertTrue(ok_l)
                ok_c, _ = mgr.tcp_connect("127.0.0.1", free_p)
                self.assertTrue(ok_c)
                ok_s, _ = mgr.tcp_send("ping-test", is_hex=False, crlf=True)
                self.assertTrue(ok_s)
                time.sleep(0.15)
                st = mgr.status()
                self.assertTrue(any(l["dir"] == "RX" and "ping-test" in l["text"] for l in st["logs"]))
                self.assertEqual(parse_payload("aa bb 01", is_hex=True), b"\xaa\xbb\x01")
            finally:
                mgr.close_all()

            # 5. Ephemeral Web UI
            with tempfile.TemporaryDirectory() as td:
                store = Store(Path(td))
                mgr2 = TcpUdpManager()
                s_tmp2 = socket.socket()
                s_tmp2.bind(("127.0.0.1", 0))
                web_p = s_tmp2.getsockname()[1]
                s_tmp2.close()
                web = EphemeralWebServer(lambda: {"devices": [], "ifaces": []}, lambda i: None, store, mgr2, port=web_p)
                self.assertTrue(web.start())
                try:
                    r_html = run_http_request(f"http://127.0.0.1:{web_p}/")
                    self.assertTrue(r_html["ok"] and r_html["status"] == 200)
                    r_meta = run_http_request(f"http://127.0.0.1:{web_p}/api/meta")
                    self.assertTrue(r_meta["ok"] and "System" not in r_meta["error"])
                finally:
                    web.stop()
                    mgr2.close_all()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_port_spec_and_ui_render(self) -> None:
        self.assertEqual(parse_port_spec("80,443,8080-8082"), [80, 443, 8080, 8081, 8082])
        self.assertTrue(len(parse_port_spec("1-1000")) == 512)  # capped sensibly
        ui = NetSwordUI(preview=True)
        ui.load_sample_data()
        for t in range(4):
            ui.tab = t
            img = ui.render()
            self.assertEqual(img.size, (320, 170))
        tr = run_traceroute("127.0.0.1", max_hops=3)
        self.assertTrue(tr["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
