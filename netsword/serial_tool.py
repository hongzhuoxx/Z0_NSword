"""Pure-Python Linux Serial / UART tool using stdlib termios + os + select."""

from __future__ import annotations

import glob
import os
import select
import termios
import threading
import time
from pathlib import Path
from typing import Any

BAUD_RATES = [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600]
DATA_BITS_LIST = [8, 7]
PARITY_LIST = ["N", "E", "O"]
STOP_BITS_LIST = [1, 2]
LINE_ENDINGS = ["crlf", "lf", "none"]
LINE_ENDING_LABELS = {"crlf": "\\r\\n", "lf": "\\n", "none": "无"}


def _read_sysfs_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _describe_port(dev_path: str) -> str:
    name = os.path.basename(dev_path)
    sys_dev = Path(f"/sys/class/tty/{name}/device")
    if not sys_dev.exists():
        return name
    real = sys_dev.resolve()
    driver = ""
    drv_link = sys_dev / "driver"
    if drv_link.exists():
        driver = drv_link.resolve().name
    product = ""
    manufacturer = ""
    for parent in [real, real.parent, real.parent.parent]:
        if not product:
            product = _read_sysfs_text(parent / "product")
        if not manufacturer:
            manufacturer = _read_sysfs_text(parent / "manufacturer")
        if product:
            break
    parts = [p for p in [product, manufacturer, driver] if p]
    if parts:
        return " / ".join(dict.fromkeys(parts))[:36]
    return name


def list_serial_ports() -> list[dict[str, str]]:
    """Discover available serial ports with USB/ACM prioritized before ttyAMA/ttyS."""
    ports: list[dict[str, str]] = []
    seen: set[str] = set()
    patterns = ["/dev/ttyUSB*", "/dev/ttyACM*", "/dev/ttyAMA*", "/dev/ttyS*"]
    for pat in patterns:
        for path in sorted(glob.glob(pat)):
            if path in seen or not os.path.exists(path):
                continue
            name = os.path.basename(path)
            # Skip unbacked legacy ttyS* slots (no sysfs device driver)
            if name.startswith("ttyS"):
                sys_drv = Path(f"/sys/class/tty/{name}/device/driver")
                if not sys_drv.exists():
                    continue
            seen.add(path)
            ports.append({
                "port": path,
                "name": name,
                "label": _describe_port(path),
                "writable": "1" if os.access(path, os.R_OK | os.W_OK) else "0",
            })
    return ports


def _termios_baud(baudrate: int) -> int:
    const = getattr(termios, f"B{int(baudrate)}", None)
    if const is None:
        raise ValueError(f"系统不支持波特率 {baudrate}")
    return const


def configure_fd(fd: int, baudrate: int = 115200, databits: int = 8, parity: str = "N", stopbits: int = 1) -> None:
    """Configure a serial file descriptor in raw mode with stdlib termios."""
    attrs = termios.tcgetattr(fd)
    # Input flags: raw
    attrs[0] &= ~(
        termios.IGNBRK | termios.BRKINT | termios.PARMRK | termios.ISTRIP
        | termios.INLCR | termios.IGNCR | termios.ICRNL | termios.IXON
        | termios.IXOFF | termios.IXANY
    )
    # Output flags: raw
    attrs[1] &= ~termios.OPOST
    # Control flags
    cflag = attrs[2]
    cflag &= ~(termios.CSIZE | termios.PARENB | termios.PARODD | termios.CSTOPB)
    cflag |= termios.CLOCAL | termios.CREAD
    cflag |= termios.CS7 if int(databits) == 7 else termios.CS8
    p = str(parity).upper()
    if p == "E":
        cflag |= termios.PARENB
    elif p == "O":
        cflag |= termios.PARENB | termios.PARODD
    if int(stopbits) == 2:
        cflag |= termios.CSTOPB
    attrs[2] = cflag
    # Local flags: raw
    attrs[3] &= ~(termios.ECHO | termios.ECHONL | termios.ICANON | termios.ISIG | termios.IEXTEN)
    # Baud rate
    bconst = _termios_baud(baudrate)
    attrs[4] = bconst
    attrs[5] = bconst
    # Non-blocking read thresholds
    attrs[6][termios.VMIN] = 1
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


def _format_ascii(raw: bytes) -> str:
    out: list[str] = []
    for b in raw:
        if 32 <= b <= 126:
            out.append(chr(b))
        elif b == 10:
            out.append("\n")
        elif b == 13:
            out.append("\r")
        elif b == 9:
            out.append("\t")
        else:
            out.append(f"\\x{b:02X}")
    return "".join(out)


def _parse_hex_bytes(text: str) -> bytes:
    cleaned = text.replace("0x", "").replace("0X", "").replace(",", " ").strip()
    if not cleaned:
        return b""
    parts = cleaned.split()
    if len(parts) == 1 and len(parts[0]) > 2:
        hx = parts[0]
        if len(hx) % 2 == 1:
            raise ValueError("HEX 长度须为偶数")
        return bytes.fromhex(hx)
    return bytes(int(p, 16) for p in parts)


class SerialManager:
    def __init__(self, max_logs: int = 300) -> None:
        self._lock = threading.Lock()
        self._fd: int | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.port: str = ""
        self.baudrate: int = 115200
        self.databits: int = 8
        self.parity: str = "N"
        self.stopbits: int = 1
        self.paused: bool = False
        self.rx_bytes: int = 0
        self.tx_bytes: int = 0
        self.last_error: str = ""
        self.logs: list[dict[str, Any]] = []
        self._max_logs = max_logs

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._fd is not None

    def _append_log(self, direction: str, raw: bytes) -> None:
        entry = {
            "ts": time.strftime("%H:%M:%S"),
            "dir": direction,
            "hex": raw.hex(" ").upper(),
            "ascii": _format_ascii(raw),
            "len": len(raw),
        }
        with self._lock:
            self.logs.append(entry)
            if len(self.logs) > self._max_logs:
                self.logs = self.logs[-self._max_logs:]

    def open(
        self,
        port: str,
        baudrate: int = 115200,
        databits: int = 8,
        parity: str = "N",
        stopbits: int = 1,
    ) -> tuple[bool, str]:
        self.close()
        port = port.strip()
        if not port:
            self.last_error = "请先选择串口设备"
            return False, self.last_error
        try:
            fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except PermissionError:
            self.last_error = "无权限打开串口：当前用户未加入 dialout 组（请确认串口权限或执行 usermod -aG dialout）"
            return False, self.last_error
        except FileNotFoundError:
            self.last_error = f"串口不存在: {port}"
            return False, self.last_error
        except OSError as e:
            self.last_error = f"打开串口失败: {e}"
            return False, self.last_error

        try:
            configure_fd(fd, baudrate=baudrate, databits=databits, parity=parity, stopbits=stopbits)
        except Exception as e:
            try:
                os.close(fd)
            except OSError:
                pass
            self.last_error = f"串口参数配置失败: {e}"
            return False, self.last_error

        with self._lock:
            self._fd = fd
            self.port = port
            self.baudrate = int(baudrate)
            self.databits = int(databits)
            self.parity = str(parity).upper()
            self.stopbits = int(stopbits)
            self.last_error = ""
            self._stop.clear()
        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()
        return True, f"已打开 {os.path.basename(port)} ({self.baudrate} {self.databits}{self.parity}{self.stopbits})"

    def _reader_loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                fd = self._fd
            if fd is None:
                break
            try:
                rlist, _, _ = select.select([fd], [], [], 0.15)
            except (OSError, ValueError):
                break
            if not rlist:
                continue
            try:
                data = os.read(fd, 1024)
            except BlockingIOError:
                continue
            except OSError as e:
                with self._lock:
                    self.last_error = f"读取错误: {e}"
                break
            if not data:
                time.sleep(0.05)
                continue
            with self._lock:
                self.rx_bytes += len(data)
                paused = self.paused
            if not paused:
                self._append_log("RX", data)

    def send(self, text: str, is_hex: bool = False, line_ending: str = "crlf") -> tuple[bool, str]:
        with self._lock:
            fd = self._fd
        if fd is None:
            return False, "串口未打开"
        try:
            if is_hex:
                payload = _parse_hex_bytes(text)
            else:
                payload = text.encode("utf-8")
                if line_ending == "crlf":
                    payload += b"\r\n"
                elif line_ending == "lf":
                    payload += b"\n"
        except Exception as e:
            return False, f"发送格式错误: {e}"
        if not payload:
            return False, "发送内容为空"
        try:
            written = 0
            while written < len(payload):
                n = os.write(fd, payload[written:])
                written += n
            with self._lock:
                self.tx_bytes += len(payload)
            self._append_log("TX", payload)
            return True, f"已发送 {len(payload)} 字节"
        except OSError as e:
            return False, f"发送失败: {e}"

    def clear_logs(self) -> None:
        with self._lock:
            self.logs.clear()
            self.rx_bytes = 0
            self.tx_bytes = 0

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            fd = self._fd
            self._fd = None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.4)
        self._thread = None

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "open": self._fd is not None,
                "port": self.port,
                "baudrate": self.baudrate,
                "databits": self.databits,
                "parity": self.parity,
                "stopbits": self.stopbits,
                "paused": self.paused,
                "rx_bytes": self.rx_bytes,
                "tx_bytes": self.tx_bytes,
                "last_error": self.last_error,
                "logs": list(self.logs[-120:]),
            }
