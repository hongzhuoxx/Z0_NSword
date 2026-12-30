"""Tests for v0.1.3 hostname priority and local-device identification."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from netsword import discovery
from netsword.discovery import classify_device
from netsword.oui import lookup_vendor
from netsword.storage import Store
from netsword.ui import NetSwordUI

PRIVATE = "da:a1:19:11:22:33"


class TestV013Classification(unittest.TestCase):
    def classify(self, hostname="", vendor="未知厂商", mac=PRIVATE, ports=(), services=(), ip="192.168.2.100", **kw):
        return classify_device(ip, mac, vendor, hostname, list(ports), list(services), gateway_ip="192.168.2.1", **kw)

    def test_reported_computer_hosts(self):
        cat, reason = self.classify("ZxMacBookAir", lookup_vendor(PRIVATE), ports=[22, 445])
        self.assertEqual(cat, "电脑")
        self.assertIn("ZxMacBookAir", reason)
        self.assertEqual(self.classify("ZxMacBookAir", lookup_vendor(PRIVATE))[0], "电脑")
        for services in ([], ["_googlecast._tcp.local"], ["_hap._tcp.local"], ["urn:schemas-upnp-org:device:MediaRenderer:1"]):
            with self.subTest(services=services):
                cat, reason = self.classify(
                    "DESKTOP-JJLPUV7", "Intel", mac="00:1b:21:00:00:01",
                    ports=[445, 1883] if services else [445], services=services, ip="192.168.2.160",
                )
                self.assertEqual(cat, "电脑")
                self.assertIn("DESKTOP-JJLPUV7", reason)

    def test_computer_hostnames(self):
        for name in [
            "ZxMacBookAir.local", "iMac", "Mac-mini", "Mac mini", "MacStudio", "Mac_Studio",
            "DESKTOP-ABC123", "LAPTOP-ABC123", "OFFICE-PC", "WIN-7H3K2ABC",
            "XiaomiBook-Pro", "Huawei-MateBook", "张三MacBook",
        ]:
            with self.subTest(name=name):
                self.assertEqual(self.classify(name)[0], "电脑")

    def test_mobile_hostnames(self):
        for name in [
            "iPhone", "iPad-Pro", "android-1234", "HUAWEI-Mate60", "Galaxy-S24",
            "Redmi-Note", "Xiaomi-14", "OPPO-Find", "vivo-X100", "OnePlus",
        ]:
            with self.subTest(name=name):
                cat, reason = self.classify(name, "Intel", mac="00:1b:21:00:00:01", ports=[80], services=["_googlecast._tcp.local"])
                self.assertEqual(cat, "手机/平板")
                self.assertIn(name, reason)

    def test_netbios_name(self):
        self.assertEqual(self.classify("ZXOFFICE", netbios=True)[0], "电脑")
        self.assertEqual(self.classify("ZXOFFICE")[0], "手机/平板")
        self.assertEqual(self.classify("HOME-NAS", netbios=True)[0], "NAS/服务器")
        self.assertEqual(self.classify("PRINTSRV", vendor="Brother", netbios=True)[0], "打印机")

    def test_huawei_mesh_routers_preserved(self):
        for ip in ("192.168.2.12", "192.168.2.15"):
            cat, reason = self.classify("HUAWEI-Mesh", "Huawei", mac="00:11:22:33:44:55", ports=[53, 80], ip=ip)
            self.assertEqual((cat, reason), ("路由器/网关", "华为 + DNS + 管理页面"))
        cat, _ = self.classify("", "Huawei", ports=[80], services=["urn:schemas-upnp-org:device:InternetGatewayDevice:1"])
        self.assertEqual(cat, "路由器/网关")

    def run_scan(self, local_mac):
        remote = "192.168.2.10"
        iface = {
            "iface": "wlan0", "ip": "192.168.2.172", "subnet": "192.168.2.0/24",
            "gateway": "192.168.2.1", "mac": local_mac,
        }
        with mock.patch.multiple(
            discovery,
            probe_mdns=mock.Mock(return_value={}),
            probe_ssdp=mock.Mock(return_value={}),
            _ping_one=mock.Mock(return_value=None),
            read_neighbor_table=mock.Mock(return_value={remote: PRIVATE}),
            probe_netbios_name=mock.Mock(return_value="ZXOFFICE"),
            probe_key_ports=mock.Mock(return_value=[22, 80]),
        ), mock.patch.object(discovery.socket, "gethostbyaddr", side_effect=OSError), \
             mock.patch.object(discovery, "MIN_DISCOVERY_S", 0), \
             mock.patch.object(discovery.socket, "gethostname", return_value="zx-zero"):
            return discovery.scan_lan(iface)

    def test_scan_marks_and_sorts_local_device_first(self):
        for mac, vendor in [
            (PRIVATE, "本机"),
            ("", "本机"),
            ("3c:22:fb:08:4d:e2", "Apple"),
        ]:
            with self.subTest(mac=mac):
                devices = self.run_scan(mac)
                self.assertEqual(devices[0]["ip"], "192.168.2.172")
                self.assertEqual(devices[0]["category"], "本机")
                self.assertEqual(devices[0]["vendor"], vendor)
                self.assertTrue(devices[0]["is_local"])
                self.assertIn("本机", devices[0]["reason"])
                self.assertEqual([d["ip"] for d in devices[1:]], ["192.168.2.1", "192.168.2.10"])
                self.assertEqual(devices[2]["category"], "电脑")
                self.assertEqual(devices[2]["hostname_source"], "netbios")

    def test_v012_saved_scan_refresh_and_ui(self):
        devices = [
            {"ip": "192.168.2.1", "mac": "50:c7:bf:12:34:56", "vendor": "TP-Link", "category": "路由器/网关",
             "reason": "默认网关", "open_ports": [], "is_gateway": True},
            {"ip": "192.168.2.169", "mac": PRIVATE, "vendor": "随机MAC（隐私地址）", "hostname": "ZxMacBookAir",
             "category": "手机/平板", "reason": "随机隐私MAC", "open_ports": []},
            {"ip": "192.168.2.172", "mac": PRIVATE, "vendor": "未知厂商", "hostname": "zx-zero",
             "category": "NAS/服务器", "reason": "本机 (wlan0)", "open_ports": [22], "is_local": True, "note": "Zero"},
        ]
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "scans.json").write_text(json.dumps([{"iface": "wlan0", "identification_version": 2, "devices": devices}]))
            result = Store(d).scans[0]["devices"]
        self.assertEqual([x["category"] for x in result], ["本机", "路由器/网关", "电脑"])
        self.assertEqual(result[0]["vendor"], "本机")
        self.assertEqual(result[0]["note"], "Zero")
        ui = NetSwordUI(preview=True)
        ui.devices = result
        ui.tab = 1
        self.assertIn("本机", ui.filter_options)
        self.assertEqual(ui.filtered_devices()[0]["ip"], "192.168.2.172")
        ui.render()
        ui.detail_open = True
        ui.dev_idx = 0
        self.assertEqual(ui.render().size, (320, 170))


if __name__ == "__main__":
    unittest.main()
