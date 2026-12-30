"""320x170 LCD UI mixin for Serial / UART communications tool."""

from __future__ import annotations

import os
from typing import Any

from .serial_tool import (
    BAUD_RATES,
    DATA_BITS_LIST,
    LINE_ENDING_LABELS,
    LINE_ENDINGS,
    PARITY_LIST,
    STOP_BITS_LIST,
    SerialManager,
    list_serial_ports,
)


class SerialUIMixin:
    def _init_serial_state(self) -> None:
        sr = self.store.get_serial()
        self.serial_mgr = SerialManager()
        self.serial_ports: list[dict[str, str]] = []
        self.serial_port_idx = 0
        self.serial_port = str(sr.get("port", ""))
        self.serial_baud = int(sr.get("baudrate", 115200))
        self.serial_databits = int(sr.get("databits", 8))
        self.serial_parity = str(sr.get("parity", "N"))
        self.serial_stopbits = int(sr.get("stopbits", 1))
        self.serial_hex = bool(sr.get("hex_mode", False))
        self.serial_line_ending = str(sr.get("line_ending", "crlf"))
        self.serial_show_ts = bool(sr.get("show_ts", True))
        self.serial_payload = "AT"
        self.serial_scroll = 0
        self.serial_quick_idx = 0

    def _save_serial_cfg(self) -> None:
        self.store.save_serial({
            "port": self.serial_port,
            "baudrate": self.serial_baud,
            "databits": self.serial_databits,
            "parity": self.serial_parity,
            "stopbits": self.serial_stopbits,
            "hex_mode": self.serial_hex,
            "line_ending": self.serial_line_ending,
            "show_ts": self.serial_show_ts,
        })

    def _refresh_serial_ports(self) -> None:
        self.serial_ports = list_serial_ports()
        if self.serial_ports:
            paths = [p["port"] for p in self.serial_ports]
            if self.serial_port in paths:
                self.serial_port_idx = paths.index(self.serial_port)
            else:
                self.serial_port_idx = 0
                self.serial_port = self.serial_ports[0]["port"]

    def _key_serial(self, key: str) -> None:
        if key == "ENTER":
            if self.serial_mgr.is_open:
                self.serial_mgr.close()
                self.toast("已关闭串口")
            else:
                if not self.serial_port:
                    self._refresh_serial_ports()
                ok, msg = self.serial_mgr.open(
                    self.serial_port,
                    baudrate=self.serial_baud,
                    databits=self.serial_databits,
                    parity=self.serial_parity,
                    stopbits=self.serial_stopbits,
                )
                self.toast(msg, 2.8 if not ok else 1.8)
        elif key == "I":
            self._refresh_serial_ports()
            if not self.serial_ports:
                self.toast("未检测到可用串口 (ttyUSB/ttyACM)")
                return
            self.serial_port_idx = (self.serial_port_idx + 1) % len(self.serial_ports)
            self.serial_port = self.serial_ports[self.serial_port_idx]["port"]
            self._save_serial_cfg()
            self.toast(f"串口: {os.path.basename(self.serial_port)}")
        elif key == "B":
            idx = BAUD_RATES.index(self.serial_baud) if self.serial_baud in BAUD_RATES else 4
            self.serial_baud = BAUD_RATES[(idx + 1) % len(BAUD_RATES)]
            self._save_serial_cfg()
            self.toast(f"波特率: {self.serial_baud}")
        elif key == "M":
            # Cycle common framing presets: 8N1 -> 8E1 -> 8O1 -> 8N2 -> 7E1
            presets = [(8, "N", 1), (8, "E", 1), (8, "O", 1), (8, "N", 2), (7, "E", 1)]
            cur = (self.serial_databits, self.serial_parity, self.serial_stopbits)
            idx = presets.index(cur) if cur in presets else 0
            self.serial_databits, self.serial_parity, self.serial_stopbits = presets[(idx + 1) % len(presets)]
            self._save_serial_cfg()
            self.toast(f"格式: {self.serial_databits}{self.serial_parity}{self.serial_stopbits}")
        elif key == "H":
            self.serial_hex = not self.serial_hex
            self._save_serial_cfg()
            self.toast("显示/发送: HEX" if self.serial_hex else "显示/发送: ASCII")
        elif key == "E":
            idx = LINE_ENDINGS.index(self.serial_line_ending) if self.serial_line_ending in LINE_ENDINGS else 0
            self.serial_line_ending = LINE_ENDINGS[(idx + 1) % len(LINE_ENDINGS)]
            self._save_serial_cfg()
            self.toast(f"结尾: {LINE_ENDING_LABELS[self.serial_line_ending]}")
        elif key == "T":
            def set_tx(v: str) -> None:
                self.serial_payload = v
                self.store.add_history("serial_tx", v)
            self.open_editor("串口发送内容" + (" (HEX)" if self.serial_hex else ""), self.serial_payload, self.store.get_history("serial_tx"), set_tx)
        elif key == "S":
            ok, msg = self.serial_mgr.send(self.serial_payload, is_hex=self.serial_hex, line_ending=self.serial_line_ending)
            if not ok:
                self.toast(msg, 2.4)
        elif key == "N":
            cmds = self.store.get_serial().get("quick_cmds", [])
            if cmds:
                self.serial_quick_idx = (self.serial_quick_idx + 1) % len(cmds)
                c = cmds[self.serial_quick_idx]
                self.serial_payload = str(c.get("data", ""))
                self.serial_hex = bool(c.get("is_hex", False))
                self.serial_line_ending = str(c.get("line_ending", "crlf"))
                self.toast(f"快捷: {c.get('name', self.serial_payload)}")
        elif key == "P":
            self.serial_mgr.paused = not self.serial_mgr.paused
            self.toast("已暂停接收显示" if self.serial_mgr.paused else "恢复接收显示")
        elif key == "R":
            self.serial_mgr.clear_logs()
            self.serial_scroll = 0
            self.toast("已清空日志")
        elif key == "UP":
            self.serial_scroll = min(self.serial_scroll + 1, 100)
        elif key == "DOWN":
            self.serial_scroll = max(0, self.serial_scroll - 1)

    def _draw_serial(self, draw: Any) -> None:
        from .ui import (
            W, ACCENT, ACCENT_BG, BORDER, CARD_BG, CRIMSON, DIM, GREEN,
            MUTED, ROW_BG, SKY, TEXT, pill, trunc,
        )
        f = self.fonts
        st = self.serial_mgr.status()
        # Parameter strip (y=22..38)
        draw.rounded_rectangle((6, 22, W - 6, 38), radius=3, fill=CARD_BG, outline=BORDER)
        pname = os.path.basename(self.serial_port) if self.serial_port else "无串口"
        fmt = f"{self.serial_baud} {self.serial_databits}{self.serial_parity}{self.serial_stopbits}"
        mode = "HEX" if self.serial_hex else f"ASC({LINE_ENDING_LABELS[self.serial_line_ending]})"
        draw.text((10, 25), trunc(draw, f"{pname} {fmt}", f.tiny, 160), font=f.tiny, fill=SKY)
        pill(draw, 174, 24, mode, f.tiny, ACCENT_BG if self.serial_hex else ROW_BG, ACCENT if self.serial_hex else TEXT, px=4, h=12)
        cnt = f"R:{st['rx_bytes']} T:{st['tx_bytes']}"
        cw = int(draw.textlength(cnt, font=f.tiny))
        draw.text((W - 10 - cw, 25), cnt, font=f.tiny, fill=MUTED)

        # Log panel (y=41..133)
        draw.rounded_rectangle((6, 41, W - 6, 133), radius=4, fill=ROW_BG, outline=BORDER)
        logs = st.get("logs", [])
        if st.get("last_error") and not st.get("open"):
            draw.text((11, 50), "串口错误:", font=f.small, fill=CRIMSON)
            err = str(st["last_error"])
            draw.text((11, 67), trunc(draw, err, f.tiny, W - 22), font=f.tiny, fill=TEXT)
            if len(err) > 34:
                draw.text((11, 83), trunc(draw, err[34:], f.tiny, W - 22), font=f.tiny, fill=MUTED)
        elif not logs:
            hint = "串口已打开，等待数据..." if st.get("open") else "按 [Enter] 打开串口，[I] 选端口，[B] 调波特率"
            draw.text((11, 78), trunc(draw, hint, f.small, W - 22), font=f.small, fill=MUTED)
        else:
            max_lines = 6
            end = max(0, len(logs) - self.serial_scroll)
            start = max(0, end - max_lines)
            for i, item in enumerate(logs[start:end]):
                y = 44 + i * 14
                d = item.get("dir", "RX")
                col = SKY if d == "TX" else GREEN
                ts = f"{item.get('ts', '')} " if self.serial_show_ts else ""
                body = item.get("hex", "") if self.serial_hex else item.get("ascii", "").replace("\r", "").replace("\n", " ")
                line = f"{ts}{d}> {body}"
                draw.text((10, y), trunc(draw, line, f.tiny, W - 20), font=f.tiny, fill=col)

        # Send bar (y=136..151)
        draw.rounded_rectangle((6, 136, W - 6, 151), radius=3, fill=CARD_BG, outline=BORDER)
        draw.text((10, 138), trunc(draw, f"发[S/T]: {self.serial_payload}", f.tiny, W - 78), font=f.tiny, fill=TEXT)
        st_txt = "暂停" if st.get("paused") else ("在线" if st.get("open") else "关闭")
        st_col = ACCENT if st.get("paused") else (GREEN if st.get("open") else DIM)
        sw = int(draw.textlength(st_txt, font=f.tiny))
        draw.text((W - 10 - sw, 138), st_txt, font=f.tiny, fill=st_col)
