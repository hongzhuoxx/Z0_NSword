"""Pure non-root LAN device discovery & multi-signal fingerprinting engine."""

from __future__ import annotations

import ipaddress
import re
import select
import socket
import struct
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from .oui import is_randomized_mac, lookup_vendor, normalize_mac

CATEGORIES = [
    "路由器/网关",
    "电脑",
    "手机/平板",
    "IoT",
    "摄像头",
    "NAS/服务器",
    "打印机",
    "未知",
]

CATEGORY_SHORT = {
    "路由器/网关": "路由",
    "电脑": "电脑",
    "手机/平板": "手机",
    "IoT": "IoT",
    "摄像头": "摄像",
    "NAS/服务器": "NAS",
    "打印机": "打印",
    "未知": "未知",
}

KEY_PORTS = [22, 53, 80, 443, 445, 548, 554, 1883, 3389, 5000, 5001, 8000, 8080, 8443, 9100, 62078]

PORT_NAMES = {
    21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP", 53: "DNS", 80: "HTTP",
    110: "POP3", 135: "RPC", 139: "NetBIOS", 143: "IMAP", 443: "HTTPS",
    445: "SMB", 548: "AFP", 554: "RTSP", 631: "IPP", 1883: "MQTT",
    3306: "MySQL", 3389: "RDP", 5000: "DSM/HTTP", 5001: "DSM-SSL",
    5353: "mDNS", 5900: "VNC", 6379: "Redis", 8000: "HTTP-Alt",
    8080: "HTTP-Proxy", 8443: "HTTPS-Alt", 8883: "MQTT-SSL",
    9100: "JetDirect", 62078: "iOS-Sync",
}


def parse_ip_neigh(text: str, iface: str | None = None) -> dict[str, str]:
    """Parse 'ip neigh show' output into {ip: mac}."""
    res: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        ip = parts[0]
        if ":" in ip:  # skip IPv6
            continue
        if iface and "dev" in parts:
            dev_idx = parts.index("dev")
            if dev_idx + 1 < len(parts) and parts[dev_idx + 1] != iface:
                continue
        if "FAILED" in parts or "INCOMPLETE" in parts:
            continue
        if "lladdr" in parts:
            idx = parts.index("lladdr")
            if idx + 1 < len(parts):
                mac = normalize_mac(parts[idx + 1])
                if mac and mac != "00:00:00:00:00:00":
                    res[ip] = mac
    return res


def parse_proc_arp(text: str, iface: str | None = None) -> dict[str, str]:
    """Parse /proc/net/arp output into {ip: mac}."""
    res: dict[str, str] = {}
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 6:
            continue
        ip, _hw, flags, mac, _mask, dev = parts[:6]
        if iface and dev != iface:
            continue
        if flags == "0x0" or mac == "00:00:00:00:00:00":
            continue
        res[ip] = normalize_mac(mac)
    return res


def read_neighbor_table(iface: str | None = None) -> dict[str, str]:
    table: dict[str, str] = {}
    try:
        cmd = ["ip", "-4", "neigh", "show"]
        if iface:
            cmd += ["dev", iface]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=2.0)
        if r.returncode == 0:
            table.update(parse_ip_neigh(r.stdout, iface=iface))
    except Exception:
        pass
    try:
        with open("/proc/net/arp", "r", encoding="utf-8") as f:
            for ip, mac in parse_proc_arp(f.read(), iface=iface).items():
                table.setdefault(ip, mac)
    except Exception:
        pass
    return table


def _ping_one(ip: str, timeout_s: float = 0.7) -> float | None:
    """Return RTT in ms if host responds to ICMP ping or quick TCP probe."""
    try:
        res = subprocess.run(
            ["ping", "-c", "1", "-W", "1", ip],
            capture_output=True,
            text=True,
            timeout=max(1.2, timeout_s + 0.6),
        )
        if res.returncode == 0:
            m = re.search(r"time[=<]([0-9.]+)\s*ms", res.stdout)
            return round(float(m.group(1)), 1) if m else 1.0
    except Exception:
        pass
    # Lightweight TCP connect fallback to populate ARP and detect ping-blocked hosts
    for port in (80, 443, 445, 22, 62078):
        t0 = time.monotonic()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.22)
        try:
            err = s.connect_ex((ip, port))
            if err in (0, 111):  # connected or ECONNREFUSED => host is alive!
                return round((time.monotonic() - t0) * 1000.0, 1)
        except Exception:
            pass
        finally:
            s.close()
    return None


def _build_mdns_query(name: str, qtype: int = 12) -> bytes:
    header = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0)
    qname = b"".join(bytes([len(p)]) + p.encode("utf-8") for p in name.strip(".").split(".")) + b"\x00"
    return header + qname + struct.pack("!HH", qtype, 1)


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


def probe_mdns(timeout_s: float = 1.0) -> dict[str, dict[str, Any]]:
    """Active mDNS query for common Bonjour/IoT services; returns {ip: {hostname, services}}."""
    found: dict[str, dict[str, Any]] = {}
    queries = [
        "_services._dns-sd._udp.local",
        "_airplay._tcp.local",
        "_hap._tcp.local",
        "_smb._tcp.local",
        "_ssh._tcp.local",
        "_http._tcp.local",
        "_printer._tcp.local",
        "_ipp._tcp.local",
        "_esphomelib._tcp.local",
        "_googlecast._tcp.local",
    ]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setblocking(False)
        for q in queries:
            try:
                sock.sendto(_build_mdns_query(q, 12), ("224.0.0.251", 5353))
            except Exception:
                pass
        deadline = time.monotonic() + timeout_s
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            r, _, _ = select.select([sock], [], [], min(0.15, rem))
            if not r:
                continue
            try:
                data, (src_ip, _) = sock.recvfrom(4096)
            except Exception:
                break
            if len(data) < 12:
                continue
            _, _, qd, an, ns, ar = struct.unpack_from("!HHHHHH", data, 0)
            off = 12
            for _ in range(qd):
                _, off = _decode_dns_name(data, off)
                off += 4
            entry = found.setdefault(src_ip, {"hostname": "", "services": []})
            for _ in range(an + ns + ar):
                if off >= len(data):
                    break
                rname, off = _decode_dns_name(data, off)
                if off + 10 > len(data):
                    break
                rtype, _rclass, _ttl, rdlen = struct.unpack_from("!HHIH", data, off)
                off += 10
                rdata_off = off
                off += rdlen
                if rtype == 12:  # PTR
                    target, _ = _decode_dns_name(data, rdata_off)
                    if target and target not in entry["services"]:
                        entry["services"].append(target)
                elif rtype == 1 and rdlen == 4:  # A record
                    if rname.endswith(".local") and not entry["hostname"]:
                        entry["hostname"] = rname[:-6]
    except Exception:
        pass
    finally:
        sock.close()
    return found


def probe_ssdp(timeout_s: float = 0.9) -> dict[str, dict[str, Any]]:
    """SSDP / UPnP M-SEARCH discovery; returns {ip: {server, services}}."""
    found: dict[str, dict[str, Any]] = {}
    req = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        "MAN: \"ssdp:discover\"\r\n"
        "MX: 1\r\n"
        "ST: ssdp:all\r\n\r\n"
    ).encode("ascii")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setblocking(False)
        sock.sendto(req, ("239.255.255.250", 1900))
        deadline = time.monotonic() + timeout_s
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            r, _, _ = select.select([sock], [], [], min(0.15, rem))
            if not r:
                continue
            try:
                data, (src_ip, _) = sock.recvfrom(4096)
            except Exception:
                break
            text = data.decode("utf-8", errors="ignore")
            entry = found.setdefault(src_ip, {"server": "", "services": []})
            for line in text.splitlines():
                low = line.lower()
                if low.startswith("server:") and not entry["server"]:
                    entry["server"] = line.split(":", 1)[1].strip()
                elif low.startswith("st:"):
                    st = line.split(":", 1)[1].strip()
                    if st and st not in entry["services"]:
                        entry["services"].append(st)
    except Exception:
        pass
    finally:
        sock.close()
    return found


def probe_netbios_name(ip: str, timeout_s: float = 0.35) -> str:
    """UDP 137 NBSTAT node status query for Windows/SMB/NAS hostname."""
    pkt = (
        b"\x82\x28\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00"
        b"\x20CKAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\x00\x00\x21\x00\x01"
    )
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout_s)
    try:
        s.sendto(pkt, (ip, 137))
        data, _ = s.recvfrom(1024)
        if len(data) > 57:
            num_names = data[56]
            off = 57
            for _ in range(min(num_names, 12)):
                if off + 18 > len(data):
                    break
                name_raw = data[off : off + 15].decode("ascii", errors="ignore").strip()
                suffix = data[off + 15]
                flags = struct.unpack_from("!H", data, off + 16)[0]
                is_group = bool(flags & 0x8000)
                if name_raw and not is_group and suffix in (0x00, 0x20):
                    return name_raw
                off += 18
    except Exception:
        pass
    finally:
        s.close()
    return ""


def probe_key_ports(ip: str, ports: list[int] | None = None, timeout_s: float = 0.22) -> list[int]:
    open_ports: list[int] = []
    for p in (ports or KEY_PORTS):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout_s)
        try:
            if s.connect_ex((ip, p)) == 0:
                open_ports.append(p)
        except Exception:
            pass
        finally:
            s.close()
    return open_ports


def classify_device(
    ip: str,
    mac: str,
    vendor: str,
    hostname: str,
    open_ports: list[int],
    services: list[str],
    ssdp_server: str = "",
    gateway_ip: str = "",
) -> tuple[str, str]:
    """Multi-signal device classifier returning (category, chinese_reason)."""
    v_low = (vendor or "").lower()
    h_low = (hostname or "").lower()
    svc_low = " ".join(services).lower() + " " + (ssdp_server or "").lower()
    pset = set(open_ports)

    # 1. Router / Gateway
    if gateway_ip and ip == gateway_ip:
        return "路由器/网关", "本网段默认网关"
    if any(k in svc_low for k in ("internetgatewaydevice", "wanipconnection", "router", "openwrt")):
        return "路由器/网关", "UPnP/网关服务特征"
    if (53 in pset and (80 in pset or 443 in pset)) and any(
        k in v_low for k in ("tp-link", "asus", "netgear", "ubiquiti", "mikrotik", "h3c", "tenda", "ruijie", "huawei")
    ):
        return "路由器/网关", f"{vendor} + DNS/Web端口"

    # 2. Camera
    if 554 in pset or any(k in v_low for k in ("hikvision", "dahua", "reolink", "axis")) or "onvif" in svc_low:
        why = "开放RTSP(554)" if 554 in pset else f"摄像头厂商({vendor})"
        return "摄像头", why

    # 3. Printer
    if 9100 in pset or 631 in pset or "_ipp._tcp" in svc_low or "_printer._tcp" in svc_low:
        return "打印机", "打印端口/IPP服务"
    if any(k in v_low for k in ("canon", "epson", "brother")) or "printer" in h_low:
        return "打印机", f"打印机厂商/主机名({vendor})"

    # 4. NAS / Server
    if any(k in v_low for k in ("synology", "qnap")) or (5000 in pset and 5001 in pset):
        return "NAS/服务器", f"NAS特征({vendor or 'DSM端口'})"
    if "nas" in h_low or "server" in h_low or "pve" in h_low or "esxi" in h_low:
        return "NAS/服务器", f"主机名特征({hostname})"
    if 22 in pset and (445 in pset or 80 in pset or 8080 in pset) and any(
        k in v_low for k in ("raspberry pi", "qemu", "vmware", "virtualbox", "hyper-v")
    ):
        return "NAS/服务器", f"{vendor} + SSH/服务端口"

    # 5. IoT
    if any(k in v_low for k in ("espressif", "tuya", "lumi", "aqara", "bambu", "philips hue", "sonos")):
        return "IoT", f"IoT厂商({vendor})"
    if 1883 in pset or "_hap._tcp" in svc_low or "_esphomelib._tcp" in svc_low or "esp32" in h_low or "bambu" in h_low:
        return "IoT", "智能家居/ESP协议特征"

    # 6. Phone / Tablet
    if 62078 in pset or any(k in h_low for k in ("iphone", "ipad", "android", "redmi", "mi-", "huawei-", "oppo", "vivo", "oneplus", "galaxy")):
        why = "iOS同步端口(62078)" if 62078 in pset else f"移动设备主机名({hostname})"
        return "手机/平板", why
    if any(k in v_low for k in ("oppo", "vivo", "oneplus")):
        return "手机/平板", f"手机厂商({vendor})"
    if v_low == "apple" and not (22 in pset or 445 in pset or 548 in pset) and "macbook" not in h_low and "imac" not in h_low:
        return "手机/平板", "Apple无线终端"

    # 7. Computer
    if 3389 in pset or 548 in pset or any(k in h_low for k in ("macbook", "imac", "desktop-", "laptop-", "pc", "ubuntu", "debian", "arch", "fedora", "win")):
        why = "开放RDP(3389)" if 3389 in pset else f"主机名/桌面协议"
        return "电脑", why
    if any(k in v_low for k in ("dell", "hp", "lenovo", "intel", "realtek", "microsoft", "apple")) and (
        22 in pset or 445 in pset or "_smb._tcp" in svc_low or "_ssh._tcp" in svc_low or not pset
    ):
        return "电脑", f"PC厂商({vendor})"
    if any(k in v_low for k in ("xiaomi", "huawei", "samsung")) and not pset:
        return "手机/平板", f"移动/消费品牌({vendor})"
    if is_randomized_mac(mac) and not pset:
        return "手机/平板", "随机隐私MAC(常见于手机/平板)"
    if any(k in v_low for k in ("sony", "nintendo", "lg", "google", "amazon")):
        return "IoT", f"影音/智能终端({vendor})"

    return "未知", "暂未匹配到明确指纹"


def scan_lan(
    iface_info: dict[str, Any],
    progress_cb: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[dict[str, Any]]:
    """Full non-root LAN scan for a given interface dict from netinfo.list_interfaces()."""
    iface = iface_info.get("iface", "")
    local_ip = iface_info.get("ip", "")
    subnet_str = iface_info.get("subnet", "")
    gateway_ip = iface_info.get("gateway", "")
    local_mac = normalize_mac(iface_info.get("mac", ""))

    def report(pct: float, msg: str) -> None:
        if progress_cb:
            progress_cb(pct, msg)

    # Cap sweep to /24 around local_ip so huge /16 corporate nets don't stall CM0
    try:
        net = ipaddress.IPv4Network(subnet_str, strict=False)
        if net.prefixlen < 24 and local_ip:
            net = ipaddress.IPv4Network(f"{local_ip}/24", strict=False)
        hosts = [str(h) for h in net.hosts()]
    except Exception:
        hosts = []

    report(0.05, f"探活 {len(hosts)} 个地址...")
    rtts: dict[str, float] = {}

    # Start mDNS & SSDP discovery in background while ping sweep runs
    mdns_res: dict[str, dict[str, Any]] = {}
    ssdp_res: dict[str, dict[str, Any]] = {}

    def _run_mdns() -> None:
        mdns_res.update(probe_mdns(timeout_s=1.2))

    def _run_ssdp() -> None:
        ssdp_res.update(probe_ssdp(timeout_s=1.0))

    t_mdns = threading.Thread(target=_run_mdns, daemon=True)
    t_ssdp = threading.Thread(target=_run_ssdp, daemon=True)
    t_mdns.start()
    t_ssdp.start()

    # Phase 1: Concurrent ping/TCP sweep
    done = 0
    total = max(1, len(hosts))
    with ThreadPoolExecutor(max_workers=40) as ex:
        futs = {ex.submit(_ping_one, ip): ip for ip in hosts if ip != local_ip}
        for fut in as_completed(futs):
            if cancel_event and cancel_event.is_set():
                break
            ip = futs[fut]
            done += 1
            try:
                rtt = fut.result()
                if rtt is not None:
                    rtts[ip] = rtt
            except Exception:
                pass
            if done % 16 == 0 or done == len(futs):
                report(0.08 + 0.48 * (done / total), f"探活 {done}/{len(futs)} (发现 {len(rtts)})")

    t_mdns.join(timeout=1.5)
    t_ssdp.join(timeout=1.5)

    if cancel_event and cancel_event.is_set():
        return []

    # Phase 2: Read kernel ARP / neighbor table
    report(0.60, "读取邻居表(ARP)...")
    neigh = read_neighbor_table(iface=iface or None)

    alive_ips: set[str] = set(rtts.keys()) | set(neigh.keys()) | set(mdns_res.keys()) | set(ssdp_res.keys())
    if local_ip:
        alive_ips.add(local_ip)
    if gateway_ip:
        alive_ips.add(gateway_ip)

    # Filter to same subnet if possible
    try:
        net_check = ipaddress.IPv4Network(subnet_str, strict=False)
        alive_ips = {ip for ip in alive_ips if ipaddress.IPv4Address(ip) in net_check}
    except Exception:
        pass

    sorted_ips = sorted(alive_ips, key=lambda x: tuple(int(p) for p in x.split(".")))
    report(0.66, f"识别 {len(sorted_ips)} 台设备指纹...")

    # Phase 3 & 4: Enrich each host (hostname, NetBIOS, key ports, classification)
    def _enrich(ip: str) -> dict[str, Any]:
        mac = local_mac if ip == local_ip else neigh.get(ip, "")
        vendor = lookup_vendor(mac)
        md = mdns_res.get(ip, {})
        sd = ssdp_res.get(ip, {})
        hostname = md.get("hostname", "")
        if not hostname:
            try:
                old_to = socket.getdefaulttimeout()
                socket.setdefaulttimeout(0.35)
                try:
                    hn, _, _ = socket.gethostbyaddr(ip)
                    if hn and hn != ip:
                        hostname = hn.rstrip(".")
                finally:
                    socket.setdefaulttimeout(old_to)
            except Exception:
                pass
        if not hostname and ip != local_ip:
            hostname = probe_netbios_name(ip)
        if not hostname and ip == local_ip:
            hostname = socket.gethostname()

        open_ports = probe_key_ports(ip) if not (cancel_event and cancel_event.is_set()) else []
        services = list(md.get("services", [])) + list(sd.get("services", []))
        ssdp_srv = sd.get("server", "")

        cat, reason = classify_device(
            ip=ip,
            mac=mac,
            vendor=vendor,
            hostname=hostname,
            open_ports=open_ports,
            services=services,
            ssdp_server=ssdp_srv,
            gateway_ip=gateway_ip,
        )
        if ip == local_ip:
            reason = f"本机 ({iface})"
        return {
            "ip": ip,
            "mac": mac,
            "vendor": vendor,
            "hostname": hostname,
            "category": cat,
            "reason": reason,
            "rtt_ms": rtts.get(ip, 0.0 if ip == local_ip else None),
            "open_ports": open_ports,
            "services": services[:8],
            "ssdp_server": ssdp_srv,
            "is_local": ip == local_ip,
            "is_gateway": ip == gateway_ip,
        }

    devices: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(_enrich, ip) for ip in sorted_ips]
        idx = 0
        for fut in as_completed(futs):
            idx += 1
            try:
                devices.append(fut.result())
            except Exception:
                pass
            report(0.66 + 0.32 * (idx / max(1, len(sorted_ips))), f"识别指纹 {idx}/{len(sorted_ips)}")

    devices.sort(key=lambda d: tuple(int(p) for p in d["ip"].split(".")))
    report(1.0, f"扫描完成，共 {len(devices)} 台设备")
    return devices
