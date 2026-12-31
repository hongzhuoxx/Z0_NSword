"""LCD pages for the HTTP tool: client (custom headers/body) and test server."""

from __future__ import annotations

import threading
import time
from typing import Any

from .http_tool import (
    BODY_TEMPLATES,
    HEADER_PRESETS,
    HTTP_METHODS,
    HttpWorkbench,
    guess_content_type,
    has_header,
    pretty_json,
    set_header,
    text_to_headers,
    headers_to_text,
    validate_server_port,
)
from .tools import run_http_request

W, H = 320, 170
CARD_BG = (20, 27, 45)
ROW_BG = (19, 25, 42)
ROW_SEL = (46, 33, 52)
BORDER = (46, 58, 86)
ACCENT = (249, 115, 22)
ACCENT_BG = (68, 34, 14)
CRIMSON = (239, 68, 68)
GREEN = (16, 185, 129)
GREEN_BG = (14, 58, 46)
AMBER = (245, 158, 11)
SKY = (56, 189, 248)
TEXT = (241, 245, 249)
MUTED = (148, 163, 184)
DIM = (100, 116, 139)


def _trunc(draw, text, font, max_w):
    from .ui import trunc
    return trunc(draw, text, font, max_w)


def _pill(draw, x, y, text, font, bg, fg, px=4, h=12):
    from .ui import pill
    return pill(draw, x, y, text, font, bg, fg, px=px, h=h)


class HttpUIMixin:
    # ------------------------------------------------------------------
    # state
    # ------------------------------------------------------------------
    def _init_http_state(self) -> None:
        self.http_wb = HttpWorkbench()
        self.http_wb.server.restore_host(self.store)
        self.http_methods = list(HTTP_METHODS)
        self.http_wb.url = self.http_url
        self.http_mode = 0          # 0 client, 1 server
        self.http_view = "main"     # main | headers | presets | body | detail | srv_resp | srv_headers | logdetail
        self.http_hdr_idx = 0
        self.http_preset_idx = 0
        self.http_preset_target = "client"   # client | server
        self.http_preset_edit_idx: int | None = None
        self.http_body_target = "client"
        self.http_body_buf = ""
        self.http_body_cur = 0
        self.http_body_orig = ""
        self.http_detail_scroll = 0
        self.http_resp_view = 0      # 0 body, 1 response headers
        self.http_srv_idx = 0
        self.http_srv_resp_idx = 0
        self.http_srv_hdr_idx = 0
        self.http_log_sel = 0        # 0 = newest
        self.http_log_detail: dict[str, Any] | None = None
        self.http_hint_ct = ""

    @property
    def body_edit_active(self) -> bool:
        return self.current_screen() == "http" and self.http_view == "body"

    def _http_sync_client(self) -> None:
        wb = self.http_wb
        with wb.lock:
            wb.method = self.http_methods[self.http_method_idx]
            wb.url = self.http_url

    def http_leave_subview(self) -> bool:
        if self.current_screen() != "http":
            return False
        v = self.http_view
        if v == "main":
            return False
        if v == "presets":
            self.http_view = "srv_headers" if self.http_preset_target == "server" else "headers"
        elif v == "body":
            self.http_view = "srv_resp" if self.http_body_target == "server" else "main"
        elif v in ("srv_headers",):
            self.http_view = "srv_resp"
        else:
            self.http_view = "main"
        return True

    def http_on_leave(self) -> None:
        self.http_view = "main"
        if self.http_wb.server.running:
            self.http_wb.server.stop()

    # ------------------------------------------------------------------
    # header helpers
    # ------------------------------------------------------------------
    def _hdr_list(self, target: str) -> list[list[str]]:
        return self.http_wb.server.resp_headers if target == "server" else self.http_wb.headers

    def _apply_preset(self, target: str, name: str, value: str) -> None:
        lst = self._hdr_list(target)
        idx = self.http_preset_edit_idx
        if idx is not None and 0 <= idx < len(lst):
            lst[idx] = [name, value]
        else:
            set_header(lst, name, value)
        self.http_preset_edit_idx = None
        self.toast(f"已添加 {name}")

    def _open_preset_picker(self, target: str, edit_idx: int | None = None) -> None:
        self.http_preset_target = target
        self.http_preset_edit_idx = edit_idx
        self.http_preset_idx = 0
        self.http_view = "presets"

    def _choose_preset(self) -> None:
        i = self.http_preset_idx
        label, name, val, prompt = HEADER_PRESETS[i]
        target = self.http_preset_target
        back = "srv_headers" if target == "server" else "headers"
        if prompt == "":
            self._apply_preset(target, name, val)
            self.http_view = back
        elif prompt == "value":
            what = "Token" if name == "Authorization" else "Key"

            def _done(v: str) -> None:
                value = ("Bearer " + v.strip()) if name == "Authorization" else v.strip()
                self._apply_preset(target, name, value)
                self.http_view = back

            self.http_view = back
            self.open_editor(f"{name}: 输入 {what}", "", [], _done, allow_empty=True)
        elif prompt == "basic":
            def _user(u: str) -> None:
                def _pw(p: str) -> None:
                    from .http_tool import basic_auth_value
                    self._apply_preset(target, "Authorization", basic_auth_value(u, p))
                    self.http_view = back
                self.open_editor("Basic 密码", "", [], _pw, allow_empty=True)
            self.http_view = back
            self.open_editor("Basic 用户名", "", [], _user, allow_empty=True)
        else:  # custom
            def _name(n: str) -> None:
                n = n.strip()
                if not n:
                    return

                def _val(v: str) -> None:
                    self._apply_preset(target, n, v.strip())
                    self.http_view = back
                self.open_editor(f"{n}: 值", "", [], _val, allow_empty=True)
            self.http_view = back
            self.open_editor("自定义请求头名称", "", [], _name)

    def _edit_header_row(self, target: str, idx: int) -> None:
        lst = self._hdr_list(target)
        if not (0 <= idx < len(lst)):
            return
        name = lst[idx][0]

        def _val(v: str) -> None:
            if 0 <= idx < len(lst):
                lst[idx][1] = v
        self.open_editor(f"{name}: 值", lst[idx][1], [], _val, allow_empty=True)

    # ------------------------------------------------------------------
    # body editor
    # ------------------------------------------------------------------
    def _open_body_editor(self, target: str) -> None:
        self.http_body_target = target
        self.http_body_orig = self.http_wb.server.resp_body if target == "server" else self.http_wb.body
        self.http_body_buf = self.http_body_orig
        self.http_body_cur = len(self.http_body_buf)
        self.http_view = "body"

    def _body_finish(self, save: bool) -> None:
        if save:
            if self.http_body_target == "server":
                self.http_wb.server.set_config(body=self.http_body_buf)
            else:
                self.http_wb.body = self.http_body_buf
                self._http_ct_hint()
            self.toast("已保存内容")
        else:
            self.toast("已取消编辑")
        self.http_view = "srv_resp" if self.http_body_target == "server" else "main"

    def _http_ct_hint(self) -> None:
        body = self.http_wb.body
        if body.strip() and not has_header(self.http_wb.headers, "Content-Type"):
            ct = guess_content_type(body)
            set_header(self.http_wb.headers, "Content-Type", ct)
            self.http_hint_ct = ct

    def handle_body_event(self, kind: str, val: str) -> bool:
        if kind == "KEY" and val in ("ESC_LONG", "QUIT"):
            return False
        if kind == "CHAR":
            self.http_body_buf = self.http_body_buf[: self.http_body_cur] + val + self.http_body_buf[self.http_body_cur:]
            self.http_body_cur += len(val)
            return True
        buf, cur = self.http_body_buf, self.http_body_cur
        if val == "ENTER":
            self.http_body_buf = buf[:cur] + "\n" + buf[cur:]
            self.http_body_cur = cur + 1
        elif val == "TAB":
            self._body_finish(True)
        elif val in ("ESC", "ESC_SHORT"):
            self._body_finish(False)
        elif val == "BACKSPACE":
            if cur > 0:
                self.http_body_buf = buf[: cur - 1] + buf[cur:]
                self.http_body_cur = cur - 1
        elif val == "LEFT":
            self.http_body_cur = max(0, cur - 1)
        elif val == "RIGHT":
            self.http_body_cur = min(len(buf), cur + 1)
        elif val in ("UP", "DOWN"):
            start = buf.rfind("\n", 0, cur) + 1
            col = cur - start
            if val == "UP":
                if start > 0:
                    pstart = buf.rfind("\n", 0, start - 1) + 1
                    self.http_body_cur = min(pstart + col, start - 1)
            else:
                nl = buf.find("\n", cur)
                if nl >= 0:
                    nend = buf.find("\n", nl + 1)
                    nend = len(buf) if nend < 0 else nend
                    self.http_body_cur = min(nl + 1 + col, nend)
        return True

    # ------------------------------------------------------------------
    # keys
    # ------------------------------------------------------------------
    def _key_http(self, key: str) -> None:
        v = self.http_view
        if v == "headers" or v == "srv_headers":
            self._key_http_headers(key, "server" if v == "srv_headers" else "client")
        elif v == "presets":
            n = len(HEADER_PRESETS)
            if key == "UP":
                self.http_preset_idx = (self.http_preset_idx - 1) % n
            elif key == "DOWN":
                self.http_preset_idx = (self.http_preset_idx + 1) % n
            elif key == "ENTER":
                self._choose_preset()
        elif v == "detail":
            if key == "UP":
                self.http_detail_scroll = max(0, self.http_detail_scroll - 1)
            elif key == "DOWN":
                self.http_detail_scroll += 1
            elif key == "V":
                self.http_resp_view ^= 1
                self.http_detail_scroll = 0
        elif v == "logdetail":
            if key == "UP":
                self.http_detail_scroll = max(0, self.http_detail_scroll - 1)
            elif key == "DOWN":
                self.http_detail_scroll += 1
        elif v == "srv_resp":
            self._key_http_srv_resp(key)
        elif self.http_mode == 1:
            self._key_http_server(key)
        else:
            self._key_http_client(key)

    def _key_http_client(self, key: str) -> None:
        wb = self.http_wb
        if key == "TAB":
            self.http_mode = 1
            self.http_srv_idx = 0
        elif key == "ENTER":
            self._start_http()
        elif key == "T":
            self.open_editor("HTTP/HTTPS 网址", self.http_url, "http_url",
                             lambda v: self._set_attr("http_url", "http_url", v))
        elif key == "M":
            self.http_method_idx = (self.http_method_idx + 1) % len(self.http_methods)
        elif key == "H":
            self.http_view = "headers"
            self.http_hdr_idx = 0
        elif key == "B":
            self._open_body_editor("client")
        elif key == "K":
            self._cycle_body_template("client")
        elif key == "J":
            self._pretty_body("client")
        elif key == "V":
            if self.http_result:
                self.http_view = "detail"
                self.http_detail_scroll = 0
        elif key == "S":
            favs = self.store.get_http_favorites()
            if favs:
                self.http_fav_idx = (self.http_fav_idx + 1) % len(favs)
                f = favs[self.http_fav_idx]
                self.http_url = f["url"]
                if f.get("method") in self.http_methods:
                    self.http_method_idx = self.http_methods.index(f["method"])
                wb.headers = text_to_headers(f.get("headers", ""))
                wb.body = f.get("body", "") or ""
                self.http_result = None
                self.toast(f"收藏: {f['name']}")
        elif key == "A":
            self._http_sync_client()
            self.store.add_http_favorite(self.http_url.replace("https://", "").replace("http://", "")[:22],
                                         self.http_methods[self.http_method_idx], self.http_url,
                                         headers_to_text(wb.headers), wb.body)
            self.toast("已收藏当前请求")
        elif key == "UP":
            self.http_scroll = max(0, self.http_scroll - 1)
        elif key == "DOWN":
            self.http_scroll += 1

    def _cycle_body_template(self, target: str) -> None:
        cur = self.http_wb.server.resp_body if target == "server" else self.http_wb.body
        idx = -1
        for i, (_, t) in enumerate(BODY_TEMPLATES):
            if t == cur:
                idx = i
                break
        name, t = BODY_TEMPLATES[(idx + 1) % len(BODY_TEMPLATES)]
        if target == "server":
            self.http_wb.server.set_config(body=t)
        else:
            self.http_wb.body = t
            self._http_ct_hint()
        self.toast(f"模板: {name}")

    def _pretty_body(self, target: str) -> None:
        cur = self.http_wb.server.resp_body if target == "server" else self.http_wb.body
        ok, out = pretty_json(cur)
        if not ok:
            self.toast("JSON 格式错误")
            return
        if target == "server":
            self.http_wb.server.set_config(body=out)
        else:
            self.http_wb.body = out
        self.toast("JSON 已格式化")

    def _key_http_headers(self, key: str, target: str) -> None:
        lst = self._hdr_list(target)
        idx_attr = "http_srv_hdr_idx" if target == "server" else "http_hdr_idx"
        idx = getattr(self, idx_attr)
        if key == "UP":
            idx = max(0, idx - 1)
        elif key == "DOWN":
            idx = min(max(0, len(lst) - 1), idx + 1)
        elif key == "N":
            self._open_preset_picker(target)
            return
        elif key == "P":
            self._open_preset_picker(target)
            return
        elif key == "ENTER" and lst:
            self._edit_header_row(target, min(idx, len(lst) - 1))
        elif key == "E" and lst:
            self._edit_header_row(target, min(idx, len(lst) - 1))
        elif key == "D" and lst:
            lst.pop(min(idx, len(lst) - 1))
            idx = max(0, min(idx, len(lst) - 1))
            self.toast("已删除请求头")
        setattr(self, idx_attr, idx)

    def _key_http_server(self, key: str) -> None:
        srv = self.http_wb.server
        logs = srv.get_logs()
        if key == "TAB":
            self.http_mode = 0
        elif key == "G":
            def _w() -> None:
                _, msg = srv.toggle()
                self.toast(msg)
            threading.Thread(target=_w, daemon=True).start()
        elif key in ("T", "B"):
            from .http_bind import device_addresses
            choices = ["*"] + [x["ip"] for x in device_addresses()]
            self.open_editor("监听 IP: * = 所有地址，或输入本机 IP", srv.host, choices,
                             self._set_http_listen_host, allow_empty=True)
        elif key == "N":
            from .http_bind import device_addresses
            # Cycle through all addresses and the device's current IPv4 addresses.
            choices = ["*"] + [x["ip"] for x in device_addresses() if ":" not in x["ip"]]
            idx = choices.index(srv.host) if srv.host in choices else -1
            ok, msg = srv.set_host(choices[(idx + 1) % len(choices)])
            self.toast(msg, 2.0 if ok else 3.5)
        elif key == "P":
            if srv.running:
                self.toast("请先停止服务再修改端口")
                return

            def _p(v: str) -> None:
                ok, msg = srv.set_config(port=v)
                self.toast(msg if not ok else f"端口: {srv.port}")
            self.open_editor("监听端口 (1024-65535, 不含8089)", str(srv.port), [], _p)
        elif key == "O":
            self.http_view = "srv_resp"
            self.http_srv_resp_idx = 0
        elif key == "E":
            srv.set_config(echo=not srv.echo)
            self.toast("回显模式: 开" if srv.echo else "回显模式: 关")
        elif key == "L":
            srv.clear_logs()
            self.http_log_sel = 0
            self.toast("已清空请求日志")
        elif key == "UP":
            self.http_log_sel = min(max(0, len(logs) - 1), self.http_log_sel + 1)
        elif key == "DOWN":
            self.http_log_sel = max(0, self.http_log_sel - 1)
        elif key == "ENTER" and logs:
            ordered = list(reversed(logs))
            self.http_log_detail = ordered[min(self.http_log_sel, len(ordered) - 1)]
            self.http_view = "logdetail"
            self.http_detail_scroll = 0

    def _set_http_listen_host(self, value: str) -> None:
        srv = self.http_wb.server
        v = value.strip()
        if v.count(":") == 1 or (v.startswith("[") and "]:" in v):
            host, port = v.rsplit(":", 1)
            ok, msg = srv.set_config(port=port, host=host)
        else:
            ok, msg = srv.set_host(v)
        if not ok:
            srv.error = msg
        self.toast(msg, 2.0 if ok else 3.5)

    def _key_http_srv_resp(self, key: str) -> None:
        srv = self.http_wb.server
        rows = 3
        if key == "UP":
            self.http_srv_resp_idx = (self.http_srv_resp_idx - 1) % rows
        elif key == "DOWN":
            self.http_srv_resp_idx = (self.http_srv_resp_idx + 1) % rows
        elif key == "K" and self.http_srv_resp_idx == 2:
            self._cycle_body_template("server")
        elif key == "J" and self.http_srv_resp_idx == 2:
            self._pretty_body("server")
        elif key == "ENTER":
            i = self.http_srv_resp_idx
            if i == 0:
                codes = [200, 201, 204, 400, 404, 500]

                def _c(v: str) -> None:
                    ok, msg = srv.set_config(status=v)
                    self.toast(msg if not ok else f"状态码: {srv.status}")
                if key == "ENTER":
                    self.open_editor("响应状态码 (100-599)", str(srv.status), [str(c) for c in codes], _c)
            elif i == 1:
                self.http_view = "srv_headers"
                self.http_srv_hdr_idx = 0
            else:
                self._open_body_editor("server")
        elif key == "M" and self.http_srv_resp_idx == 0:
            codes = [200, 201, 204, 400, 404, 500]
            nxt = codes[(codes.index(srv.status) + 1) % len(codes)] if srv.status in codes else 200
            srv.set_config(status=nxt)

    # ------------------------------------------------------------------
    # request
    # ------------------------------------------------------------------
    def _start_http(self) -> None:
        if self.http_running:
            return
        self.http_running = True
        self.http_scroll = 0
        self._http_sync_client()
        method = self.http_methods[self.http_method_idx]
        url = self.http_url
        self.store.add_history("http_url", url)
        wb = self.http_wb
        with wb.lock:
            headers = [list(h) for h in wb.headers]
            body = wb.body
        if body and method not in ("GET", "HEAD") and not has_header(headers, "Content-Type"):
            set_header(headers, "Content-Type", guess_content_type(body))
            with wb.lock:
                if not has_header(wb.headers, "Content-Type"):
                    set_header(wb.headers, "Content-Type", guess_content_type(body))

        def _w() -> None:
            res = run_http_request(url, method=method, headers_text=headers_to_text(headers), body=body)
            with self._lock:
                self.http_result = res
                self.http_running = False

        threading.Thread(target=_w, daemon=True).start()

    # ------------------------------------------------------------------
    # drawing
    # ------------------------------------------------------------------
    def _draw_http_tabs(self, draw, right_text: str = "") -> None:
        x = 6
        for i, label in enumerate(("客户端", "服务端")):
            active = self.http_mode == i
            w = _pill(draw, x, 23, label, self.fonts.tiny, ACCENT_BG if active else ROW_BG,
                      ACCENT if active else MUTED, px=5, h=13)
            x += w + 4
        draw.text((x + 2, 24), "[Tab]", font=self.fonts.tiny, fill=DIM)
        if right_text:
            tw = draw.textlength(right_text, font=self.fonts.tiny)
            draw.text((W - 8 - tw, 24), right_text, font=self.fonts.tiny, fill=SKY)

    def _draw_tool_http(self, draw) -> None:
        v = self.http_view
        if v == "headers" or v == "srv_headers":
            self._draw_http_headers(draw, "server" if v == "srv_headers" else "client")
        elif v == "presets":
            self._draw_http_presets(draw)
        elif v == "body":
            self._draw_http_body(draw)
        elif v == "detail":
            self._draw_http_detail(draw)
        elif v == "srv_resp":
            self._draw_http_srv_resp(draw)
        elif v == "logdetail":
            self._draw_http_logdetail(draw)
        elif self.http_mode == 1:
            self._draw_http_server(draw)
        else:
            self._draw_http_client(draw)

    def _draw_http_client(self, draw) -> None:
        wb = self.http_wb
        m = self.http_methods[self.http_method_idx]
        self._draw_http_tabs(draw)
        draw.rounded_rectangle((6, 39, W - 6, 55), radius=3, fill=CARD_BG, outline=BORDER)
        mw = _pill(draw, 9, 41, m, self.fonts.tiny, ACCENT_BG, ACCENT, px=4, h=12)
        draw.text((14 + mw, 41), _trunc(draw, self.http_url, self.fonts.small, W - 26 - mw), font=self.fonts.small, fill=TEXT)
        blen = len(wb.body.encode("utf-8"))
        info = f"请求头[H] {len(wb.headers)} 条   内容[B] {blen} B"
        draw.text((8, 58), info, font=self.fonts.tiny, fill=SKY)
        if wb.headers:
            hs = "  ".join(f"{k}: {v}" for k, v in wb.headers[:2])
            draw.text((8, 70), _trunc(draw, hs, self.fonts.tiny, W - 16), font=self.fonts.tiny, fill=MUTED)
        top = 83 if wb.headers else 72
        if self.http_running:
            draw.text((12, 100), "正在发送 HTTP 请求...", font=self.fonts.body, fill=ACCENT)
            return
        res = self.http_result
        if not res:
            draw.text((12, top + 14), "按 [Enter] 发送  [H] 请求头  [B] 内容", font=self.fonts.small, fill=MUTED)
            draw.text((12, top + 30), "[K] 内容模板  [S] 收藏  [Tab] 服务端", font=self.fonts.tiny, fill=DIM)
            return
        if not res.get("ok"):
            draw.text((12, top + 10), _trunc(draw, res.get("error", "请求失败"), self.fonts.small, W - 24), font=self.fonts.small, fill=CRIMSON)
            return
        code = res.get("status", 0)
        ccol = GREEN if 200 <= code < 300 else (AMBER if 300 <= code < 400 else CRIMSON)
        tm = res.get("timings", {})
        draw.text((8, top), _trunc(draw, f"状态 {code} {res.get('reason', '')}  {res.get('body_bytes', 0)}B  总耗时 {tm.get('total_ms', 0)}ms", self.fonts.small, W - 16), font=self.fonts.small, fill=ccol)
        draw.text((8, top + 14), f"DNS:{tm.get('dns_ms', 0)} TCP:{tm.get('connect_ms', 0)} TLS:{tm.get('tls_ms', 0)} TTFB:{tm.get('ttfb_ms', 0)}ms", font=self.fonts.tiny, fill=SKY)
        y_box = top + 27
        cert = res.get("cert")
        if cert and y_box < 118:
            draw.text((8, y_box), _trunc(draw, f"证书: {cert.get('issuer', '')} (剩{cert.get('days_left', '?')}天)", self.fonts.tiny, W - 16), font=self.fonts.tiny, fill=GREEN)
            y_box += 12
        draw.rounded_rectangle((6, y_box, W - 6, 150), radius=4, fill=ROW_BG, outline=BORDER)
        lines = (res.get("body_preview") or "").splitlines()
        max_l = max(1, (150 - y_box - 4) // 13)
        self.http_scroll = min(self.http_scroll, max(0, len(lines) - max_l))
        for i, line in enumerate(lines[self.http_scroll:self.http_scroll + max_l]):
            draw.text((10, y_box + 3 + i * 13), _trunc(draw, line, self.fonts.tiny, W - 20), font=self.fonts.tiny, fill=TEXT)

    def _draw_http_headers(self, draw, target: str) -> None:
        lst = self._hdr_list(target)
        idx = self.http_srv_hdr_idx if target == "server" else self.http_hdr_idx
        title = "响应头" if target == "server" else "请求头"
        draw.text((8, 23), f"{title} ({len(lst)} 条)", font=self.fonts.small, fill=ACCENT)
        draw.rounded_rectangle((6, 38, W - 6, 150), radius=4, fill=ROW_BG, outline=BORDER)
        if not lst:
            draw.text((12, 70), "暂无请求头，按 [N] 从预设添加", font=self.fonts.small, fill=MUTED)
            return
        rows = 6
        idx = min(idx, len(lst) - 1)
        start = max(0, min(idx - rows + 1, len(lst) - rows))
        for i, (k, v) in enumerate(lst[start:start + rows]):
            y = 42 + i * 18
            if start + i == idx:
                draw.rounded_rectangle((9, y - 2, W - 9, y + 14), radius=3, fill=ROW_SEL)
            draw.text((13, y), _trunc(draw, f"{k}: {v}", self.fonts.small, W - 28), font=self.fonts.small,
                      fill=TEXT if start + i == idx else MUTED)

    def _draw_http_presets(self, draw) -> None:
        draw.text((8, 23), "选择常用请求头", font=self.fonts.small, fill=ACCENT)
        draw.rounded_rectangle((6, 38, W - 6, 150), radius=4, fill=ROW_BG, outline=BORDER)
        rows = 6
        n = len(HEADER_PRESETS)
        idx = self.http_preset_idx
        start = max(0, min(idx - rows + 1, n - rows))
        for i in range(start, min(n, start + rows)):
            y = 42 + (i - start) * 18
            if i == idx:
                draw.rounded_rectangle((9, y - 2, W - 9, y + 14), radius=3, fill=ROW_SEL)
            draw.text((13, y), HEADER_PRESETS[i][0], font=self.fonts.small, fill=TEXT if i == idx else MUTED)

    def _body_lines(self) -> tuple[list[str], int, int]:
        buf = self.http_body_buf
        cur = self.http_body_cur
        lines = buf.split("\n")
        before = buf[:cur]
        row = before.count("\n")
        col = cur - (before.rfind("\n") + 1)
        return lines, row, col

    def _draw_http_body(self, draw) -> None:
        who = "响应内容" if self.http_body_target == "server" else "请求内容"
        blen = len(self.http_body_buf.encode("utf-8"))
        draw.text((8, 23), f"{who}编辑  {blen} B", font=self.fonts.small, fill=ACCENT)
        hint = "[Tab] 完成  [Esc] 取消"
        tw = draw.textlength(hint, font=self.fonts.tiny)
        draw.text((W - 8 - tw, 24), hint, font=self.fonts.tiny, fill=MUTED)
        draw.rounded_rectangle((6, 38, W - 6, 150), radius=4, fill=(8, 12, 20), outline=BORDER)
        lines, row, col = self._body_lines()
        rows = 7
        start = max(0, row - rows + 1)
        for i in range(start, min(len(lines), start + rows)):
            y = 41 + (i - start) * 15
            draw.text((10, y), str(i + 1), font=self.fonts.tiny, fill=DIM)
            text = lines[i]
            if i == row:
                text = text[:col] + "|" + text[col:]
            # horizontal scroll so cursor stays visible
            if i == row:
                while text and draw.textlength(text[: text.index("|") + 1], font=self.fonts.small) > W - 40:
                    text = text[1:]
            draw.text((28, y - 1), text, font=self.fonts.small, fill=TEXT)

    def _detail_lines(self, res: dict[str, Any]) -> list[tuple[str, tuple[int, int, int]]]:
        out: list[tuple[str, tuple[int, int, int]]] = []
        if not res.get("ok"):
            return [(res.get("error", "请求失败"), CRIMSON)]
        tm = res.get("timings", {})
        out.append((f"状态 {res.get('status')} {res.get('reason', '')}  {res.get('body_bytes', 0)}B  {res.get('ip', '')}", GREEN))
        out.append((f"DNS:{tm.get('dns_ms', 0)} TCP:{tm.get('connect_ms', 0)} TLS:{tm.get('tls_ms', 0)} TTFB:{tm.get('ttfb_ms', 0)} 总:{tm.get('total_ms', 0)}ms", SKY))
        cert = res.get("cert")
        if cert:
            out.append((f"证书: {cert.get('issuer', '')} (剩{cert.get('days_left', '?')}天)", GREEN))
        if self.http_resp_view == 1:
            out.append(("--- 响应头 [V] 看正文 ---", ACCENT))
            for k, v in res.get("headers", []):
                out.append((f"{k}: {v}", TEXT))
        else:
            out.append(("--- 正文 [V] 看响应头 ---", ACCENT))
            for line in (res.get("body_preview") or "").splitlines():
                out.append((line, TEXT))
        return out

    def _draw_lines_box(self, draw, lines, top=38) -> None:
        draw.rounded_rectangle((6, top, W - 6, 150), radius=4, fill=ROW_BG, outline=BORDER)
        rows = max(1, (150 - top - 4) // 14)
        self.http_detail_scroll = min(self.http_detail_scroll, max(0, len(lines) - rows))
        s = self.http_detail_scroll
        for i, (line, col) in enumerate(lines[s:s + rows]):
            draw.text((10, top + 3 + i * 14), _trunc(draw, line, self.fonts.tiny, W - 20), font=self.fonts.tiny, fill=col)

    def _draw_http_detail(self, draw) -> None:
        res = self.http_result or {}
        draw.text((8, 23), "响应详情", font=self.fonts.small, fill=ACCENT)
        self._draw_lines_box(draw, self._detail_lines(res))

    def _draw_http_server(self, draw) -> None:
        from .listeners import listen_endpoint
        srv = self.http_wb.server
        running = srv.running
        host = srv.active_host if running else srv.host
        port = srv.port
        self._draw_http_tabs(draw, f":{port}")
        st = "运行中" if running else "已停止"
        _pill(draw, 236, 23, st, self.fonts.tiny, GREEN_BG if running else ROW_BG, GREEN if running else MUTED, px=4, h=13)
        header = f"[T] 监听: {listen_endpoint(host, port)}"
        if host == "*":
            header += " (所有地址)"
        if running and srv.host != srv.active_host:
            header += f"  重启后: {srv.host}"
        draw.text((8, 39), _trunc(draw, header, self.fonts.tiny, W - 16), font=self.fonts.tiny,
                  fill=GREEN if running else TEXT)
        urls = srv.display_urls()
        if srv.error and not running:
            draw.text((8, 51), _trunc(draw, srv.error, self.fonts.tiny, W - 16), font=self.fonts.tiny, fill=CRIMSON)
        else:
            idx = int(time.monotonic() / 3) % len(urls)
            url = urls[idx]
            if len(urls) > 1:
                url += f"  ({idx + 1}/{len(urls)})"
            draw.text((8, 51), _trunc(draw, ("URL: " if running else "预计 URL: ") + url,
                                      self.fonts.tiny, W - 16), font=self.fonts.tiny, fill=GREEN if running else MUTED)
        echo = "开" if srv.echo else "关"
        draw.text((8, 63), f"响应 {srv.status}  回显[E] {echo}  共 {srv.count} 个请求", font=self.fonts.tiny, fill=SKY)
        draw.rounded_rectangle((6, 76, W - 6, 150), radius=4, fill=ROW_BG, outline=BORDER)
        logs = list(reversed(srv.get_logs()))
        if not logs:
            draw.text((12, 105), "等待请求... 日志会显示在这里", font=self.fonts.small, fill=MUTED)
            return
        rows = 4
        sel = min(self.http_log_sel, len(logs) - 1)
        start = max(0, min(sel - rows + 1, len(logs) - rows))
        for i in range(start, min(len(logs), start + rows)):
            e = logs[i]
            y = 79 + (i - start) * 17
            if i == sel:
                draw.rounded_rectangle((9, y - 1, W - 9, y + 14), radius=3, fill=ROW_SEL)
            line = f"{e['time']} {e['client']} {e['method']} {e['path']} {e['size']}B"
            draw.text((12, y), _trunc(draw, line, self.fonts.tiny, W - 24), font=self.fonts.tiny,
                      fill=TEXT if i == sel else MUTED)

    def _draw_http_srv_resp(self, draw) -> None:
        srv = self.http_wb.server
        draw.text((8, 23), "服务端响应设置", font=self.fonts.small, fill=ACCENT)
        rows = [
            ("状态码", str(srv.status) + "   [M] 切换  [Enter] 自定义"),
            ("响应头", f"{len(srv.resp_headers)} 条   [Enter] 编辑"),
            ("响应内容", f"{len(srv.resp_body.encode('utf-8'))} B   [Enter] 编辑 [K] 模板"),
        ]
        for i, (k, v) in enumerate(rows):
            y = 42 + i * 26
            sel = i == self.http_srv_resp_idx
            draw.rounded_rectangle((6, y, W - 6, y + 22), radius=3, fill=ROW_SEL if sel else ROW_BG, outline=ACCENT if sel else BORDER)
            draw.text((12, y + 5), k, font=self.fonts.small, fill=ACCENT if sel else TEXT)
            draw.text((70, y + 5), _trunc(draw, v, self.fonts.tiny, W - 82), font=self.fonts.tiny, fill=TEXT)
        draw.text((8, 124), _trunc(draw, "内容: " + srv.resp_body.replace("\n", " "), self.fonts.tiny, W - 16), font=self.fonts.tiny, fill=MUTED)

    def _draw_http_logdetail(self, draw) -> None:
        e = self.http_log_detail or {}
        draw.text((8, 23), _trunc(draw, f"请求 {e.get('method', '')} {e.get('path', '')}", self.fonts.small, W - 16), font=self.fonts.small, fill=ACCENT)
        lines: list[tuple[str, tuple[int, int, int]]] = [
            (f"{e.get('time', '')}  来自 {e.get('client', '')}  {e.get('size', 0)}B", SKY),
            ("--- 请求头 ---", ACCENT),
        ]
        for k, v in e.get("headers", []):
            lines.append((f"{k}: {v}", TEXT))
        lines.append(("--- 内容 ---", ACCENT))
        body = e.get("body", "")
        if body:
            ok, pretty = pretty_json(body)
            for line in (pretty if ok else body).splitlines():
                lines.append((line, TEXT))
        else:
            lines.append(("(空)", DIM))
        self._draw_lines_box(draw, lines)

    def _http_footer(self) -> str:
        v = self.http_view
        if v in ("headers", "srv_headers"):
            return "↑↓选择  N/P预设  Enter编辑  D删除  Esc返回"
        if v == "presets":
            return "↑↓选择  Enter使用  Esc返回"
        if v == "body":
            return "Enter换行  Tab完成  Esc取消  方向键移动"
        if v == "detail":
            return "↑↓滚动  V正文/响应头  Esc返回"
        if v == "logdetail":
            return "↑↓滚动  Esc返回"
        if v == "srv_resp":
            return "↑↓选择  Enter编辑  M状态码  K模板  Esc返回"
        if self.http_mode == 1:
            return "G启停 T监听IP N切换 P端口 O响应 Tab客户端"
        return "Enter发送 T网址 M方法 H头 B内容 V详情 Tab服务端"
