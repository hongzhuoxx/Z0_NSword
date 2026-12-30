"""Network configuration backend for Z0_NetSword (网剑): nmcli wrapper, validation, IP presets.

Pure Python, no root: NetworkManager authorises changes through polkit. The
package installs a scoped polkit rule (via DEBIAN/postinst) so members of the
netdev/sudo groups may modify NetworkManager connections.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable

from .storage import get_data_dir

Runner = Callable[[list[str]], tuple[int, str, str]]

NM_ENV = {"LC_ALL": "C", "LANG": "C"}

TYPE_ZH = {
    "ethernet": "有线",
    "802-3-ethernet": "有线",
    "wifi": "Wi-Fi",
    "802-11-wireless": "Wi-Fi",
}
SUPPORTED_DEV_TYPES = {"ethernet", "wifi"}
SUPPORTED_CON_TYPES = {"ethernet", "802-3-ethernet", "wifi", "802-11-wireless"}

BUILTIN_PRESETS: list[dict[str, Any]] = [
    {"name": "自动 DHCP", "mode": "auto", "ip": "", "prefix": None, "gateway": "", "dns": [], "builtin": True},
    {"name": "PLC 常用 192.168.0.200/24", "mode": "manual", "ip": "192.168.0.200", "prefix": 24, "gateway": "", "dns": [], "builtin": True},
    {"name": "工控常用 192.168.1.200/24", "mode": "manual", "ip": "192.168.1.200", "prefix": 24, "gateway": "", "dns": [], "builtin": True},
]


# ----------------------------------------------------------------------
# Validation helpers
# ----------------------------------------------------------------------
class ConfigError(ValueError):
    """Validation error carrying a Chinese message."""


def is_valid_ipv4(text: str) -> bool:
    s = (text or "").strip()
    if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", s):
        return False
    try:
        ipaddress.IPv4Address(s)
        return True
    except ValueError:
        return False


def prefix_to_mask(prefix: int) -> str:
    if not isinstance(prefix, int) or prefix < 0 or prefix > 32:
        raise ConfigError("前缀长度必须在 0–32 之间")
    bits = (0xFFFFFFFF << (32 - prefix)) & 0xFFFFFFFF if prefix else 0
    return ".".join(str((bits >> shift) & 0xFF) for shift in (24, 16, 8, 0))


def mask_to_prefix(mask: str) -> int:
    """Dotted mask -> prefix. Raises ConfigError for invalid / non-contiguous masks."""
    s = (mask or "").strip()
    if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", s):
        raise ConfigError(f"子网掩码格式错误: {s or '(空)'}")
    parts = [int(p) for p in s.split(".")]
    if any(p > 255 for p in parts):
        raise ConfigError(f"子网掩码超出范围: {s}")
    bits = (parts[0] << 24) | (parts[1] << 16) | (parts[2] << 8) | parts[3]
    inv = (~bits) & 0xFFFFFFFF
    if inv & (inv + 1):
        raise ConfigError(f"子网掩码不连续: {s}")
    return bin(bits).count("1")


def parse_mask(text: str) -> int:
    """Accept '24', '/24' or '255.255.255.0' and return the prefix length."""
    s = (text or "").strip()
    if s.startswith("/"):
        s = s[1:].strip()
    if not s:
        raise ConfigError("请输入子网掩码，如 255.255.255.0 或 24")
    if re.fullmatch(r"\d{1,2}", s):
        p = int(s)
        if 0 <= p <= 32:
            return p
        raise ConfigError("前缀长度必须在 0–32 之间")
    return mask_to_prefix(s)


def mask_display(prefix: int | None) -> str:
    if prefix is None:
        return ""
    return f"{prefix_to_mask(prefix)} (/{prefix})"


def parse_dns_list(text: str | list[str] | None) -> list[str]:
    if text is None:
        return []
    items = text if isinstance(text, list) else re.split(r"[,，;；\s]+", str(text))
    out: list[str] = []
    for it in items:
        s = str(it).strip()
        if not s:
            continue
        if not is_valid_ipv4(s):
            raise ConfigError(f"DNS 服务器地址无效: {s}")
        if s not in out:
            out.append(s)
    return out


def normalize_mode(mode: Any) -> str:
    s = str(mode or "").strip().lower()
    if s in ("auto", "dhcp", "自动", "自动dhcp", "自动 dhcp"):
        return "auto"
    if s in ("manual", "static", "静态", "手动", "手动静态"):
        return "manual"
    raise ConfigError(f"未知的 IP 模式: {mode}")


def validate_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Validate a user config dict and return a normalized copy.

    Keys: mode (auto/manual), ip, mask (dotted or prefix), gateway (optional), dns (optional).
    """
    mode = normalize_mode(cfg.get("mode", "auto"))
    dns = parse_dns_list(cfg.get("dns", ""))
    out: dict[str, Any] = {"mode": mode, "ip": "", "prefix": None, "gateway": "", "dns": dns}
    if mode == "manual":
        ip = str(cfg.get("ip", "") or "").strip()
        if not ip:
            raise ConfigError("静态模式需要填写 IP 地址")
        if not is_valid_ipv4(ip):
            raise ConfigError(f"IP 地址无效: {ip}")
        mask_src = cfg.get("mask", "")
        if mask_src in ("", None) and cfg.get("prefix") not in ("", None):
            mask_src = str(cfg.get("prefix"))
        prefix = parse_mask(str(mask_src if mask_src is not None else ""))
        gw = str(cfg.get("gateway", "") or "").strip()
        if gw and not is_valid_ipv4(gw):
            raise ConfigError(f"默认网关无效: {gw}")
        if gw:
            net = ipaddress.IPv4Network(f"{ip}/{prefix}", strict=False)
            g = ipaddress.IPv4Address(gw)
            if prefix < 31 and (g == net.network_address or g == net.broadcast_address):
                raise ConfigError("默认网关不能是网络地址或广播地址")
        out.update({"ip": ip, "prefix": prefix, "gateway": gw})
    return out


# ----------------------------------------------------------------------
# nmcli execution & parsing
# ----------------------------------------------------------------------
def default_runner(args: list[str]) -> tuple[int, str, str]:
    exe = shutil.which("nmcli")
    if not exe:
        return 127, "", "nmcli: command not found"
    env = dict(os.environ)
    env.update(NM_ENV)
    try:
        p = subprocess.run([exe] + list(args), capture_output=True, text=True, timeout=45, env=env)
        return p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as e:  # pragma: no cover
        return 1, "", str(e)


def split_terse(line: str) -> list[str]:
    """Split an nmcli -t line on unescaped ':'."""
    fields: list[str] = []
    cur: list[str] = []
    esc = False
    for ch in line:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if esc:
        cur.append("\\")
    fields.append("".join(cur))
    return fields


def parse_device_status(text: str) -> list[dict[str, str]]:
    out = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        f = split_terse(line)
        if len(f) < 3:
            continue
        dev, typ, state = f[0], f[1], f[2]
        conn = f[3] if len(f) > 3 else ""
        if typ not in SUPPORTED_DEV_TYPES or dev == "lo":
            continue
        out.append({"device": dev, "type": typ, "state": state, "connection": "" if conn == "--" else conn})
    return out


def parse_connections(text: str) -> list[dict[str, str]]:
    out = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        f = split_terse(line)
        if len(f) < 3:
            continue
        name, uuid, typ = f[0], f[1], f[2]
        dev = f[3] if len(f) > 3 else ""
        if typ not in SUPPORTED_CON_TYPES:
            continue
        out.append({"name": name, "uuid": uuid, "type": typ, "device": "" if dev == "--" else dev})
    return out


def parse_kv(text: str) -> dict[str, list[str]]:
    """Parse nmcli -t key:value output (multiline values repeat the key)."""
    out: dict[str, list[str]] = {}
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        f = split_terse(line)
        if len(f) < 2:
            continue
        key = f[0]
        val = ":".join(f[1:]) if len(f) > 2 else f[1]
        if val == "--":
            val = ""
        out.setdefault(key, []).append(val)
    return out


def _first(kv: dict[str, list[str]], key: str) -> str:
    vals = kv.get(key) or []
    return vals[0] if vals else ""


def _split_addr(addr: str) -> tuple[str, int | None]:
    s = (addr or "").strip()
    if not s:
        return "", None
    if "/" in s:
        ip, p = s.split("/", 1)
        try:
            return ip.strip(), int(p.strip())
        except ValueError:
            return ip.strip(), None
    return s, None


def _dns_values(vals: list[str]) -> list[str]:
    out: list[str] = []
    for v in vals:
        for part in re.split(r"[,;\s]+", v or ""):
            if part and part not in out:
                out.append(part)
    return out


def method_to_mode(method: str) -> str:
    m = (method or "").strip().lower()
    if m == "manual":
        return "manual"
    if m in ("auto", ""):
        return "auto"
    if m == "disabled":
        return "disabled"
    return m


def mode_zh(mode: str) -> str:
    return {"auto": "DHCP", "manual": "静态", "disabled": "禁用"}.get(mode, mode or "未知")


def state_zh(state: str) -> str:
    s = (state or "").lower()
    if s.startswith("connected") or s.startswith("100"):
        return "已连"
    if "connecting" in s or s.startswith(("40", "50", "60", "70", "80", "90")):
        return "连接中"
    if "unavailable" in s or s.startswith("20"):
        return "无链路"
    if "unmanaged" in s or s.startswith("10"):
        return "未托管"
    return "未连"


def translate_error(rc: int, out: str, err: str) -> str:
    msg = (err or out or "").strip()
    low = msg.lower()
    if rc == 127 or "command not found" in low:
        return "未找到 nmcli，请确认系统已安装 NetworkManager"
    if rc == 124 or "timeout" in low:
        return "NetworkManager 响应超时，请稍后重试"
    if "not authorized" in low or "insufficient privileges" in low or "permission" in low or "polkit" in low:
        return "没有修改网络配置的权限（polkit 未授权）。请重新安装本应用以写入授权规则，或确认当前用户属于 netdev/sudo 组"
    if "not running" in low or "could not connect" in low or "networkmanager is not" in low:
        return "NetworkManager 未运行，无法修改网络配置"
    if "secrets were required" in low or "no suitable device" in low:
        return "激活失败：需要 Wi-Fi 密码或没有可用网卡。" + (f"（{msg}）" if msg else "")
    if "invalid" in low:
        return f"NetworkManager 认为参数无效：{msg}"
    return f"nmcli 执行失败：{msg or ('返回码 ' + str(rc))}"


# ----------------------------------------------------------------------
# Manager
# ----------------------------------------------------------------------
class NetConfigManager:
    def __init__(self, runner: Runner | None = None, data_dir: Path | None = None) -> None:
        self.runner: Runner = runner or default_runner
        self.data_dir = Path(data_dir) if data_dir else None
        self._lock = threading.Lock()

    # -- low level --
    def _run(self, args: list[str]) -> tuple[int, str, str]:
        return self.runner(list(args))

    def available(self) -> bool:
        rc, out, _ = self._run(["-t", "-f", "RUNNING", "general"])
        return rc == 0 and "running" in out.lower()

    def _connection_settings(self, uuid: str) -> dict[str, Any]:
        rc, out, _ = self._run([
            "-t", "-f",
            "connection.id,connection.interface-name,connection.type,ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns,ipv4.ignore-auto-dns",
            "con", "show", "uuid", uuid,
        ])
        if rc != 0:
            return {}
        kv = parse_kv(out)
        addrs = [a for a in kv.get("ipv4.addresses", []) if a]
        ip, prefix = _split_addr(addrs[0].split(",")[0]) if addrs else ("", None)
        ign = _first(kv, "ipv4.ignore-auto-dns").lower()
        return {
            "name": _first(kv, "connection.id"),
            "interface_name": _first(kv, "connection.interface-name"),
            "type": _first(kv, "connection.type"),
            "method": _first(kv, "ipv4.method"),
            "mode": method_to_mode(_first(kv, "ipv4.method")),
            "cfg_ip": ip,
            "cfg_prefix": prefix,
            "cfg_gateway": _first(kv, "ipv4.gateway"),
            "cfg_dns": _dns_values(kv.get("ipv4.dns", [])),
            "ignore_auto_dns": ign in ("yes", "true", "1"),
        }

    def _device_details(self, dev: str) -> dict[str, Any]:
        rc, out, _ = self._run(["-t", "-f", "GENERAL.CONNECTION,GENERAL.CON-UUID,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS", "device", "show", dev])
        if rc != 0:
            return {}
        kv = parse_kv(out)
        addrs = [a for k, vs in kv.items() if k.startswith("IP4.ADDRESS") for a in vs if a]
        ip, prefix = _split_addr(addrs[0]) if addrs else ("", None)
        uuid = _first(kv, "GENERAL.CON-UUID")
        return {
            "connection": _first(kv, "GENERAL.CONNECTION"),
            "uuid": uuid,
            "ip": ip,
            "prefix": prefix,
            "gateway": _first(kv, "IP4.GATEWAY"),
            "dns": _dns_values([v for k, vs in kv.items() if k.startswith("IP4.DNS") for v in vs]),
        }

    # -- listing --
    def list_targets(self) -> dict[str, Any]:
        rc, out, err = self._run(["-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"])
        if rc != 0:
            return {"ok": False, "error": translate_error(rc, out, err), "targets": []}
        devices = parse_device_status(out)
        rc2, out2, err2 = self._run(["-t", "-f", "NAME,UUID,TYPE,DEVICE", "con", "show"])
        if rc2 != 0:
            return {"ok": False, "error": translate_error(rc2, out2, err2), "targets": []}
        cons = parse_connections(out2)
        by_name_dev: dict[tuple[str, str], dict[str, str]] = {}
        for c in cons:
            if c["device"]:
                by_name_dev[(c["name"], c["device"])] = c

        targets: list[dict[str, Any]] = []
        active_uuids: set[str] = set()
        for d in devices:
            det = self._device_details(d["device"]) if d["state"].lower().startswith("connected") else {}
            uuid = det.get("uuid", "")
            if not uuid and d["connection"]:
                c = by_name_dev.get((d["connection"], d["device"]))
                uuid = c["uuid"] if c else ""
            settings = self._connection_settings(uuid) if uuid else {}
            if uuid:
                active_uuids.add(uuid)
            prefix = det.get("prefix")
            mode = settings.get("mode", "auto" if uuid else "")
            targets.append({
                "id": f"dev:{d['device']}",
                "kind": "device",
                "name": d["device"],
                "iface": d["device"],
                "type": d["type"],
                "type_zh": TYPE_ZH.get(d["type"], d["type"]),
                "state": d["state"],
                "state_zh": state_zh(d["state"]),
                "connected": d["state"].lower().startswith("connected"),
                "connection": d["connection"] or det.get("connection", ""),
                "uuid": uuid,
                "has_profile": bool(uuid),
                "mode": mode,
                "mode_zh": mode_zh(mode) if mode else "无配置",
                "ip": det.get("ip", ""),
                "prefix": prefix,
                "mask": prefix_to_mask(prefix) if prefix is not None else "",
                "gateway": det.get("gateway", ""),
                "dns": det.get("dns", []),
                "cfg_ip": settings.get("cfg_ip", ""),
                "cfg_prefix": settings.get("cfg_prefix"),
                "cfg_gateway": settings.get("cfg_gateway", ""),
                "cfg_dns": settings.get("cfg_dns", []),
                "ignore_auto_dns": settings.get("ignore_auto_dns", False),
                "active": bool(uuid),
            })

        for c in cons:
            settings = self._connection_settings(c["uuid"])
            active = bool(c["device"]) or c["uuid"] in active_uuids
            prefix = settings.get("cfg_prefix")
            mode = settings.get("mode", "")
            live = {}
            if active and c["device"]:
                live = self._device_details(c["device"])
            ip = live.get("ip", "") if live else settings.get("cfg_ip", "")
            if live and live.get("prefix") is not None:
                prefix = live.get("prefix")
            targets.append({
                "id": f"con:{c['uuid']}",
                "kind": "profile",
                "name": c["name"],
                "iface": c["device"] or settings.get("interface_name", ""),
                "type": c["type"],
                "type_zh": TYPE_ZH.get(c["type"], c["type"]),
                "state": "connected" if active else "inactive",
                "state_zh": "已连" if active else "未连",
                "connected": active,
                "connection": c["name"],
                "uuid": c["uuid"],
                "has_profile": True,
                "mode": mode,
                "mode_zh": mode_zh(mode) if mode else "未知",
                "ip": ip,
                "prefix": prefix,
                "mask": prefix_to_mask(prefix) if prefix is not None else "",
                "gateway": live.get("gateway", "") if live else settings.get("cfg_gateway", ""),
                "dns": live.get("dns", []) if live and live.get("dns") else settings.get("cfg_dns", []),
                "cfg_ip": settings.get("cfg_ip", ""),
                "cfg_prefix": settings.get("cfg_prefix"),
                "cfg_gateway": settings.get("cfg_gateway", ""),
                "cfg_dns": settings.get("cfg_dns", []),
                "ignore_auto_dns": settings.get("ignore_auto_dns", False),
                "active": active,
            })
        return {"ok": True, "targets": targets, "error": ""}

    def find_target(self, target_id: str) -> dict[str, Any] | None:
        res = self.list_targets()
        for t in res.get("targets", []):
            if t["id"] == target_id:
                return t
        return None

    # -- command generation --
    @staticmethod
    def build_modify_args(uuid: str, cfg: dict[str, Any]) -> list[str]:
        args = ["con", "modify", "uuid", uuid]
        dns = ",".join(cfg.get("dns") or [])
        if cfg["mode"] == "manual":
            args += [
                "ipv4.method", "manual",
                "ipv4.addresses", f"{cfg['ip']}/{cfg['prefix']}",
                "ipv4.gateway", cfg.get("gateway", "") or "",
                "ipv4.dns", dns,
            ]
            if dns:
                args += ["ipv4.ignore-auto-dns", "yes"]
        else:
            args += [
                "ipv4.method", "auto",
                "ipv4.addresses", "",
                "ipv4.gateway", "",
                "ipv4.dns", dns,
                "ipv4.ignore-auto-dns", "yes" if dns else "no",
            ]
        return args

    @staticmethod
    def build_add_ethernet_args(iface: str, con_name: str) -> list[str]:
        return ["con", "add", "type", "ethernet", "ifname", iface, "con-name", con_name]

    # -- apply --
    def _ensure_uuid(self, target: dict[str, Any]) -> tuple[str, str]:
        if target.get("uuid"):
            return target["uuid"], ""
        if target.get("kind") != "device":
            return "", "找不到该网络配置"
        if target.get("type") != "ethernet":
            return "", "该 Wi-Fi 网卡还没有保存的网络，请先连接一次 Wi-Fi 再配置"
        name = f"netsword-{target['iface']}"
        rc, add_out, err = self._run(self.build_add_ethernet_args(target["iface"], name))
        if rc != 0:
            return "", translate_error(rc, add_out, err)
        rc, out, _ = self._run(["-t", "-f", "NAME,UUID,TYPE,DEVICE", "con", "show"])
        for c in parse_connections(out if rc == 0 else ""):
            if c["name"] == name:
                return c["uuid"], ""
        m = re.search(r"\(([0-9a-fA-F-]{36})\)", add_out or "")
        return (m.group(1), "") if m else ("", "已创建网络配置，但未能读取其 UUID")

    def apply(self, target_id: str, cfg: dict[str, Any], activate: bool = True) -> dict[str, Any]:
        try:
            norm = validate_config(cfg)
        except ConfigError as e:
            return {"ok": False, "error": str(e)}
        with self._lock:
            target = self.find_target(target_id)
            if not target:
                return {"ok": False, "error": "找不到指定的网卡或网络配置，请刷新后重试"}
            uuid, err = self._ensure_uuid(target)
            if not uuid:
                return {"ok": False, "error": err}
            rc, out, errout = self._run(self.build_modify_args(uuid, norm))
            if rc != 0:
                return {"ok": False, "error": translate_error(rc, out, errout)}
            msg = "配置已保存"
            applied = False
            if activate:
                if target.get("active") and target.get("iface"):
                    rc, out, errout = self._run(["device", "reapply", target["iface"]])
                    if rc != 0:
                        rc, out, errout = self._run(["con", "up", "uuid", uuid])
                else:
                    rc, out, errout = self._run(["con", "up", "uuid", uuid])
                if rc != 0:
                    return {"ok": False, "saved": True, "error": "配置已保存，但生效失败：" + translate_error(rc, out, errout)}
                applied = True
                msg = "配置已应用并生效"
            elif target.get("active") and target.get("iface"):
                rc, out, errout = self._run(["device", "reapply", target["iface"]])
                applied = rc == 0
                msg = "配置已保存并生效" if applied else "配置已保存，将在下次连接时生效"
            else:
                msg = "配置已保存，激活该网络后生效"
            return {"ok": True, "message": msg, "applied": applied, "uuid": uuid, "config": norm,
                    "new_ip": norm["ip"] if norm["mode"] == "manual" else ""}

    def restore_dhcp(self, target_id: str, keep_dns: bool = False) -> dict[str, Any]:
        dns: list[str] = []
        if keep_dns:
            t = self.find_target(target_id)
            if t:
                dns = list(t.get("cfg_dns") or [])
        return self.apply(target_id, {"mode": "auto", "dns": dns}, activate=True)

    def activate(self, target_id: str) -> dict[str, Any]:
        target = self.find_target(target_id)
        if not target:
            return {"ok": False, "error": "找不到指定的网卡或网络配置"}
        if not target.get("uuid"):
            return {"ok": False, "error": "该网卡还没有保存的网络配置"}
        rc, out, err = self._run(["con", "up", "uuid", target["uuid"]])
        if rc != 0:
            return {"ok": False, "error": translate_error(rc, out, err)}
        return {"ok": True, "message": f"已激活 {target['name']}"}

    def summary_lines(self, target: dict[str, Any], cfg: dict[str, Any]) -> list[str]:
        try:
            n = validate_config(cfg)
        except ConfigError as e:
            return [str(e)]
        label = target.get("name", "")
        if target.get("kind") == "device":
            label = f"网卡 {label}"
        else:
            label = f"网络 {label}"
        lines = [f"目标: {label}", f"模式: {'手动静态' if n['mode'] == 'manual' else '自动 DHCP'}"]
        if n["mode"] == "manual":
            lines.append(f"IP: {n['ip']} / {prefix_to_mask(n['prefix'])} (/{n['prefix']})")
            lines.append(f"网关: {n['gateway'] or '(无)'}   DNS: {', '.join(n['dns']) or '(无)'}")
        else:
            lines.append(f"DNS: {', '.join(n['dns']) or '(自动获取)'}")
        return lines

    # -- presets --
    def _preset_path(self) -> Path:
        d = self.data_dir or get_data_dir()
        d.mkdir(parents=True, exist_ok=True)
        return d / "ip_presets.json"

    def _load_custom_presets(self) -> list[dict[str, Any]]:
        p = self._preset_path()
        try:
            if p.exists():
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return [x for x in data if isinstance(x, dict) and x.get("name")]
        except Exception:
            pass
        return []

    def _save_custom_presets(self, items: list[dict[str, Any]]) -> None:
        p = self._preset_path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)

    def list_presets(self) -> list[dict[str, Any]]:
        out = [dict(x) for x in BUILTIN_PRESETS]
        for x in self._load_custom_presets():
            y = dict(x)
            y["builtin"] = False
            out.append(y)
        for x in out:
            x["summary"] = preset_summary(x)
        return out

    def save_preset(self, name: str, cfg: dict[str, Any]) -> dict[str, Any]:
        nm = (name or "").strip()
        if not nm:
            return {"ok": False, "error": "方案名称不能为空"}
        if any(b["name"] == nm for b in BUILTIN_PRESETS):
            return {"ok": False, "error": "不能覆盖内置方案，请换一个名称"}
        try:
            n = validate_config(cfg)
        except ConfigError as e:
            return {"ok": False, "error": str(e)}
        items = [x for x in self._load_custom_presets() if x.get("name") != nm]
        items.append({"name": nm, **n})
        self._save_custom_presets(items)
        return {"ok": True, "message": f"已保存方案「{nm}」", "presets": self.list_presets()}

    def delete_preset(self, name: str) -> dict[str, Any]:
        if any(b["name"] == name for b in BUILTIN_PRESETS):
            return {"ok": False, "error": "内置方案不能删除"}
        items = self._load_custom_presets()
        left = [x for x in items if x.get("name") != name]
        if len(left) == len(items):
            return {"ok": False, "error": "找不到该方案"}
        self._save_custom_presets(left)
        return {"ok": True, "message": f"已删除方案「{name}」", "presets": self.list_presets()}


def preset_summary(p: dict[str, Any]) -> str:
    if p.get("mode") != "manual":
        dns = p.get("dns") or []
        return "自动获取 IP" + (f" · DNS {', '.join(dns)}" if dns else "")
    prefix = p.get("prefix")
    s = f"{p.get('ip', '')}/{prefix if prefix is not None else ''}"
    if p.get("gateway"):
        s += f" 网关 {p['gateway']}"
    else:
        s += " 无网关"
    return s


def preset_to_form(p: dict[str, Any]) -> dict[str, Any]:
    prefix = p.get("prefix")
    return {
        "mode": "manual" if p.get("mode") == "manual" else "auto",
        "ip": p.get("ip", "") or "",
        "mask": f"{prefix_to_mask(prefix)} (/{prefix})" if prefix is not None else "",
        "prefix": prefix,
        "gateway": p.get("gateway", "") or "",
        "dns": ", ".join(p.get("dns") or []),
    }
