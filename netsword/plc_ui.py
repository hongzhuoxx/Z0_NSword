"""320x170 LCD UI mixin for Modbus TCP, Siemens S7, and Write Confirmation modal."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .modbus import (
    BYTE_ORDERS,
    MODBUS_READ_FCS,
    MODBUS_TYPES,
    poll_modbus_points,
    read_modbus_point,
    write_modbus_point,
)
from .s7 import (
    S7_MODEL_NAMES,
    S7_MODELS,
    S7_TYPES,
    poll_s7_points,
    read_s7_point,
    write_s7_point,
)


class PlcUIMixin:
    def _init_plc_state(self) -> None:
        # Write confirmation modal
        self.confirm_active = False
        self.confirm_title = ""
        self.confirm_lines: list[str] = []
        self.confirm_cb: Callable[[], None] | None = None

        # Modbus TCP state
        mb = self.store.get_modbus()
        self.mb_view = 0  # 0: 点位表, 1: 单点读写
        self.mb_host = str(mb.get("host", "192.168.1.10"))
        self.mb_port = int(mb.get("port", 502))
        self.mb_unit_id = int(mb.get("unit_id", 1))
        self.mb_byte_order = str(mb.get("byte_order", "ABCD"))
        self.mb_readonly = bool(mb.get("readonly_lock", True))
        self.mb_points: list[dict[str, Any]] = list(mb.get("points", []))
        self.mb_pt_idx = 0
        self.mb_pt_results: list[dict[str, Any]] = []
        self.mb_polling = False
        self.mb_busy = False
        self.mb_last_poll = 0.0
        # Single-point state
        self.mb_single_fc = 3
        self.mb_single_addr = "0"
        self.mb_single_dtype = "UINT16"
        self.mb_single_count = 1
        self.mb_single_res: dict[str, Any] | None = None

        # Siemens S7 state
        s7 = self.store.get_s7()
        self.s7_view = 0  # 0: 点位表, 1: 单点读写
        self.s7_host = str(s7.get("host", "192.168.0.1"))
        self.s7_port = int(s7.get("port", 102))
        self.s7_model = str(s7.get("model", "S7-1200/1500"))
        self.s7_rack = int(s7.get("rack", 0))
        self.s7_slot = int(s7.get("slot", 1))
        self.s7_readonly = bool(s7.get("readonly_lock", True))
        self.s7_points: list[dict[str, Any]] = list(s7.get("points", []))
        self.s7_pt_idx = 0
        self.s7_pt_results: list[dict[str, Any]] = []
        self.s7_polling = False
        self.s7_busy = False
        self.s7_last_poll = 0.0
        # Single-point state
        self.s7_single_addr = "DB1.DBW0"
        self.s7_single_dtype = "INT"
        self.s7_single_res: dict[str, Any] | None = None

    def open_confirm(self, title: str, lines: list[str], cb: Callable[[], None], ok_label: str = "[Enter] 确认写入") -> None:
        self.confirm_active = True
        self.confirm_title = title
        self.confirm_lines = lines[:5]
        self.confirm_cb = cb
        self.confirm_ok_label = ok_label

    def _save_modbus_cfg(self) -> None:
        self.store.save_modbus({
            "host": self.mb_host,
            "port": self.mb_port,
            "unit_id": self.mb_unit_id,
            "byte_order": self.mb_byte_order,
            "readonly_lock": self.mb_readonly,
            "points": self.mb_points,
        })

    def _save_s7_cfg(self) -> None:
        self.store.save_s7({
            "host": self.s7_host,
            "port": self.s7_port,
            "model": self.s7_model,
            "rack": self.s7_rack,
            "slot": self.s7_slot,
            "readonly_lock": self.s7_readonly,
            "points": self.s7_points,
        })

    def _mb_cfg(self) -> dict[str, Any]:
        return {
            "host": self.mb_host,
            "port": self.mb_port,
            "unit_id": self.mb_unit_id,
            "byte_order": self.mb_byte_order,
            "timeout": 2.0,
        }

    def _s7_cfg(self) -> dict[str, Any]:
        return {
            "host": self.s7_host,
            "port": self.s7_port,
            "model": self.s7_model,
            "rack": self.s7_rack,
            "slot": self.s7_slot,
            "timeout": 2.5,
        }

    def _plc_tick(self) -> None:
        now = time.monotonic()
        screen = self.current_screen()
        if screen == "modbus" and self.mb_polling and not self.mb_busy and (now - self.mb_last_poll) >= 1.0:
            self._mb_poll_async()
        elif screen == "s7" and self.s7_polling and not self.s7_busy and (now - self.s7_last_poll) >= 1.0:
            self._s7_poll_async()

    def _mb_poll_async(self) -> None:
        if self.mb_busy:
            return
        self.mb_busy = True
        self.mb_last_poll = time.monotonic()
        cfg = self._mb_cfg()
        pts = list(self.mb_points)

        def worker() -> None:
            res = poll_modbus_points(cfg, pts)
            with self._lock:
                self.mb_pt_results = res
                self.mb_busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _mb_read_single_async(self) -> None:
        if self.mb_busy:
            return
        self.mb_busy = True
        cfg = self._mb_cfg()
        pt = {
            "fc": self.mb_single_fc,
            "address": self.mb_single_addr,
            "dtype": self.mb_single_dtype,
            "count": self.mb_single_count,
            "byte_order": self.mb_byte_order,
        }

        def worker() -> None:
            res = read_modbus_point(cfg, pt)
            with self._lock:
                self.mb_single_res = res
                self.mb_busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _mb_write_with_confirm(self, pt: dict[str, Any], val_str: str) -> None:
        cfg = self._mb_cfg()
        fc = int(pt.get("fc", 3))
        addr = pt.get("address", 0)
        dtype = str(pt.get("dtype", "UINT16"))

        def do_write() -> None:
            def worker() -> None:
                res = write_modbus_point(cfg, pt, val_str)
                if res.get("ok"):
                    self.toast(f"写入成功 ({res.get('rtt_ms', 0)}ms)")
                    if self.mb_view == 0:
                        self._mb_poll_async()
                    else:
                        self._mb_read_single_async()
                else:
                    self.toast(f"写入失败: {res.get('error', '')[:28]}", 3.0)
            threading.Thread(target=worker, daemon=True).start()

        self.open_confirm(
            "确认写入 Modbus PLC",
            [
                f"目标: {self.mb_host}:{self.mb_port}  ID:{self.mb_unit_id}",
                f"点位: FC0{fc} 地址 {addr} ({dtype})",
                f"新值: {val_str}",
                "警告: 将直接修改现场设备寄存器!",
            ],
            do_write,
        )

    def _s7_poll_async(self) -> None:
        if self.s7_busy:
            return
        self.s7_busy = True
        self.s7_last_poll = time.monotonic()
        cfg = self._s7_cfg()
        pts = list(self.s7_points)

        def worker() -> None:
            res = poll_s7_points(cfg, pts)
            with self._lock:
                self.s7_pt_results = res
                self.s7_busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _s7_read_single_async(self) -> None:
        if self.s7_busy:
            return
        self.s7_busy = True
        cfg = self._s7_cfg()
        pt = {"address": self.s7_single_addr, "dtype": self.s7_single_dtype}

        def worker() -> None:
            res = read_s7_point(cfg, pt)
            with self._lock:
                self.s7_single_res = res
                self.s7_busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _s7_write_with_confirm(self, pt: dict[str, Any], val_str: str) -> None:
        cfg = self._s7_cfg()
        addr = str(pt.get("address", ""))
        dtype = str(pt.get("dtype", ""))

        def do_write() -> None:
            def worker() -> None:
                res = write_s7_point(cfg, pt, val_str)
                if res.get("ok"):
                    self.toast(f"S7 写入成功 ({res.get('rtt_ms', 0)}ms)")
                    if self.s7_view == 0:
                        self._s7_poll_async()
                    else:
                        self._s7_read_single_async()
                else:
                    self.toast(f"S7 写入失败: {res.get('error', '')[:28]}", 3.0)
            threading.Thread(target=worker, daemon=True).start()

        self.open_confirm(
            "确认写入西门子 S7 PLC",
            [
                f"目标: {self.s7_host}:{self.s7_port} ({self.s7_model})",
                f"机架/槽: R{self.s7_rack}/S{self.s7_slot}",
                f"点位: {addr} ({dtype})",
                f"新值: {val_str}",
            ],
            do_write,
        )

    # ------------------------------------------------------------------
    # Keyboard handlers
    # ------------------------------------------------------------------
    def _key_modbus(self, key: str) -> None:
        if key in ("LEFT", "RIGHT", "TAB"):
            self.mb_view = 1 - self.mb_view
            return
        if key == "L":
            self.mb_readonly = not self.mb_readonly
            self._save_modbus_cfg()
            self.toast("只读锁已开启" if self.mb_readonly else "已解锁写入（写入前仍需二次确认）")
            return
        if key == "B":
            idx = BYTE_ORDERS.index(self.mb_byte_order) if self.mb_byte_order in BYTE_ORDERS else 0
            self.mb_byte_order = BYTE_ORDERS[(idx + 1) % len(BYTE_ORDERS)]
            self._save_modbus_cfg()
            self.toast(f"字节序: {self.mb_byte_order}")
            return
        if key == "I":
            def set_hp(v: str) -> None:
                if ":" in v:
                    h, p = v.rsplit(":", 1)
                    self.mb_host = h.strip()
                    if p.strip().isdigit():
                        self.mb_port = int(p.strip())
                else:
                    self.mb_host = v.strip()
                self.store.add_history("modbus_host", self.mb_host)
                self._save_modbus_cfg()
            self.open_editor("Modbus 目标 IP:端口", f"{self.mb_host}:{self.mb_port}", self.store.get_history("modbus_host"), set_hp)
            return
        if key == "U":
            def set_uid(v: str) -> None:
                if v.strip().isdigit():
                    self.mb_unit_id = max(0, min(255, int(v.strip())))
                    self._save_modbus_cfg()
            self.open_editor("从站 Unit ID (1~247)", str(self.mb_unit_id), [], set_uid)
            return

        if self.mb_view == 0:
            if key == "UP" and self.mb_points:
                self.mb_pt_idx = (self.mb_pt_idx - 1) % len(self.mb_points)
            elif key == "DOWN" and self.mb_points:
                self.mb_pt_idx = (self.mb_pt_idx + 1) % len(self.mb_points)
            elif key == "ENTER":
                self._mb_poll_async()
            elif key == "R":
                self.mb_polling = not self.mb_polling
                self.toast("定时轮询已开启 (1s)" if self.mb_polling else "已停止轮询")
                if self.mb_polling:
                    self._mb_poll_async()
            elif key == "W" and self.mb_points:
                if self.mb_readonly:
                    self.toast("只读锁开启，先按 L 解锁写入")
                    return
                pt = self.mb_points[self.mb_pt_idx]
                if int(pt.get("fc", 3)) in (2, 4):
                    self.toast("该功能码为只读输入区")
                    return
                self.open_editor(
                    f"写入 {pt.get('name', pt.get('address'))} ({pt.get('dtype')})",
                    "",
                    [],
                    lambda val, p=pt: self._mb_write_with_confirm(p, val),
                )
            elif key == "N":
                def add_pt(v: str) -> None:
                    # Format: addr[,fc[,dtype[,name]]] e.g. 100,3,UINT16,速度
                    parts = [x.strip() for x in v.split(",")]
                    addr = parts[0] if parts else "0"
                    fc = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 3
                    dtype = parts[2].upper() if len(parts) > 2 and parts[2].upper() in MODBUS_TYPES else ("BOOL" if fc in (1, 2) else "UINT16")
                    name = parts[3] if len(parts) > 3 and parts[3] else f"FC{fc}:{addr}"
                    self.mb_points.append({"name": name, "fc": fc, "address": addr, "dtype": dtype, "count": 1, "byte_order": self.mb_byte_order})
                    self.mb_pt_idx = len(self.mb_points) - 1
                    self._save_modbus_cfg()
                self.open_editor("新增点位 地址,FC,类型,名称", "0,3,UINT16,寄存器0", [], add_pt)
            elif key == "D" and self.mb_points:
                self.mb_points.pop(self.mb_pt_idx)
                self.mb_pt_idx = max(0, min(self.mb_pt_idx, len(self.mb_points) - 1))
                self.mb_pt_results = []
                self._save_modbus_cfg()
                self.toast("已删除点位")
        else:
            if key == "M":
                idx = MODBUS_READ_FCS.index(self.mb_single_fc) if self.mb_single_fc in MODBUS_READ_FCS else 0
                self.mb_single_fc = MODBUS_READ_FCS[(idx + 1) % len(MODBUS_READ_FCS)]
                if self.mb_single_fc in (1, 2):
                    self.mb_single_dtype = "BOOL"
                elif self.mb_single_dtype == "BOOL":
                    self.mb_single_dtype = "UINT16"
            elif key == "A":
                def set_addr(v: str) -> None:
                    self.mb_single_addr = v.strip() or "0"
                self.open_editor("寄存器/线圈地址 (支持40001)", self.mb_single_addr, [], set_addr)
            elif key == "T":
                idx = MODBUS_TYPES.index(self.mb_single_dtype) if self.mb_single_dtype in MODBUS_TYPES else 0
                self.mb_single_dtype = MODBUS_TYPES[(idx + 1) % len(MODBUS_TYPES)]
            elif key == "ENTER":
                self._mb_read_single_async()
            elif key == "W":
                if self.mb_readonly:
                    self.toast("只读锁开启，先按 L 解锁写入")
                    return
                if self.mb_single_fc in (2, 4):
                    self.toast("FC02/FC04 为只读区")
                    return
                pt = {
                    "fc": self.mb_single_fc,
                    "address": self.mb_single_addr,
                    "dtype": self.mb_single_dtype,
                    "count": self.mb_single_count,
                    "byte_order": self.mb_byte_order,
                }
                self.open_editor(
                    f"写入 FC0{self.mb_single_fc}:{self.mb_single_addr} ({self.mb_single_dtype})",
                    "",
                    [],
                    lambda val, p=pt: self._mb_write_with_confirm(p, val),
                )

    def _key_s7(self, key: str) -> None:
        if key in ("LEFT", "RIGHT", "TAB"):
            self.s7_view = 1 - self.s7_view
            return
        if key == "L":
            self.s7_readonly = not self.s7_readonly
            self._save_s7_cfg()
            self.toast("只读锁已开启" if self.s7_readonly else "已解锁写入（写入前仍需二次确认）")
            return
        if key == "I":
            def set_hp(v: str) -> None:
                if ":" in v:
                    h, p = v.rsplit(":", 1)
                    self.s7_host = h.strip()
                    if p.strip().isdigit():
                        self.s7_port = int(p.strip())
                else:
                    self.s7_host = v.strip()
                self.store.add_history("s7_host", self.s7_host)
                self._save_s7_cfg()
            self.open_editor("S7 PLC IP:端口", f"{self.s7_host}:{self.s7_port}", self.store.get_history("s7_host"), set_hp)
            return
        if key == "M":
            idx = S7_MODEL_NAMES.index(self.s7_model) if self.s7_model in S7_MODEL_NAMES else 0
            self.s7_model = S7_MODEL_NAMES[(idx + 1) % len(S7_MODEL_NAMES)]
            preset = S7_MODELS[self.s7_model]
            self.s7_rack = preset["rack"]
            self.s7_slot = preset["slot"]
            self._save_s7_cfg()
            self.toast(f"型号: {self.s7_model} (R{self.s7_rack}/S{self.s7_slot})")
            return
        if key == "G":
            def set_rs(v: str) -> None:
                parts = v.replace("/", ",").replace(":", ",").split(",")
                if len(parts) >= 2 and parts[0].strip().isdigit() and parts[1].strip().isdigit():
                    self.s7_rack = int(parts[0].strip())
                    self.s7_slot = int(parts[1].strip())
                    self.s7_model = "自定义"
                    self._save_s7_cfg()
            self.open_editor("自定义 机架,槽号 (如 0,2)", f"{self.s7_rack},{self.s7_slot}", [], set_rs)
            return

        if self.s7_view == 0:
            if key == "UP" and self.s7_points:
                self.s7_pt_idx = (self.s7_pt_idx - 1) % len(self.s7_points)
            elif key == "DOWN" and self.s7_points:
                self.s7_pt_idx = (self.s7_pt_idx + 1) % len(self.s7_points)
            elif key == "ENTER":
                self._s7_poll_async()
            elif key == "R":
                self.s7_polling = not self.s7_polling
                self.toast("定时轮询已开启 (1s)" if self.s7_polling else "已停止轮询")
                if self.s7_polling:
                    self._s7_poll_async()
            elif key == "W" and self.s7_points:
                if self.s7_readonly:
                    self.toast("只读锁开启，先按 L 解锁写入")
                    return
                pt = self.s7_points[self.s7_pt_idx]
                self.open_editor(
                    f"写入 {pt.get('address')} ({pt.get('dtype')})",
                    "",
                    [],
                    lambda val, p=pt: self._s7_write_with_confirm(p, val),
                )
            elif key == "N":
                def add_pt(v: str) -> None:
                    parts = [x.strip() for x in v.split(",")]
                    addr = parts[0] if parts else "DB1.DBW0"
                    dtype = parts[1].upper() if len(parts) > 1 and parts[1].upper() in S7_TYPES else ""
                    name = parts[2] if len(parts) > 2 and parts[2] else addr
                    self.s7_points.append({"name": name, "address": addr, "dtype": dtype or "INT", "length": 16})
                    self.s7_pt_idx = len(self.s7_points) - 1
                    self._save_s7_cfg()
                self.open_editor("新增点位 地址,类型,名称", "DB1.DBW0,INT,点位1", [], add_pt)
            elif key == "D" and self.s7_points:
                self.s7_points.pop(self.s7_pt_idx)
                self.s7_pt_idx = max(0, min(self.s7_pt_idx, len(self.s7_points) - 1))
                self.s7_pt_results = []
                self._save_s7_cfg()
                self.toast("已删除点位")
        else:
            if key == "A":
                def set_addr(v: str) -> None:
                    self.s7_single_addr = v.strip().upper() or "DB1.DBW0"
                self.open_editor("S7 地址 (如 DB1.DBD4, M0.0)", self.s7_single_addr, [], set_addr)
            elif key == "T":
                idx = S7_TYPES.index(self.s7_single_dtype) if self.s7_single_dtype in S7_TYPES else 0
                self.s7_single_dtype = S7_TYPES[(idx + 1) % len(S7_TYPES)]
            elif key == "ENTER":
                self._s7_read_single_async()
            elif key == "W":
                if self.s7_readonly:
                    self.toast("只读锁开启，先按 L 解锁写入")
                    return
                pt = {"address": self.s7_single_addr, "dtype": self.s7_single_dtype}
                self.open_editor(
                    f"写入 {self.s7_single_addr} ({self.s7_single_dtype})",
                    "",
                    [],
                    lambda val, p=pt: self._s7_write_with_confirm(p, val),
                )

    # ------------------------------------------------------------------
    # Renderers
    # ------------------------------------------------------------------
    def _draw_modbus(self, draw: Any) -> None:
        from .ui import (
            W, ACCENT, ACCENT_BG, BORDER, CARD_BG, CRIMSON, CRIMSON_BG,
            DIM, GREEN, GREEN_BG, MUTED, ROW_BG, ROW_SEL, SKY, TEXT, pill, trunc,
        )
        f = self.fonts
        # Sub-tabs + target strip (y=22..38)
        draw.rounded_rectangle((6, 22, W - 6, 38), radius=3, fill=CARD_BG, outline=BORDER)
        t0_bg = ACCENT_BG if self.mb_view == 0 else ROW_BG
        t0_fg = ACCENT if self.mb_view == 0 else MUTED
        t1_bg = ACCENT_BG if self.mb_view == 1 else ROW_BG
        t1_fg = ACCENT if self.mb_view == 1 else MUTED
        w0 = pill(draw, 8, 24, "点位表", f.tiny, t0_bg, t0_fg, px=4, h=12)
        w1 = pill(draw, 11 + w0, 24, "单点", f.tiny, t1_bg, t1_fg, px=4, h=12)
        info = f"{self.mb_host}:{self.mb_port} ID:{self.mb_unit_id} {self.mb_byte_order}"
        draw.text((16 + w0 + w1, 25), trunc(draw, info, f.tiny, W - 24 - w0 - w1), font=f.tiny, fill=SKY)

        if self.mb_view == 0:
            if not self.mb_points:
                draw.text((12, 64), "暂无点位，按 [N] 新增或用手机网页端导入", font=f.small, fill=MUTED)
                return
            visible = 5
            start = max(0, min(self.mb_pt_idx - 2, len(self.mb_points) - visible))
            for row_i, pt in enumerate(self.mb_points[start:start + visible]):
                idx = start + row_i
                y = 41 + row_i * 22
                sel = idx == self.mb_pt_idx
                draw.rounded_rectangle((6, y, W - 6, y + 20), radius=3, fill=ROW_SEL if sel else ROW_BG, outline=ACCENT if sel else BORDER)
                name = str(pt.get("name") or f"P{idx + 1}")
                meta = f"FC0{pt.get('fc', 3)}:{pt.get('address', 0)} {pt.get('dtype', 'UINT16')}"
                draw.text((11, y + 4), trunc(draw, name, f.small, 92), font=f.small, fill=TEXT)
                draw.text((106, y + 5), trunc(draw, meta, f.tiny, 112), font=f.tiny, fill=MUTED)
                res = self.mb_pt_results[idx] if idx < len(self.mb_pt_results) else None
                if res is None:
                    vtxt, vcol = "--", DIM
                elif res.get("ok"):
                    vtxt, vcol = str(res.get("display", "")), GREEN
                else:
                    vtxt, vcol = "ERR", CRIMSON
                vtxt = trunc(draw, vtxt, f.small, 88)
                vw = int(draw.textlength(vtxt, font=f.small))
                draw.text((W - 11 - vw, y + 4), vtxt, font=f.small, fill=vcol)
        else:
            draw.rounded_rectangle((6, 42, W - 6, 86), radius=4, fill=CARD_BG, outline=BORDER)
            draw.text((12, 46), f"功能码[M]: FC0{self.mb_single_fc}   地址[A]: {self.mb_single_addr}", font=f.small, fill=TEXT)
            draw.text((12, 65), f"类型[T]: {self.mb_single_dtype}   字节序[B]: {self.mb_byte_order}", font=f.small, fill=SKY)

            draw.rounded_rectangle((6, 91, W - 6, 148), radius=4, fill=ROW_BG, outline=BORDER)
            if self.mb_busy:
                draw.text((12, 108), "正在通讯...", font=f.body, fill=ACCENT)
            elif not self.mb_single_res:
                draw.text((12, 108), "按 [Enter] 读取   按 [W] 写入", font=f.small, fill=MUTED)
            elif self.mb_single_res.get("ok"):
                draw.text((12, 96), f"数值: {trunc(draw, str(self.mb_single_res.get('display', '')), f.body, 210)}", font=f.body, fill=GREEN)
                draw.text((12, 115), f"原始: {trunc(draw, str(self.mb_single_res.get('raw', '')), f.tiny, 290)}", font=f.tiny, fill=MUTED)
                draw.text((12, 130), f"耗时: {self.mb_single_res.get('rtt_ms', 0)} ms", font=f.tiny, fill=DIM)
            else:
                draw.text((12, 98), "读取失败:", font=f.small, fill=CRIMSON)
                err = str(self.mb_single_res.get("error", ""))
                draw.text((12, 115), trunc(draw, err, f.tiny, W - 24), font=f.tiny, fill=TEXT)
                if len(err) > 36:
                    draw.text((12, 130), trunc(draw, err[36:], f.tiny, W - 24), font=f.tiny, fill=MUTED)

    def _draw_s7(self, draw: Any) -> None:
        from .ui import (
            W, ACCENT, ACCENT_BG, BORDER, CARD_BG, CRIMSON,
            DIM, GREEN, MUTED, ROW_BG, ROW_SEL, SKY, TEXT, pill, trunc,
        )
        f = self.fonts
        draw.rounded_rectangle((6, 22, W - 6, 38), radius=3, fill=CARD_BG, outline=BORDER)
        t0_bg = ACCENT_BG if self.s7_view == 0 else ROW_BG
        t0_fg = ACCENT if self.s7_view == 0 else MUTED
        t1_bg = ACCENT_BG if self.s7_view == 1 else ROW_BG
        t1_fg = ACCENT if self.s7_view == 1 else MUTED
        w0 = pill(draw, 8, 24, "点位表", f.tiny, t0_bg, t0_fg, px=4, h=12)
        w1 = pill(draw, 11 + w0, 24, "单点", f.tiny, t1_bg, t1_fg, px=4, h=12)
        info = f"{self.s7_host} {self.s7_model} R{self.s7_rack}/S{self.s7_slot}"
        draw.text((16 + w0 + w1, 25), trunc(draw, info, f.tiny, W - 24 - w0 - w1), font=f.tiny, fill=SKY)

        if self.s7_view == 0:
            if not self.s7_points:
                draw.text((12, 64), "暂无点位，按 [N] 新增或用手机网页端导入", font=f.small, fill=MUTED)
                return
            visible = 5
            start = max(0, min(self.s7_pt_idx - 2, len(self.s7_points) - visible))
            for row_i, pt in enumerate(self.s7_points[start:start + visible]):
                idx = start + row_i
                y = 41 + row_i * 22
                sel = idx == self.s7_pt_idx
                draw.rounded_rectangle((6, y, W - 6, y + 20), radius=3, fill=ROW_SEL if sel else ROW_BG, outline=ACCENT if sel else BORDER)
                name = str(pt.get("name") or pt.get("address", ""))
                meta = f"{pt.get('address', '')} {pt.get('dtype', '')}"
                draw.text((11, y + 4), trunc(draw, name, f.small, 86), font=f.small, fill=TEXT)
                draw.text((100, y + 5), trunc(draw, meta, f.tiny, 120), font=f.tiny, fill=MUTED)
                res = self.s7_pt_results[idx] if idx < len(self.s7_pt_results) else None
                if res is None:
                    vtxt, vcol = "--", DIM
                elif res.get("ok"):
                    vtxt, vcol = str(res.get("display", "")), GREEN
                else:
                    vtxt, vcol = "ERR", CRIMSON
                vtxt = trunc(draw, vtxt, f.small, 84)
                vw = int(draw.textlength(vtxt, font=f.small))
                draw.text((W - 11 - vw, y + 4), vtxt, font=f.small, fill=vcol)
        else:
            draw.rounded_rectangle((6, 42, W - 6, 86), radius=4, fill=CARD_BG, outline=BORDER)
            draw.text((12, 46), f"地址[A]: {self.s7_single_addr}   类型[T]: {self.s7_single_dtype}", font=f.small, fill=TEXT)
            draw.text((12, 65), f"型号[M]: {self.s7_model}   机架/槽[G]: R{self.s7_rack}/S{self.s7_slot}", font=f.small, fill=SKY)

            draw.rounded_rectangle((6, 91, W - 6, 148), radius=4, fill=ROW_BG, outline=BORDER)
            if self.s7_busy:
                draw.text((12, 108), "正在与 PLC 通讯...", font=f.body, fill=ACCENT)
            elif not self.s7_single_res:
                draw.text((12, 102), "按 [Enter] 读取   按 [W] 写入", font=f.small, fill=MUTED)
                draw.text((12, 122), "1200/1500需开PUT/GET且DB关闭优化访问", font=f.tiny, fill=DIM)
            elif self.s7_single_res.get("ok"):
                draw.text((12, 96), f"数值: {trunc(draw, str(self.s7_single_res.get('display', '')), f.body, 210)}", font=f.body, fill=GREEN)
                draw.text((12, 115), f"原始: {trunc(draw, str(self.s7_single_res.get('raw', '')), f.tiny, 290)}", font=f.tiny, fill=MUTED)
                draw.text((12, 130), f"耗时: {self.s7_single_res.get('rtt_ms', 0)} ms", font=f.tiny, fill=DIM)
            else:
                draw.text((12, 96), "通讯失败:", font=f.small, fill=CRIMSON)
                err = str(self.s7_single_res.get("error", ""))
                draw.text((12, 113), trunc(draw, err, f.tiny, W - 24), font=f.tiny, fill=TEXT)
                if len(err) > 35:
                    draw.text((12, 129), trunc(draw, err[35:], f.tiny, W - 24), font=f.tiny, fill=MUTED)

    def _draw_confirm_modal(self, draw: Any) -> None:
        from .ui import W, CRIMSON, CRIMSON_BG, GREEN, MUTED, TEXT, trunc
        f = self.fonts
        draw.rounded_rectangle((14, 28, W - 14, 142), radius=6, fill=(20, 14, 24), outline=CRIMSON, width=2)
        draw.rounded_rectangle((16, 30, W - 16, 49), radius=4, fill=CRIMSON_BG)
        draw.text((22, 33), trunc(draw, self.confirm_title, f.small, W - 44), font=f.small, fill=CRIMSON)
        for i, line in enumerate(self.confirm_lines[:4]):
            draw.text((22, 54 + i * 16), trunc(draw, line, f.small, W - 44), font=f.small, fill=TEXT if i < 3 else CRIMSON)
        draw.text((22, 123), getattr(self, "confirm_ok_label", "[Enter] 确认写入"), font=f.small, fill=GREEN)
        draw.text((182, 123), "[Esc] 取消", font=f.small, fill=MUTED)
