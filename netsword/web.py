"""Ephemeral mobile-friendly Chinese Web UI for Z0_NetSword (runs only while app is open)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import __version__
from .discovery import CATEGORIES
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
    p = Path(__file__).resolve().parent / "web_index.html"
    if p.exists():
        return p.read_bytes()
    return b"<h1>Z0_NetSword</h1>"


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
                    })
                    return
                if parsed.path == "/api/state":
                    st = parent.get_state_cb()
                    st["http_favorites"] = parent.store.get_http_favorites()
                    self._send_json(st)
                    return
                if parsed.path == "/api/wifi":
                    if parent.wifi is None:
                        self._send_json({"error": "Wi-Fi 分析仪不可用"}, status=404)
                        return
                    parent.wifi.activate(web=True)
                    self._send_json(parent.wifi.snapshot())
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
                if parsed.path == "/api/http":
                    u = str(body.get("url", "")).strip()
                    parent.store.add_history("http_url", u)
                    res = run_http_request(
                        url=u,
                        method=str(body.get("method", "GET")),
                        headers_text=str(body.get("headers", "")),
                        body=str(body.get("body", "")),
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
                    elif act == "listen":
                        ok, msg = parent.tcp_mgr.tcp_listen(port)
                    elif act == "stop_server":
                        parent.tcp_mgr.tcp_stop_server()
                    elif act == "udp_send":
                        ok, msg = parent.tcp_mgr.udp_send(host, port, data, is_hex=is_hex, crlf=crlf)
                    elif act == "udp_listen":
                        ok, msg = parent.tcp_mgr.udp_listen(port)
                    self._send_json({"ok": ok, "msg": msg, "status": parent.tcp_mgr.status()})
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
                self.send_error(404)

        try:
            ThreadingHTTPServer.allow_reuse_address = True
            self._server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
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
