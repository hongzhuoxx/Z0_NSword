"""320x170 rendering and keyboard controls for the Wi-Fi analyzer."""

from __future__ import annotations

from typing import Any

from .wifi import calculate_congestion, parse_nmcli_wifi, sort_aps


def signal_color(pct: int) -> tuple[int, int, int]:
    if pct >= 60:
        return (16, 185, 129)
    if pct >= 35:
        return (245, 158, 11)
    return (239, 68, 68)


def bars(draw: Any, x: int, y: int, pct: int) -> None:
    n = 0 if pct <= 0 else (1 if pct < 25 else (2 if pct < 50 else (3 if pct < 75 else 4)))
    col = signal_color(pct)
    for i in range(4):
        h = 3 + i * 3
        x0 = x + i * 4
        draw.rectangle((x0, y + 12 - h, x0 + 2, y + 12), fill=col if i < n else (50, 60, 82))


def dbm_text(dbm: Any, estimated: bool = False) -> str:
    if dbm is None:
        return "--"
    return ("≈" if estimated else "") + f"{dbm} dBm"


def short_band(band: str) -> str:
    return {"2.4 GHz": "2.4G", "5 GHz": "5G", "6 GHz": "6G"}.get(band, band)


class WifiUIMixin:
    def _open_tool(self, idx: int) -> None:
        self.active_tool = idx
        if idx == 6:
            self.wifi_idx = 0
            self.wifi_view = 0
            self.wifi_detail = False
            if not self.preview:
                self.wifi.activate()

    def wifi_leave_detail(self) -> bool:
        if self.tab == 2 and self.active_tool == 6 and self.wifi_detail:
            self.wifi_detail = False
            return True
        return False

    def _key_wifi(self, key: str) -> bool:
        if self.wifi_detail:
            if key in ("BACK", "ENTER", "D"):
                self.wifi_detail = False
                return True
            if key == "R":
                self.wifi.start_scan()
            return True
        if key == "BACK":
            return False
        if key in ("LEFT", "RIGHT", "TAB"):
            self.wifi_view = (self.wifi_view + (-1 if key == "LEFT" else 1)) % 3
        elif key in ("1", "2", "3"):
            self.wifi_view = int(key) - 1
        elif key == "R":
            if not self.preview:
                self.wifi.start_scan()
        elif key == "S" and self.wifi_view == 0:
            self.wifi_sort = "channel" if self.wifi_sort == "signal" else "signal"
            self.wifi_idx = 0
        elif key == "M" or (key in ("UP", "DOWN") and self.wifi_view == 1):
            if self.wifi_view == 1:
                self.wifi_band = "5 GHz" if self.wifi_band == "2.4 GHz" else "2.4 GHz"
        elif self.wifi_view == 0:
            aps = sort_aps(self.wifi.snapshot()["aps"], self.wifi_sort)
            if aps:
                self.wifi_idx = min(self.wifi_idx, len(aps) - 1)
                if key == "UP":
                    self.wifi_idx = (self.wifi_idx - 1) % len(aps)
                elif key == "DOWN":
                    self.wifi_idx = (self.wifi_idx + 1) % len(aps)
                elif key in ("ENTER", "D"):
                    self.wifi_selected = dict(aps[self.wifi_idx])
                    self.wifi_detail = True
        elif self.wifi_view == 2 and key == "ENTER":
            with self.wifi._lock:
                self.wifi._history = self.wifi._history[-1:]
            self.toast("已重置信号曲线")
        return True

    def _draw_wifi(self, draw: Any) -> None:
        from .ui import (
            W, ACCENT, ACCENT_BG, BORDER, CARD_BG, GREEN, GREEN_BG, ROW_BG,
            ROW_SEL, TEXT, MUTED, DIM, SKY, CRIMSON, pill, trunc,
        )
        f = self.fonts
        st = self.wifi.snapshot()
        if self.wifi_detail:
            ap = self.wifi_selected
            ap = next((a for a in st["aps"] if a["bssid"] == ap["bssid"] and a["band"] == ap["band"]), ap)
            draw.rounded_rectangle((6, 22, W - 6, 131), radius=5, fill=CARD_BG, outline=BORDER)
            draw.text((12, 26), trunc(draw, ap["ssid"], f.title, 220 if ap["connected"] else W - 24), font=f.title, fill=GREEN if ap["connected"] else ACCENT)
            if ap["connected"]:
                pill(draw, W - 62, 26, "已连接", f.tiny, GREEN_BG, GREEN, px=4, h=13)
            lines = [
                f"BSSID: {ap['bssid'] or '-'}  {ap['vendor']}",
                f"信道: {ap['channel']}   频段: {ap['band']}   {ap['freq'] or '-'} MHz",
                f"信号: {dbm_text(ap['dbm'], ap['dbm_estimated'])}   {ap['signal']}%",
                f"安全: {ap['security']}",
                "≈ 表示由信号百分比估算的 dBm",
            ]
            for i, line in enumerate(lines):
                draw.text((12, 46 + i * 16), trunc(draw, line, f.small, W - 24), font=f.small, fill=TEXT if i < 4 else DIM)
            draw.text((6, 136), "Esc/Enter 返回列表    R 重新扫描", font=f.tiny, fill=DIM)
            return

        for i, name in enumerate(("热点列表", "信道分布", "实时信号")):
            x = 6 + i * 62
            active = self.wifi_view == i
            draw.rounded_rectangle((x, 21, x + 58, 35), radius=3, fill=ACCENT_BG if active else ROW_BG, outline=ACCENT if active else BORDER)
            tw = draw.textlength(name, font=f.small)
            draw.text((x + (58 - tw) / 2, 22), name, font=f.small, fill=ACCENT if active else MUTED)

        if self.wifi_view == 0:
            right = ("按信号" if self.wifi_sort == "signal" else "按信道") + f" · {len(st['aps'])}个"
        elif self.wifi_view == 1:
            right = st.get("iface") or "Wi-Fi"
        else:
            right = st["live"].get("iface") or st.get("iface") or "Wi-Fi"
        if st["scanning"]:
            right = "扫描中..."
        right = trunc(draw, right, f.tiny, 119)
        draw.text((W - 7 - draw.textlength(right, font=f.tiny), 23), right, font=f.tiny, fill=MUTED)

        if self.wifi_view == 0:
            aps = sort_aps(st["aps"], self.wifi_sort)
            if not aps:
                msg = trunc(draw, st["status"], f.small, W - 24)
                draw.text(((W - draw.textlength(msg, font=f.small)) / 2, 76), msg, font=f.small, fill=MUTED)
            else:
                self.wifi_idx = min(self.wifi_idx, len(aps) - 1)
                visible = 3
                start = max(0, self.wifi_idx - visible + 1)
                # Align page start to groups for stable scrolling.
                start = (self.wifi_idx // visible) * visible
                y = 39
                for i in range(start, min(len(aps), start + visible)):
                    a = aps[i]
                    sel = i == self.wifi_idx
                    conn = a["connected"]
                    outline = ACCENT if sel else (GREEN if conn else BORDER)
                    draw.rounded_rectangle((5, y, W - 5, y + 26), radius=3, fill=GREEN_BG if conn else (ROW_SEL if sel else ROW_BG), outline=outline)
                    sig = f"{dbm_text(a['dbm'], a['dbm_estimated'])} {a['signal']}%"
                    sw = draw.textlength(sig, font=f.tiny)
                    bars(draw, 294, y + 1, a["signal"])
                    sx = 289 - sw
                    draw.text((sx, y + 2), sig, font=f.tiny, fill=signal_color(a["signal"]))
                    name = ("✓ " if conn else "") + a["ssid"]
                    draw.text((10, y + 1), trunc(draw, name, f.small, int(sx - 16)), font=f.small, fill=GREEN if conn else TEXT)
                    sec = a["security"]
                    sec = trunc(draw, sec, f.tiny, 70)
                    secw = draw.textlength(sec, font=f.tiny)
                    draw.text((W - 11 - secw, y + 13), sec, font=f.tiny, fill=CRIMSON if a["open"] else SKY)
                    info = f"CH{a['channel']} {short_band(a['band'])}  {a['bssid']}  {a['vendor']}"
                    draw.text((10, y + 13), trunc(draw, info, f.tiny, int(W - 28 - secw)), font=f.tiny, fill=MUTED)
                    y += 28
            # Status line is small; make room by checking layout below.
            status = st["status"]
            if st["updated"] and not st["scanning"]:
                status += f" · {st['updated']}"
            draw.text((6, 124), trunc(draw, status, f.tiny, W - 12), font=f.tiny, fill=DIM)
            draw.text((6, 137), "Z/C切换 S排序 R扫描 Enter详情 Esc返回", font=f.tiny, fill=MUTED)

        elif self.wifi_view == 1:
            band = self.wifi_band
            data = st["congestion"][band]
            ready = st["scanned"] and bool(st["updated"])
            rec = f"推荐信道 {data['recommended']}" if ready else "等待扫描结果"
            draw.text((7, 39), band, font=f.small, fill=TEXT)
            draw.text((62, 39), rec, font=f.small, fill=GREEN if ready else MUTED)
            count_s = f"{data['ap_count']}个热点"
            draw.text((W - 7 - draw.textlength(count_s, font=f.tiny), 40), count_s, font=f.tiny, fill=MUTED)

            x0, y0, x1, y1 = 6, 54, W - 6, 133
            draw.rounded_rectangle((x0, y0, x1, y1), radius=3, fill=CARD_BG, outline=BORDER)
            rows = data["channels"]
            if not ready:
                msg = trunc(draw, st["status"], f.small, W - 24)
                draw.text(((W - draw.textlength(msg, font=f.small)) / 2, 86), msg, font=f.small, fill=MUTED)
            else:
                base = 133 - (24 if len(rows) > 14 else 15)
                max_score = max([1.0] + [r["score"] for r in rows])
                step = (x1 - x0 - 8) / max(1, len(rows))
                draw.line((x0 + 4, base, x1 - 4, base), fill=BORDER)
                live = st["live"]
                current_ch = live.get("channel") if live.get("connected") and live.get("band") == band else None
                for i, r in enumerate(rows):
                    cx = x0 + 4 + step * (i + 0.5)
                    bw = max(3, min(14, int(step - 3)))
                    recommended = r["channel"] == data["recommended"]
                    if r["score"] > 0:
                        h = max(2, int((base - y0 - 5) * r["score"] / max_score))
                        col = GREEN if recommended else (SKY if r["channel"] == current_ch else ACCENT)
                        draw.rectangle((int(cx - bw / 2), base - h, int(cx + bw / 2), base - 1), fill=col)
                    elif recommended:
                        draw.rectangle((int(cx - bw / 2), base - 3, int(cx + bw / 2), base - 1), fill=GREEN)
                    label = str(r["channel"])
                    lw = draw.textlength(label, font=f.tiny)
                    ly = base + 2 + ((11 if i % 2 else 0) if len(rows) > 14 else 0)
                    col = GREEN if recommended else (SKY if r["channel"] == current_ch else MUTED)
                    draw.text((cx - lw / 2, ly), label, font=f.tiny, fill=col)
            draw.text((6, 137), "M切换频段 R扫描   绿:推荐  蓝:当前  Z/C切换", font=f.tiny, fill=MUTED)

        else:
            live = st["live"]
            if not live.get("connected"):
                msg = trunc(draw, live.get("message") or "当前未连接 Wi-Fi", f.body, W - 24)
                draw.text(((W - draw.textlength(msg, font=f.body)) / 2, 76), msg, font=f.body, fill=MUTED)
            else:
                draw.text((7, 39), trunc(draw, live.get("ssid", ""), f.body, 190), font=f.body, fill=GREEN)
                channel = f"CH{live.get('channel', 0)} {short_band(live.get('band', ''))}"
                draw.text((W - 7 - draw.textlength(channel, font=f.small), 40), channel, font=f.small, fill=MUTED)
                pct = int(live.get("signal") or 0)
                draw.text((7, 56), dbm_text(live.get("dbm"), bool(live.get("estimated"))), font=f.big, fill=signal_color(pct))
                bars(draw, 174, 60, pct)
                draw.text((195, 59), f"{pct}%", font=f.body, fill=TEXT)
                vals = [h["dbm"] for h in st["history"] if h.get("dbm") is not None]
                if vals:
                    stats = f"最低 {min(vals)}   平均 {sum(vals)/len(vals):.0f}   最高 {max(vals)} dBm"
                    draw.text((7, 78), stats, font=f.tiny, fill=MUTED)

                gx0, gy0, gx1, gy1 = 6, 92, W - 6, 134
                draw.rounded_rectangle((gx0, gy0, gx1, gy1), radius=3, fill=CARD_BG, outline=BORDER)
                draw.text((gx0 + 3, gy0), "-30", font=f.tiny, fill=DIM)
                draw.text((gx0 + 3, gy1 - 11), "-100", font=f.tiny, fill=DIM)
                hist = st["history"][-60:]
                pts = []
                for i, h in enumerate(hist):
                    if h.get("dbm") is None:
                        continue
                    val = max(-100, min(-30, h["dbm"]))
                    px = gx0 + 29 + (gx1 - gx0 - 36) * i / max(1, len(hist) - 1)
                    py = gy1 - 5 - (val + 100) / 70 * (gy1 - gy0 - 10)
                    pts.append((px, py))
                if len(pts) >= 2:
                    draw.line(pts, fill=GREEN, width=2)
                elif pts:
                    px, py = pts[0]
                    draw.ellipse((px - 2, py - 2, px + 2, py + 2), fill=GREEN)
            draw.text((6, 137), "每秒更新   Enter重置曲线   Z/C切换   Esc返回", font=f.tiny, fill=MUTED)

    def load_wifi_sample(self) -> None:
        def row(active: str, ssid: str, mac: str, ch: int, sig: int, sec: str) -> str:
            freq = 5180 if ch == 36 else (2412 + (ch - 1) * 5 if ch <= 13 else 5000 + ch * 5)
            return ":".join([active, ssid, mac.replace(":", "\\:"), str(ch), f"{freq} MHz", str(sig), sec])

        sample = "\n".join([
            row("*", "Home-5G", "50:c7:bf:12:34:56", 36, 90, "WPA2 WPA3"),
            row("", "Home-2.4G", "50:c7:bf:12:34:57", 1, 82, "WPA2"),
            row("", "Neighbor", "3c:84:27:11:22:33", 6, 64, "WPA3"),
            row("", "Cafe Guest", "b8:27:eb:11:22:33", 3, 55, ""),
            row("", "Office", "00:1f:c6:aa:bb:cc", 149, 48, "WPA2"),
            row("", "", "24:6f:28:11:22:33", 6, 40, "WPA2"),
            row("", "Neighbor-2", "00:0c:42:11:22:33", 1, 32, "WPA2"),
        ])
        aps = parse_nmcli_wifi(sample)
        aps[0]["dbm"] = -48
        aps[0]["dbm_estimated"] = False
        aps[0]["signal"] = 100
        vals = [-54, -53, -55, -51, -50, -52, -49, -48, -47, -50, -49, -48, -46, -47, -49, -48]
        with self.wifi._lock:
            self.wifi._aps = aps
            self.wifi._congestion = calculate_congestion(aps)
            self.wifi._scanned = True
            self.wifi._status = "扫描完成"
            self.wifi._updated = "15:40:12"
            self.wifi._iface = "wlan0"
            self.wifi._live = {
                "connected": True, "iface": "wlan0", "bssid": aps[0]["bssid"],
                "ssid": "Home-5G", "channel": 36, "band": "5 GHz",
                "dbm": -48, "signal": 100, "estimated": False, "source": "iw",
            }
            self.wifi._history = [{"time": "15:40:12", "dbm": v} for v in vals]
