"""Tests for Z0_NetSword v0.2.1 网络配置 (nmcli is always mocked; never touches the real network)."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

os.environ.setdefault("XDG_DATA_HOME", tempfile.mkdtemp(prefix="netsword-test-"))

from netsword.netconfig import (
    ConfigError,
    NetConfigManager,
    is_valid_ipv4,
    mask_to_prefix,
    parse_connections,
    parse_device_status,
    parse_dns_list,
    parse_mask,
    prefix_to_mask,
    split_terse,
    validate_config,
)
from netsword.storage import Store
from netsword.tools import TcpUdpManager
from netsword.ui import MENU_CATEGORIES, NetSwordUI
from netsword.web import EphemeralWebServer

WLAN_UUID = "11111111-1111-1111-1111-111111111111"
ETH_UUID = "22222222-2222-2222-2222-222222222222"
CMCC_UUID = "33333333-3333-3333-3333-333333333333"


class FakeNM:
    def __init__(self, eth_profile: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.eth_profile = eth_profile
        self.fail: dict[str, tuple[int, str]] = {}

    def __call__(self, args: list[str]) -> tuple[int, str, str]:
        self.calls.append(list(args))
        key = " ".join(args)
        for k, (rc, err) in self.fail.items():
            if k in key:
                return rc, "", err
        if args[:2] == ["-t", "-f"] and args[-2:] == ["device", "status"]:
            return 0, "wlan0:wifi:connected:ZxWIFI-X\neth0:ethernet:connected:有线连接 1\nlo:loopback:unmanaged:\np2p-dev-wlan0:wifi-p2p:disconnected:\n", ""
        if args[-2:] == ["con", "show"] and "NAME,UUID,TYPE,DEVICE" in key:
            eth = f"有线连接 1:{ETH_UUID}:802-3-ethernet:eth0\n" if self.eth_profile else ""
            return 0, f"ZxWIFI-X:{WLAN_UUID}:802-11-wireless:wlan0\nCMCC\\:VCMv:{CMCC_UUID}:802-11-wireless:\n{eth}lo:44444444-4444-4444-4444-444444444444:loopback:lo\n", ""
        if "device" in args and "show" in args:
            dev = args[-1]
            if dev == "wlan0":
                return 0, f"GENERAL.CONNECTION:ZxWIFI-X\nGENERAL.CON-UUID:{WLAN_UUID}\nIP4.ADDRESS[1]:192.168.2.35/24\nIP4.GATEWAY:192.168.2.1\nIP4.DNS[1]:192.168.2.1\n", ""
            if dev == "eth0":
                return 0, f"GENERAL.CONNECTION:有线连接 1\nGENERAL.CON-UUID:{ETH_UUID}\nIP4.ADDRESS[1]:192.168.0.200/24\nIP4.GATEWAY:--\n", ""
        if "con" in args and "show" in args and "uuid" in args:
            uuid = args[-1]
            if uuid == ETH_UUID:
                return 0, "connection.id:有线连接 1\nconnection.interface-name:eth0\nconnection.type:802-3-ethernet\nipv4.method:manual\nipv4.addresses:192.168.0.200/24\nipv4.gateway:--\nipv4.dns:\nipv4.ignore-auto-dns:no\n", ""
            if uuid == CMCC_UUID:
                return 0, "connection.id:CMCC\\:VCMv\nconnection.interface-name:--\nconnection.type:802-11-wireless\nipv4.method:auto\nipv4.addresses:\nipv4.gateway:\nipv4.dns:223.5.5.5,114.114.114.114\nipv4.ignore-auto-dns:yes\n", ""
            return 0, "connection.id:ZxWIFI-X\nconnection.interface-name:--\nconnection.type:802-11-wireless\nipv4.method:auto\nipv4.addresses:\nipv4.gateway:\nipv4.dns:\nipv4.ignore-auto-dns:no\n", ""
        if args[:2] == ["con", "add"]:
            self.eth_profile = True
            return 0, f"Connection 'netsword-eth0' ({ETH_UUID}) successfully added.\n", ""
        if args[:3] == ["-t", "-f", "RUNNING"]:
            return 0, "running\n", ""
        return 0, "", ""


class TestValidation(unittest.TestCase):
    def test_prefix_mask_roundtrip(self) -> None:
        for p in range(0, 33):
            self.assertEqual(mask_to_prefix(prefix_to_mask(p)), p)
        self.assertEqual(prefix_to_mask(24), "255.255.255.0")
        self.assertEqual(prefix_to_mask(16), "255.255.0.0")
        self.assertEqual(prefix_to_mask(30), "255.255.255.252")
        self.assertEqual(prefix_to_mask(0), "0.0.0.0")
        self.assertEqual(mask_to_prefix("255.255.254.0"), 23)

    def test_parse_mask_accepts_both(self) -> None:
        self.assertEqual(parse_mask("24"), 24)
        self.assertEqual(parse_mask("/24"), 24)
        self.assertEqual(parse_mask(" 255.255.255.0 "), 24)
        self.assertEqual(parse_mask("255.255.0.0"), 16)

    def test_invalid_masks_rejected(self) -> None:
        for bad in ["255.0.255.0", "255.255.255.1", "255.255.255", "33", "-1", "abc", "", "256.255.255.0", "0.255.255.255"]:
            with self.assertRaises(ConfigError, msg=bad):
                parse_mask(bad)

    def test_ipv4_gateway_dns(self) -> None:
        self.assertTrue(is_valid_ipv4("192.168.1.50"))
        for bad in ["192.168.1", "192.168.1.256", "abc", "1.2.3.4.5", "::1", "192.168.01.x"]:
            self.assertFalse(is_valid_ipv4(bad), bad)
        # optional gateway
        n = validate_config({"mode": "manual", "ip": "192.168.0.200", "mask": "24", "gateway": ""})
        self.assertEqual(n["gateway"], "")
        self.assertEqual(n["prefix"], 24)
        n = validate_config({"mode": "静态", "ip": "192.168.0.200", "mask": "255.255.255.0", "gateway": "192.168.0.1"})
        self.assertEqual(n["gateway"], "192.168.0.1")
        with self.assertRaises(ConfigError):
            validate_config({"mode": "manual", "ip": "192.168.0.200", "mask": "24", "gateway": "999.1.1.1"})
        with self.assertRaises(ConfigError):
            validate_config({"mode": "manual", "ip": "300.1.1.1", "mask": "24"})
        with self.assertRaises(ConfigError):
            validate_config({"mode": "manual", "ip": "", "mask": "24"})
        # multi DNS
        self.assertEqual(parse_dns_list("223.5.5.5, 114.114.114.114"), ["223.5.5.5", "114.114.114.114"])
        self.assertEqual(parse_dns_list("8.8.8.8 1.1.1.1，8.8.8.8"), ["8.8.8.8", "1.1.1.1"])
        with self.assertRaises(ConfigError):
            parse_dns_list("223.5.5.5, nope")
        n = validate_config({"mode": "dhcp", "dns": "223.5.5.5 114.114.114.114"})
        self.assertEqual(n["mode"], "auto")
        self.assertEqual(len(n["dns"]), 2)


class TestParsingAndCommands(unittest.TestCase):
    def test_terse_split(self) -> None:
        self.assertEqual(split_terse(r"CMCC\:VCMv:uuid:802-11-wireless:"), ["CMCC:VCMv", "uuid", "802-11-wireless", ""])

    def test_parse_lists(self) -> None:
        devs = parse_device_status("wlan0:wifi:connected:ZxWIFI-X\neth0:ethernet:unavailable:\nlo:loopback:unmanaged:\n")
        self.assertEqual([d["device"] for d in devs], ["wlan0", "eth0"])
        cons = parse_connections(f"A:{WLAN_UUID}:802-11-wireless:wlan0\nlo:x:loopback:lo\n")
        self.assertEqual(len(cons), 1)
        self.assertEqual(cons[0]["device"], "wlan0")

    def test_list_targets(self) -> None:
        nm = FakeNM()
        mgr = NetConfigManager(runner=nm, data_dir=Path(tempfile.mkdtemp()))
        res = mgr.list_targets()
        self.assertTrue(res["ok"], res)
        ids = [t["id"] for t in res["targets"]]
        self.assertEqual(ids[:2], ["dev:wlan0", "dev:eth0"])
        self.assertIn(f"con:{CMCC_UUID}", ids)
        self.assertFalse(any("lo" == t["name"] for t in res["targets"]))
        wlan = res["targets"][0]
        self.assertEqual(wlan["ip"], "192.168.2.35")
        self.assertEqual(wlan["mask"], "255.255.255.0")
        self.assertEqual(wlan["gateway"], "192.168.2.1")
        self.assertEqual(wlan["dns"], ["192.168.2.1"])
        self.assertEqual(wlan["mode"], "auto")
        self.assertEqual(wlan["state_zh"], "已连")
        eth = res["targets"][1]
        self.assertEqual(eth["mode_zh"], "静态")
        self.assertEqual(eth["gateway"], "")
        cmcc = [t for t in res["targets"] if t["id"] == f"con:{CMCC_UUID}"][0]
        self.assertEqual(cmcc["name"], "CMCC:VCMv")
        self.assertEqual(cmcc["state_zh"], "未连")
        self.assertTrue(cmcc["ignore_auto_dns"])
        self.assertEqual(cmcc["cfg_dns"], ["223.5.5.5", "114.114.114.114"])

    def test_modify_command_generation(self) -> None:
        st = validate_config({"mode": "manual", "ip": "192.168.0.200", "mask": "255.255.255.0", "gateway": "", "dns": "223.5.5.5, 114.114.114.114"})
        self.assertEqual(NetConfigManager.build_modify_args("U", st), [
            "con", "modify", "uuid", "U", "ipv4.method", "manual", "ipv4.addresses", "192.168.0.200/24",
            "ipv4.gateway", "", "ipv4.dns", "223.5.5.5,114.114.114.114", "ipv4.ignore-auto-dns", "yes"])
        dh = validate_config({"mode": "auto"})
        self.assertEqual(NetConfigManager.build_modify_args("U", dh), [
            "con", "modify", "uuid", "U", "ipv4.method", "auto", "ipv4.addresses", "", "ipv4.gateway", "",
            "ipv4.dns", "", "ipv4.ignore-auto-dns", "no"])
        dh2 = validate_config({"mode": "auto", "dns": "8.8.8.8"})
        self.assertEqual(NetConfigManager.build_modify_args("U", dh2)[-3:], ["8.8.8.8", "ipv4.ignore-auto-dns", "yes"])
        self.assertEqual(NetConfigManager.build_add_ethernet_args("eth0", "netsword-eth0"),
                         ["con", "add", "type", "ethernet", "ifname", "eth0", "con-name", "netsword-eth0"])

    def test_apply_active_device_reapplies(self) -> None:
        nm = FakeNM()
        mgr = NetConfigManager(runner=nm, data_dir=Path(tempfile.mkdtemp()))
        res = mgr.apply("dev:eth0", {"mode": "manual", "ip": "192.168.0.201", "mask": "24", "gateway": ""})
        self.assertTrue(res["ok"], res)
        self.assertIn(["con", "modify", "uuid", ETH_UUID, "ipv4.method", "manual", "ipv4.addresses", "192.168.0.201/24",
                       "ipv4.gateway", "", "ipv4.dns", ""], nm.calls)
        self.assertIn(["device", "reapply", "eth0"], nm.calls)

    def test_apply_inactive_profile_activates(self) -> None:
        nm = FakeNM()
        mgr = NetConfigManager(runner=nm, data_dir=Path(tempfile.mkdtemp()))
        res = mgr.apply(f"con:{CMCC_UUID}", {"mode": "auto", "dns": "8.8.8.8"})
        self.assertTrue(res["ok"], res)
        self.assertIn(["con", "up", "uuid", CMCC_UUID], nm.calls)
        res = mgr.apply(f"con:{CMCC_UUID}", {"mode": "auto"}, activate=False)
        self.assertTrue(res["ok"])

    def test_create_profile_for_wired_without_profile(self) -> None:
        nm = FakeNM(eth_profile=False)
        # device status says connected with a connection name, but no uuid -> simulate no profile
        orig = nm.__call__

        def runner(args: list[str]) -> tuple[int, str, str]:
            if "device" in args and "show" in args and args[-1] == "eth0":
                nm.calls.append(list(args))
                return 0, "GENERAL.CONNECTION:--\nGENERAL.CON-UUID:--\n", ""
            if args[-2:] == ["device", "status"]:
                nm.calls.append(list(args))
                return 0, "eth0:ethernet:disconnected:\n", ""
            return orig(args)

        mgr = NetConfigManager(runner=runner, data_dir=Path(tempfile.mkdtemp()))
        t = mgr.find_target("dev:eth0")
        self.assertFalse(t["has_profile"])
        res = mgr.apply("dev:eth0", {"mode": "manual", "ip": "192.168.1.200", "mask": "255.255.255.0"})
        self.assertTrue(res["ok"], res)
        self.assertIn(["con", "add", "type", "ethernet", "ifname", "eth0", "con-name", "netsword-eth0"], nm.calls)
        self.assertTrue(any(c[:4] == ["con", "modify", "uuid", ETH_UUID] for c in nm.calls))

    def test_restore_dhcp_and_errors(self) -> None:
        nm = FakeNM()
        mgr = NetConfigManager(runner=nm, data_dir=Path(tempfile.mkdtemp()))
        res = mgr.restore_dhcp("dev:eth0")
        self.assertTrue(res["ok"], res)
        self.assertTrue(any(c[:2] == ["con", "modify"] and "auto" in c for c in nm.calls))
        nm.fail["con modify"] = (1, "Error: Failed to modify connection: insufficient privileges")
        res = mgr.apply("dev:eth0", {"mode": "auto"})
        self.assertFalse(res["ok"])
        self.assertIn("权限", res["error"])
        res = mgr.apply("dev:nope", {"mode": "auto"})
        self.assertFalse(res["ok"])
        bad = mgr.apply("dev:eth0", {"mode": "manual", "ip": "1.2.3", "mask": "24"})
        self.assertFalse(bad["ok"])
        missing = NetConfigManager(runner=lambda a: (127, "", "nmcli: command not found"), data_dir=Path(tempfile.mkdtemp()))
        r = missing.list_targets()
        self.assertFalse(r["ok"])
        self.assertIn("nmcli", r["error"])

    def test_presets(self) -> None:
        d = Path(tempfile.mkdtemp())
        mgr = NetConfigManager(runner=FakeNM(), data_dir=d)
        ps = mgr.list_presets()
        self.assertEqual([p["name"] for p in ps][:3], ["自动 DHCP", "PLC 常用 192.168.0.200/24", "工控常用 192.168.1.200/24"])
        r = mgr.save_preset("我的PLC", {"mode": "manual", "ip": "192.168.0.50", "mask": "255.255.255.0", "gateway": "", "dns": ""})
        self.assertTrue(r["ok"], r)
        self.assertTrue((d / "ip_presets.json").exists())
        mgr2 = NetConfigManager(runner=FakeNM(), data_dir=d)
        names = [p["name"] for p in mgr2.list_presets()]
        self.assertIn("我的PLC", names)
        self.assertFalse(mgr.save_preset("自动 DHCP", {"mode": "auto"})["ok"])
        self.assertFalse(mgr.save_preset("坏", {"mode": "manual", "ip": "1.1.1.1", "mask": "255.0.255.0"})["ok"])
        self.assertFalse(mgr.delete_preset("自动 DHCP")["ok"])
        self.assertTrue(mgr.delete_preset("我的PLC")["ok"])
        self.assertNotIn("我的PLC", [p["name"] for p in mgr.list_presets()])


class TestUIAndWeb(unittest.TestCase):
    def test_menu_and_navigation(self) -> None:
        cats = dict((c, [i[0] for i in items]) for c, items in MENU_CATEGORIES)
        self.assertIn("netconfig", cats["网络侦测"])
        ui = NetSwordUI(preview=True)
        ui.load_sample_data()
        ui.menu_cat_idx = 0
        ui.menu_item_idx = 2
        ui.handle_key("ENTER")
        self.assertEqual(ui.current_screen(), "netconfig")
        self.assertEqual(ui.nc_view, 0)
        ui.handle_key("DOWN")
        self.assertEqual(ui.nc_idx, 1)
        ui.handle_key("ENTER")
        self.assertEqual(ui.nc_view, 1)
        self.assertEqual(ui.nc_form["mode"], "manual")
        self.assertEqual(ui.nc_form["ip"], "192.168.0.200")
        ui.handle_key("P")
        self.assertEqual(ui.nc_view, 2)
        ui.handle_key("DOWN")
        ui.handle_key("ENTER")  # apply PLC preset into form
        self.assertEqual(ui.nc_view, 1)
        self.assertEqual(ui.nc_form["ip"], "192.168.0.200")
        ui.handle_key("A")
        self.assertTrue(ui.confirm_active)
        ui.handle_key("ESC_SHORT")
        self.assertFalse(ui.confirm_active)
        self.assertEqual(ui.nc_view, 1)
        ui.handle_key("ESC_SHORT")
        self.assertEqual(ui.nc_view, 0)
        self.assertEqual(ui.current_screen(), "netconfig")
        ui.handle_key("ESC_SHORT")
        self.assertEqual(ui.current_screen(), "menu")
        self.assertTrue(ui.handle_key("ESC_SHORT"))
        self.assertFalse(ui.handle_key("ESC_LONG"))
        for v in (0, 1, 2):
            ui.nav_stack = ["menu", "netconfig"]
            ui.nc_view = v
            self.assertEqual(ui.render().size, (320, 170))

    def test_editor_allows_empty_gateway(self) -> None:
        ui = NetSwordUI(preview=True)
        ui.load_netconfig_sample()
        ui.nav_stack = ["menu", "netconfig"]
        ui._nc_open_editor_for(ui.nc_targets[1])
        ui.nc_form["gateway"] = "192.168.0.1"
        ui.open_editor("默认网关", "192.168.0.1", [], lambda v: ui._nc_set_field("gateway", v), allow_empty=True)
        ui.edit_buf = ""
        ui.handle_edit_event("KEY", "ENTER")
        self.assertEqual(ui.nc_form["gateway"], "")
        ui._nc_set_field("mask", "255.0.255.0")
        self.assertEqual(ui.nc_form["mask"], "255.255.255.0 (/24)")
        ui._nc_set_field("mask", "16")
        self.assertEqual(ui.nc_form["mask"], "255.255.0.0 (/16)")

    def test_web_api(self) -> None:
        nm = FakeNM()
        nc = NetConfigManager(runner=nm, data_dir=Path(tempfile.mkdtemp()))
        with tempfile.TemporaryDirectory() as td:
            store = Store(Path(td))
            s = __import__("socket").socket()
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            s.close()
            web = EphemeralWebServer(lambda: {"devices": [], "ifaces": []}, lambda i: None, store, TcpUdpManager(), port=port)
            web.netcfg = nc
            self.assertTrue(web.start())
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/netconfig", timeout=5) as r:
                    d = json.loads(r.read())
                self.assertTrue(d["ok"])
                self.assertGreaterEqual(len(d["targets"]), 3)
                self.assertEqual(len(d["presets"]), 3)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                self.assertIn("网络配置", html)
                self.assertIn("v0.2.1", html)

                def post(path: str, body: dict) -> dict:
                    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(),
                                                 headers={"Content-Type": "application/json"}, method="POST")
                    with urllib.request.urlopen(req, timeout=5) as r:
                        return json.loads(r.read())

                self.assertFalse(post("/api/netconfig/validate", {"mode": "manual", "ip": "1.2.3.4", "mask": "255.0.255.0"})["ok"])
                self.assertTrue(post("/api/netconfig/validate", {"mode": "manual", "ip": "1.2.3.4", "mask": "24"})["ok"])
                r = post("/api/netconfig/apply", {"id": "dev:eth0", "mode": "manual", "ip": "192.168.0.210", "mask": "24", "gateway": ""})
                self.assertTrue(r["ok"], r)
                self.assertTrue(post("/api/netconfig/dhcp", {"id": "dev:wlan0"})["ok"])
                self.assertTrue(post("/api/netconfig/up", {"id": f"con:{CMCC_UUID}"})["ok"])
                r = post("/api/netconfig/preset_save", {"name": "web方案", "mode": "manual", "ip": "10.0.0.5", "mask": "8"})
                self.assertTrue(r["ok"], r)
                self.assertIn("web方案", [p["name"] for p in r["presets"]])
                r = post("/api/netconfig/preset_delete", {"name": "web方案"})
                self.assertTrue(r["ok"])
            finally:
                web.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
