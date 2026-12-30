"""Tests for the full offline vendor database and device identification."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from netsword import oui
from netsword.discovery import classify_device
from netsword.oui import VendorDB, is_randomized_mac, lookup_vendor
from netsword.storage import Store
from netsword.ui import NetSwordUI

ROOT = Path(__file__).resolve().parent.parent


class TestVendorDatabase(unittest.TestCase):
    def test_full_registry_counts_and_size(self) -> None:
        db = VendorDB(ROOT / "assets" / "oui.bin")
        self.assertGreater(db.counts["MA-L"], 40000)
        self.assertGreater(db.counts["MA-M"], 6000)
        self.assertGreater(db.counts["MA-S"], 7000)
        self.assertLess((ROOT / "assets" / "oui.bin").stat().st_size, 2_000_000)
        with self.assertRaises((TypeError, AttributeError)):
            db.mm[0:1] = b"X"
        db.mm.close()

    def test_extended_prefixes(self) -> None:
        self.assertEqual(lookup_vendor("C8:5C:E2:70:00:01"), "SYNERGY SYSTEMS AND SOLUTIONS")
        self.assertEqual(lookup_vendor("8C-1F-64-AF-A0-01"), "DATA ELECTRONIC DEVICES")
        # Adjacent addresses in the same parent block must not inherit a child assignment.
        self.assertNotEqual(lookup_vendor("c8:5c:e2:80:00:01"), "SYNERGY SYSTEMS AND SOLUTIONS")
        self.assertNotEqual(lookup_vendor("8c:1f:64:af:b0:01"), "DATA ELECTRONIC DEVICES")

    def test_lookup_is_lazy_and_randomized_macs_do_not_load_db(self) -> None:
        code = (
            "from netsword import oui\n"
            "assert not oui._LOADED\n"
            "assert oui.lookup_vendor('da:a1:19:11:22:33') == '随机MAC（隐私地址）'\n"
            "assert not oui._LOADED\n"
            "assert oui.lookup_vendor('3c:22:fb:08:4d:e2') == 'Apple'\n"
            "assert oui._LOADED\n"
        )
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)

    def test_randomized_mac_bits(self) -> None:
        for second in "26AEae":
            for first in "0DF":
                mac = f"{first}{second}:12:34:56:78:9a"
                with self.subTest(mac=mac):
                    self.assertTrue(is_randomized_mac(mac))
                    self.assertEqual(lookup_vendor(mac), "随机MAC（隐私地址）")
        self.assertEqual(lookup_vendor("02:70:b3:00:00:01"), "随机MAC（隐私地址）")
        self.assertFalse(is_randomized_mac("3c:22:fb:08:4d:e2"))
        self.assertFalse(is_randomized_mac("03:00:00:00:00:01"))  # multicast
        self.assertFalse(is_randomized_mac("ff:ff:ff:ff:ff:ff"))
        self.assertFalse(is_randomized_mac(""))
        self.assertEqual(lookup_vendor(""), "未知厂商")
        self.assertEqual(lookup_vendor("not a mac"), "未知厂商")

    def test_missing_database(self) -> None:
        with mock.patch.object(oui, "_DB", None), mock.patch.object(oui, "_LOADED", True):
            self.assertEqual(lookup_vendor("3c:22:fb:08:4d:e2"), "未知厂商")

    def test_generator_longest_prefix_and_duplicate_names(self) -> None:
        spec = importlib.util.spec_from_file_location("build_oui", ROOT / "scripts" / "build-oui.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rows = {
                "oui.csv": "MA-L,001122,Parent Company Ltd.,\nMA-L,001122,Other Parent Inc.,\n",
                "mam.csv": "MA-M,0011223,Medium Ltd.,\n",
                "oui36.csv": "MA-S,001122334,Small Inc.,\n",
            }
            for name, body in rows.items():
                (d / name).write_text("Registry,Assignment,Organization Name,Organization Address\n" + body)
            out = d / "test.bin"
            with mock.patch("builtins.print"):
                mod.build(d, out)
            db = VendorDB(out)
            try:
                self.assertEqual(db.lookup("001122334000"), "Small")
                self.assertEqual(db.lookup("001122335000"), "Medium")
                self.assertEqual(db.lookup("001122400000"), "Parent / Other Parent")
                self.assertEqual(db.lookup("AABBCC000000"), "")
            finally:
                db.mm.close()


class TestClassification(unittest.TestCase):
    GW = "192.168.2.1"

    def classify(self, ip="192.168.2.12", vendor="未知厂商", ports=(), services=(), hostname="", mac="00:11:22:33:44:55", server=""):
        return classify_device(ip, mac, vendor, hostname, list(ports), list(services), server, self.GW)

    def test_default_gateway(self) -> None:
        cat, reason = self.classify(ip=self.GW)
        self.assertEqual(cat, "路由器/网关")
        self.assertIn("默认网关", reason)

    def test_real_lan_web_hosts_are_not_routers(self) -> None:
        cases = [
            ("192.168.2.12", "未知厂商", [80], [], "", "未知"),
            ("192.168.2.15", "TP-Link", [80, 443], [], "", "未知"),
            ("192.168.2.12", "Espressif", [80], ["upnp:rootdevice"], "", "IoT"),
            ("192.168.2.15", "Synology", [80, 443], ["upnp:rootdevice"], "", "NAS/服务器"),
            ("192.168.2.15", "未知厂商", [22, 80], [], "", "NAS/服务器"),
            ("192.168.2.12", "未知厂商", [53, 80], [], "", "NAS/服务器"),
            ("192.168.2.15", "未知厂商", [80], [], "Linux/3.0 UPnP/1.0 router", "未知"),
            ("192.168.2.12", "未知厂商", [8080], ["OpenWrt"], "", "未知"),
        ]
        for ip, vendor, ports, services, server, expected in cases:
            with self.subTest(ip=ip, vendor=vendor, ports=ports, services=services):
                cat, reason = self.classify(ip=ip, vendor=vendor, ports=ports, services=services, server=server)
                self.assertEqual(cat, expected)
                self.assertTrue(reason)

    def test_ssdp_gateway_evidence(self) -> None:
        for service, token in [
            ("urn:schemas-upnp-org:device:InternetGatewayDevice:1", "InternetGatewayDevice"),
            ("urn:schemas-upnp-org:device:InternetGatewayDevice:2", "InternetGatewayDevice"),
            ("urn:schemas-upnp-org:service:WANIPConnection:1", "WANIPConnection"),
        ]:
            with self.subTest(service=service):
                cat, reason = self.classify(services=[service])
                self.assertEqual(cat, "路由器/网关")
                self.assertIn(token, reason)

    def test_secondary_router_requires_all_signals(self) -> None:
        cat, reason = self.classify(vendor="TP-Link", ports=[53, 80])
        self.assertEqual(cat, "路由器/网关")
        for part in ("TP-Link", "53", "80"):
            self.assertIn(part, reason)
        for vendor, ports in [
            ("TP-Link", [53]),
            ("TP-Link", [443]),
            ("Huawei", [80]),
            ("Apple", [53, 80]),
            ("未知厂商", [53, 443]),
        ]:
            with self.subTest(vendor=vendor, ports=ports):
                self.assertNotEqual(self.classify(vendor=vendor, ports=ports)[0], "路由器/网关")

    def test_private_mac_mobile_hint_and_stronger_evidence(self) -> None:
        mac = "da:a1:19:11:22:33"
        vendor = lookup_vendor(mac)
        for ports in ([], [80], [8080, 8443]):
            cat, reason = self.classify(mac=mac, vendor=vendor, ports=ports)
            self.assertEqual(cat, "手机/平板")
            self.assertIn("隐私MAC", reason)
        self.assertEqual(self.classify(mac=mac, vendor=vendor, hostname="MacBook-Pro")[0], "电脑")
        self.assertEqual(self.classify(mac=mac, vendor=vendor, ports=[9100])[0], "打印机")
        self.assertEqual(self.classify(ip=self.GW, mac=mac, vendor=vendor)[0], "路由器/网关")

    def test_vendor_substrings_do_not_create_false_categories(self) -> None:
        cat, _ = self.classify(vendor="Praxis Instruments")
        self.assertEqual(cat, "未知")
        cat, _ = self.classify(vendor="Shenzhen Something", ports=[])
        self.assertEqual(cat, "未知")

    def test_saved_scan_is_refreshed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            devices = [
                {"ip": self.GW, "mac": "50:c7:bf:12:34:56", "vendor": "TP-Link", "category": "路由器/网关",
                 "reason": "本网段默认网关", "open_ports": [80], "services": [], "is_gateway": True},
                {"ip": "192.168.2.12", "mac": "24:6f:28:aa:bb:cc", "vendor": "未知厂商", "category": "路由器/网关",
                 "reason": "UPnP/网关服务特征", "open_ports": [80], "services": [], "note": "保留备注"},
                {"ip": "192.168.2.15", "mac": "da:a1:19:11:22:33", "vendor": "随机MAC(隐私)", "category": "路由器/网关",
                 "reason": "UPnP/网关服务特征", "open_ports": [80], "services": []},
            ]
            (d / "scans.json").write_text(json.dumps([{"timestamp": "2026-12-30 17:00:00", "devices": devices}]))
            st = Store(d)
            result = st.scans[0]["devices"]
            self.assertEqual([x["category"] for x in result], ["路由器/网关", "IoT", "手机/平板"])
            self.assertEqual(result[1]["vendor"], "Espressif")
            self.assertEqual(result[1]["note"], "保留备注")
            self.assertEqual(result[2]["vendor"], "随机MAC（隐私地址）")
            st.save()
            self.assertEqual(Store(d).scans[0]["devices"], result)

    def test_device_detail_displays_reasoning(self) -> None:
        ui = NetSwordUI(preview=True)
        ui.load_sample_data()
        ui.nav_stack = ["menu", "lan", "lan_detail"]
        ui.dev_idx = 0
        from PIL import ImageDraw

        original = ImageDraw.ImageDraw.text
        for vendor in ("TP-Link", "A Very Long Vendor Organization Name"):
            reason = "仅发现Web服务(8000/8080)，无法确定设备类型，请结合主机名和其他端口判断"
            ui.devices[0].update(vendor=vendor, reason=reason)
            drawn: list[str] = []

            def capture(draw, xy, text, *args, **kwargs):
                drawn.append(str(text))
                return original(draw, xy, text, *args, **kwargs)

            with mock.patch.object(ImageDraw.ImageDraw, "text", capture):
                img = ui.render()
            self.assertEqual(img.size, (320, 170))
            joined = "".join(drawn)
            self.assertIn("依据:", joined)
            self.assertIn("请结合主机名和其他端口判断", joined)
            self.assertIn(vendor, joined)


if __name__ == "__main__":
    unittest.main()
