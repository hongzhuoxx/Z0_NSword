"""Non-root Linux network interface, gateway, subnet and DNS inspection."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
from typing import Any


def _run_cmd(cmd: list[str], timeout: float = 2.0) -> str:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if res.returncode == 0:
            return res.stdout
    except Exception:
        pass
    return ""


def get_dns_servers() -> list[str]:
    servers: list[str] = []
    try:
        with open("/etc/resolv.conf", "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("nameserver"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1] not in servers:
                        servers.append(parts[1])
    except Exception:
        pass
    return servers


def _classify_iface(name: str) -> tuple[str, str]:
    sys_wireless = f"/sys/class/net/{name}/wireless"
    if os.path.exists(sys_wireless) or name.startswith(("wl", "wlan")):
        return "wifi", "无线"
    if name.startswith(("eth", "en", "usb")):
        return "ethernet", "有线"
    if name.startswith(("tun", "tap", "wg", "tailscale", "zt")):
        return "vpn", "虚拟"
    return "other", "网卡"


def get_gateways() -> dict[str, str]:
    gws: dict[str, str] = {}
    out = _run_cmd(["ip", "-4", "-j", "route", "show", "default"])
    if out.strip():
        try:
            routes = json.loads(out)
            for r in routes:
                dev = r.get("dev")
                gw = r.get("gateway")
                if dev and gw and dev not in gws:
                    gws[dev] = gw
            return gws
        except Exception:
            pass
    out = _run_cmd(["ip", "-4", "route", "show", "default"])
    for line in out.splitlines():
        m_gw = re.search(r"via\s+(\d+\.\d+\.\d+\.\d+)", line)
        m_dev = re.search(r"dev\s+(\S+)", line)
        if m_gw and m_dev:
            gws.setdefault(m_dev.group(1), m_gw.group(1))
    return gws


def list_interfaces() -> list[dict[str, Any]]:
    gws = get_gateways()
    dns = get_dns_servers()
    ifaces: list[dict[str, Any]] = []

    out = _run_cmd(["ip", "-4", "-j", "addr", "show"])
    if out.strip():
        try:
            data = json.loads(out)
            for item in data:
                name = item.get("ifname", "")
                if not name or name == "lo":
                    continue
                oper = item.get("operstate", "UNKNOWN")
                mac = item.get("address", "")
                kind, label = _classify_iface(name)
                for ai in item.get("addr_info", []):
                    if ai.get("family") != "inet":
                        continue
                    ip = ai.get("local", "")
                    prefix = int(ai.get("prefixlen", 24))
                    try:
                        net = ipaddress.IPv4Interface(f"{ip}/{prefix}").network
                        subnet = str(net)
                    except Exception:
                        subnet = f"{ip}/{prefix}"
                    ifaces.append({
                        "iface": name,
                        "kind": kind,
                        "label": label,
                        "operstate": oper,
                        "ip": ip,
                        "prefix": prefix,
                        "subnet": subnet,
                        "mac": mac,
                        "gateway": gws.get(name, ""),
                        "dns": dns,
                    })
        except Exception:
            pass

    if not ifaces:
        out = _run_cmd(["ip", "-4", "-o", "addr", "show"])
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 4:
                continue
            name = parts[1]
            if name == "lo":
                continue
            cidr = parts[3]
            if "/" not in cidr:
                continue
            ip, p_str = cidr.split("/", 1)
            prefix = int(p_str)
            kind, label = _classify_iface(name)
            try:
                subnet = str(ipaddress.IPv4Interface(cidr).network)
            except Exception:
                subnet = cidr
            ifaces.append({
                "iface": name,
                "kind": kind,
                "label": label,
                "operstate": "UP",
                "ip": ip,
                "prefix": prefix,
                "subnet": subnet,
                "mac": "",
                "gateway": gws.get(name, ""),
                "dns": dns,
            })

    def _rank(x: dict[str, Any]) -> tuple[int, int, str]:
        has_gw = 0 if x.get("gateway") else 1
        kind_ord = {"ethernet": 0, "wifi": 1, "other": 2, "vpn": 3}.get(x.get("kind", "other"), 2)
        return (has_gw, kind_ord, x.get("iface", ""))

    ifaces.sort(key=_rank)
    return ifaces


def get_primary_ip() -> str:
    ifaces = list_interfaces()
    if ifaces:
        return ifaces[0]["ip"]
    return "127.0.0.1"
