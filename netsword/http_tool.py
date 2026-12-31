"""HTTP client helpers (header presets, body templates) and a small HTTP test server."""

from __future__ import annotations

import base64
import errno
import socketserver
import json
import socket
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from . import __version__

HTTP_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]

# (label, header name, value, prompt)  prompt: "" none, "value" ask value, "basic" ask user+password
HEADER_PRESETS: list[tuple[str, str, str, str]] = [
    ("Content-Type: application/json", "Content-Type", "application/json", ""),
    ("Content-Type: application/x-www-form-urlencoded", "Content-Type", "application/x-www-form-urlencoded", ""),
    ("Content-Type: text/plain", "Content-Type", "text/plain", ""),
    ("Accept: application/json", "Accept", "application/json", ""),
    ("Accept: */*", "Accept", "*/*", ""),
    ("Authorization: Bearer <token>", "Authorization", "Bearer ", "value"),
    ("Authorization: Basic (用户名+密码)", "Authorization", "Basic ", "basic"),
    (f"User-Agent: Z0_NSword/{__version__}", "User-Agent", f"Z0_NSword/{__version__}", ""),
    ("Cache-Control: no-cache", "Cache-Control", "no-cache", ""),
    ("Connection: close", "Connection", "close", ""),
    ("X-API-Key: <key>", "X-API-Key", "", "value"),
    ("自定义请求头", "", "", "custom"),
]

BODY_TEMPLATES: list[tuple[str, str]] = [
    ("空 JSON {}", "{}"),
    ("示例 JSON", '{\n  "name": "Z0_NSword",\n  "value": 1\n}'),
    ("表单 key=value", "key=value&k2=v2"),
    ("清空", ""),
]

RESERVED_WEB_PORT = 8089


def basic_auth_value(user: str, password: str) -> str:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return "Basic " + token


def preset_header(index: int, value: str = "", user: str = "", password: str = "") -> tuple[str, str] | None:
    """Resolve a preset into (name, value). Returns None for the custom entry."""
    if not (0 <= index < len(HEADER_PRESETS)):
        return None
    _, name, val, prompt = HEADER_PRESETS[index]
    if prompt == "custom":
        return None
    if prompt == "basic":
        return name, basic_auth_value(user, password)
    if prompt == "value":
        return name, (val + value.strip()) if name == "Authorization" else value.strip()
    return name, val


def headers_to_text(headers: list[list[str]] | list[tuple[str, str]]) -> str:
    return "\n".join(f"{k}: {v}" for k, v in headers)


def text_to_headers(text: str) -> list[list[str]]:
    out: list[list[str]] = []
    for line in (text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            if k.strip():
                out.append([k.strip(), v.strip()])
    return out


def set_header(headers: list[list[str]], name: str, value: str) -> None:
    """Replace an existing header with the same name (case-insensitive) or append."""
    for h in headers:
        if h[0].lower() == name.lower():
            h[0], h[1] = name, value
            return
    headers.append([name, value])


def has_header(headers: list[list[str]], name: str) -> bool:
    return any(h[0].lower() == name.lower() for h in headers)


def guess_content_type(body: str) -> str:
    s = (body or "").strip()
    if s.startswith(("{", "[")):
        return "application/json"
    if "=" in s and "\n" not in s and " " not in s:
        return "application/x-www-form-urlencoded"
    return "text/plain; charset=utf-8"


def pretty_json(body: str) -> tuple[bool, str]:
    try:
        return True, json.dumps(json.loads(body), ensure_ascii=False, indent=2)
    except Exception as e:
        return False, str(e)


def local_ipv4_addresses() -> list[str]:
    ips: list[str] = []
    try:
        from .netinfo import list_interfaces
        for it in list_interfaces():
            ip = it.get("ip") or ""
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127."):
                ips.append(ip)
        except Exception:
            pass
    return ips


def validate_server_port(port: Any) -> tuple[bool, int, str]:
    try:
        p = int(str(port).strip())
    except Exception:
        return False, 0, "端口无效"
    if p < 1024 or p > 65535:
        return False, p, "非root模式仅允许 1024-65535"
    if p == RESERVED_WEB_PORT:
        return False, p, "8089 已被手机网页端占用"
    return True, p, ""


class _DualStackHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        socketserver.TCPServer.server_bind(self)
        self.server_name = "localhost"
        self.server_port = self.server_address[1]

    def get_request(self):
        request, addr = super().get_request()
        if addr[0].startswith("::ffff:"):
            addr = (addr[0][7:], addr[1])
        return request, addr


class HttpTestServer:
    """Small configurable HTTP server for testing clients (non-root, port >= 1024)."""

    def __init__(self, max_log: int = 100) -> None:
        self._lock = threading.RLock()
        self._srv: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 8080
        self.status = 200
        self.resp_headers: list[list[str]] = [["Content-Type", "text/plain; charset=utf-8"]]
        self.resp_body = "Hello from Z0_NSword"
        self.echo = False
        self.logs: deque[dict[str, Any]] = deque(maxlen=max_log)
        self.count = 0
        self._seq = 0
        self.error = ""

    # ---- config -------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._srv is not None

    def config(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "port": self.port,
                "status": self.status,
                "headers": [list(h) for h in self.resp_headers],
                "body": self.resp_body,
                "echo": self.echo,
                "count": self.count,
                "error": self.error,
                "urls": self.urls() if self.running else [],
            }

    def set_config(self, *, port: Any = None, status: Any = None, headers: Any = None,
                   body: Any = None, echo: Any = None) -> tuple[bool, str]:
        with self._lock:
            if port is not None:
                ok, p, msg = validate_server_port(port)
                if not ok:
                    return False, msg
                if self.running and p != self.port:
                    return False, "请先停止服务再修改端口"
                self.port = p
            if status is not None:
                try:
                    st = int(str(status).strip())
                except Exception:
                    return False, "状态码无效"
                if not (100 <= st <= 599):
                    return False, "状态码需在 100-599"
                self.status = st
            if headers is not None:
                if isinstance(headers, str):
                    headers = text_to_headers(headers)
                self.resp_headers = [[str(h[0]).strip(), str(h[1])] for h in headers if str(h[0]).strip()]
            if body is not None:
                self.resp_body = str(body)
            if echo is not None:
                self.echo = bool(echo)
        return True, "已保存"

    def urls(self) -> list[str]:
        port = self._srv.server_address[1] if self._srv else self.port
        urls = [f"http://{ip}:{port}" for ip in local_ipv4_addresses()]
        urls.append(f"http://127.0.0.1:{port}")
        return urls

    # ---- lifecycle ----------------------------------------------------
    def start(self, port: Any = None) -> tuple[bool, str]:
        with self._lock:
            if self.running:
                return True, f"已在监听 :{self.port}"
            if port is not None:
                ok, p, msg = validate_server_port(port)
                if not ok:
                    self.error = msg
                    return False, msg
                self.port = p
            ok, _, msg = validate_server_port(self.port)
            if not ok:
                self.error = msg
                return False, msg
            owner = self

            class Handler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"
                server_version = f"Z0_NSword/{__version__}"
                sys_version = ""

                def log_message(self, fmt: str, *args: Any) -> None:
                    return

                def _handle(self) -> None:
                    owner._serve(self)

                do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle
                do_HEAD = do_OPTIONS = _handle

            try:
                srv = None
                if socket.has_ipv6:
                    try:
                        srv = _DualStackHTTPServer(("::", self.port), Handler)
                    except OSError as e:
                        if e.errno not in (errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT,
                                           errno.ENOPROTOOPT, errno.EADDRNOTAVAIL, errno.ENODEV):
                            raise
                if srv is None:
                    srv = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
            except OSError as e:
                self.error = f"监听失败: {e.strerror or e}"
                return False, self.error
            srv.daemon_threads = True
            self._srv = srv
            self.error = ""
            self._thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.5},
                                            daemon=True, name="netsword-http-server")
            self._thread.start()
            return True, f"HTTP 服务已启动 :{self.port}"

    def stop(self) -> None:
        with self._lock:
            srv = self._srv
            self._srv = None
            th = self._thread
            self._thread = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        if th is not None and th is not threading.current_thread():
            th.join(timeout=2.0)

    def toggle(self) -> tuple[bool, str]:
        if self.running:
            self.stop()
            return True, "HTTP 服务已停止"
        return self.start()

    # ---- request handling ---------------------------------------------
    def _serve(self, h: BaseHTTPRequestHandler) -> None:
        try:
            ln = int(h.headers.get("Content-Length", "0") or "0")
        except ValueError:
            ln = 0
        ln = max(0, min(ln, 1024 * 1024))
        raw = h.rfile.read(ln) if ln else b""
        body_text = raw.decode("utf-8", errors="replace")
        with self._lock:
            self._seq += 1
            self.count += 1
            entry = {
                "id": self._seq,
                "time": time.strftime("%H:%M:%S"),
                "client": h.client_address[0],
                "method": h.command,
                "path": h.path,
                "size": len(raw),
                "headers": [[k, v] for k, v in h.headers.items()],
                "body": body_text[:16384],
            }
            self.logs.append(entry)
            echo = self.echo
            status = self.status
            headers = [list(x) for x in self.resp_headers]
            body = self.resp_body
        if echo:
            payload = json.dumps({
                "method": entry["method"], "path": entry["path"], "client": entry["client"],
                "headers": {k: v for k, v in entry["headers"]}, "body": body_text,
            }, ensure_ascii=False, indent=2).encode("utf-8")
            status = 200
            headers = [["Content-Type", "application/json; charset=utf-8"]]
        else:
            payload = body.encode("utf-8")
        if status in (204, 304) or h.command == "HEAD":
            send_body = False
        else:
            send_body = True
        try:
            h.send_response(status)
            names = set()
            for k, v in headers:
                if k.lower() in ("content-length", "connection"):
                    continue
                h.send_header(k, v)
                names.add(k.lower())
            if status not in (204, 304):
                h.send_header("Content-Length", str(len(payload)))
            h.send_header("Connection", "close")
            h.end_headers()
            if send_body:
                h.wfile.write(payload)
        except Exception:
            pass
        h.close_connection = True

    def get_logs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(e, headers=[list(x) for x in e["headers"]]) for e in self.logs]

    def clear_logs(self) -> None:
        with self._lock:
            self.logs.clear()


class HttpWorkbench:
    """Shared HTTP client/server state for the LCD UI and the phone web UI."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.method = "GET"
        self.url = ""
        self.headers: list[list[str]] = []
        self.body = ""
        self.server = HttpTestServer()

    def client_state(self) -> dict[str, Any]:
        with self.lock:
            return {"method": self.method, "url": self.url,
                    "headers": [list(h) for h in self.headers], "body": self.body}

    def set_client(self, method: str | None = None, url: str | None = None,
                   headers: Any = None, body: str | None = None) -> None:
        with self.lock:
            if method:
                m = str(method).upper()
                if m in HTTP_METHODS:
                    self.method = m
            if url is not None:
                self.url = str(url).strip()
            if headers is not None:
                if isinstance(headers, str):
                    headers = text_to_headers(headers)
                self.headers = [[str(h[0]).strip(), str(h[1])] for h in headers if str(h[0]).strip()]
            if body is not None:
                self.body = str(body)
