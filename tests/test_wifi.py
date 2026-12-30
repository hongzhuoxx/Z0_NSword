"""Tests for the non-root Wi-Fi analyzer."""

import json
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from netsword.storage import Store
from netsword.tools import TcpUdpManager
from netsword.web import EphemeralWebServer
from netsword.wifi import (
    WifiAnalyzer, calculate_congestion, list_wifi_interfaces, parse_iw_link,
    parse_nmcli_wifi, parse_proc_wireless, sort_aps, split_nmcli,
)

NMCLI = "\n".join([
    r"*:Home\:5G:50\:C7\:BF\:12\:34\:56:36:5180 MHz:80:WPA2 WPA3",
    r":back\\slash:24\:6F\:28\:11\:22\:33:1:2412 MHz:60:WPA3",
    r"::DA\:A1\:19\:88\:77\:66:6:2437 MHz:40:",
    r":中文 访客 :00\:11\:32\:AA\:BB\:CC:6:5955 MHz:20:--",
])


class TestWifi(unittest.TestCase):
    def test_parse_nmcli_escaped_and_hidden(self):
        aps = parse_nmcli_wifi(NMCLI + "\nmalformed:line\n")
        self.assertEqual(len(aps), 4)
        a = aps[0]
        self.assertEqual(a["ssid"], "Home:5G")
        self.assertEqual(a["bssid"], "50:c7:bf:12:34:56")
        self.assertEqual(a["vendor"], "TP-Link")
        self.assertEqual((a["channel"], a["band"], a["signal"]), (36, "5 GHz", 80))
        self.assertEqual(a["dbm"], -60)
        self.assertTrue(a["connected"])
        self.assertTrue(a["dbm_estimated"])
        self.assertEqual(aps[1]["ssid"], "back\\slash")
        self.assertEqual(aps[2]["ssid"], "隐藏网络")
        self.assertEqual(aps[2]["security"], "开放")
        self.assertEqual(aps[3]["ssid"], "中文 访客 ")
        self.assertEqual(aps[3]["band"], "6 GHz")
        self.assertTrue(aps[3]["open"])
        self.assertEqual(split_nmcli("a:b:"), ["a", "b", ""])

    def test_sorting(self):
        aps = parse_nmcli_wifi(NMCLI)
        self.assertEqual([a["signal"] for a in sort_aps(aps)], [80, 60, 40, 20])
        self.assertEqual(
            [(a["band"], a["channel"]) for a in sort_aps(aps, "channel")],
            [("2.4 GHz", 1), ("2.4 GHz", 6), ("5 GHz", 36), ("6 GHz", 6)],
        )

    def test_congestion(self):
        def ap(ch, band="2.4 GHz", signal=100):
            return {"channel": ch, "band": band, "signal": signal}
        aps = [
            ap(1), ap(1), ap(3, signal=50), ap(6),
            ap(36, "5 GHz"), ap(40, "5 GHz", 50),
            ap(11, "6 GHz"),
        ]
        c = calculate_congestion(aps)
        b24 = {r["channel"]: r for r in c["2.4 GHz"]["channels"]}
        b5 = {r["channel"]: r for r in c["5 GHz"]["channels"]}
        self.assertEqual(b24[1]["count"], 2)
        self.assertEqual(b24[1]["score"], 2.36)
        self.assertEqual(b24[11]["score"], 0)
        self.assertEqual(c["2.4 GHz"]["recommended"], 11)
        self.assertEqual(b5[36]["count"], 1)
        self.assertEqual(b5[40]["score"], 0.6)
        self.assertEqual(c["5 GHz"]["recommended"], 44)
        self.assertTrue(b5[52]["dfs"])
        self.assertEqual(c["5 GHz"]["ap_count"], 2)
        self.assertEqual(len(c["2.4 GHz"]["channels"]), 13)
        empty = calculate_congestion([])
        self.assertEqual(empty["2.4 GHz"]["recommended"], 1)
        self.assertTrue(all(r["score"] == 0 for r in empty["5 GHz"]["channels"]))

    def test_live_signal_parsers(self):
        link = parse_iw_link(
            "Connected to 50:c7:bf:12:34:56 (on wlan0)\n"
            "\tSSID: Home:5G\n\tfreq: 5180\n\tsignal: -53 dBm\n"
            "\ttx bitrate: 300.0 MBit/s\n"
        )
        self.assertTrue(link["connected"])
        self.assertEqual(link["dbm"], -53)
        self.assertEqual(link["channel"], 36)
        self.assertEqual(link["ssid"], "Home:5G")
        self.assertFalse(parse_iw_link("Not connected.\n")["connected"])
        proc = parse_proc_wireless(
            "Inter-| sta-| Quality | Discarded packets\n"
            " face | tus | link level noise | nwid\n"
            " wlan0: 0000   58.  -62.  -256  0 0 0 0 0 0\n"
            " wlan1: 0000   40   204   0     0 0 0 0 0 0\n"
            " wlan2: 0000    0     0    0     0 0 0 0 0 0\n"
        )
        self.assertEqual(proc["wlan0"]["dbm"], -62)
        self.assertEqual(proc["wlan1"]["dbm"], -52)
        self.assertNotIn("wlan2", proc)

    def test_permission_denied_uses_cached_results(self):
        w = WifiAnalyzer()
        calls = []
        def cmd(args, timeout=4):
            calls.append(args)
            if "rescan" in args:
                return 1, "", "Error: Failed to request Wi-Fi scan: Not authorized."
            return 0, NMCLI, ""
        with patch("netsword.wifi.list_wifi_interfaces", return_value=["wlan0"]), \
             patch("netsword.wifi.shutil.which", return_value="/usr/bin/nmcli"), \
             patch.object(w, "_cmd", side_effect=cmd):
            w._scan_worker()
        st = w.snapshot()
        self.assertIn("无重新扫描权限", st["status"])
        self.assertEqual(len(st["aps"]), 4)
        self.assertIn("--rescan", calls[1])
        self.assertEqual(calls[1][calls[1].index("--rescan") + 1], "no")
        self.assertFalse(any("disconnect" in c or "connect" in c for c in calls))
        w.close()

    def test_no_wifi_and_missing_nmcli(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "eth0").mkdir()
            self.assertEqual(list_wifi_interfaces(td), [])
            (Path(td) / "wlan0" / "wireless").mkdir(parents=True)
            self.assertEqual(list_wifi_interfaces(td), ["wlan0"])
        w = WifiAnalyzer()
        with patch("netsword.wifi.list_wifi_interfaces", return_value=[]), \
             patch("netsword.wifi.shutil.which", return_value=None):
            w._scan_worker()
        self.assertEqual(w.snapshot()["status"], "未检测到 Wi-Fi 网卡")
        self.assertFalse(w.snapshot()["scanning"])
        with patch("netsword.wifi.list_wifi_interfaces", return_value=["wlan0"]), \
             patch("netsword.wifi.shutil.which", return_value=None):
            w._scan_worker()
        self.assertIn("nmcli", w.snapshot()["status"])
        w.close()

    def test_live_signals(self):
        w = WifiAnalyzer()
        link = "Connected to 50:c7:bf:12:34:56 (on wlan0)\n\tSSID: Home\n\tfreq: 2412\n\tsignal: -58 dBm\n"
        with patch("netsword.wifi.list_wifi_interfaces", return_value=["wlan0"]), \
             patch("netsword.wifi.shutil.which", return_value="/usr/sbin/iw"), \
             patch.object(w, "_cmd", return_value=(0, link, "")):
            live = w._read_live()
        self.assertEqual(live["dbm"], -58)
        self.assertFalse(live["estimated"])
        original = Path.read_text
        def fake_read(p, *a, **kw):
            if str(p) == "/proc/net/wireless":
                return "header\nheader\n wlan0: 0000 50. -70. -256 0 0 0 0 0 0\n"
            if str(p) == "/sys/class/net/wlan0/operstate":
                return "up\n"
            return original(p, *a, **kw)
        with patch("netsword.wifi.list_wifi_interfaces", return_value=["wlan0"]), \
             patch("netsword.wifi.shutil.which", return_value=None), \
             patch.object(Path, "read_text", fake_read):
            live = w._read_live()
        self.assertEqual(live["dbm"], -70)
        self.assertEqual(live["source"], "/proc/net/wireless")
        w.close()

    def test_web_wifi(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = TcpUdpManager()
            web = EphemeralWebServer(lambda: {}, lambda i: None, Store(Path(td)), mgr, port=0)
            w = WifiAnalyzer()
            web.wifi = w
            self.assertTrue(web.start())
            port = web._server.server_port
            try:
                with patch.object(w, "activate"), patch.object(w, "start_scan", return_value=True) as scan:
                    w._aps = parse_nmcli_wifi(NMCLI)
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/wifi", timeout=3) as r:
                        data = json.load(r)
                    self.assertEqual(len(data["aps"]), 4)
                    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/wifi/scan", data=b"{}", method="POST")
                    with urllib.request.urlopen(req, timeout=3) as r:
                        self.assertTrue(json.load(r)["ok"])
                    scan.assert_called_once()
            finally:
                web.stop()
                w.close()
                mgr.close_all()

    def test_device_ui_navigation(self):
        from netsword.ui import NetSwordUI
        with tempfile.TemporaryDirectory() as td, patch.dict("os.environ", {"XDG_DATA_HOME": td}):
            ui = NetSwordUI(preview=True)
        ui.load_wifi_sample()
        ui.tab = 2
        self.assertTrue(ui.handle_key("7"))
        self.assertEqual(ui.active_tool, 6)
        ui.handle_key("S")
        self.assertEqual(ui.wifi_sort, "channel")
        ui.handle_key("ENTER")
        self.assertTrue(ui.wifi_detail)
        self.assertEqual(ui.render().size, (320, 170))
        ui.handle_key("ESC")
        self.assertFalse(ui.wifi_detail)
        ui.handle_key("2")
        ui.handle_key("M")
        self.assertEqual(ui.wifi_band, "5 GHz")
        ui.handle_key("3")
        self.assertEqual(ui.render().size, (320, 170))
        ui.wifi = WifiAnalyzer()
        for view in range(3):
            ui.wifi_view = view
            self.assertEqual(ui.render().size, (320, 170))
        ui.handle_key("ESC")
        self.assertIsNone(ui.active_tool)
        ui.wifi.close()


if __name__ == "__main__":
    unittest.main()
