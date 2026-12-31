"""Non-root network toolbox: Ping, Port Test, TCP/UDP, HTTP, DNS, Traceroute."""

from __future__ import annotations

import http.client
import json
import re
import select
import shutil
import socket
import ssl
import struct
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from .discovery import PORT_NAMES
from .listeners import listen_endpoint, normalize_listen_host, open_listener, peer_endpoint

# ---------------------------------------------------------------------------
# 1. Ping (ICMP via system ping + TCP-Ping fallback)
# ---------------------------------------------------------------------------

class PingSession:
    def __init__(self, target: str, mode: str = "icmp", tcp_port: int = 80, count: int = 0) -> None:
        self.target = target.strip()
        self.mode = mode  # "icmp" or "tcp"
        self.tcp_port = int(tcp_port)
        self.count = int(count)  # 0 = continuous
        self.running = False
        self._stop = threading.Event()
        self._proc: subprocess.Popen[str] | None = None
        self.sent = 0
        self.received = 0
        self.rtts: list[float | None] = []  # None = timeout/lost
        self.lines: list[str] = []
        self.error = ""
        self._lock = threading.Lock()

    def start(self) -> None:
        self.running = True
        self._stop.clear()
        t = threading.Thread(target=self._run, daemon=True)
        t.start()

    def stop(self) -> None:
        self._stop.set()
        self.running = False
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass

    def stats(self) -> dict[str, Any]:
        with self._lock:
            valid = [x for x in self.rtts if x is not None]
            loss = ((self.sent - self.received) / self.sent * 100.0) if self.sent else 0.0
            mn = min(valid) if valid else 0.0
            mx = max(valid) if valid else 0.0
            avg = (sum(valid) / len(valid)) if valid else 0.0
            jitter = 0.0
            if len(valid) >= 2:
                diffs = [abs(valid[i] - valid[i - 1]) for i in range(1, len(valid))]
                jitter = sum(diffs) / len(diffs)
            return {
                "target": self.target,
                "mode": self.mode,
                "tcp_port": self.tcp_port,
                "running": self.running,
                "sent": self.sent,
                "received": self.received,
                "loss_pct": round(loss, 1),
                "min_ms": round(mn, 1),
                "avg_ms": round(avg, 1),
                "max_ms": round(mx, 1),
                "jitter_ms": round(jitter, 1),
                "rtts": list(self.rtts[-40:]),
                "lines": list(self.lines[-10:]),
                "error": self.error,
            }

    def _record(self, rtt: float | None, line: str) -> None:
        with self._lock:
            self.sent += 1
            if rtt is not None:
                self.received += 1
            self.rtts.append(rtt)
            if len(self.rtts) > 120:
                self.rtts = self.rtts[-120:]
            self.lines.append(line)
            if len(self.lines) > 40:
                self.lines = self.lines[-40:]

    def _run(self) -> None:
        try:
            if self.mode == "icmp" and shutil.which("ping"):
                self._run_icmp()
            else:
                if self.mode == "icmp":
                    self.mode = "tcp"
                self._run_tcp()
        except Exception as e:
            self.error = str(e)
        finally:
            self.running = False

    def _run_icmp(self) -> None:
        seq = 0
        while not self._stop.is_set():
            if self.count > 0 and seq >= self.count:
                break
            seq += 1
            try:
                res = subprocess.run(
                    ["ping", "-c", "1", "-W", "1", self.target],
                    capture_output=True,
                    text=True,
                    timeout=2.2,
                )
                if res.returncode == 0:
                    m = re.search(r"time[=<]([0-9.]+)\s*ms", res.stdout)
                    rtt = round(float(m.group(1)), 1) if m else 1.0
                    self._record(rtt, f"#{seq} {rtt:.1f} ms")
                else:
                    self._record(None, f"#{seq} 超时")
            except Exception as e:
                self._record(None, f"#{seq} 错误: {e}")
            self._stop.wait(0.8)

    def _run_tcp(self) -> None:
        seq = 0
        while not self._stop.is_set():
            if self.count > 0 and seq >= self.count:
                break
            seq += 1
            t0 = time.monotonic()
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1.5)
            try:
                err = s.connect_ex((self.target, self.tcp_port))
                rtt = round((time.monotonic() - t0) * 1000.0, 1)
                if err == 0:
                    self._record(rtt, f"#{seq} TCP:{self.tcp_port} {rtt:.1f} ms")
                elif err == 111:
                    self._record(rtt, f"#{seq} RST:{self.tcp_port} {rtt:.1f} ms")
                else:
                    self._record(None, f"#{seq} TCP:{self.tcp_port} 超时")
            except Exception as e:
                self._record(None, f"#{seq} {e}")
            finally:
                s.close()
            self._stop.wait(0.8)


def run_ping_once(target: str, count: int = 4, mode: str = "icmp", tcp_port: int = 80) -> dict[str, Any]:
    sess = PingSession(target=target, mode=mode, tcp_port=tcp_port, count=max(1, min(count, 20)))
    sess._run()
    return sess.stats()


# ---------------------------------------------------------------------------
# 2. Port Test (single, range, presets + banner grab)
# ---------------------------------------------------------------------------

PORT_PRESETS: dict[str, list[int]] = {
    "常用": [21, 22, 23, 53, 80, 443, 445, 554, 1883, 3306, 3389, 5000, 8000, 8080, 8443, 9100],
    "网页": [80, 443, 8000, 8080, 8088, 8089, 8443, 8888, 3000, 5000],
    "远程": [22, 23, 3389, 5900, 5901],
    "文件共享": [21, 139, 445, 548, 2049, 5000, 5001],
    "摄像头": [80, 443, 554, 8000, 8080, 8554, 37777],
    "IoT": [53, 80, 443, 1883, 5353, 8080, 8266, 8883, 6053, 6668],
}

MAX_PORTS_PER_SCAN = 512


def parse_port_spec(spec: str) -> list[int]:
    spec = spec.strip()
    if spec in PORT_PRESETS:
        return list(PORT_PRESETS[spec])
    ports: list[int] = []
    seen: set[int] = set()
    for part in re.split(r"[,\s]+", spec):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            if a.isdigit() and b.isdigit():
                lo, hi = max(1, int(a)), min(65535, int(b))
                if lo > hi:
                    lo, hi = hi, lo
                for p in range(lo, hi + 1):
                    if p not in seen:
                        ports.append(p)
                        seen.add(p)
                        if len(ports) >= MAX_PORTS_PER_SCAN:
                            return ports
        elif part.isdigit():
            p = int(part)
            if 1 <= p <= 65535 and p not in seen:
                ports.append(p)
                seen.add(p)
                if len(ports) >= MAX_PORTS_PER_SCAN:
                    return ports
    return ports


def _grab_banner(sock: socket.socket, port: int, host: str) -> str:
    try:
        sock.settimeout(0.45)
        if port in (80, 8000, 8080, 8088, 8089, 8888, 3000, 5000):
            sock.sendall(f"HEAD / HTTP/1.0\r\nHost: {host}\r\n\r\n".encode("ascii", errors="ignore"))
        data = sock.recv(256)
        if not data:
            return ""
        text = data.decode("utf-8", errors="ignore").strip()
        for line in text.splitlines():
            if line.lower().startswith("server:"):
                return line.split(":", 1)[1].strip()[:48]
        return text.splitlines()[0][:48] if text else ""
    except Exception:
        return ""


def test_single_port(host: str, port: int, timeout_s: float = 0.6) -> dict[str, Any]:
    t0 = time.monotonic()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout_s)
    state = "无响应"
    banner = ""
    try:
        err = s.connect_ex((host, port))
        rtt = round((time.monotonic() - t0) * 1000.0, 1)
        if err == 0:
            state = "开放"
            banner = _grab_banner(s, port, host)
        elif err == 111:
            state = "关闭"
        else:
            state = "无响应"
    except socket.timeout:
        rtt = round((time.monotonic() - t0) * 1000.0, 1)
        state = "无响应"
    except Exception:
        rtt = round((time.monotonic() - t0) * 1000.0, 1)
        state = "无响应"
    finally:
        s.close()
    return {
        "port": port,
        "state": state,
        "service": PORT_NAMES.get(port, ""),
        "banner": banner,
        "rtt_ms": rtt,
    }


def scan_ports(host: str, spec: str, timeout_s: float = 0.55) -> dict[str, Any]:
    ports = parse_port_spec(spec)
    if not ports:
        return {"host": host, "spec": spec, "results": [], "error": "端口格式无效"}
    try:
        resolved = socket.gethostbyname(host)
    except Exception as e:
        return {"host": host, "spec": spec, "results": [], "error": f"解析失败: {e}"}

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=32) as ex:
        futs = [ex.submit(test_single_port, resolved, p, timeout_s) for p in ports]
        for fut in as_completed(futs):
            results.append(fut.result())
    results.sort(key=lambda r: r["port"])
    open_cnt = sum(1 for r in results if r["state"] == "开放")
    closed_cnt = sum(1 for r in results if r["state"] == "关闭")
    return {
        "host": host,
        "resolved_ip": resolved,
        "spec": spec,
        "total": len(results),
        "open_count": open_cnt,
        "closed_count": closed_cnt,
        "timeout_count": len(results) - open_cnt - closed_cnt,
        "results": results,
        "error": "",
    }


# ---------------------------------------------------------------------------
# 3. TCP / UDP Client & Server Tool (non-root: listen ports >= 1024)
# ---------------------------------------------------------------------------

def parse_payload(text: str, is_hex: bool = False, append_crlf: bool = False) -> bytes:
    if is_hex:
        cleaned = re.sub(r"[^0-9a-fA-F]", "", text)
        if len(cleaned) % 2 == 1:
            cleaned = "0" + cleaned
        data = bytes.fromhex(cleaned) if cleaned else b""
    else:
        data = text.encode("utf-8")
    if append_crlf:
        data += b"\r\n"
    return data


def format_bytes_pair(data: bytes) -> dict[str, str]:
    txt = data.decode("utf-8", errors="replace").replace("\r", "\\r").replace("\n", "\\n")
    hx = " ".join(f"{b:02x}" for b in data[:64])
    if len(data) > 64:
        hx += " ..."
    return {"text": txt[:200], "hex": hx}


class TcpUdpManager:
    """Manages interactive TCP client, TCP server (>=1024), and UDP send/listen."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.logs: list[dict[str, Any]] = []
        self._tcp_client: socket.socket | None = None
        self._tcp_client_peer = ""
        self._tcp_server: socket.socket | None = None
        self._tcp_server_port = 0
        self._tcp_peers: list[tuple[socket.socket, str]] = []
        self._udp_server: socket.socket | None = None
        self._udp_server_port = 0
        self._tcp_server_host = "*"
        self._udp_server_host = "*"
        self._tcp_listener_thread = None
        self._udp_listener_thread = None
        self._tcp_target = None  # selected accepted socket; None means all
        self._udp_peers: dict[str, tuple] = {}
        self._udp_last = ""
        self._udp_target = "last"
        self._stop = threading.Event()

    def _log(self, direction: str, peer: str, data: bytes | str) -> None:
        ts = time.strftime("%H:%M:%S")
        if isinstance(data, bytes):
            pair = format_bytes_pair(data)
            entry = {"ts": ts, "dir": direction, "peer": peer, "text": pair["text"], "hex": pair["hex"], "len": len(data)}
        else:
            entry = {"ts": ts, "dir": direction, "peer": peer, "text": data, "hex": "", "len": len(data)}
        with self._lock:
            self.logs.append(entry)
            if len(self.logs) > 80:
                self.logs = self.logs[-80:]

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "tcp_connected": self._tcp_client is not None,
                # aliases used by the LCD TCP/UDP page
                "client_connected": self._tcp_client is not None,
                "server_listening": self._tcp_server is not None,
                "udp_listening": self._udp_server is not None,
                "tcp_peer": self._tcp_client_peer,
                "tcp_server_port": self._tcp_server_port,
                "tcp_server_peers": [p for _, p in self._tcp_peers],
                "udp_server_port": self._udp_server_port,
                "tcp_server_host": self._tcp_server_host,
                "udp_server_host": self._udp_server_host,
                "tcp_server_target": next((p for c, p in self._tcp_peers if c is self._tcp_target), "*"),
                "udp_peers": list(self._udp_peers),
                "udp_last_peer": self._udp_last,
                "udp_target": self._udp_target,
                "logs": list(self.logs[-30:]),
            }

    def tcp_connect(self, host: str, port: int, timeout_s: float = 3.0) -> tuple[bool, str]:
        self.tcp_disconnect()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout_s)
        try:
            s.connect((host, int(port)))
            s.settimeout(0.3)
            with self._lock:
                self._tcp_client = s
                self._tcp_client_peer = f"{host}:{port}"
            self._log("SYS", f"{host}:{port}", "TCP已连接")
            threading.Thread(target=self._tcp_client_loop, args=(s, f"{host}:{port}"), daemon=True).start()
            return True, "已连接"
        except Exception as e:
            s.close()
            self._log("ERR", f"{host}:{port}", f"连接失败: {e}")
            return False, str(e)

    def _tcp_client_loop(self, s: socket.socket, peer: str) -> None:
        while not self._stop.is_set():
            with self._lock:
                if self._tcp_client is not s:
                    break
            try:
                data = s.recv(4096)
                if not data:
                    self._log("SYS", peer, "对方关闭连接")
                    break
                self._log("RX", peer, data)
            except socket.timeout:
                continue
            except Exception:
                break
        with self._lock:
            if self._tcp_client is s:
                self._tcp_client = None
                self._tcp_client_peer = ""
        try:
            s.close()
        except Exception:
            pass

    def tcp_send(self, text: str, is_hex: bool = False, crlf: bool = False) -> tuple[bool, str]:
        data = parse_payload(text, is_hex=is_hex, append_crlf=crlf)
        with self._lock:
            s = self._tcp_client
            peer = self._tcp_client_peer
        if not s:
            return False, "未连接TCP"
        try:
            s.sendall(data)
            self._log("TX", peer, data)
            return True, f"已发送 {len(data)}B"
        except Exception as e:
            self._log("ERR", peer, f"发送失败: {e}")
            return False, str(e)

    def tcp_disconnect(self) -> None:
        with self._lock:
            s = self._tcp_client
            self._tcp_client = None
            self._tcp_client_peer = ""
        if s:
            try:
                s.close()
            except Exception:
                pass

    def tcp_listen(self, port: int, host: str = "*") -> tuple[bool, str]:
        port = int(port)
        if port < 1024 or port > 65535:
            return False, "非root模式仅允许监听 1024-65535"
        try:
            host = normalize_listen_host(host)
        except ValueError as e:
            return False, str(e)
        self.tcp_stop_server()
        try:
            srv = open_listener(host, port, socket.SOCK_STREAM)
            with self._lock:
                self._tcp_server = srv
                self._tcp_server_port = port
                self._tcp_server_host = host
            endpoint = listen_endpoint(host, port)
            self._log("SYS", endpoint, f"TCP服务监听中 {endpoint}")
            self._tcp_listener_thread = threading.Thread(target=self._tcp_accept_loop, args=(srv, port), daemon=True)
            self._tcp_listener_thread.start()
            return True, f"监听 {endpoint}"
        except Exception as e:
            return False, str(e)

    def _tcp_accept_loop(self, srv: socket.socket, port: int) -> None:
        while not self._stop.is_set():
            with self._lock:
                if self._tcp_server is not srv:
                    break
            try:
                conn, addr = srv.accept()
                peer = peer_endpoint(addr)
                conn.settimeout(0.3)
                with self._lock:
                    stale = self._tcp_server is not srv
                    if not stale:
                        self._tcp_peers.append((conn, peer))
                if stale:
                    conn.close()
                    break
                self._log("SYS", peer, "客户端已接入")
                threading.Thread(target=self._tcp_peer_loop, args=(conn, peer), daemon=True).start()
            except socket.timeout:
                continue
            except Exception:
                break

    def _drop_tcp_peer(self, conn: socket.socket, peer: str, log: bool = True) -> None:
        with self._lock:
            existed = any(c is conn for c, _ in self._tcp_peers)
            self._tcp_peers = [(c, p) for c, p in self._tcp_peers if c is not conn]
            if self._tcp_target is conn:
                self._tcp_target = None
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass
        if existed and log:
            self._log("SYS", peer, "客户端断开")

    def _tcp_peer_loop(self, conn: socket.socket, peer: str) -> None:
        while not self._stop.is_set():
            try:
                data = conn.recv(4096)
                if not data:
                    break
                self._log("RX", peer, data)
            except socket.timeout:
                continue
            except Exception:
                break
        self._drop_tcp_peer(conn, peer)

    def _select_tcp_peer(self, target: str):
        # Caller holds self._lock.
        if target in ("*", "", "all"):
            self._tcp_target = None
            return True
        for c, p in self._tcp_peers:
            if p == target:
                self._tcp_target = c
                return True
        return False

    def set_tcp_target(self, target: str) -> tuple[bool, str]:
        with self._lock:
            if not self._select_tcp_peer(str(target)):
                return False, f"目标客户端已断开: {target}"
            selected = next((p for c, p in self._tcp_peers if c is self._tcp_target), "*")
        return True, "发送目标: " + ("全部" if selected == "*" else selected)

    def cycle_tcp_target(self) -> str:
        with self._lock:
            if not self._tcp_peers:
                self._tcp_target = None
                return "暂无客户端连接"
            choices = [None] + [c for c, _ in self._tcp_peers]
            idx = next((i for i, c in enumerate(choices) if c is self._tcp_target), 0)
            self._tcp_target = choices[(idx + 1) % len(choices)]
            selected = next((p for c, p in self._tcp_peers if c is self._tcp_target), "*")
        return "发送目标: " + ("全部" if selected == "*" else selected)

    def tcp_server_broadcast(self, text: str, is_hex: bool = False, crlf: bool = False) -> tuple[bool, str]:
        return self.tcp_server_send(text, is_hex=is_hex, crlf=crlf, target="*")

    def tcp_server_send(self, text: str, is_hex: bool = False, crlf: bool = False,
                        target: str | None = None) -> tuple[bool, str]:
        data = parse_payload(text, is_hex=is_hex, append_crlf=crlf)
        with self._lock:
            peers = list(self._tcp_peers)
            selected = self._tcp_target
        if not peers:
            return False, "暂无客户端连接"
        if target is not None and target not in ("*", "all"):
            peers = [(c, p) for c, p in peers if p == target]
            if not peers:
                return False, f"目标客户端已断开: {target}"
        elif target is None and selected is not None:
            peers = [(c, p) for c, p in peers if c is selected]
            if not peers:
                return False, "暂无客户端连接"
        sent = 0
        errors = []
        for c, peer in peers:
            try:
                c.sendall(data)
                self._log("TX", peer, data)
                sent += 1
            except Exception as e:
                errors.append(str(e))
                self._log("ERR", peer, f"发送失败: {e}")
                self._drop_tcp_peer(c, peer)
        if not sent:
            with self._lock:
                remaining = bool(self._tcp_peers)
            return False, (f"发送失败: {errors[-1]}" if remaining else "暂无客户端连接")
        if errors:
            return True, f"已回复 {sent} 个客户端，{len(errors)} 个失败"
        return True, f"已回复 {sent} 个客户端"

    def tcp_stop_server(self) -> None:
        with self._lock:
            srv = self._tcp_server
            self._tcp_server = None
            self._tcp_server_port = 0
            thread = self._tcp_listener_thread
            self._tcp_listener_thread = None
            peers = list(self._tcp_peers)
            self._tcp_peers = []
            self._tcp_target = None
        if srv:
            try:
                # Wake the accepting thread so the port is released immediately.
                srv.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._join_listener(thread)
            try:
                srv.close()
            except Exception:
                pass
        for c, peer in peers:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                c.close()
            except Exception:
                pass
            self._log("SYS", peer, "客户端断开")

    def udp_send(self, host: str, port: int, text: str, is_hex: bool = False, crlf: bool = False) -> tuple[bool, str]:
        data = parse_payload(text, is_hex=is_hex, append_crlf=crlf)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.0)
        try:
            s.sendto(data, (host, int(port)))
            self._log("TX", f"UDP {host}:{port}", data)
            # Briefly listen for an immediate reply on the ephemeral port
            try:
                resp, addr = s.recvfrom(4096)
                if resp:
                    self._log("RX", f"UDP {peer_endpoint(addr)}", resp)
            except socket.timeout:
                pass
            return True, f"UDP已发 {len(data)}B"
        except Exception as e:
            self._log("ERR", f"UDP {host}:{port}", str(e))
            return False, str(e)
        finally:
            s.close()

    def udp_listen(self, port: int, host: str = "*") -> tuple[bool, str]:
        port = int(port)
        if port < 1024 or port > 65535:
            return False, "非root模式仅允许监听 1024-65535"
        try:
            host = normalize_listen_host(host)
        except ValueError as e:
            return False, str(e)
        self.udp_stop_server()
        try:
            s = open_listener(host, port, socket.SOCK_DGRAM)
            with self._lock:
                self._udp_server = s
                self._udp_server_port = port
                self._udp_server_host = host
                self._udp_peers = {}
                self._udp_last = ""
                self._udp_target = "last"
            endpoint = listen_endpoint(host, port)
            self._log("SYS", f"UDP {endpoint}", f"UDP监听中 {endpoint}")
            self._udp_listener_thread = threading.Thread(target=self._udp_loop, args=(s,), daemon=True)
            self._udp_listener_thread.start()
            return True, f"UDP监听 {endpoint}"
        except Exception as e:
            return False, str(e)

    def _udp_loop(self, s: socket.socket) -> None:
        while not self._stop.is_set():
            with self._lock:
                if self._udp_server is not s:
                    break
            try:
                data, addr = s.recvfrom(4096)
                peer = peer_endpoint(addr)
                with self._lock:
                    if self._udp_server is not s:
                        break
                    self._udp_peers[peer] = addr
                    self._udp_last = peer
                    while len(self._udp_peers) > 32:
                        oldest = next(iter(self._udp_peers))
                        del self._udp_peers[oldest]
                        if self._udp_target == oldest:
                            self._udp_target = "last"
                self._log("RX", f"UDP {peer}", data)
            except socket.timeout:
                continue
            except Exception:
                break

    def set_udp_target(self, target: str) -> tuple[bool, str]:
        target = str(target)
        with self._lock:
            if target not in ("last", "manual") and target not in self._udp_peers and target != "*":
                return False, f"未知的 UDP 对端: {target}"
            self._udp_target = target
        return True, self.udp_target_label()

    def udp_target_label(self) -> str:
        with self._lock:
            target = self._udp_target
            last = self._udp_last
        if target == "manual":
            return "发送目标: 指定目标"
        if target == "*":
            return "发送目标: 全部"
        peer = last if target == "last" else target
        if not peer:
            return "暂无 UDP 来信"
        return "发送目标: " + peer

    def cycle_udp_target(self) -> str:
        with self._lock:
            choices = ["last"] + [p for p in self._udp_peers if p != self._udp_last]
            if len(self._udp_peers) > 1:
                choices.append("*")
            choices.append("manual")
            idx = choices.index(self._udp_target) if self._udp_target in choices else 0
            self._udp_target = choices[(idx + 1) % len(choices)]
        return self.udp_target_label()

    def udp_reply(self, text: str, is_hex: bool = False, crlf: bool = False,
                  target: str | None = None) -> tuple[bool, str]:
        data = parse_payload(text, is_hex=is_hex, append_crlf=crlf)
        with self._lock:
            s = self._udp_server
            target = self._udp_target if target is None else target
            if target == "last":
                target = self._udp_last
            if target == "*":
                peers = list(self._udp_peers.items())
            elif target and target in self._udp_peers:
                peers = [(target, self._udp_peers[target])]
            else:
                peers = []
        if not peers:
            return False, "暂无 UDP 来信"
        if s is None:
            return False, "UDP 监听未开启"
        sent = 0
        error = ""
        for peer, addr in peers:
            try:
                s.sendto(data, addr)
                self._log("TX", f"UDP {peer}", data)
                sent += 1
            except OSError as e:
                error = str(e)
                self._log("ERR", f"UDP {peer}", f"发送失败: {e}")
        if not sent:
            return False, f"发送失败: {error}"
        return True, f"已回复 {sent} 个客户端"

    def udp_stop_server(self) -> None:
        with self._lock:
            s = self._udp_server
            self._udp_server = None
            self._udp_server_port = 0
            thread = self._udp_listener_thread
            self._udp_listener_thread = None
        if s:
            try:
                # Wake the UDP receiver; the closed-state check discards this datagram.
                local = s.getsockname()
                target = local[0]
                if target == "::":
                    target = "::1"
                elif target == "0.0.0.0":
                    target = "127.0.0.1"
                with socket.socket(s.family, socket.SOCK_DGRAM) as wake:
                    wake.settimeout(0.1)
                    if s.family == socket.AF_INET6:
                        wake.sendto(b"", (target, local[1], 0, local[3]))
                    else:
                        wake.sendto(b"", (target, local[1]))
            except OSError:
                pass
            self._join_listener(thread)
            try:
                s.close()
            except Exception:
                pass

    @staticmethod
    def _join_listener(thread) -> None:
        # Closing a socket from another thread may leave the listening port
        # open until the blocked syscall returns.
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def udp_stop(self) -> None:
        self.udp_stop_server()

    def close_all(self) -> None:
        self._stop.set()
        errors = []
        for close in (self.tcp_disconnect, self.tcp_stop_server, self.udp_stop_server):
            try:
                close()
            except Exception as e:
                errors.append(e)
        if errors:
            raise errors[0]


# ---------------------------------------------------------------------------
# 4. HTTP Tool (GET/POST/HEAD, timing breakdown, JSON pretty, TLS cert info)
# ---------------------------------------------------------------------------

def _parse_headers_text(headers_text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (headers_text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            if k:
                out[k] = v.strip()
    return out


def _extract_cert_info(ssock: ssl.SSLSocket) -> dict[str, Any]:
    try:
        cert = ssock.getpeercert()
        if not cert:
            return {}
        issuer_parts = []
        for tup in cert.get("issuer", ()):
            for k, v in tup:
                if k in ("organizationName", "commonName"):
                    issuer_parts.append(v)
        subj_cn = ""
        for tup in cert.get("subject", ()):
            for k, v in tup:
                if k == "commonName":
                    subj_cn = v
        not_after = cert.get("notAfter", "")
        days_left = None
        if not_after:
            try:
                exp = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                days_left = int((exp - datetime.now(timezone.utc)).total_seconds() // 86400)
            except Exception:
                pass
        return {
            "issuer": " / ".join(dict.fromkeys(issuer_parts)) or "未知签发方",
            "subject": subj_cn,
            "not_after": not_after,
            "days_left": days_left,
        }
    except Exception:
        return {}


def run_http_request(
    url: str,
    method: str = "GET",
    headers_text: str = "",
    body: str = "",
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    raw_url = url.strip()
    if not raw_url:
        return {"ok": False, "error": "URL为空"}
    if not re.match(r"^https?://", raw_url, re.I):
        raw_url = "http://" + raw_url
    parsed = urlparse(raw_url)
    scheme = parsed.scheme.lower()
    host = parsed.hostname or ""
    port = parsed.port or (443 if scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    method = method.upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
        method = "GET"

    timings = {"dns_ms": 0.0, "connect_ms": 0.0, "tls_ms": 0.0, "ttfb_ms": 0.0, "total_ms": 0.0}
    t_start = time.monotonic()

    # 1. DNS
    t0 = time.monotonic()
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        ip = infos[0][4][0]
    except Exception as e:
        return {"ok": False, "url": raw_url, "method": method, "error": f"DNS解析失败: {e}", "timings": timings}
    timings["dns_ms"] = round((time.monotonic() - t0) * 1000.0, 1)

    # 2. TCP Connect
    t1 = time.monotonic()
    raw_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    raw_sock.settimeout(timeout_s)
    try:
        raw_sock.connect((ip, port))
    except Exception as e:
        raw_sock.close()
        return {"ok": False, "url": raw_url, "method": method, "ip": ip, "error": f"TCP连接失败: {e}", "timings": timings}
    timings["connect_ms"] = round((time.monotonic() - t1) * 1000.0, 1)

    # 3. TLS Handshake (if https)
    cert_info: dict[str, Any] = {}
    sock: socket.socket = raw_sock
    if scheme == "https":
        t2 = time.monotonic()
        try:
            ctx = ssl.create_default_context()
            ssock = ctx.wrap_socket(raw_sock, server_hostname=host)
            cert_info = _extract_cert_info(ssock)
            sock = ssock
        except Exception as e:
            raw_sock.close()
            return {"ok": False, "url": raw_url, "method": method, "ip": ip, "error": f"TLS握手失败: {e}", "timings": timings}
        timings["tls_ms"] = round((time.monotonic() - t2) * 1000.0, 1)

    # 4. Send HTTP request & read response
    req_headers = {"User-Agent": "Z0_NSword/0.2.10", "Accept": "*/*", "Connection": "close"}
    req_headers.update(_parse_headers_text(headers_text))
    payload = body.encode("utf-8") if (body and method not in ("GET", "HEAD")) else b""
    if payload and "Content-Length" not in req_headers:
        req_headers["Content-Length"] = str(len(payload))
    if payload and "Content-Type" not in req_headers:
        req_headers["Content-Type"] = "application/json" if body.strip().startswith(("{", "[")) else "text/plain; charset=utf-8"

    conn = http.client.HTTPConnection(host, port, timeout=timeout_s)
    conn.sock = sock
    t3 = time.monotonic()
    try:
        conn.request(method, path, body=payload if payload else None, headers=req_headers)
        resp = conn.getresponse()
        timings["ttfb_ms"] = round((time.monotonic() - t3) * 1000.0, 1)
        raw_body = b"" if method == "HEAD" else resp.read(65536)
        timings["total_ms"] = round((time.monotonic() - t_start) * 1000.0, 1)
        resp_headers = list(resp.getheaders())
        body_text = raw_body.decode("utf-8", errors="replace")
        is_json = False
        ct = resp.getheader("Content-Type", "")
        if "json" in ct.lower() or body_text.strip().startswith(("{", "[")):
            try:
                parsed_json = json.loads(body_text)
                body_text = json.dumps(parsed_json, ensure_ascii=False, indent=2)
                is_json = True
            except Exception:
                pass
        return {
            "ok": True,
            "url": raw_url,
            "method": method,
            "ip": ip,
            "status": resp.status,
            "reason": resp.reason,
            "headers": resp_headers,
            "body_preview": body_text[:8000],
            "body_bytes": len(raw_body),
            "is_json": is_json,
            "timings": timings,
            "cert": cert_info,
            "error": "",
        }
    except Exception as e:
        timings["total_ms"] = round((time.monotonic() - t_start) * 1000.0, 1)
        return {"ok": False, "url": raw_url, "method": method, "ip": ip, "error": f"HTTP错误: {e}", "timings": timings, "cert": cert_info}
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 5. DNS Query (Pure Python RFC 1035: A, AAAA, CNAME, MX, TXT, PTR)
# ---------------------------------------------------------------------------

DNS_TYPES = {"A": 1, "CNAME": 5, "PTR": 12, "MX": 15, "TXT": 16, "AAAA": 28}
DNS_RESOLVERS = [
    ("系统默认", ""),
    ("阿里DNS", "223.5.5.5"),
    ("腾讯DNS", "119.29.29.29"),
    ("Cloudflare", "1.1.1.1"),
    ("Google", "8.8.8.8"),
]


def _get_system_resolver() -> str:
    try:
        with open("/etc/resolv.conf", "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("nameserver"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return parts[1]
    except Exception:
        pass
    return "223.5.5.5"


def _dns_decode_name(buf: bytes, off: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    orig_next = off
    seen: set[int] = set()
    while off < len(buf):
        if off in seen:
            break
        seen.add(off)
        ln = buf[off]
        if ln == 0:
            off += 1
            if not jumped:
                orig_next = off
            break
        if (ln & 0xC0) == 0xC0:
            if off + 1 >= len(buf):
                break
            ptr = ((ln & 0x3F) << 8) | buf[off + 1]
            if not jumped:
                orig_next = off + 2
                jumped = True
            off = ptr
            continue
        off += 1
        labels.append(buf[off : off + ln].decode("utf-8", errors="replace"))
        off += ln
        if not jumped:
            orig_next = off
    return ".".join(labels), orig_next


def run_dns_query(name: str, qtype_str: str = "A", resolver: str = "", timeout_s: float = 3.0) -> dict[str, Any]:
    qname = name.strip().rstrip(".")
    qtype_str = qtype_str.upper()
    if qtype_str not in DNS_TYPES:
        qtype_str = "A"
    if qtype_str == "PTR" and re.match(r"^\d+\.\d+\.\d+\.\d+$", qname):
        qname = ".".join(reversed(qname.split("."))) + ".in-addr.arpa"

    server = resolver.strip() or _get_system_resolver()
    txid = int(time.monotonic() * 1000) & 0xFFFF
    header = struct.pack("!HHHHHH", txid, 0x0100, 1, 0, 0, 0)
    encoded_name = b"".join(bytes([len(p)]) + p.encode("idna") for p in qname.split(".")) + b"\x00"
    packet = header + encoded_name + struct.pack("!HH", DNS_TYPES[qtype_str], 1)

    t0 = time.monotonic()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout_s)
    try:
        s.sendto(packet, (server, 53))
        data, _ = s.recvfrom(4096)
        elapsed = round((time.monotonic() - t0) * 1000.0, 1)
    except Exception as e:
        return {"ok": False, "name": name, "qtype": qtype_str, "resolver": server, "records": [], "error": f"查询失败: {e}"}
    finally:
        s.close()

    if len(data) < 12:
        return {"ok": False, "name": name, "qtype": qtype_str, "resolver": server, "records": [], "error": "响应过短"}

    _, flags, qd, an, _ns, _ar = struct.unpack_from("!HHHHHH", data, 0)
    rcode = flags & 0x0F
    off = 12
    for _ in range(qd):
        _, off = _dns_decode_name(data, off)
        off += 4

    records: list[dict[str, Any]] = []
    type_names = {v: k for k, v in DNS_TYPES.items()}
    for _ in range(an):
        if off >= len(data):
            break
        rname, off = _dns_decode_name(data, off)
        if off + 10 > len(data):
            break
        rtype, _rclass, ttl, rdlen = struct.unpack_from("!HHIH", data, off)
        off += 10
        rd_start = off
        rd = data[off : off + rdlen]
        off += rdlen
        val = ""
        if rtype == 1 and len(rd) == 4:
            val = socket.inet_ntoa(rd)
        elif rtype == 28 and len(rd) == 16:
            val = socket.inet_ntop(socket.AF_INET6, rd)
        elif rtype in (5, 12):
            val, _ = _dns_decode_name(data, rd_start)
        elif rtype == 15 and len(rd) >= 2:
            pref = struct.unpack_from("!H", rd, 0)[0]
            exch, _ = _dns_decode_name(data, rd_start + 2)
            val = f"{pref} {exch}"
        elif rtype == 16:
            pos = 0
            chunks = []
            while pos < len(rd):
                clen = rd[pos]
                pos += 1
                chunks.append(rd[pos : pos + clen].decode("utf-8", errors="replace"))
                pos += clen
            val = "".join(chunks)
        else:
            val = rd.hex()
        records.append({"name": rname, "type": type_names.get(rtype, str(rtype)), "ttl": ttl, "value": val})

    rcode_map = {0: "NOERROR", 1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN", 5: "REFUSED"}
    return {
        "ok": rcode == 0,
        "name": name,
        "qtype": qtype_str,
        "resolver": server,
        "rcode": rcode_map.get(rcode, f"RCODE={rcode}"),
        "rtt_ms": elapsed,
        "records": records,
        "error": "" if rcode == 0 else f"DNS返回 {rcode_map.get(rcode, rcode)}",
    }


# ---------------------------------------------------------------------------
# 6. Non-root Traceroute (tracepath / traceroute / pure Python IP_RECVERR)
# ---------------------------------------------------------------------------

IP_RECVERR = 11
MSG_ERRQUEUE = 0x2000


def _traceroute_ip_recverr(target_ip: str, max_hops: int = 20, timeout_s: float = 1.0) -> list[dict[str, Any]]:
    """Pure Python non-root Linux UDP traceroute using IP_RECVERR (no root/CAP_NET_RAW)."""
    hops: list[dict[str, Any]] = []
    base_port = 33434
    for ttl in range(1, max_hops + 1):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, ttl)
            s.setsockopt(socket.IPPROTO_IP, IP_RECVERR, 1)
            s.settimeout(timeout_s)
            t0 = time.monotonic()
            s.sendto(b"Z0_NSword", (target_ip, base_port + ttl))
            r, _, _ = select.select([s], [], [], timeout_s)
            rtt = round((time.monotonic() - t0) * 1000.0, 1)
            hop_ip = "*"
            reached = False
            if r:
                try:
                    _msg, ancdata, _flags, _addr = s.recvmsg(512, 512, MSG_ERRQUEUE)
                    for cmsg_level, cmsg_type, cmsg_data in ancdata:
                        if cmsg_level == socket.IPPROTO_IP and cmsg_type == IP_RECVERR and len(cmsg_data) >= 24:
                            # struct sock_extended_err (16 bytes) + sockaddr_in (offset 16, sin_addr at +4)
                            ee_type = cmsg_data[5]
                            hop_ip = socket.inet_ntoa(cmsg_data[20:24])
                            if hop_ip == target_ip or ee_type == 3:  # ICMP Dest Unreachable (port unreachable)
                                reached = True
                            break
                except Exception:
                    pass
            hops.append({"hop": ttl, "ip": hop_ip, "rtt_ms": rtt if hop_ip != "*" else None})
            if reached or hop_ip == target_ip:
                break
        except Exception:
            hops.append({"hop": ttl, "ip": "*", "rtt_ms": None})
        finally:
            s.close()
    return hops


def run_traceroute(target: str, max_hops: int = 16) -> dict[str, Any]:
    target = target.strip()
    if not target:
        return {"ok": False, "target": target, "hops": [], "method": "", "error": "目标为空"}
    try:
        target_ip = socket.gethostbyname(target)
    except Exception as e:
        return {"ok": False, "target": target, "hops": [], "method": "", "error": f"解析失败: {e}"}

    # Prefer system tracepath or traceroute if present on Debian 13
    tp = shutil.which("tracepath")
    tr = shutil.which("traceroute")
    if tp:
        try:
            res = subprocess.run([tp, "-n", "-m", str(max_hops), target_ip], capture_output=True, text=True, timeout=18)
            hops: list[dict[str, Any]] = []
            for line in res.stdout.splitlines():
                m = re.match(r"^\s*(\d+):\s+(\S+)\s+([0-9.]+)ms", line)
                if m:
                    hops.append({"hop": int(m.group(1)), "ip": m.group(2), "rtt_ms": round(float(m.group(3)), 1)})
                elif re.match(r"^\s*(\d+):\s+no reply", line):
                    hops.append({"hop": int(line.split(":")[0].strip()), "ip": "*", "rtt_ms": None})
            if hops:
                return {"ok": True, "target": target, "target_ip": target_ip, "method": "tracepath", "hops": hops, "error": ""}
        except Exception:
            pass
    if tr:
        try:
            res = subprocess.run([tr, "-n", "-m", str(max_hops), "-q", "1", "-w", "1", target_ip], capture_output=True, text=True, timeout=18)
            hops = []
            for line in res.stdout.splitlines()[1:]:
                parts = line.split()
                if not parts or not parts[0].isdigit():
                    continue
                hop_n = int(parts[0])
                if len(parts) >= 2 and parts[1] == "*":
                    hops.append({"hop": hop_n, "ip": "*", "rtt_ms": None})
                elif len(parts) >= 3:
                    rtt = float(parts[2]) if re.match(r"^[0-9.]+$", parts[2]) else None
                    hops.append({"hop": hop_n, "ip": parts[1], "rtt_ms": round(rtt, 1) if rtt is not None else None})
            if hops:
                return {"ok": True, "target": target, "target_ip": target_ip, "method": "traceroute", "hops": hops, "error": ""}
        except Exception:
            pass

    # Built-in non-root IP_RECVERR UDP traceroute
    hops = _traceroute_ip_recverr(target_ip, max_hops=max_hops, timeout_s=0.8)
    return {"ok": True, "target": target, "target_ip": target_ip, "method": "udp-recverr", "hops": hops, "error": ""}
