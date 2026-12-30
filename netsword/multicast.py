"""Repeated mDNS and SSDP discovery collected throughout a LAN scan."""

from __future__ import annotations

import ipaddress
import select
import socket
import struct
import threading
import time
from typing import Any

MDNS_GROUP = ("224.0.0.251", 5353)
SSDP_GROUP = ("239.255.255.250", 1900)
SEND_OFFSETS = (0.0, 1.0, 2.5)
ENUMERATION = "_services._dns-sd._udp.local"
COMMON_SERVICES = [
    ENUMERATION,
    "_airplay._tcp.local",
    "_hap._tcp.local",
    "_smb._tcp.local",
    "_ssh._tcp.local",
    "_http._tcp.local",
    "_https._tcp.local",
    "_printer._tcp.local",
    "_ipp._tcp.local",
    "_esphomelib._tcp.local",
    "_googlecast._tcp.local",
    "_workstation._tcp.local",
    "_device-info._tcp.local",
    "_companion-link._tcp.local",
    "_raop._tcp.local",
    "_matter._tcp.local",
    "_miio._udp.local",
    "_androidtvremote2._tcp.local",
    "_pdl-datastream._tcp.local",
]
SSDP_TARGETS = (
    "ssdp:all",
    "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
)


def _build_mdns_query(name: str, qtype: int = 12, unicast: bool = False) -> bytes:
    return _build_mdns_queries([(name, qtype)], unicast=unicast)


def _build_mdns_queries(questions: list[tuple[str, int]], unicast: bool = False) -> bytes:
    out = bytearray(struct.pack("!HHHHHH", 0, 0, len(questions), 0, 0, 0))
    for name, qtype in questions:
        for part in name.strip(".").split("."):
            label = part.encode("utf-8")[:63]
            out += bytes([len(label)]) + label
        out += b"\x00" + struct.pack("!HH", qtype, 0x8001 if unicast else 1)
    return bytes(out)


def _decode_dns_name(buf: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    orig_next = offset
    seen: set[int] = set()
    while offset < len(buf):
        if offset in seen:
            break
        seen.add(offset)
        length = buf[offset]
        if length == 0:
            offset += 1
            if not jumped:
                orig_next = offset
            break
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(buf):
                break
            ptr = ((length & 0x3F) << 8) | buf[offset + 1]
            if not jumped:
                orig_next = offset + 2
                jumped = True
            offset = ptr
            continue
        offset += 1
        labels.append(buf[offset : offset + length].decode("utf-8", errors="ignore"))
        offset += length
        if not jumped:
            orig_next = offset
    return ".".join(labels), orig_next


def reverse_name(ip: str) -> str:
    return ipaddress.IPv4Address(ip).reverse_pointer


def _local_hostname(name: str) -> str:
    if name.lower().endswith(".local"):
        return name[:-6]
    return ""


def _add_service(entry: dict[str, Any], value: str) -> None:
    if not value or value in entry["services"]:
        return
    low = value.lower()
    gateway = "internetgatewaydevice" in low or "wanipconnection" in low or "wanpppconnection" in low
    if len(entry["services"]) < 64:
        entry["services"].append(value)
    elif gateway:
        entry["services"].insert(0, value)
        del entry["services"][64:]


def _set_hostname(entry: dict[str, Any], name: str, priority: int) -> None:
    if name and (not entry["hostname"] or priority > entry.get("_priority", 0)):
        entry["hostname"] = name
        entry["_priority"] = priority


def parse_mdns_packet(data: bytes, src_ip: str, found: dict[str, dict[str, Any]], discovered: list[str] | None = None) -> None:
    if len(data) < 12:
        return
    _id, flags, qd, an, ns, ar = struct.unpack_from("!HHHHHH", data, 0)
    if not flags & 0x8000:
        return
    off = 12
    for _ in range(qd):
        _, off = _decode_dns_name(data, off)
        off += 4

    def entry() -> dict[str, Any]:
        return found.setdefault(src_ip, {"hostname": "", "services": []})

    for _ in range(an + ns + ar):
        if off >= len(data):
            break
        rname, off = _decode_dns_name(data, off)
        if off + 10 > len(data):
            break
        rtype, _cls, ttl, rdlen = struct.unpack_from("!HHIH", data, off)
        off += 10
        start = off
        off += rdlen
        if off > len(data):
            break
        if ttl == 0:  # goodbye record
            continue
        low = rname.lower()
        if rtype == 12:
            target, _ = _decode_dns_name(data, start)
            if low.endswith(".in-addr.arpa"):
                parts = low[:-len(".in-addr.arpa")].split(".")
                if len(parts) == 4:
                    ip = ".".join(reversed(parts))
                    if ip == src_ip:
                        name = _local_hostname(target) or target
                        _set_hostname(entry(), name, 2)
                continue
            if target:
                _add_service(entry(), target)
            if low == ENUMERATION and discovered is not None:
                t = target.lower()
                if (t.endswith("._tcp.local") or t.endswith("._udp.local")) and t not in discovered:
                    discovered.append(t)
        elif rtype == 1 and rdlen == 4:
            name = _local_hostname(rname)
            addr = socket.inet_ntoa(data[start:off])
            if name:
                _set_hostname(entry(), name, 3 if addr == src_ip else 1)
        elif rtype == 33 and rdlen >= 7:
            target, _ = _decode_dns_name(data, start + 6)
            _set_hostname(entry(), _local_hostname(target), 1)


def parse_ssdp_packet(data: bytes, src_ip: str, found: dict[str, dict[str, Any]]) -> None:
    text = data.decode("utf-8", errors="ignore")
    lines = text.splitlines()
    if not lines:
        return
    first = lines[0].strip().lower()
    if not (first.startswith("http/") or first.startswith("notify ")):
        return
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers.append((k.strip().lower(), v.strip()))
    if any(k == "nts" and v.lower() == "ssdp:byebye" for k, v in headers):
        return
    entry = found.setdefault(src_ip, {"server": "", "services": []})
    for k, v in headers:
        if k == "server" and v and not entry["server"]:
            entry["server"] = v
        elif k in ("st", "nt"):
            _add_service(entry, v)
        elif k == "usn" and "::" in v:
            service = v.split("::", 1)[1].strip()
            low = service.lower()
            if "internetgatewaydevice" in low or "wanipconnection" in low or "wanpppconnection" in low:
                _add_service(entry, service)
        elif k == "location" and v and not entry.get("location"):
            entry["location"] = v


class DiscoveryCollector:
    def __init__(self, local_ip: str = "", passive: bool = True):
        self.local_ip = local_ip
        self.passive = passive
        self.stop_event = threading.Event()
        self.lock = threading.RLock()
        self.mdns: dict[str, dict[str, Any]] = {}
        self.ssdp: dict[str, dict[str, Any]] = {}
        # ip -> (attempts, next send time)
        self.reverse: dict[str, tuple[int, float]] = {}

    def request_reverse(self, ip: str) -> None:
        try:
            ipaddress.IPv4Address(ip)
        except ValueError:
            return
        with self.lock:
            if ip not in self.reverse:
                self.reverse[ip] = (0, 0.0)

    def snapshot(self) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        with self.lock:
            md = {ip: {"hostname": e.get("hostname", ""), "services": list(e.get("services", []))} for ip, e in self.mdns.items()}
            sd = {
                ip: {
                    "server": e.get("server", ""),
                    "services": list(e.get("services", [])),
                    **({"location": e["location"]} if e.get("location") else {}),
                }
                for ip, e in self.ssdp.items()
            }
            return md, sd

    def hostname(self, ip: str) -> str:
        with self.lock:
            return self.mdns.get(ip, {}).get("hostname", "")

    def _open_query_socket(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if self.local_ip:
                try:
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(self.local_ip))
                    sock.bind((self.local_ip, 0))
                except OSError:
                    sock.close()
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setblocking(False)
            return sock
        except Exception:
            sock.close()
            raise

    def _open_passive_socket(self, group: tuple[str, int]) -> socket.socket | None:
        if not self.passive:
            return None
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            sock.bind(("", group[1]))
            iface = socket.inet_aton(self.local_ip or "0.0.0.0")
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(group[0]) + iface)
            sock.setblocking(False)
            return sock
        except OSError:
            if sock is not None:
                sock.close()
            return None

    def run(self, kind: str, deadline: float) -> dict[str, dict[str, Any]]:
        is_mdns = kind == "mdns"
        group = MDNS_GROUP if is_mdns else SSDP_GROUP
        sockets: list[socket.socket] = []
        found = self.mdns if is_mdns else self.ssdp
        try:
            sock = self._open_query_socket()
            sockets.append(sock)
            passive = self._open_passive_socket(group)
            if passive is not None:
                sockets.append(passive)

            def send(payload: bytes, dest: tuple[str, int]) -> None:
                try:
                    sock.sendto(payload, dest)
                except OSError:
                    pass

            def query_ssdp(target: str) -> None:
                req = (
                    "M-SEARCH * HTTP/1.1\r\n"
                    "HOST: 239.255.255.250:1900\r\n"
                    'MAN: "ssdp:discover"\r\n'
                    "MX: 1\r\n"
                    f"ST: {target}\r\n\r\n"
                )
                send(req.encode("ascii"), SSDP_GROUP)

            start = time.monotonic()
            round_idx = 0
            discovered: list[str] = []
            queried: set[str] = set(COMMON_SERVICES)
            while not self.stop_event.is_set():
                now = time.monotonic()
                if now >= deadline:
                    break
                if round_idx < len(SEND_OFFSETS) and now - start >= SEND_OFFSETS[round_idx]:
                    if is_mdns:
                        for name in COMMON_SERVICES:
                            send(_build_mdns_query(name, 12, unicast=True), MDNS_GROUP)
                    else:
                        query_ssdp("ssdp:all")
                        if round_idx:
                            query_ssdp(SSDP_TARGETS[round_idx])
                    round_idx += 1

                if is_mdns:
                    follow = [s for s in discovered if s not in queried]
                    room = max(0, 40 - (len(queried) - len(COMMON_SERVICES)))
                    follow = follow[:room]
                    queried.update(follow)
                    for i in range(0, len(follow), 8):
                        send(_build_mdns_queries([(s, 12) for s in follow[i:i + 8]], unicast=True), MDNS_GROUP)
                    reverse_due: list[str] = []
                    with self.lock:
                        for ip, (attempts, due) in self.reverse.items():
                            if attempts >= 2 or now < due:
                                continue
                            if self.mdns.get(ip, {}).get("hostname"):
                                self.reverse[ip] = (2, due)
                                continue
                            reverse_due.append(ip)
                            self.reverse[ip] = (attempts + 1, now + 1.5)
                    for i in range(0, len(reverse_due), 12):
                        batch = reverse_due[i:i + 12]
                        send(_build_mdns_queries([(reverse_name(ip), 12) for ip in batch], unicast=True), MDNS_GROUP)
                    for ip in reverse_due:
                        send(_build_mdns_query(reverse_name(ip), 12, unicast=True), (ip, 5353))

                try:
                    ready, _, _ = select.select(sockets, [], [], max(0.0, min(0.1, deadline - time.monotonic())))
                except (OSError, ValueError):
                    break
                for current in ready:
                    # Bound each drain so a busy network cannot delay stopping.
                    for _ in range(64):
                        if self.stop_event.is_set():
                            break
                        try:
                            data, (src_ip, _) = current.recvfrom(9000)
                        except (BlockingIOError, InterruptedError):
                            break
                        except OSError:
                            break
                        try:
                            with self.lock:
                                if is_mdns:
                                    parse_mdns_packet(data, src_ip, found, discovered)
                                else:
                                    parse_ssdp_packet(data, src_ip, found)
                        except Exception:
                            continue
        except OSError:
            pass
        finally:
            for s in sockets:
                try:
                    s.close()
                except OSError:
                    pass
        return found


def probe_mdns(timeout_s: float = 1.0, collector: DiscoveryCollector | None = None) -> dict[str, dict[str, Any]]:
    """Active mDNS query; returns {ip: {hostname, services}}."""
    c = collector or DiscoveryCollector(passive=False)
    return c.run("mdns", time.monotonic() + timeout_s)


def probe_ssdp(timeout_s: float = 0.9, collector: DiscoveryCollector | None = None) -> dict[str, dict[str, Any]]:
    """SSDP / UPnP M-SEARCH discovery; returns {ip: {server, services}}."""
    c = collector or DiscoveryCollector(passive=False)
    return c.run("ssdp", time.monotonic() + timeout_s)
