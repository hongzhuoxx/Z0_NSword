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
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from .evidence import ensure_cache, merge_evidence, order_services, prune
from .multicast import (
    DiscoveryCollector,
    _build_mdns_query,
    _decode_dns_name,
    probe_mdns,
    probe_ssdp,
)
from .oui import PRIVATE_MAC_LABEL, is_randomized_mac, lookup_vendor, normalize_mac

CATEGORIES = [
    "本机",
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
    "本机": "本机",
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


_WEB_PORTS = (80, 443, 8000, 8080, 8443)
_ROUTER_VENDORS = (
    "tp-link", "asus", "asustek", "netgear", "ubiquiti", "mikrotik", "routerboard",
    "h3c", "tenda", "ruijie", "huawei", "d-link", "zyxel", "linksys", "cisco",
    "juniper", "mercusys", "draytek", "keenetic", "fortinet",
)


@lru_cache(maxsize=None)
def _vendor_pattern(keys: tuple[str, ...]) -> re.Pattern[str]:
    # Avoid false matches inside unrelated vendor names, e.g. "hp" or "lg".
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(k) for k in keys) + r")(?![a-z0-9])")


def _has_vendor(vendor: str, keys: tuple[str, ...]) -> bool:
    return bool(_vendor_pattern(keys).search(vendor))


_GATEWAY_SERVICE = re.compile(
    r"(?:^|:)(internetgatewaydevice|wanipconnection|wanpppconnection)(?::\d+)?$",
    re.IGNORECASE,
)


def _gateway_service(services: list[str], ssdp_server: str = "") -> str:
    for s in list(services) + ([ssdp_server] if ssdp_server else []):
        m = _GATEWAY_SERVICE.search((s or "").strip())
        if m:
            return {
                "internetgatewaydevice": "InternetGatewayDevice",
                "wanipconnection": "WANIPConnection",
                "wanpppconnection": "WANPPPConnection",
            }[m.group(1).lower()]
    return ""


def local_device_identity(vendor: str, iface: str = "") -> tuple[str, str, str]:
    """Return vendor, category and reason for the device running the app."""
    if not vendor or vendor in ("未知厂商", PRIVATE_MAC_LABEL):
        vendor = "本机"
    return vendor, "本机", f"本机 ({iface})，运行网剑的设备" if iface else "本机，运行网剑的设备"


def hostname_identity(hostname: str) -> tuple[str, str] | None:
    """Identify computers and mobile devices from distinctive hostname evidence."""
    full = (hostname or "").strip().lower()
    if not full:
        return None
    h = full.split(".")[0] if not re.fullmatch(r"\d+(\.\d+){3}", full) else ""
    if not h:
        return None
    tokens = [t for t in re.split(r"[^a-z0-9]+|[\u0080-\uffff]+", h) if t]

    computer = (
        any(k in h for k in (
            "macbook", "macmini", "mac-mini", "mac_mini", "mac mini",
            "macstudio", "mac-studio", "mac_studio", "mac studio",
            "macpro", "mac-pro", "imac", "thinkpad", "thinkbook", "matebook",
            "magicbook", "xiaomibook", "redmibook", "galaxybook", "surface-laptop",
            "surface-pro", "chromebook", "笔记本", "台式机",
        ))
        or any(
            t.startswith(("desktop", "laptop", "windows", "ubuntu", "debian", "fedora"))
            or t == "arch"
            or re.fullmatch(r"pc\d*", t)
            for t in tokens
        )
        or re.match(r"^win-[a-z0-9]+", h) is not None
    )
    if computer:
        return "电脑", f"电脑主机名({hostname})"

    # Explicit non-mobile products from brands that also make phones.
    other_product = any(
        k in h for k in (
            "router", "gateway", "mesh", "camera", "printer", "speaker", "vacuum",
            "purifier", "television", "airpurifier", "watch", "openwrt",
        )
    ) or any(t in ("tv", "box", "nas", "server", "ap", "hub", "plug", "lamp", "light") for t in tokens)

    mobile = (
        any(k in h for k in (
            "iphone", "ipad", "ipod", "android", "redmi", "xiaomi", "galaxy",
            "oneplus", "realme", "pixel", "手机", "平板",
        ))
        or re.match(r"^(huawei|honor|oppo|vivo|mi|poco|samsung|meizu|zte|moto|motorola)([-_ ]|$)", h) is not None
        or any(t.startswith(("oppo", "vivo")) for t in tokens)
        or re.match(r"^(oppo|vivo|huawei|honor)[a-z]*\d", h) is not None
        or h in ("huawei", "honor", "mi")
        or re.match(r"^sm-[a-z]\d", h) is not None
    )
    if mobile and not other_product:
        return "手机/平板", f"移动设备主机名({hostname})"
    return None


def classify_device(
    ip: str,
    mac: str,
    vendor: str,
    hostname: str,
    open_ports: list[int],
    services: list[str],
    ssdp_server: str = "",
    gateway_ip: str = "",
    netbios: bool = False,
) -> tuple[str, str]:
    """Classify a device and explain the evidence; generic web ports never imply a router."""
    v_low = (vendor or "").lower()
    h_low = (hostname or "").lower()
    svc_low = " ".join(services).lower() + " " + (ssdp_server or "").lower()
    pset = set(open_ports)
    web = [p for p in _WEB_PORTS if p in pset]

    def vm(*keys: str) -> bool:
        return _has_vendor(v_low, tuple(keys))

    # 1. Router / Gateway: default gateway or strong evidence only.
    if gateway_ip and ip == gateway_ip:
        return "路由器/网关", f"默认网关({ip})"
    gw_service = _gateway_service(services, ssdp_server)
    if gw_service:
        if vm("huawei"):
            return "路由器/网关", f"华为 + SSDP广播{gw_service}"
        return "路由器/网关", f"SSDP广播{gw_service}"

    host_tokens = [t for t in re.split(r"[^a-z0-9]+", h_low) if t]
    host_id = hostname_identity(hostname)

    # Huawei mesh/sub-routers retain router status based on DNS and management UI.
    if vm("huawei") and 53 in pset and web:
        return "路由器/网关", "华为 + DNS + 管理页面"

    # Distinct hostnames outrank randomized-MAC, vendor and generic service hints.
    if host_id and not vm("synology", "qnap", "hikvision", "dahua", "reolink"):
        return host_id

    # 2. Camera
    if 554 in pset or vm("hikvision", "dahua", "reolink", "axis") or "onvif" in svc_low:
        if 554 in pset:
            why = "开放RTSP(554)"
        elif "onvif" in svc_low:
            why = "ONVIF摄像头服务"
        else:
            why = f"摄像头厂商({vendor})"
        return "摄像头", why

    # 3. Printer
    for p in (9100, 631):
        if p in pset:
            return "打印机", f"打印端口({p})"
    if "_ipp._tcp" in svc_low or "_printer._tcp" in svc_low:
        return "打印机", "IPP/打印服务广播"
    if vm("canon", "epson", "brother") or "printer" in h_low:
        return "打印机", f"打印机厂商/主机名({vendor if vm('canon', 'epson', 'brother') else hostname})"

    # 4. NAS / Server with explicit identity
    if vm("synology", "qnap") or (5000 in pset and 5001 in pset):
        return "NAS/服务器", f"NAS特征({vendor})" if vm("synology", "qnap") else "开放DSM端口(5000/5001)"
    if any(t in ("nas", "server", "pve", "esxi", "proxmox") or t.endswith("server") for t in host_tokens) or re.match(r"^nas\d", h_low):
        return "NAS/服务器", f"主机名特征({hostname})"

    # 5. Secondary router: require all three signals.
    if 53 in pset and web and _has_vendor(v_low, _ROUTER_VENDORS):
        return "路由器/网关", f"{vendor}+DNS(53)+Web({web[0]})"

    if 22 in pset and (445 in pset or 80 in pset or 8080 in pset) and vm(
        "raspberry pi", "qemu", "vmware", "virtualbox", "hyper-v"
    ):
        return "NAS/服务器", f"{vendor} + SSH/服务端口"

    # 6. IoT
    if vm("espressif", "tuya", "lumi", "aqara", "bambu", "bambu lab", "philips hue", "sonos"):
        return "IoT", f"IoT厂商({vendor})"
    if 1883 in pset or "_hap._tcp" in svc_low or "_esphomelib._tcp" in svc_low or "esp32" in h_low or "bambu" in h_low:
        return "IoT", "智能家居/ESP协议特征"

    # 7. Explicit mobile devices
    if 62078 in pset or any(k in h_low for k in ("iphone", "ipad", "android", "redmi", "mi-", "huawei-", "oppo", "vivo", "oneplus", "galaxy")):
        why = "iOS同步端口(62078)" if 62078 in pset else f"移动设备主机名({hostname})"
        return "手机/平板", why

    # 8. Computer
    if netbios and hostname and not vm("espressif", "tuya", "lumi", "aqara", "sonos"):
        return "电脑", f"NetBIOS电脑名称({hostname})"
    computer_host = any(
        t.startswith(("macbook", "imac", "desktop", "laptop", "ubuntu", "debian", "fedora", "windows"))
        or t == "arch" or re.fullmatch(r"pc\d*", t)
        for t in host_tokens
    ) or h_low.startswith("win-")
    if 3389 in pset:
        return "电脑", "开放RDP(3389)"
    if 548 in pset or computer_host:
        return "电脑", "开放AFP(548)" if 548 in pset else f"电脑主机名({hostname})"

    private = is_randomized_mac(mac)
    if private:
        # Locally administered addresses are common on phones, tablets and modern laptops.
        if 445 in pset or 139 in pset or "_smb._tcp" in svc_low:
            return "电脑", "隐私MAC + 文件共享服务"
        if 22 in pset or "_ssh._tcp" in svc_low:
            return "NAS/服务器", "隐私MAC + SSH服务"
        if 53 in pset:
            return "NAS/服务器", "隐私MAC + DNS服务(53)"
        return "手机/平板", "随机隐私MAC，常见于手机/平板"

    if vm("oppo", "vivo", "oneplus"):
        return "手机/平板", f"手机厂商({vendor})"
    if vm("apple") and not (22 in pset or 445 in pset or 548 in pset):
        return "手机/平板", "Apple无线终端"

    if vm("dell", "hp", "hpe", "lenovo", "intel", "realtek", "microsoft", "apple") and (
        22 in pset or 445 in pset or "_smb._tcp" in svc_low or "_ssh._tcp" in svc_low or not pset
    ):
        return "电脑", f"PC厂商({vendor})"
    if vm("xiaomi", "huawei", "samsung") and not pset:
        return "手机/平板", f"移动/消费品牌({vendor})"

    if any(k in svc_low for k in ("mediarenderer", "_googlecast._tcp", "_airplay._tcp", "_raop._tcp")):
        return "IoT", "媒体/投屏服务广播"
    if vm("sony", "nintendo", "lg", "google", "amazon", "silicon laboratories", "nordic semiconductor", "bouffalo", "midea"):
        return "IoT", f"影音/智能终端({vendor})"

    # 9. Service-based fallbacks.
    if 53 in pset:
        return "NAS/服务器", "开放DNS(53)，非默认网关"
    if 22 in pset or 3306 in pset or 6379 in pset or "_ssh._tcp" in svc_low:
        ps = "/".join(str(p) for p in (22, 3306, 6379) if p in pset)
        return "NAS/服务器", f"服务器服务({ps})" if ps else "SSH服务广播"
    if 445 in pset or "_smb._tcp" in svc_low:
        return "NAS/服务器", "SMB文件共享服务"

    if web:
        ps = "/".join(str(p) for p in web[:2])
        if vm("xiaomi", "huawei", "samsung") or any(
            k in svc_low for k in ("_hap.", "wemo", "shelly", "zigbee", "hue")
        ):
            return "IoT", f"Web({ps}) + 智能设备线索"
        return "未知", f"仅发现Web服务({ps})，无法确定类型"
    if services or ssdp_server:
        if "mediaserver" in svc_low:
            return "NAS/服务器", "UPnP媒体服务器"
        return "未知", "仅发现通用服务，无法确定类型"
    return "未知", "暂未匹配到明确指纹"


MIN_DISCOVERY_S = 1.0


def scan_lan(
    iface_info: dict[str, Any],
    progress_cb: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    store: Any = None,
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
    started = time.monotonic()
    collector = DiscoveryCollector(local_ip=local_ip)
    threads = [
        threading.Thread(target=probe_mdns, kwargs={"timeout_s": 300.0, "collector": collector}, daemon=True),
        threading.Thread(target=probe_ssdp, kwargs={"timeout_s": 300.0, "collector": collector}, daemon=True),
    ]

    def stop_listeners() -> None:
        collector.stop_event.set()
        for t in threads:
            if t.is_alive():
                t.join(timeout=0.5)

    def cancelled() -> bool:
        return bool(cancel_event and cancel_event.is_set())

    try:
        for t in threads:
            t.start()

        # Phase 1: Concurrent ping/TCP sweep; discovery listens during this and later phases.
        done = 0
        total = max(1, len(hosts))
        with ThreadPoolExecutor(max_workers=40) as ex:
            futs = {ex.submit(_ping_one, ip): ip for ip in hosts if ip != local_ip}
            for fut in as_completed(futs):
                if cancelled():
                    break
                ip = futs[fut]
                done += 1
                try:
                    rtt = fut.result()
                    if rtt is not None:
                        rtts[ip] = rtt
                        collector.request_reverse(ip)
                except Exception:
                    pass
                if done % 16 == 0 or done == len(futs):
                    report(0.08 + 0.48 * (done / total), f"探活 {done}/{len(futs)} (发现 {len(rtts)})")

        if cancelled():
            return []

        # Phase 2: Read kernel ARP / neighbor table
        report(0.60, "读取邻居表(ARP)...")
        neigh = read_neighbor_table(iface=iface or None)
        md_initial, sd_initial = collector.snapshot()
        alive_ips: set[str] = set(rtts.keys()) | set(neigh.keys()) | set(md_initial.keys()) | set(sd_initial.keys())
        if local_ip:
            alive_ips.add(local_ip)
        if gateway_ip:
            alive_ips.add(gateway_ip)

        def in_subnet(ip: str) -> bool:
            try:
                return ipaddress.IPv4Address(ip) in net
            except (ValueError, UnboundLocalError):
                return False

        if hosts:
            alive_ips = {ip for ip in alive_ips if in_subnet(ip)}
        else:
            # Preserve the previous filtering behavior for invalid subnet input.
            try:
                check = ipaddress.IPv4Network(subnet_str, strict=False)
                alive_ips = {ip for ip in alive_ips if ipaddress.IPv4Address(ip) in check}
            except Exception:
                pass

        sorted_ips = sorted(alive_ips, key=lambda x: tuple(int(p) for p in x.split(".")))
        for ip in sorted_ips:
            if ip != local_ip:
                collector.request_reverse(ip)
        report(0.66, f"识别 {len(sorted_ips)} 台设备指纹...")

        # Phase 3: Collect hostnames and ports.
        def _enrich(ip: str) -> dict[str, Any]:
            mac = local_mac if ip == local_ip else neigh.get(ip, "")
            vendor = lookup_vendor(mac)
            hostname = collector.hostname(ip)
            hostname_source = "mdns" if hostname else ""
            if not hostname:
                try:
                    old_to = socket.getdefaulttimeout()
                    socket.setdefaulttimeout(0.35)
                    try:
                        hn, _, _ = socket.gethostbyaddr(ip)
                        if hn and hn != ip:
                            hostname = hn.rstrip(".")
                            hostname_source = "dns"
                    finally:
                        socket.setdefaulttimeout(old_to)
                except Exception:
                    pass
            if not hostname:
                hostname = collector.hostname(ip)
                if hostname:
                    hostname_source = "mdns"
            if not hostname and ip != local_ip:
                hostname = probe_netbios_name(ip)
                if hostname:
                    hostname_source = "netbios"
            if not hostname and ip == local_ip:
                hostname = socket.gethostname()
                hostname_source = "local"

            open_ports = probe_key_ports(ip) if not cancelled() else []
            return {
                "ip": ip,
                "mac": mac,
                "vendor": vendor,
                "hostname": hostname,
                "hostname_source": hostname_source,
                "rtt_ms": rtts.get(ip, 0.0 if ip == local_ip else None),
                "open_ports": open_ports,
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
                if not cancelled():
                    report(0.66 + 0.32 * (idx / max(1, len(sorted_ips))), f"识别指纹 {idx}/{len(sorted_ips)}")

        if cancelled():
            return []

        # Very small networks can finish almost immediately; give discovery a brief minimum window.
        remaining = MIN_DISCOVERY_S - (time.monotonic() - started)
        if remaining > 0 and hosts:
            if cancel_event is not None:
                cancel_event.wait(remaining)
            else:
                time.sleep(remaining)
        stop_listeners()
        if cancelled():
            return []

        # Phase 4: Use all replies received through the end of the scan.
        mdns_res, ssdp_res = collector.snapshot()
        seen = {d["ip"] for d in devices}
        for ip in sorted(set(mdns_res) | set(ssdp_res), key=lambda x: tuple(int(p) for p in x.split("."))):
            if ip not in seen and ip not in alive_ips and (not hosts or in_subnet(ip)):
                # A device that first appeared late is retained without starting another probe round.
                mac = neigh.get(ip, "")
                devices.append({
                    "ip": ip,
                    "mac": mac,
                    "vendor": lookup_vendor(mac),
                    "hostname": "",
                    "hostname_source": "",
                    "rtt_ms": None,
                    "open_ports": [],
                    "is_local": False,
                    "is_gateway": False,
                })

        now = time.time()
        cache = ensure_cache(store, now) if store is not None else None
        for d in devices:
            ip = d["ip"]
            md = mdns_res.get(ip, {})
            sd = ssdp_res.get(ip, {})
            hostname = d["hostname"]
            source = d["hostname_source"]
            if not hostname and md.get("hostname"):
                hostname = md["hostname"]
                source = "mdns"
            fresh = {
                "hostname": hostname,
                "hostname_source": source,
                "mdns_services": list(md.get("services", [])),
                "ssdp_services": list(sd.get("services", [])),
                "ssdp_server": sd.get("server", ""),
                "ssdp_location": sd.get("location", ""),
            }
            if cache is not None:
                ev = merge_evidence(cache, ip, d["mac"], fresh, now)
            else:
                ev = {
                    "hostname": hostname,
                    "hostname_source": source,
                    "services": order_services(fresh["mdns_services"] + fresh["ssdp_services"]),
                    "ssdp_server": fresh["ssdp_server"],
                    "ssdp_location": fresh["ssdp_location"],
                    "historical": [],
                }
            services = ev["services"]
            cat, reason = classify_device(
                ip=ip,
                mac=d["mac"],
                vendor=d["vendor"],
                hostname=ev["hostname"],
                open_ports=d["open_ports"],
                services=services,
                ssdp_server=ev["ssdp_server"],
                gateway_ip=gateway_ip,
                netbios=ev["hostname_source"] == "netbios",
            )
            if d["is_local"]:
                d["vendor"], cat, reason = local_device_identity(d["vendor"], iface)
            historical = list(ev["historical"])
            if historical:
                reason = "历史记录：" + reason
            d.update({
                "hostname": ev["hostname"],
                "hostname_source": ev["hostname_source"],
                "category": cat,
                "reason": reason,
                "services": services[:8],
                "ssdp_server": ev["ssdp_server"],
                "historical_evidence": historical,
            })
            if ev["ssdp_location"]:
                d["ssdp_location"] = ev["ssdp_location"]

        if cache is not None:
            prune(cache, now)

        devices.sort(key=lambda d: (not d.get("is_local", False), tuple(int(p) for p in d["ip"].split("."))))
        report(1.0, f"扫描完成，共 {len(devices)} 台设备")
        return devices
    finally:
        stop_listeners()
