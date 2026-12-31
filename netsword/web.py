"""Ephemeral mobile-friendly Chinese Web UI for Z0_NSword (runs only while app is open)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import __version__
from .discovery import CATEGORIES
from .modbus import BYTE_ORDERS, MODBUS_TYPES, poll_modbus_points, read_modbus_point, write_modbus_point
from .s7 import S7_MODEL_NAMES, S7_MODELS, S7_TYPES, poll_s7_points, read_s7_point, write_s7_point
from .serial_tool import BAUD_RATES, SerialManager, list_serial_ports
from .tools import (
    DNS_RESOLVERS,
    DNS_TYPES,
    PORT_PRESETS,
    TcpUdpManager,
    run_dns_query,
    run_http_request,
    run_ping_once,
    run_traceroute,
    scan_ports,
)


def _load_html() -> bytes:
    from .i18n import EXACT, PHRASES
    p = Path(__file__).resolve().parent / "web_index.html"
    if not p.exists():
        return b"<h1>Z0_NSword</h1>"
    html = p.read_text(encoding="utf-8")
    table = dict(PHRASES)
    table.update({k: v for k, v in EXACT.items() if v})
    blob = json.dumps(table, ensure_ascii=False).replace("</", "<\\/")
    html = html.replace("/*__I18N__*/{}", blob)
    return html.encode("utf-8")


class EphemeralWebServer:
    """Runs on port 8089 only while the NetSword UI is open; stops cleanly on exit."""

    def __init__(
        self,
        get_state_cb: Callable[[], dict[str, Any]],
        trigger_scan_cb: Callable[[int], None],
        store: Any,
        tcp_mgr: TcpUdpManager,
        port: int = 8089,
    ) -> None:
        self.get_state_cb = get_state_cb
        self.trigger_scan_cb = trigger_scan_cb
        self.store = store
        self.tcp_mgr = tcp_mgr
        self.port = port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.running = False
        self.wifi: Any = None
        self.serial_mgr: SerialManager | None = None
        self.netcfg: Any = None
        self.lang_getter: Callable[[], str] | None = None
        self.lang_setter: Callable[[str], str] | None = None

    def get_lang(self) -> str:
        try:
            return "en" if self.lang_getter and self.lang_getter() == "en" else "zh"
        except Exception:
            return "zh"

    def set_lang(self, lang: str) -> str:
        if self.lang_setter:
            return self.lang_setter(lang)
        return "en" if lang == "en" else "zh"

    def start(self) -> bool:
        parent = self
        html_bytes = _load_html()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def _send_json(self, obj: Any, status: int = 200) -> None:
                raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                ln = int(self.headers.get("Content-Length", "0") or "0")
                if ln <= 0 or ln > 262144:
                    return {}
                try:
                    return json.loads(self.rfile.read(ln).decode("utf-8"))
                except Exception:
                    return {}

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                if parsed.path in ("/", "/index.html"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html_bytes)))
                    self.end_headers()
                    self.wfile.write(html_bytes)
                    return
                if parsed.path == "/api/meta":
                    self._send_json({
                        "version": __version__,
                        "categories": CATEGORIES,
                        "port_presets": list(PORT_PRESETS.keys()),
                        "dns_types": list(DNS_TYPES.keys()),
                        "dns_resolvers": DNS_RESOLVERS,
                        "lang": parent.get_lang(),
                    })
                    return
                if parsed.path == "/api/state":
                    st = parent.get_state_cb()
                    st["http_favorites"] = parent.store.get_http_favorites()
                    st["tcp_status"] = parent.tcp_mgr.status()
                    self._send_json(st)
                    return
                if parsed.path == "/api/http/state":
                    wb = getattr(parent, "http_wb", None)
                    if wb is None:
                        self._send_json({"ok": False}, status=404)
                        return
                    from .http_tool import BODY_TEMPLATES, HEADER_PRESETS, HTTP_METHODS
                    from .http_bind import device_addresses
                    self._send_json({
                        "ok": True,
                        "listen_addresses": device_addresses(),
                        "client": wb.client_state(),
                        "server": wb.server.config(),
                        "logs": list(reversed(wb.server.get_logs())),
                        "methods": HTTP_METHODS,
                        "presets": [{"label": l, "name": n, "value": v, "prompt": p}
                                     for l, n, v, p in HEADER_PRESETS],
                        "templates": [{"label": l, "body": b} for l, b in BODY_TEMPLATES],
                        "favorites": parent.store.get_http_favorites(),
                    })
                    return
                if parsed.path == "/api/wifi":
                    if parent.wifi is None:
                        self._send_json({"error": "Wi-Fi 分析仪不可用"}, status=404)
                        return
                    parent.wifi.activate(web=True)
                    self._send_json(parent.wifi.snapshot())
                    return
                if parsed.path == "/api/modbus/config":
                    self._send_json(parent.store.get_modbus())
                    return
                if parsed.path == "/api/s7/config":
                    self._send_json(parent.store.get_s7())
                    return
                if parsed.path == "/api/serial/status":
                    mgr = parent.serial_mgr
                    self._send_json({
                        "ports": list_serial_ports(),
                        "status": mgr.status() if mgr else {"open": False, "logs": []},
                        "config": parent.store.get_serial(),
                        "baud_rates": BAUD_RATES,
                    })
                    return
                if parsed.path == "/api/netconfig":
                    if parent.netcfg is None:
                        self._send_json({"ok": False, "error": "网络配置模块不可用", "targets": []})
                        return
                    res = parent.netcfg.list_targets()
                    res["presets"] = parent.netcfg.list_presets()
                    self._send_json(res)
                    return
                if parsed.path == "/api/export":
                    fmt = "csv" if "fmt=csv" in (parsed.query or "") else "json"
                    path = parent.store.export_scan(fmt=fmt)
                    data = path.read_bytes()
                    self.send_response(200)
                    ctype = "text/csv; charset=utf-8" if fmt == "csv" else "application/json; charset=utf-8"
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_error(404)

            def do_POST(self) -> None:
                parsed = urlparse(self.path)
                body = self._read_json()
                if parsed.path == "/api/lang":
                    lang = str(body.get("lang", "")).lower()
                    if lang not in ("zh", "en"):
                        self._send_json({"ok": False, "error": "lang must be zh or en"}, status=400)
                        return
                    self._send_json({"ok": True, "lang": parent.set_lang(lang)})
                    return
                if parsed.path == "/api/wifi/scan":
                    if parent.wifi is None:
                        self._send_json({"ok": False}, status=404)
                        return
                    self._send_json({"ok": parent.wifi.start_scan()})
                    return
                if parsed.path == "/api/scan":
                    parent.trigger_scan_cb(int(body.get("iface_idx", 0)))
                    self._send_json({"ok": True})
                    return
                if parsed.path == "/api/note":
                    parent.store.set_note(str(body.get("key", "")), str(body.get("note", "")))
                    self._send_json({"ok": True})
                    return
                if parsed.path == "/api/ping":
                    t = str(body.get("target", "")).strip()
                    parent.store.add_history("ping", t)
                    res = run_ping_once(
                        target=t,
                        count=int(body.get("count", 4)),
                        mode=str(body.get("mode", "icmp")),
                        tcp_port=int(body.get("tcp_port", 80)),
                    )
                    self._send_json(res)
                    return
                if parsed.path == "/api/ports":
                    h = str(body.get("host", "")).strip()
                    parent.store.add_history("port", h)
                    self._send_json(scan_ports(h, str(body.get("spec", "常用"))))
                    return
                if parsed.path.startswith("/api/http/"):
                    wb = getattr(parent, "http_wb", None)
                    if wb is None:
                        self._send_json({"ok": False}, status=404)
                        return
                    from .http_tool import basic_auth_value, guess_content_type, has_header, pretty_json, set_header
                    act = parsed.path[len("/api/http/"):]
                    if act == "client":
                        wb.set_client(method=body.get("method"), url=body.get("url"),
                                      headers=body.get("headers"), body=body.get("body"))
                        self._send_json({"ok": True, "client": wb.client_state()})
                        return
                    if act == "basic":
                        self._send_json({"ok": True, "value": basic_auth_value(str(body.get("user", "")), str(body.get("password", "")))})
                        return
                    if act == "pretty":
                        ok, out = pretty_json(str(body.get("body", "")))
                        self._send_json({"ok": ok, "body": out if ok else "", "error": "" if ok else out,
                                         "content_type": guess_content_type(str(body.get("body", "")))})
                        return
                    if act == "server/config":
                        kw = {}
                        for k in ("port", "status", "headers", "body", "echo", "host"):
                            if k in body:
                                kw[k] = body[k]
                        if "host" in kw and kw["host"] is None:
                            kw["host"] = ""
                        ok, msg = wb.server.set_config(**kw)
                        self._send_json({"ok": ok, "msg": msg, "server": wb.server.config()})
                        return
                    if act == "server/start":
                        with wb.server._lock:
                            ok, msg = True, ""
                            if "host" in body:
                                kw = {"host": "" if body["host"] is None else body["host"]}
                                if body.get("port") is not None:
                                    kw["port"] = body["port"]
                                ok, msg = wb.server.set_config(**kw)
                            if ok:
                                ok, msg = wb.server.start(body.get("port"))
                        self._send_json({"ok": ok, "msg": msg, "server": wb.server.config()})
                        return
                    if act == "server/stop":
                        wb.server.stop()
                        self._send_json({"ok": True, "msg": "HTTP 服务已停止", "server": wb.server.config()})
                        return
                    if act == "server/clear":
                        wb.server.clear_logs()
                        self._send_json({"ok": True})
                        return
                    self._send_json({"ok": False, "error": "unknown"}, status=404)
                    return
                if parsed.path == "/api/http":
                    u = str(body.get("url", "")).strip()
                    parent.store.add_history("http_url", u)
                    hdrs = str(body.get("headers", ""))
                    bdy = str(body.get("body", ""))
                    wb = getattr(parent, "http_wb", None)
                    if wb is not None:
                        wb.set_client(method=str(body.get("method", "GET")), url=u, headers=hdrs, body=bdy)
                    from .http_tool import guess_content_type, text_to_headers
                    m_ = str(body.get("method", "GET")).upper()
                    if bdy and m_ not in ("GET", "HEAD") and not any(h[0].lower() == "content-type" for h in text_to_headers(hdrs)):
                        hdrs = (hdrs + "\n" if hdrs.strip() else "") + "Content-Type: " + guess_content_type(bdy)
                    res = run_http_request(
                        url=u,
                        method=m_,
                        headers_text=hdrs,
                        body=bdy,
                    )
                    self._send_json(res)
                    return
                if parsed.path == "/api/http_fav":
                    parent.store.add_http_favorite(
                        name=str(body.get("name", "")),
                        method=str(body.get("method", "GET")),
                        url=str(body.get("url", "")),
                        headers=str(body.get("headers", "")),
                        body=str(body.get("body", "")),
                    )
                    self._send_json({"ok": True})
                    return
                if parsed.path == "/api/tcp":
                    act = str(body.get("action", ""))
                    host = str(body.get("host", "127.0.0.1"))
                    port = int(body.get("port", 8080))
                    data = str(body.get("data", ""))
                    is_hex = bool(body.get("hex", False))
                    crlf = bool(body.get("crlf", False))
                    ok, msg = True, ""
                    if act == "connect":
                        ok, msg = parent.tcp_mgr.tcp_connect(host, port)
                    elif act == "disconnect":
                        parent.tcp_mgr.tcp_disconnect()
                    elif act == "send":
                        ok, msg = parent.tcp_mgr.tcp_send(data, is_hex=is_hex, crlf=crlf)
                    elif act == "server_send":
                        target = body.get("target")
                        ok, msg = parent.tcp_mgr.tcp_server_send(
                            data, is_hex=is_hex, crlf=crlf,
                            target=None if target is None else str(target))
                    elif act == "server_target":
                        ok, msg = parent.tcp_mgr.set_tcp_target(str(body.get("target", "*")))
                    elif act == "udp_reply":
                        target = body.get("target")
                        ok, msg = parent.tcp_mgr.udp_reply(
                            data, is_hex=is_hex, crlf=crlf,
                            target=None if target is None else str(target))
                    elif act == "udp_target":
                        ok, msg = parent.tcp_mgr.set_udp_target(str(body.get("target", "last")))
                    elif act in ("listen", "udp_listen"):
                        from .listeners import normalize_listen_host
                        try:
                            bind_host = normalize_listen_host(body.get("bind_host", "*"))
                        except ValueError as e:
                            ok, msg = False, str(e)
                        else:
                            listen = parent.tcp_mgr.tcp_listen if act == "listen" else parent.tcp_mgr.udp_listen
                            ok, msg = listen(port, bind_host)
                            if ok:
                                cb = getattr(parent, "listen_changed", None)
                                if cb:
                                    cb(bind_host, port)
                    elif act == "stop_server":
                        parent.tcp_mgr.tcp_stop_server()
                    elif act == "udp_stop":
                        parent.tcp_mgr.udp_stop()
                    elif act == "udp_send":
                        ok, msg = parent.tcp_mgr.udp_send(host, port, data, is_hex=is_hex, crlf=crlf)
                    status = parent.tcp_mgr.status()
                    if act in ("listen", "udp_listen"):
                        from .netinfo import list_interfaces
                        status["local_ips"] = [i["ip"] for i in list_interfaces() if i.get("ip")]
                    self._send_json({"ok": ok, "msg": msg, "status": status})
                    return
                if parsed.path == "/api/dns":
                    n = str(body.get("name", "")).strip()
                    parent.store.add_history("dns", n)
                    self._send_json(run_dns_query(n, str(body.get("qtype", "A")), str(body.get("resolver", ""))))
                    return
                if parsed.path == "/api/trace":
                    t = str(body.get("target", "")).strip()
                    parent.store.add_history("trace", t)
                    self._send_json(run_traceroute(t))
                    return
                if parsed.path == "/api/modbus/config":
                    saved = parent.store.save_modbus(body)
                    self._send_json({"ok": True, "config": saved})
                    return
                if parsed.path == "/api/modbus/read":
                    cfg = dict(parent.store.get_modbus())
                    cfg.update({k: body[k] for k in ("host", "port", "unit_id", "byte_order", "timeout") if k in body})
                    pt = body.get("point") if isinstance(body.get("point"), dict) else body
                    self._send_json(read_modbus_point(cfg, pt))
                    return
                if parsed.path == "/api/modbus/write":
                    cfg = dict(parent.store.get_modbus())
                    if cfg.get("readonly_lock", True) and not body.get("override_lock"):
                        self._send_json({"ok": False, "error": "只读锁已开启，请先关闭只读锁后再写入"})
                        return
                    if not body.get("confirm"):
                        self._send_json({"ok": False, "error": "写入前需二次确认"})
                        return
                    cfg.update({k: body[k] for k in ("host", "port", "unit_id", "byte_order", "timeout") if k in body})
                    pt = body.get("point") if isinstance(body.get("point"), dict) else body
                    self._send_json(write_modbus_point(cfg, pt, body.get("value", "")))
                    return
                if parsed.path == "/api/modbus/poll":
                    cfg = dict(parent.store.get_modbus())
                    cfg.update({k: body[k] for k in ("host", "port", "unit_id", "byte_order", "timeout") if k in body})
                    pts = body.get("points") if isinstance(body.get("points"), list) else cfg.get("points", [])
                    self._send_json({"ok": True, "results": poll_modbus_points(cfg, pts)})
                    return
                if parsed.path == "/api/s7/config":
                    saved = parent.store.save_s7(body)
                    self._send_json({"ok": True, "config": saved})
                    return
                if parsed.path == "/api/s7/read":
                    cfg = dict(parent.store.get_s7())
                    cfg.update({k: body[k] for k in ("host", "port", "model", "rack", "slot", "timeout") if k in body})
                    pt = body.get("point") if isinstance(body.get("point"), dict) else body
                    self._send_json(read_s7_point(cfg, pt))
                    return
                if parsed.path == "/api/s7/write":
                    cfg = dict(parent.store.get_s7())
                    if cfg.get("readonly_lock", True) and not body.get("override_lock"):
                        self._send_json({"ok": False, "error": "只读锁已开启，请先关闭只读锁后再写入"})
                        return
                    if not body.get("confirm"):
                        self._send_json({"ok": False, "error": "写入前需二次确认"})
                        return
                    cfg.update({k: body[k] for k in ("host", "port", "model", "rack", "slot", "timeout") if k in body})
                    pt = body.get("point") if isinstance(body.get("point"), dict) else body
                    self._send_json(write_s7_point(cfg, pt, body.get("value", "")))
                    return
                if parsed.path == "/api/s7/poll":
                    cfg = dict(parent.store.get_s7())
                    cfg.update({k: body[k] for k in ("host", "port", "model", "rack", "slot", "timeout") if k in body})
                    pts = body.get("points") if isinstance(body.get("points"), list) else cfg.get("points", [])
                    self._send_json({"ok": True, "results": poll_s7_points(cfg, pts)})
                    return
                if parsed.path == "/api/serial/open":
                    mgr = parent.serial_mgr
                    if mgr is None:
                        self._send_json({"ok": False, "error": "串口管理器不可用"}, status=404)
                        return
                    ok, msg = mgr.open(
                        str(body.get("port", "")),
                        baudrate=int(body.get("baudrate", 115200)),
                        databits=int(body.get("databits", 8)),
                        parity=str(body.get("parity", "N")),
                        stopbits=int(body.get("stopbits", 1)),
                    )
                    parent.store.save_serial({
                        "port": str(body.get("port", "")),
                        "baudrate": int(body.get("baudrate", 115200)),
                        "databits": int(body.get("databits", 8)),
                        "parity": str(body.get("parity", "N")),
                        "stopbits": int(body.get("stopbits", 1)),
                    })
                    self._send_json({"ok": ok, "msg": msg, "status": mgr.status()})
                    return
                if parsed.path == "/api/serial/close":
                    if parent.serial_mgr:
                        parent.serial_mgr.close()
                    self._send_json({"ok": True, "status": parent.serial_mgr.status() if parent.serial_mgr else {}})
                    return
                if parsed.path == "/api/serial/send":
                    mgr = parent.serial_mgr
                    if mgr is None:
                        self._send_json({"ok": False, "error": "串口管理器不可用"}, status=404)
                        return
                    ok, msg = mgr.send(
                        str(body.get("data", "")),
                        is_hex=bool(body.get("hex", False)),
                        line_ending=str(body.get("line_ending", "crlf")),
                    )
                    self._send_json({"ok": ok, "msg": msg, "status": mgr.status()})
                    return
                if parsed.path == "/api/serial/clear":
                    if parent.serial_mgr:
                        parent.serial_mgr.clear_logs()
                    self._send_json({"ok": True, "status": parent.serial_mgr.status() if parent.serial_mgr else {}})
                    return
                if parsed.path.startswith("/api/netconfig/"):
                    nc = parent.netcfg
                    if nc is None:
                        self._send_json({"ok": False, "error": "网络配置模块不可用"})
                        return
                    act = parsed.path[len("/api/netconfig/"):]
                    tid = str(body.get("id", ""))
                    cfg = {k: body.get(k, "") for k in ("mode", "ip", "mask", "gateway", "dns")}
                    if act == "validate":
                        from .netconfig import ConfigError, validate_config, prefix_to_mask
                        try:
                            n = validate_config(cfg)
                            if n["prefix"] is not None:
                                n["mask"] = prefix_to_mask(n["prefix"])
                            self._send_json({"ok": True, "config": n})
                        except ConfigError as e:
                            self._send_json({"ok": False, "error": str(e)})
                        return
                    if act == "apply":
                        self._send_json(nc.apply(tid, cfg, activate=bool(body.get("activate", True))))
                        return
                    if act == "dhcp":
                        self._send_json(nc.restore_dhcp(tid))
                        return
                    if act == "up":
                        self._send_json(nc.activate(tid))
                        return
                    if act == "preset_save":
                        self._send_json(nc.save_preset(str(body.get("name", "")), cfg))
                        return
                    if act == "preset_delete":
                        self._send_json(nc.delete_preset(str(body.get("name", ""))))
                        return
                    self.send_error(404)
                    return
                if parsed.path == "/api/serial/quick_cmds":
                    saved = parent.store.save_serial({"quick_cmds": body.get("quick_cmds", [])})
                    self._send_json({"ok": True, "config": saved})
                    return
                self.send_error(404)

        try:
            ThreadingHTTPServer.allow_reuse_address = True
            self._server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
            self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
            self._thread.start()
            self.running = True
            return True
        except Exception:
            self.running = False
            return False

    def stop(self) -> None:
        self.running = False
        if self._server:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
