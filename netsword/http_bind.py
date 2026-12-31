"""Device addresses available to the configurable HTTP test server."""
from __future__ import annotations

import ipaddress
import socket

from .listeners import normalize_listen_host
from .netinfo import _run_cmd


def device_addresses() -> list[dict[str, str]]:
    out = _run_cmd(["ip", "-o", "addr", "show"])
    result: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(iface: str, ip: str) -> None:
        if ip not in seen:
            seen.add(ip)
            result.append({"iface": iface, "ip": ip})

    ipv6: list[tuple[str, str]] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[2] not in ("inet", "inet6"):
            continue
        iface = parts[1].split("@", 1)[0]
        try:
            addr = ipaddress.ip_interface(parts[3]).ip
        except ValueError:
            continue
        if addr.is_loopback:
            continue
        if addr.version == 6:
            value = str(addr)
            if addr.is_link_local:
                value += "%" + iface
            ipv6.append((iface, value))
        else:
            add(iface, str(addr))

    if not out.strip():
        from .http_tool import local_ipv4_addresses
        for ip in local_ipv4_addresses():
            add("", ip)

    # Stable ordering by interface type; loopback addresses come last.
    result.sort(key=lambda x: {"eth": 0, "wlan": 1}.get(
        "wlan" if x["iface"].startswith(("wl",)) else "eth" if x["iface"].startswith(("eth", "en")) else "", 2))
    for iface, ip in sorted(ipv6, key=lambda x: ipaddress.ip_address(x[1].split("%")[0]).is_link_local):
        add(iface, ip)
    if not any(x["ip"] == "127.0.0.1" for x in result):
        add("lo", "127.0.0.1")
    if socket.has_ipv6:
        if any(" inet6 ::1/" in line for line in out.splitlines()) or not out.strip():
            add("lo", "::1")
    return result


def validate_device_listen_host(host) -> str:
    h = normalize_listen_host(host)
    if h == "*":
        return h
    addr = ipaddress.ip_address(h.split("%")[0])
    available = {x["ip"] for x in device_addresses()}
    if h in available:
        return h
    # Allow additional IPv4 loopback addresses only when they are reported by the OS.
    raise ValueError(f"本机不存在此 IP: {h}")
