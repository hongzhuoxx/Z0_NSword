"""Shared TCP/UDP/HTTP listener binding."""
from __future__ import annotations

import errno
import ipaddress
import socket


def normalize_listen_host(host) -> str:
    h = "" if host is None else str(host).strip()
    if h in ("", "*", "0.0.0.0", "::", "[::]"):
        return "*"
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    if h.lower() == "localhost":
        return "127.0.0.1"
    try:
        return str(ipaddress.ip_address(h))
    except ValueError:
        raise ValueError(f"无效的监听 IP: {h}") from None


def listen_endpoint(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def peer_endpoint(addr) -> str:
    h = addr[0]
    if h.startswith("::ffff:"):
        h = h[7:]
    return listen_endpoint(h, addr[1])


def open_listener(host, port: int, kind: int) -> socket.socket:
    h = normalize_listen_host(host)
    attempts = []
    if h == "*":
        if socket.has_ipv6:
            attempts.append((socket.AF_INET6, "::", True))
        attempts.append((socket.AF_INET, "0.0.0.0", False))
    elif ipaddress.ip_address(h).version == 6:
        attempts.append((socket.AF_INET6, h.split("%")[0], False))
    else:
        attempts.append((socket.AF_INET, h, False))

    unsupported = {errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT, errno.ENOPROTOOPT,
                   errno.EADDRNOTAVAIL, errno.ENODEV}
    for i, (family, addr, dual) in enumerate(attempts):
        s = None
        try:
            s = socket.socket(family, kind)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0 if dual else 1)
            address = (addr, port)
            if family == socket.AF_INET6:
                scope = 0
                if "%" in h:
                    zone = h.split("%", 1)[1]
                    scope = int(zone) if zone.isdigit() else socket.if_nametoindex(zone)
                address = (addr, port, 0, scope)
            s.bind(address)
            if kind == socket.SOCK_STREAM:
                s.listen(8)
            s.settimeout(0.4)
            return s
        except OSError as e:
            if s is not None:
                s.close()
            if dual and i + 1 < len(attempts) and e.errno in unsupported:
                continue
            raise
    raise OSError("无法创建监听服务")
