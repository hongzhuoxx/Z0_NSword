"""Read-only, non-root Wi-Fi analyzer using NetworkManager, iw and /proc."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .oui import lookup_vendor, normalize_mac

WIFI_FIELDS = "IN-USE,SSID,BSSID,CHAN,FREQ,SIGNAL,SECURITY"
CHANNELS_24 = list(range(1, 14))
CHANNELS_5_NON_DFS = [36, 40, 44, 48, 149, 153, 157, 161, 165]
CHANNELS_5 = CHANNELS_5_NON_DFS[:4] + [52, 56, 60, 64] + list(range(100, 145, 4)) + CHANNELS_5_NON_DFS[4:]


def split_nmcli(line: str) -> list[str]:
    """Split terse nmcli output, unescaping backslash-escaped colons and backslashes."""
    fields: list[str] = []
    cur: list[str] = []
    escaped = False
    for ch in line.rstrip("\r\n"):
        if escaped:
            cur.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if escaped:
        cur.append("\\")
    fields.append("".join(cur))
    return fields


def _number(text: str) -> int:
    m = re.search(r"-?\d+", text or "")
    return int(m.group()) if m else 0


def freq_to_band(freq: int, channel: int = 0) -> str:
    if 2400 <= freq < 2500:
        return "2.4 GHz"
    if 4900 <= freq < 5925:
        return "5 GHz"
    if 5925 <= freq <= 7125:
        return "6 GHz"
    if not freq and channel:
        return "2.4 GHz" if channel <= 14 else "5 GHz"
    return "未知"


def freq_to_channel(freq: int) -> int:
    if freq == 2484:
        return 14
    if 2412 <= freq <= 2472:
        return (freq - 2407) // 5
    if 4900 <= freq < 5925:
        return (freq - 5000) // 5
    if freq == 5935:
        return 2
    if 5955 <= freq <= 7115:
        return (freq - 5950) // 5
    return 0


def percent_to_dbm(pct: int) -> int:
    """Estimate dBm from NetworkManager quality (0% = -100, 100% = -50 dBm)."""
    return int(round(max(0, min(100, pct)) / 2.0 - 100))


def dbm_to_percent(dbm: int) -> int:
    return max(0, min(100, int(round((dbm + 100) * 2))))


def security_label(security: str) -> str:
    s = (security or "").strip()
    if not s or s in ("--", "NONE", "none"):
        return "开放"
    if "OWE" in s.upper().split():
        return s
    return s.replace("802.1X", "企业")


def parse_nmcli_wifi(text: str) -> list[dict[str, Any]]:
    aps: dict[tuple[str, str, str], dict[str, Any]] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        f = split_nmcli(line)
        if len(f) != 7:
            continue
        in_use, ssid, bssid, chan, freq, signal, security = f
        bssid = normalize_mac(bssid) if bssid else ""
        channel = _number(chan)
        frequency = _number(freq)
        if not channel and frequency:
            channel = freq_to_channel(frequency)
        pct = max(0, min(100, _number(signal)))
        ap = {
            "ssid": ssid or "隐藏网络",
            "hidden": not ssid,
            "bssid": bssid,
            "vendor": lookup_vendor(bssid),
            "channel": channel,
            "freq": frequency,
            "band": freq_to_band(frequency, channel),
            "signal": pct,
            "dbm": percent_to_dbm(pct),
            "dbm_estimated": True,
            "security": security_label(security),
            "open": not security.strip() or security.strip() == "--",
            "connected": in_use.strip() in ("*", "yes"),
        }
        key = (bssid, ap["band"], str(channel)) if bssid else (ssid, ap["band"], str(channel))
        old = aps.get(key)
        if old is None:
            aps[key] = ap
        else:
            connected = old["connected"] or ap["connected"]
            if ap["signal"] > old["signal"]:
                aps[key] = ap
            aps[key]["connected"] = connected
    return list(aps.values())


def sort_aps(aps: list[dict[str, Any]], mode: str = "signal") -> list[dict[str, Any]]:
    if mode == "channel":
        bands = {"2.4 GHz": 0, "5 GHz": 1, "6 GHz": 2}
        return sorted(aps, key=lambda a: (bands.get(a["band"], 3), a["channel"], -a["signal"]))
    return sorted(aps, key=lambda a: (-a["signal"], a["channel"], a["ssid"]))


def calculate_congestion(aps: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for band, base in (("2.4 GHz", CHANNELS_24), ("5 GHz", CHANNELS_5)):
        relevant = [a for a in aps if a.get("band") == band and a.get("channel")]
        channels = sorted(set(base) | {int(a["channel"]) for a in relevant})
        rows = []
        for ch in channels:
            score = 0.0
            count = 0
            for a in relevant:
                other = int(a["channel"])
                if other == ch:
                    count += 1
                dist = abs(other - ch)
                if band == "2.4 GHz":
                    overlap = max(0.0, 1.0 - dist / 5.0)
                else:
                    overlap = 1.0 if dist == 0 else 0.0
                if overlap:
                    strength = 0.2 + 0.8 * max(0, min(100, int(a.get("signal", 0)))) / 100.0
                    score += overlap * strength
            rows.append({
                "channel": ch,
                "count": count,
                "score": round(score, 2),
                "dfs": band == "5 GHz" and 52 <= ch <= 144,
            })
        candidates = [1, 6, 11] if band == "2.4 GHz" else CHANNELS_5_NON_DFS
        by_ch = {r["channel"]: r for r in rows}
        best = min(candidates, key=lambda c: (by_ch[c]["score"], by_ch[c]["count"], candidates.index(c)))
        result[band] = {
            "channels": rows,
            "recommended": best,
            "ap_count": len(relevant),
            "recommended_candidates": candidates,
        }
    return result


def parse_iw_link(text: str) -> dict[str, Any]:
    m = re.search(r"Connected to\s+([0-9a-fA-F:]{17})(?:\s+\(on\s+([^)]+)\))?", text)
    if not m:
        return {"connected": False}
    out: dict[str, Any] = {"connected": True, "bssid": normalize_mac(m.group(1))}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("SSID:"):
            out["ssid"] = line[5:].lstrip(" ")
        elif line.startswith("freq:"):
            freq = _number(line[5:])
            out["freq"] = freq
            out["channel"] = freq_to_channel(freq)
            out["band"] = freq_to_band(freq)
        elif line.startswith("signal:"):
            sm = re.search(r"(-?\d+)\s*dBm", line)
            if sm:
                out["dbm"] = int(sm.group(1))
        elif line.startswith("tx bitrate:"):
            out["bitrate"] = line.split(":", 1)[1].strip().split(" MCS")[0]
    return out


def parse_proc_wireless(text: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        parts = rest.split()
        if len(parts) < 3:
            continue
        try:
            quality = float(parts[1].rstrip("."))
            level = float(parts[2].rstrip("."))
        except ValueError:
            continue
        if level > 127 and level <= 255:
            level -= 256
        # Zero / positive readings do not represent a usable received signal.
        if level < 0 and level >= -127:
            dbm = int(round(level))
            out[name.strip()] = {"dbm": dbm, "quality": quality, "signal": dbm_to_percent(dbm)}
    return out


def list_wifi_interfaces(sys_root: str = "/sys/class/net") -> list[str]:
    found: list[str] = []
    try:
        for p in sorted(Path(sys_root).iterdir()):
            if (p / "wireless").exists() or (p / "phy80211").exists():
                found.append(p.name)
    except OSError:
        pass
    return found


class WifiAnalyzer:
    def __init__(self, view_active: Callable[[], bool] | None = None) -> None:
        self.view_active = view_active or (lambda: False)
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self._procs: set[subprocess.Popen[str]] = set()
        self._thread: threading.Thread | None = None
        self._web_until = 0.0
        self._scanning = False
        self._scanned = False
        self._scan_time = 0.0
        self._aps: list[dict[str, Any]] = []
        self._congestion = calculate_congestion([])
        self._status = "尚未扫描"
        self._updated = ""
        self._live: dict[str, Any] = {"connected": False, "message": "尚未读取信号"}
        self._history: list[dict[str, Any]] = []
        self._interfaces: list[str] = []
        self._iface = ""
        self._last_live = 0.0

    def _cmd(self, args: list[str], timeout: float = 4.0) -> tuple[int, str, str]:
        if self._closed.is_set():
            return 1, "", "应用已退出"
        env = dict(os.environ)
        env["LC_ALL"] = "C"
        proc = None
        try:
            with self._lock:
                if self._closed.is_set():
                    return 1, "", "应用已退出"
                proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", env=env)
                self._procs.add(proc)
            try:
                out, err = proc.communicate(timeout=timeout)
                return proc.returncode, out, err
            except subprocess.TimeoutExpired:
                proc.kill()
                out, err = proc.communicate()
                return 124, out, "命令超时"
        except OSError as e:
            return 127, "", str(e)
        finally:
            if proc is not None:
                with self._lock:
                    self._procs.discard(proc)

    def _detect_interfaces(self) -> list[str]:
        found = list_wifi_interfaces()
        if not found and shutil.which("nmcli"):
            rc, out, _ = self._cmd(["nmcli", "-t", "-f", "DEVICE,TYPE", "dev", "status"])
            if rc == 0:
                for line in out.splitlines():
                    f = split_nmcli(line)
                    if len(f) == 2 and f[1] == "wifi":
                        found.append(f[0])
        return found

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._closed.is_set():
                return
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._live_loop, daemon=True)
                self._thread.start()

    def activate(self, web: bool = False) -> None:
        if self._closed.is_set():
            return
        if web:
            self._web_until = time.monotonic() + 3.0
        self._ensure_thread()
        with self._lock:
            need = not self._scanned and not self._scanning
        if need:
            self.start_scan()

    def start_scan(self) -> bool:
        with self._lock:
            if self._closed.is_set() or self._scanning:
                return False
            self._scanning = True
            self._status = "正在扫描附近的 Wi-Fi..."
        threading.Thread(target=self._scan_worker, daemon=True).start()
        return True

    def _scan_worker(self) -> None:
        try:
            if not shutil.which("nmcli"):
                ifaces = list_wifi_interfaces()
                self._set_status("未找到 nmcli，请安装 NetworkManager" if ifaces else "未检测到 Wi-Fi 网卡", [])
                return
            ifaces = self._detect_interfaces()
            if not ifaces:
                self._set_status("未检测到 Wi-Fi 网卡", [])
                return

            current = ""
            with self._lock:
                current = self._live.get("iface", "") if self._live.get("connected") else ""
            iface = current if current in ifaces else ifaces[0]
            status = "扫描完成"
            rc, out, err = self._cmd(["nmcli", "dev", "wifi", "rescan", "ifname", iface], timeout=5.0)
            if self._closed.is_set():
                return
            if rc == 0:
                # NetworkManager performs the rescan asynchronously.
                if self._closed.wait(3.0):
                    return
            else:
                detail = (err or out).lower()
                if any(k in detail for k in ("not authorized", "not authorised", "permission", "denied", "insufficient privileges", "privilege", "not allowed")):
                    status = "无重新扫描权限，显示系统缓存"
                elif "not allowed immediately" in detail or "scanning not allowed" in detail or "request scan rejected" in detail:
                    status = "扫描过于频繁，显示系统缓存"
                else:
                    status = "未能重新扫描，显示系统缓存"

            all_aps: list[dict[str, Any]] = []
            errors: list[str] = []
            success = False
            for dev in ifaces:
                rc2, out2, err2 = self._cmd(
                    ["nmcli", "-t", "-f", WIFI_FIELDS, "dev", "wifi", "list", "--rescan", "no", "ifname", dev],
                    timeout=5.0,
                )
                if rc2 == 0:
                    success = True
                    all_aps.extend(parse_nmcli_wifi(out2))
                else:
                    errors.append((err2 or out2).strip())
            if self._closed.is_set():
                return
            if not success:
                err_text = errors[0] if errors else ""
                with self._lock:
                    self._status = "读取 Wi-Fi 失败：" + (err_text[:80] or "未知错误")
                return
            # Combine duplicate APs if the device has more than one wireless interface.
            unique: dict[tuple[Any, ...], dict[str, Any]] = {}
            for a in all_aps:
                k = (a["bssid"], a["band"], a["channel"], a["ssid"] if not a["bssid"] else "")
                if k not in unique:
                    unique[k] = a
                else:
                    a["connected"] = a["connected"] or unique[k]["connected"]
                    if a["signal"] >= unique[k]["signal"]:
                        unique[k] = a
                    else:
                        unique[k]["connected"] = a["connected"]
            all_aps = list(unique.values())
            if not all_aps and status == "扫描完成":
                status = "未发现 Wi-Fi 网络（请检查无线是否开启）"
            with self._lock:
                self._aps = all_aps
                self._congestion = calculate_congestion(all_aps)
                self._interfaces = ifaces
                self._iface = iface
                self._status = status
                self._updated = time.strftime("%H:%M:%S")
        except Exception as e:
            with self._lock:
                self._status = f"Wi-Fi 扫描失败：{e}"
        finally:
            with self._lock:
                self._scanning = False
                self._scanned = True
                self._scan_time = time.monotonic()

    def _set_status(self, status: str, aps: list[dict[str, Any]]) -> None:
        with self._lock:
            self._status = status
            self._aps = aps
            self._congestion = calculate_congestion(aps)

    def _read_live(self) -> dict[str, Any]:
        ifaces = list_wifi_interfaces()
        if not ifaces:
            with self._lock:
                ifaces = list(self._interfaces)
        try:
            proc = parse_proc_wireless(Path("/proc/net/wireless").read_text(encoding="utf-8", errors="replace"))
        except OSError:
            proc = {}
        if not ifaces:
            ifaces = list(proc.keys())
        with self._lock:
            aps = [dict(a) for a in self._aps]
        marked = next((a for a in aps if a.get("connected")), None)
        if not ifaces:
            return {"connected": False, "message": "未检测到 Wi-Fi 网卡"}

        have_iw = bool(shutil.which("iw"))
        iw_disconnected = False
        for iface in ifaces:
            link: dict[str, Any] = {}
            if have_iw:
                rc, out, _ = self._cmd(["iw", "dev", iface, "link"], timeout=2.0)
                if rc == 0:
                    link = parse_iw_link(out)
                    if not link.get("connected"):
                        iw_disconnected = True
                        continue
            if link.get("connected"):
                ap = next((a for a in aps if a["bssid"] == link.get("bssid")), None)
                if ap is None:
                    ap = {}
                result = {
                    "connected": True,
                    "iface": iface,
                    "bssid": link.get("bssid", ""),
                    "ssid": link.get("ssid") or ap.get("ssid") or "隐藏网络",
                    "channel": link.get("channel") or ap.get("channel", 0),
                    "band": link.get("band") or ap.get("band", ""),
                    "security": ap.get("security", ""),
                    "bitrate": link.get("bitrate", ""),
                }
                if "dbm" in link:
                    result.update(dbm=link["dbm"], signal=dbm_to_percent(link["dbm"]), estimated=False, source="iw")
                elif iface in proc:
                    result.update(dbm=proc[iface]["dbm"], signal=proc[iface]["signal"], estimated=False, source="/proc/net/wireless")
                elif ap:
                    result.update(dbm=ap["dbm"], signal=ap["signal"], estimated=True, source="NetworkManager缓存")
                else:
                    result.update(dbm=None, signal=0, estimated=False, source="")
                result["vendor"] = lookup_vendor(result["bssid"])
                return result

        if iw_disconnected:
            return {"connected": False, "message": "当前未连接 Wi-Fi"}

        # Fallback when iw is unavailable or cannot read the link.
        for iface in ifaces:
            try:
                state = (Path("/sys/class/net") / iface / "operstate").read_text().strip()
            except OSError:
                state = ""
            if iface in proc and (marked is not None or state == "up"):
                ap = marked or {}
                bssid = ap.get("bssid", "")
                return {
                    "connected": True,
                    "iface": iface,
                    "bssid": bssid,
                    "ssid": ap.get("ssid") or iface,
                    "channel": ap.get("channel", 0),
                    "band": ap.get("band", ""),
                    "security": ap.get("security", ""),
                    "vendor": lookup_vendor(bssid) if bssid else "",
                    "dbm": proc[iface]["dbm"],
                    "signal": proc[iface]["signal"],
                    "estimated": False,
                    "source": "/proc/net/wireless",
                    "bitrate": "",
                }
        if marked:
            # Refresh association using a cached NetworkManager query only.
            for iface in ifaces:
                rc, out, _ = self._cmd(
                    ["nmcli", "-t", "-f", "GENERAL.STATE", "dev", "show", iface], timeout=2.0
                )
                if rc == 0 and out.strip().split(":", 1)[-1].startswith("100"):
                    return {
                        "connected": True, "iface": iface, "bssid": marked["bssid"],
                        "ssid": marked["ssid"], "channel": marked["channel"], "band": marked["band"],
                        "security": marked["security"], "vendor": marked["vendor"],
                        "dbm": marked["dbm"], "signal": marked["signal"], "estimated": True,
                        "source": "NetworkManager缓存", "bitrate": "",
                    }
        return {"connected": False, "message": "当前未连接 Wi-Fi"}

    def _live_loop(self) -> None:
        idle_since = time.monotonic()
        while not self._closed.is_set():
            now = time.monotonic()
            if self.view_active() or now < self._web_until:
                idle_since = now
                try:
                    live = self._read_live()
                except Exception as e:
                    live = {"connected": False, "message": f"读取信号失败：{e}"}
                with self._lock:
                    old_id = (self._live.get("connected"), self._live.get("bssid"), self._live.get("ssid"))
                    new_id = (live.get("connected"), live.get("bssid"), live.get("ssid"))
                    if old_id != new_id:
                        self._history = []
                    self._live = live
                    self._last_live = time.monotonic()
                    if live.get("connected"):
                        self._history.append({"time": time.strftime("%H:%M:%S"), "dbm": live.get("dbm")})
                        self._history = self._history[-60:]
            elif now - idle_since > 3.0:
                with self._lock:
                    # Avoid losing a concurrent activation.
                    if not self.view_active() and time.monotonic() >= self._web_until:
                        self._thread = None
                        return
            self._closed.wait(1.0)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            live = dict(self._live)
            aps = [dict(a) for a in self._aps]
            fresh = self._last_live and time.monotonic() - self._last_live < 5.0
            if fresh:
                for a in aps:
                    if live.get("connected") and live.get("bssid"):
                        a["connected"] = a["bssid"] == live["bssid"]
                    elif not live.get("connected") and live.get("message") == "当前未连接 Wi-Fi":
                        a["connected"] = False
                    if a["connected"] and live.get("dbm") is not None and not live.get("estimated"):
                        a["dbm"] = live["dbm"]
                        a["signal"] = live["signal"]
                        a["dbm_estimated"] = False
            return {
                "scanning": self._scanning,
                "scanned": self._scanned,
                "status": self._status,
                "updated": self._updated,
                "iface": live.get("iface") or self._iface,
                "aps": sort_aps(aps),
                "congestion": self._congestion,
                "live": live,
                "history": [dict(h) for h in self._history],
            }

    def close(self) -> None:
        self._closed.set()
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            try:
                p.kill()
            except OSError:
                pass
