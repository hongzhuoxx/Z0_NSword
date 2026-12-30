"""XDG-compliant local persistence for Z0_NetSword (~/.local/share/netsword)."""

from __future__ import annotations

import csv
import json
import os
import time
from pathlib import Path
from typing import Any


def get_data_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".local" / "share")
    d = base / "netsword"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_export_dir() -> Path:
    d = Path.home() / "netsword-exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


class Store:
    def __init__(self, data_dir: Path | None = None) -> None:
        self.dir = data_dir or get_data_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.dir / "state.json"
        self.scans_path = self.dir / "scans.json"
        self.state: dict[str, Any] = self._load_json(self.state_path, {
            "known_devices": {},
            "notes": {},
            "history": {
                "ping": ["192.168.1.1", "223.5.5.5", "1.1.1.1"],
                "port": ["192.168.1.1"],
                "tcp_host": ["127.0.0.1"],
                "tcp_port": ["8080", "9000"],
                "http_url": ["https://httpbin.org/get", "http://192.168.1.1/"],
                "dns": ["example.com", "github.com", "baidu.com"],
                "trace": ["223.5.5.5", "1.1.1.1"],
                "modbus_host": ["192.168.1.10", "127.0.0.1"],
                "s7_host": ["192.168.0.1", "127.0.0.1"],
                "serial_tx": ["AT", "AT+GMR", "hello"],
            },
            "http_favorites": [
                {"name": "网关首页", "method": "GET", "url": "http://192.168.1.1/", "headers": "", "body": ""},
                {"name": "HTTPBin测试", "method": "GET", "url": "https://httpbin.org/get", "headers": "", "body": ""},
            ],
            "modbus": {
                "host": "192.168.1.10",
                "port": 502,
                "unit_id": 1,
                "byte_order": "ABCD",
                "readonly_lock": True,
                "points": [
                    {"name": "运行状态", "fc": 1, "address": 0, "dtype": "BOOL", "count": 1, "byte_order": "ABCD"},
                    {"name": "电机转速", "fc": 3, "address": 0, "dtype": "UINT16", "count": 1, "byte_order": "ABCD"},
                    {"name": "温度值", "fc": 3, "address": 2, "dtype": "FLOAT32", "count": 2, "byte_order": "ABCD"},
                ],
            },
            "s7": {
                "host": "192.168.0.1",
                "port": 102,
                "model": "S7-1200/1500",
                "rack": 0,
                "slot": 1,
                "readonly_lock": True,
                "points": [
                    {"name": "启动位", "address": "DB1.DBX0.0", "dtype": "BOOL", "length": 1},
                    {"name": "设定值", "address": "DB1.DBW2", "dtype": "INT", "length": 2},
                    {"name": "实时温度", "address": "DB1.DBD4", "dtype": "REAL", "length": 4},
                    {"name": "标志字", "address": "MW10", "dtype": "INT", "length": 2},
                ],
            },
            "serial": {
                "port": "",
                "baudrate": 115200,
                "databits": 8,
                "parity": "N",
                "stopbits": 1,
                "hex_mode": False,
                "line_ending": "crlf",
                "show_ts": True,
                "quick_cmds": [
                    {"name": "AT测试", "data": "AT", "is_hex": False, "line_ending": "crlf"},
                    {"name": "固件版本", "data": "AT+GMR", "is_hex": False, "line_ending": "crlf"},
                    {"name": "ModbusRTU读", "data": "01 03 00 00 00 02 C4 0B", "is_hex": True, "line_ending": "none"},
                ],
            },
        })
        self.scans: list[dict[str, Any]] = self._load_json(self.scans_path, [])
        self._refresh_saved_identification()

    def _refresh_saved_identification(self) -> None:
        """Apply the current vendor database and classifier to scans saved by older versions."""
        legacy = [sc for sc in self.scans if isinstance(sc, dict) and sc.get("identification_version") != 3]
        if legacy:
            from .discovery import classify_device, local_device_identity
            from .oui import lookup_vendor

            cache: dict[str, str] = {}

            def vendor_for(d: dict[str, Any]) -> str:
                mac = d.get("mac") or ""
                if not mac:
                    return d.get("vendor") or "未知厂商"
                if mac not in cache:
                    cache[mac] = lookup_vendor(mac)
                return cache[mac]

            for sc in legacy:
                devices = sc.get("devices", [])
                gateway = next((d.get("ip", "") for d in devices if isinstance(d, dict) and d.get("is_gateway")), "")
                for d in devices:
                    if not isinstance(d, dict) or ("reason" not in d and "open_ports" not in d):
                        continue
                    d["vendor"] = vendor_for(d)
                    d["category"], d["reason"] = classify_device(
                        ip=d.get("ip", ""),
                        mac=d.get("mac") or "",
                        vendor=d["vendor"],
                        hostname=d.get("hostname") or "",
                        open_ports=d.get("open_ports") or [],
                        services=d.get("services") or [],
                        ssdp_server=d.get("ssdp_server") or "",
                        gateway_ip=gateway,
                        netbios=d.get("hostname_source") == "netbios",
                    )
                    if d.get("is_local"):
                        d["vendor"], d["category"], d["reason"] = local_device_identity(d["vendor"], sc.get("iface", ""))
                sc["devices"] = sorted(devices, key=lambda d: not (isinstance(d, dict) and d.get("is_local")))
                sc["identification_version"] = 3
            if self.scans:
                latest = self.scans[-1]
                if isinstance(latest, dict):
                    known = self.state.get("known_devices", {})
                    for d in latest.get("devices", []):
                        if isinstance(d, dict):
                            k = known.get(self.device_key(d))
                            if isinstance(k, dict):
                                k["vendor"] = d.get("vendor", k.get("vendor", ""))
                                k["category"] = d.get("category", k.get("category", "未知"))

    @staticmethod
    def _load_json(path: Path, default: Any) -> Any:
        try:
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(default, dict) and isinstance(data, dict):
                    merged = dict(default)
                    merged.update(data)
                    return merged
                if isinstance(default, list) and isinstance(data, list):
                    return data
        except Exception:
            pass
        return json.loads(json.dumps(default))

    def _save_json(self, path: Path, data: Any) -> None:
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)

    def save(self) -> None:
        self._save_json(self.state_path, self.state)
        self._save_json(self.scans_path, self.scans[-30:])

    def device_key(self, dev: dict[str, Any]) -> str:
        mac = (dev.get("mac") or "").strip().lower()
        if mac and mac != "00:00:00:00:00:00":
            return mac
        return (dev.get("ip") or "").strip()

    def get_note(self, dev: dict[str, Any]) -> str:
        notes = self.state.get("notes", {})
        k = self.device_key(dev)
        return notes.get(k, "") or notes.get(dev.get("ip", ""), "")

    def set_note(self, key: str, note: str) -> None:
        notes = self.state.setdefault("notes", {})
        note = note.strip()
        if note:
            notes[key.lower()] = note
        else:
            notes.pop(key.lower(), None)
        self.save()

    def record_scan(self, iface: str, subnet: str, devices: list[dict[str, Any]]) -> dict[str, Any]:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        known = self.state.setdefault("known_devices", {})
        has_prev = len(known) > 0

        enriched: list[dict[str, Any]] = []
        for raw in devices:
            d = dict(raw)
            k = self.device_key(d)
            d["key"] = k
            d["is_new"] = has_prev and (k not in known)
            d["note"] = self.get_note(d)
            enriched.append(d)

        for d in enriched:
            k = d["key"]
            if not k:
                continue
            prev = known.get(k, {})
            known[k] = {
                "first_seen": prev.get("first_seen", now),
                "last_seen": now,
                "ip": d.get("ip", ""),
                "mac": d.get("mac", ""),
                "hostname": d.get("hostname", ""),
                "vendor": d.get("vendor", ""),
                "category": d.get("category", "未知"),
            }

        scan_rec = {
            "timestamp": now,
            "iface": iface,
            "subnet": subnet,
            "count": len(enriched),
            "new_count": sum(1 for d in enriched if d.get("is_new")),
            "devices": enriched,
            "identification_version": 3,
        }
        self.scans.append(scan_rec)
        if len(self.scans) > 30:
            self.scans = self.scans[-30:]
        self.save()
        return scan_rec

    def diff_latest_vs_previous(self) -> dict[str, Any]:
        if len(self.scans) < 2:
            latest = self.scans[-1] if self.scans else None
            return {
                "has_prev": False,
                "latest_ts": latest["timestamp"] if latest else "",
                "prev_ts": "",
                "added": [],
                "offline": [],
                "unchanged": len(latest["devices"]) if latest else 0,
            }
        latest = self.scans[-1]
        prev = self.scans[-2]
        for s in reversed(self.scans[:-1]):
            if s.get("subnet") == latest.get("subnet"):
                prev = s
                break

        latest_map = {self.device_key(d): d for d in latest.get("devices", [])}
        prev_map = {self.device_key(d): d for d in prev.get("devices", [])}
        added = [d for k, d in latest_map.items() if k not in prev_map]
        offline = [d for k, d in prev_map.items() if k not in latest_map]
        unchanged = sum(1 for k in latest_map if k in prev_map)
        return {
            "has_prev": True,
            "latest_ts": latest.get("timestamp", ""),
            "prev_ts": prev.get("timestamp", ""),
            "added": added,
            "offline": offline,
            "unchanged": unchanged,
        }

    def get_history(self, key: str) -> list[str]:
        return list(self.state.setdefault("history", {}).get(key, []))

    def add_history(self, key: str, value: str, max_items: int = 20) -> None:
        val = value.strip()
        if not val:
            return
        hist = self.state.setdefault("history", {}).setdefault(key, [])
        if val in hist:
            hist.remove(val)
        hist.insert(0, val)
        if len(hist) > max_items:
            del hist[max_items:]
        self.save()

    def get_http_favorites(self) -> list[dict[str, str]]:
        return list(self.state.setdefault("http_favorites", []))

    def add_http_favorite(self, name: str, method: str, url: str, headers: str = "", body: str = "") -> None:
        favs = self.state.setdefault("http_favorites", [])
        favs = [f for f in favs if not (f.get("url") == url and f.get("method") == method)]
        favs.insert(0, {
            "name": name.strip() or url[:24],
            "method": method.upper(),
            "url": url.strip(),
            "headers": headers,
            "body": body,
        })
        self.state["http_favorites"] = favs[:30]
        self.save()

    def delete_http_favorite(self, index: int) -> None:
        favs = self.state.setdefault("http_favorites", [])
        if 0 <= index < len(favs):
            favs.pop(index)
            self.save()

    def export_scan(self, fmt: str = "json", scan: dict[str, Any] | None = None, out_dir: Path | None = None) -> Path:
        target = scan or (self.scans[-1] if self.scans else {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "devices": []})
        export_dir = out_dir or get_export_dir()
        export_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        if fmt.lower() == "csv":
            path = export_dir / f"netsword_scan_{stamp}.csv"
            fields = ["ip", "mac", "vendor", "hostname", "category", "reason", "rtt_ms", "open_ports", "services", "is_new", "note"]
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                for d in target.get("devices", []):
                    w.writerow({
                        "ip": d.get("ip", ""),
                        "mac": d.get("mac", ""),
                        "vendor": d.get("vendor", ""),
                        "hostname": d.get("hostname", ""),
                        "category": d.get("category", ""),
                        "reason": d.get("reason", ""),
                        "rtt_ms": d.get("rtt_ms", ""),
                        "open_ports": ",".join(str(p) for p in d.get("open_ports", [])),
                        "services": "; ".join(d.get("services", [])),
                        "is_new": "1" if d.get("is_new") else "0",
                        "note": d.get("note", ""),
                    })
            return path
        else:
            path = export_dir / f"netsword_scan_{stamp}.json"
            with open(path, "w", encoding="utf-8") as f:
                json.dump(target, f, ensure_ascii=False, indent=2)
            return path

    # ------------------------------------------------------------------
    # Modbus TCP / Siemens S7 / Serial persistence
    # ------------------------------------------------------------------
    def get_modbus(self) -> dict[str, Any]:
        mb = self.state.setdefault("modbus", {})
        mb.setdefault("host", "192.168.1.10")
        mb.setdefault("port", 502)
        mb.setdefault("unit_id", 1)
        mb.setdefault("byte_order", "ABCD")
        mb.setdefault("readonly_lock", True)
        mb.setdefault("points", [])
        return mb

    def save_modbus(self, cfg: dict[str, Any]) -> dict[str, Any]:
        mb = self.get_modbus()
        for k in ("host", "port", "unit_id", "byte_order", "readonly_lock", "points"):
            if k in cfg:
                mb[k] = cfg[k]
        self.save()
        return mb

    def get_s7(self) -> dict[str, Any]:
        s7 = self.state.setdefault("s7", {})
        s7.setdefault("host", "192.168.0.1")
        s7.setdefault("port", 102)
        s7.setdefault("model", "S7-1200/1500")
        s7.setdefault("rack", 0)
        s7.setdefault("slot", 1)
        s7.setdefault("readonly_lock", True)
        s7.setdefault("points", [])
        return s7

    def save_s7(self, cfg: dict[str, Any]) -> dict[str, Any]:
        s7 = self.get_s7()
        for k in ("host", "port", "model", "rack", "slot", "readonly_lock", "points"):
            if k in cfg:
                s7[k] = cfg[k]
        self.save()
        return s7

    def get_serial(self) -> dict[str, Any]:
        sr = self.state.setdefault("serial", {})
        sr.setdefault("port", "")
        sr.setdefault("baudrate", 115200)
        sr.setdefault("databits", 8)
        sr.setdefault("parity", "N")
        sr.setdefault("stopbits", 1)
        sr.setdefault("hex_mode", False)
        sr.setdefault("line_ending", "crlf")
        sr.setdefault("show_ts", True)
        sr.setdefault("quick_cmds", [])
        return sr

    def save_serial(self, cfg: dict[str, Any]) -> dict[str, Any]:
        sr = self.get_serial()
        for k in ("port", "baudrate", "databits", "parity", "stopbits", "hex_mode", "line_ending", "show_ts", "quick_cmds"):
            if k in cfg:
                sr[k] = cfg[k]
        self.save()
        return sr
