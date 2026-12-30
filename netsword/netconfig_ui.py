"""On-device 320x170 UI for 网络配置 (Network Configuration) in Z0_NetSword v0.2.1."""

from __future__ import annotations

import threading
from typing import Any

from .netconfig import (
    ConfigError,
    NetConfigManager,
    mask_display,
    parse_mask,
    preset_to_form,
    validate_config,
)

NC_ROWS = [
    ("mode", "模式"),
    ("ip", "IP 地址"),
    ("mask", "子网掩码"),
    ("gateway", "默认网关"),
    ("dns", "DNS 服务器"),
    ("apply", "▶ 应用配置"),
    ("dhcp", "↺ 一键恢复 DHCP"),
    ("preset", "★ 套用 / 保存方案"),
]


class NetConfigUIMixin:
    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    def _init_netconfig_state(self) -> None:
        self.nc_mgr = NetConfigManager()
        self.nc_view = 0  # 0 list, 1 editor, 2 presets
        self.nc_targets: list[dict[str, Any]] = []
        self.nc_idx = 0
        self.nc_scroll = 0
        self.nc_error = ""
        self.nc_loading = False
        self.nc_target: dict[str, Any] = {}
        self.nc_row = 0
        self.nc_scroll_ed = 0
        self.nc_form: dict[str, Any] = {"mode": "auto", "ip": "", "mask": "", "gateway": "", "dns": ""}
        self.nc_presets: list[dict[str, Any]] = []
        self.nc_preset_idx = 0
        self.nc_busy = False
        self.nc_status = ""

    def nc_enter(self) -> None:
        self.nc_view = 0
        self.nc_status = ""
        if self.preview:
            self.load_netconfig_sample()
            return
        self.nc_refresh_async()

    def load_netconfig_sample(self) -> None:
        self.nc_targets = [
            {"id": "dev:wlan0", "kind": "device", "name": "wlan0", "iface": "wlan0", "type": "wifi", "type_zh": "Wi-Fi",
             "state_zh": "已连", "connected": True, "connection": "ZxWIFI-X", "uuid": "u1", "has_profile": True,
             "mode": "auto", "mode_zh": "DHCP", "ip": "192.168.2.35", "prefix": 24, "mask": "255.255.255.0",
             "gateway": "192.168.2.1", "dns": ["192.168.2.1"], "cfg_ip": "", "cfg_prefix": None, "cfg_gateway": "",
             "cfg_dns": [], "active": True},
            {"id": "dev:eth0", "kind": "device", "name": "eth0", "iface": "eth0", "type": "ethernet", "type_zh": "有线",
             "state_zh": "已连", "connected": True, "connection": "有线连接 1", "uuid": "u2", "has_profile": True,
             "mode": "manual", "mode_zh": "静态", "ip": "192.168.0.200", "prefix": 24, "mask": "255.255.255.0",
             "gateway": "", "dns": [], "cfg_ip": "192.168.0.200", "cfg_prefix": 24, "cfg_gateway": "",
             "cfg_dns": [], "active": True},
            {"id": "con:u3", "kind": "profile", "name": "CMCC-VCMv", "iface": "", "type": "wifi", "type_zh": "Wi-Fi",
             "state_zh": "未连", "connected": False, "connection": "CMCC-VCMv", "uuid": "u3", "has_profile": True,
             "mode": "auto", "mode_zh": "DHCP", "ip": "", "prefix": None, "mask": "", "gateway": "", "dns": [],
             "cfg_ip": "", "cfg_prefix": None, "cfg_gateway": "", "cfg_dns": [], "active": False},
            {"id": "con:u4", "kind": "profile", "name": "ZxWIFI-X", "iface": "wlan0", "type": "wifi", "type_zh": "Wi-Fi",
             "state_zh": "已连", "connected": True, "connection": "ZxWIFI-X", "uuid": "u1", "has_profile": True,
             "mode": "auto", "mode_zh": "DHCP", "ip": "192.168.2.35", "prefix": 24, "mask": "255.255.255.0",
             "gateway": "192.168.2.1", "dns": ["192.168.2.1"], "cfg_ip": "", "cfg_prefix": None, "cfg_gateway": "",
             "cfg_dns": [], "active": True},
            {"id": "con:u2", "kind": "profile", "name": "PLC 直连", "iface": "eth0", "type": "ethernet", "type_zh": "有线",
             "state_zh": "已连", "connected": True, "connection": "PLC 直连", "uuid": "u2", "has_profile": True,
             "mode": "manual", "mode_zh": "静态", "ip": "192.168.0.200", "prefix": 24, "mask": "255.255.255.0",
             "gateway": "", "dns": [], "cfg_ip": "192.168.0.200", "cfg_prefix": 24, "cfg_gateway": "",
             "cfg_dns": [], "active": True},
        ]
        self.nc_presets = self.nc_mgr.list_presets() if not self.preview else [
            {"name": "自动 DHCP", "mode": "auto", "summary": "自动获取 IP", "builtin": True},
            {"name": "PLC 常用 192.168.0.200/24", "mode": "manual", "ip": "192.168.0.200", "prefix": 24, "gateway": "", "dns": [], "summary": "192.168.0.200/24 无网关", "builtin": True},
            {"name": "工控常用 192.168.1.200/24", "mode": "manual", "ip": "192.168.1.200", "prefix": 24, "gateway": "", "dns": [], "summary": "192.168.1.200/24 无网关", "builtin": True},
        ]

    def nc_refresh_async(self) -> None:
        if self.nc_loading:
            return
        self.nc_loading = True

        def worker() -> None:
            try:
                res = self.nc_mgr.list_targets()
                self.nc_targets = res.get("targets", [])
                self.nc_error = "" if res.get("ok") else res.get("error", "")
                if self.nc_idx >= len(self.nc_targets):
                    self.nc_idx = max(0, len(self.nc_targets) - 1)
            except Exception as e:
                self.nc_error = f"读取网络配置失败: {e}"
            finally:
                self.nc_loading = False

        threading.Thread(target=worker, daemon=True).start()

    def netconfig_leave_subview(self) -> bool:
        if self.current_screen() != "netconfig":
            return False
        if self.nc_view == 2:
            self.nc_view = 1
            return True
        if self.nc_view == 1:
            self.nc_view = 0
            if not self.preview:
                self.nc_refresh_async()
            return True
        return False

    # ------------------------------------------------------------------
    # Editor helpers
    # ------------------------------------------------------------------
    def _nc_open_editor_for(self, t: dict[str, Any]) -> None:
        self.nc_target = dict(t)
        mode = t.get("mode") if t.get("mode") in ("auto", "manual") else "auto"
        if mode == "manual":
            ip = t.get("cfg_ip") or t.get("ip") or ""
            prefix = t.get("cfg_prefix") if t.get("cfg_prefix") is not None else t.get("prefix")
            gw = t.get("cfg_gateway") or ""
            dns = t.get("cfg_dns") or []
        else:
            ip = t.get("ip") or ""
            prefix = t.get("prefix")
            gw = t.get("gateway") or ""
            dns = (t.get("cfg_dns") or []) if t.get("ignore_auto_dns") else []
        self.nc_form = {
            "mode": mode,
            "ip": ip,
            "mask": mask_display(prefix) if prefix is not None else "",
            "gateway": gw,
            "dns": ", ".join(dns),
        }
        self.nc_row = 0
        self.nc_scroll_ed = 0
        self.nc_status = ""
        self.nc_view = 1

    def _nc_form_cfg(self) -> dict[str, Any]:
        f = self.nc_form
        mask = f.get("mask", "")
        if "(" in mask:
            mask = mask.split("(", 1)[0].strip()
        return {"mode": f.get("mode", "auto"), "ip": f.get("ip", ""), "mask": mask,
                "gateway": f.get("gateway", ""), "dns": f.get("dns", "")}

    def _nc_run_bg(self, fn: Any, done_msg_ok: str = "") -> None:
        if self.nc_busy:
            self.toast("正在执行，请稍候")
            return
        self.nc_busy = True
        self.nc_status = "正在应用..."

        def worker() -> None:
            try:
                res = fn()
                if res.get("ok"):
                    self.nc_status = res.get("message", done_msg_ok or "完成")
                    self.toast(self.nc_status, 2.5)
                else:
                    self.nc_status = res.get("error", "失败")
                    self.toast(self.nc_status[:40], 3.5)
                if not self.preview:
                    self.refresh_interfaces()
            except Exception as e:
                self.nc_status = f"出错: {e}"
            finally:
                self.nc_busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _nc_confirm_apply(self, restore_dhcp: bool = False) -> None:
        t = self.nc_target
        if restore_dhcp:
            cfg = {"mode": "auto", "dns": ""}
        else:
            cfg = self._nc_form_cfg()
        try:
            n = validate_config(cfg)
        except ConfigError as e:
            self.toast(str(e), 3.0)
            return
        lines = self.nc_mgr.summary_lines(t, cfg)[:3]
        warn = ""
        if t.get("active") and (t.get("type") == "wifi") :
            warn = "注意: 网页端 :8089 地址可能变化"
        elif t.get("active"):
            warn = "注意: 生效后本机 IP 可能变化"
        else:
            warn = "该网络当前未连接，将保存并尝试激活"
        lines.append(warn)
        title = "确认恢复为自动 DHCP？" if restore_dhcp else "确认应用网络配置？"

        def do_it() -> None:
            tid = t.get("id", "")
            if self.preview:
                self.nc_status = "预览模式不修改网络"
                return
            if restore_dhcp:
                self.nc_form["mode"] = "auto"
                self._nc_run_bg(lambda: self.nc_mgr.restore_dhcp(tid))
            else:
                self._nc_run_bg(lambda: self.nc_mgr.apply(tid, n, activate=True))

        self.open_confirm(title, lines, do_it, ok_label="[Enter] 确认应用")

    # ------------------------------------------------------------------
    # Keys
    # ------------------------------------------------------------------
    def _key_netconfig(self, key: str) -> None:
        if self.nc_view == 0:
            self._key_nc_list(key)
        elif self.nc_view == 1:
            self._key_nc_editor(key)
        else:
            self._key_nc_presets(key)

    def _key_nc_list(self, key: str) -> None:
        n = len(self.nc_targets)
        if key == "UP" and n:
            self.nc_idx = (self.nc_idx - 1) % n
        elif key == "DOWN" and n:
            self.nc_idx = (self.nc_idx + 1) % n
        elif key == "R":
            if self.preview:
                self.toast("已刷新")
            else:
                self.nc_refresh_async()
                self.toast("正在刷新...")
        elif key == "ENTER" and n:
            self._nc_open_editor_for(self.nc_targets[self.nc_idx])
        elif key == "U" and n:
            t = self.nc_targets[self.nc_idx]
            if t.get("kind") != "profile":
                self.toast("请选择一个已保存的网络来激活")
                return
            self.open_confirm("确认激活该网络？", [f"网络: {t['name']}", f"类型: {t['type_zh']}  模式: {t['mode_zh']}",
                                              "激活后本机 IP 可能变化"],
                              lambda: self._nc_run_bg(lambda: self.nc_mgr.activate(t["id"])),
                              ok_label="[Enter] 确认激活")
        elif key == "D" and n:
            t = self.nc_targets[self.nc_idx]
            self._nc_open_editor_for(t)
            self._nc_confirm_apply(restore_dhcp=True)

    def _key_nc_editor(self, key: str) -> None:
        n = len(NC_ROWS)
        if key == "UP":
            self.nc_row = (self.nc_row - 1) % n
        elif key == "DOWN":
            self.nc_row = (self.nc_row + 1) % n
        elif key in ("LEFT", "RIGHT") and NC_ROWS[self.nc_row][0] == "mode":
            self.nc_form["mode"] = "manual" if self.nc_form.get("mode") == "auto" else "auto"
        elif key == "A":
            self._nc_confirm_apply()
        elif key == "D":
            self._nc_confirm_apply(restore_dhcp=True)
        elif key == "P":
            self._nc_open_presets()
        elif key == "ENTER":
            field = NC_ROWS[self.nc_row][0]
            if field == "mode":
                self.nc_form["mode"] = "manual" if self.nc_form.get("mode") == "auto" else "auto"
            elif field in ("ip", "mask", "gateway", "dns"):
                if self.nc_form.get("mode") != "manual" and field in ("ip", "mask", "gateway"):
                    self.toast("当前为自动 DHCP，按 Enter 切换为手动静态后可编辑")
                    return
                labels = {"ip": "IP 地址", "mask": "子网掩码 (255.255.255.0 或 24)", "gateway": "默认网关 (可留空)", "dns": "DNS (逗号分隔, 可留空)"}
                cur = self.nc_form.get(field, "")
                if field == "mask" and "(" in cur:
                    cur = cur.split("(", 1)[0].strip()

                def setter(v: str, fld: str = field) -> None:
                    self._nc_set_field(fld, v)

                self.open_editor(labels[field], cur, f"netcfg_{field}", setter, allow_empty=field in ("gateway", "dns"))
            elif field == "apply":
                self._nc_confirm_apply()
            elif field == "dhcp":
                self._nc_confirm_apply(restore_dhcp=True)
            elif field == "preset":
                self._nc_open_presets()

    def _nc_set_field(self, field: str, value: str) -> None:
        v = (value or "").strip()
        try:
            if field == "mask" and v:
                p = parse_mask(v)
                v = mask_display(p)
            elif field in ("ip", "gateway") and v:
                from .netconfig import is_valid_ipv4
                if not is_valid_ipv4(v):
                    raise ConfigError(f"{'IP 地址' if field == 'ip' else '默认网关'}无效: {v}")
            elif field == "dns" and v:
                from .netconfig import parse_dns_list
                v = ", ".join(parse_dns_list(v))
        except ConfigError as e:
            self.toast(str(e), 3.0)
            return
        self.nc_form[field] = v
        self.store.add_history(f"netcfg_{field}", value.strip()) if value.strip() else None

    def _nc_open_presets(self) -> None:
        self.nc_presets = self.nc_mgr.list_presets()
        self.nc_preset_idx = 0
        self.nc_view = 2

    def _key_nc_presets(self, key: str) -> None:
        n = len(self.nc_presets)
        if key == "UP" and n:
            self.nc_preset_idx = (self.nc_preset_idx - 1) % n
        elif key == "DOWN" and n:
            self.nc_preset_idx = (self.nc_preset_idx + 1) % n
        elif key == "ENTER" and n:
            p = self.nc_presets[self.nc_preset_idx]
            form = preset_to_form(p)
            self.nc_form = {k: form[k] for k in ("mode", "ip", "mask", "gateway", "dns")}
            self.nc_view = 1
            self.nc_row = 5
            self.toast(f"已套用方案「{p['name']}」，按 A 应用", 2.5)
        elif key == "S":
            def save(name: str) -> None:
                res = self.nc_mgr.save_preset(name, self._nc_form_cfg())
                self.toast(res.get("message") or res.get("error", ""), 2.5)
                self.nc_presets = self.nc_mgr.list_presets()

            try:
                validate_config(self._nc_form_cfg())
            except ConfigError as e:
                self.toast(str(e), 3.0)
                return
            self.open_editor("保存当前设置为方案 (名称)", "", [], save)
        elif key == "D" and n:
            p = self.nc_presets[self.nc_preset_idx]
            if p.get("builtin"):
                self.toast("内置方案不能删除")
                return
            res = self.nc_mgr.delete_preset(p["name"])
            self.toast(res.get("message") or res.get("error", ""))
            self.nc_presets = self.nc_mgr.list_presets()
            self.nc_preset_idx = min(self.nc_preset_idx, max(0, len(self.nc_presets) - 1))

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------
    def _draw_netconfig(self, draw: Any) -> None:
        if self.nc_view == 0:
            self._draw_nc_list(draw)
        elif self.nc_view == 1:
            self._draw_nc_editor(draw)
        else:
            self._draw_nc_presets(draw)

    def _nc_footer(self) -> str:
        if self.nc_view == 0:
            return "↑↓选择  Enter配置  U激活  D恢复DHCP  R刷新  Esc返回"
        if self.nc_view == 1:
            return "↑↓选行  Enter编辑  A应用  D恢复DHCP  P方案  Esc返回"
        return "↑↓选择  Enter套用  S保存当前  D删除  Esc返回"

    def _draw_nc_list(self, draw: Any) -> None:
        from .ui import (ACCENT, AMBER, BORDER, DIM, GREEN, MUTED, ROW_BG, ROW_SEL, SKY, TEXT, W, pill, trunc)
        f = self.fonts
        y0 = 22
        draw.text((6, y0), "网卡 / 已保存网络", font=f.tiny, fill=MUTED)
        draw.text((150, y0), "状态", font=f.tiny, fill=DIM)
        draw.text((178, y0), "模式", font=f.tiny, fill=DIM)
        draw.text((204, y0), "IP/掩码", font=f.tiny, fill=DIM)
        if self.nc_error:
            draw.text((8, 60), trunc(draw, self.nc_error, f.small, W - 16), font=f.small, fill=AMBER)
            return
        if not self.nc_targets:
            msg = "正在读取 NetworkManager..." if self.nc_loading else "没有可配置的网卡或网络"
            draw.text((8, 60), msg, font=f.small, fill=MUTED)
            return
        rows = 5
        rh = 21
        if self.nc_idx < self.nc_scroll:
            self.nc_scroll = self.nc_idx
        elif self.nc_idx >= self.nc_scroll + rows:
            self.nc_scroll = self.nc_idx - rows + 1
        top = 35
        for i in range(self.nc_scroll, min(len(self.nc_targets), self.nc_scroll + rows)):
            t = self.nc_targets[i]
            y = top + (i - self.nc_scroll) * rh
            sel = i == self.nc_idx
            draw.rounded_rectangle((4, y, W - 4, y + rh - 2), radius=3, fill=ROW_SEL if sel else ROW_BG, outline=ACCENT if sel else BORDER)
            tag = "网卡" if t.get("kind") == "device" else "网络"
            bw = pill(draw, 7, y + 3, tag, f.tiny, (30, 40, 64), SKY if t.get("kind") == "device" else AMBER, px=3, h=12)
            name = t.get("name", "")
            if t.get("kind") == "device":
                name = f"{name} {t.get('type_zh', '')}"
            draw.text((11 + bw, y + 3), trunc(draw, name, f.small, 118 - bw), font=f.small, fill=TEXT)
            st = t.get("state_zh", "")
            st_col = GREEN if st == "已连" else MUTED
            mode = t.get("mode_zh", "")
            ip = t.get("ip", "")
            right = f"{ip}/{t.get('prefix')}" if ip and t.get("prefix") is not None else (ip or "—")
            draw.text((150, y + 4), st, font=f.tiny, fill=st_col)
            draw.text((178, y + 4), mode, font=f.tiny, fill=ACCENT if mode == "静态" else MUTED)
            draw.text((204, y + 4), trunc(draw, right, f.tiny, W - 208), font=f.tiny, fill=TEXT if ip else DIM)
        if len(self.nc_targets) > rows:
            info = f"{self.nc_idx + 1}/{len(self.nc_targets)}"
            draw.text((W - 6 - int(draw.textlength(info, font=f.tiny)), y0), "", font=f.tiny, fill=DIM)

    def _draw_nc_editor(self, draw: Any) -> None:
        from .ui import (ACCENT, AMBER, BORDER, DIM, GREEN, MUTED, ROW_BG, ROW_SEL, SKY, TEXT, W, trunc)
        f = self.fonts
        t = self.nc_target
        kind = "网卡" if t.get("kind") == "device" else "网络"
        head = f"{kind}: {t.get('name', '')}"
        if t.get("kind") == "device" and t.get("connection"):
            head += f"  ({t.get('connection')})"
        if self.nc_status:
            ok = self.nc_status.startswith("配置已") or self.nc_status.startswith("已")
            sw = int(draw.textlength(self.nc_status, font=f.tiny))
            sw = min(sw, 170)
            draw.text((6, 21), trunc(draw, head, f.tiny, W - 24 - sw), font=f.tiny, fill=SKY)
            draw.text((W - 6 - sw, 21), trunc(draw, self.nc_status, f.tiny, 170), font=f.tiny, fill=GREEN if ok else AMBER)
        else:
            st = t.get("state_zh", "")
            draw.text((6, 21), trunc(draw, head, f.tiny, 250), font=f.tiny, fill=SKY)
            sw = int(draw.textlength(st, font=f.tiny))
            draw.text((W - 6 - sw, 21), st, font=f.tiny, fill=GREEN if st == "已连" else MUTED)

        rows_vis = 8
        rh = 14
        if self.nc_row < self.nc_scroll_ed:
            self.nc_scroll_ed = self.nc_row
        elif self.nc_row >= self.nc_scroll_ed + rows_vis:
            self.nc_scroll_ed = self.nc_row - rows_vis + 1
        top = 34
        manual = self.nc_form.get("mode") == "manual"
        for i in range(self.nc_scroll_ed, min(len(NC_ROWS), self.nc_scroll_ed + rows_vis)):
            key, label = NC_ROWS[i]
            y = top + (i - self.nc_scroll_ed) * rh
            sel = i == self.nc_row
            draw.rounded_rectangle((4, y, W - 4, y + rh - 2), radius=3, fill=ROW_SEL if sel else ROW_BG, outline=ACCENT if sel else BORDER)
            action = key in ("apply", "dhcp", "preset")
            draw.text((9, y), label, font=f.small, fill=ACCENT if action else TEXT)
            if key == "mode":
                val = "手动静态" if manual else "自动 DHCP"
                col = ACCENT if manual else GREEN
            elif key in ("ip", "mask", "gateway", "dns"):
                val = self.nc_form.get(key, "")
                if not manual and key in ("ip", "mask", "gateway"):
                    cur_ip = t.get("ip", "")
                    if key == "ip":
                        val = f"{cur_ip}  (DHCP)" if cur_ip else "(DHCP 自动)"
                    elif key == "mask":
                        val = mask_display(t.get("prefix")) + "  (DHCP)" if t.get("prefix") is not None else "(DHCP 自动)"
                    else:
                        val = (t.get("gateway") or "—") + "  (DHCP)"
                    col = MUTED
                else:
                    if not val:
                        val = "(无)" if key in ("gateway", "dns") else "(未填)"
                        col = DIM
                    else:
                        col = TEXT
            elif key == "preset":
                val = "Enter 选择"
                col = MUTED
            else:
                val = ""
                col = TEXT
            if val:
                vw = int(draw.textlength(val, font=f.tiny))
                maxw = 190
                if vw > maxw:
                    val = trunc(draw, val, f.tiny, maxw)
                    vw = int(draw.textlength(val, font=f.tiny))
                draw.text((W - 10 - vw, y + 1), val, font=f.tiny, fill=col)

    def _draw_nc_presets(self, draw: Any) -> None:
        from .ui import ACCENT, AMBER, BORDER, DIM, MUTED, ROW_BG, ROW_SEL, TEXT, W, pill, trunc
        f = self.fonts
        t = self.nc_target
        draw.text((6, 21), trunc(draw, f"常用方案 → {t.get('name', '')}", f.tiny, W - 12), font=f.tiny, fill=MUTED)
        rows = 5
        rh = 21
        start = 0
        if self.nc_preset_idx >= rows:
            start = self.nc_preset_idx - rows + 1
        top = 35
        if not self.nc_presets:
            draw.text((8, 60), "暂无方案", font=f.small, fill=MUTED)
        for i in range(start, min(len(self.nc_presets), start + rows)):
            p = self.nc_presets[i]
            y = top + (i - start) * rh
            sel = i == self.nc_preset_idx
            draw.rounded_rectangle((4, y, W - 4, y + rh - 2), radius=3, fill=ROW_SEL if sel else ROW_BG, outline=ACCENT if sel else BORDER)
            tag = "内置" if p.get("builtin") else "自定"
            bw = pill(draw, 7, y + 3, tag, f.tiny, (30, 40, 64), MUTED if p.get("builtin") else AMBER, px=3, h=12)
            draw.text((11 + bw, y + 3), trunc(draw, p.get("name", ""), f.small, 150 - bw), font=f.small, fill=TEXT)
            summ = p.get("summary", "")
            sw = int(draw.textlength(summ, font=f.tiny))
            draw.text((W - 9 - min(sw, 120), y + 4), trunc(draw, summ, f.tiny, 120), font=f.tiny, fill=DIM)
