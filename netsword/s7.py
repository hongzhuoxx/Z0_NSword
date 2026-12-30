"""Pure-Python Siemens S7comm client over ISO-on-TCP (TPKT RFC1006 + COTP + S7 PDU)."""

from __future__ import annotations

import re
import socket
import struct
import time
from dataclasses import dataclass
from typing import Any

S7_MODELS: dict[str, dict[str, Any]] = {
    "S7-1200/1500": {"rack": 0, "slot": 1, "tsap": None},
    "S7-300": {"rack": 0, "slot": 2, "tsap": None},
    "S7-400": {"rack": 0, "slot": 3, "tsap": None},
    "S7-200 SMART": {"rack": 0, "slot": 1, "tsap": (0x0200, 0x0201)},
    "自定义": {"rack": 0, "slot": 1, "tsap": None},
}

S7_MODEL_NAMES = list(S7_MODELS.keys())
S7_TYPES = ["BOOL", "BYTE", "INT", "WORD", "DINT", "DWORD", "REAL", "STRING", "ASCII"]

AREA_CODES = {
    "I": 0x81, "E": 0x81,
    "Q": 0x82, "A": 0x82,
    "M": 0x83,
    "DB": 0x84,
}

ITEM_RETURN_CODES: dict[int, str] = {
    0xFF: "成功",
    0x00: "保留错误",
    0x01: "0x01 硬件故障",
    0x03: "0x03 无访问权限（S7-1200/1500 请确认已开启 PUT/GET 且 DB 关闭优化块访问）",
    0x05: "0x05 地址越界（超出 DB/存储区范围）",
    0x06: "0x06 数据类型不支持",
    0x07: "0x07 数据长度不匹配",
    0x0A: "0x0A 对象不存在（DB 块不存在或未关闭优化块访问）",
}

PUTGET_HINT = "提示：S7-1200/1500 需在博途开启「允许 PUT/GET 通信」并关闭 DB 块的「优化的块访问」。"


class S7Error(Exception):
    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class S7Address:
    area: str          # "DB", "M", "I", "Q"
    area_code: int     # 0x84, 0x83, 0x81, 0x82
    db_number: int     # >0 for DB, else 0
    byte_offset: int
    bit_offset: int    # 0..7
    dtype: str         # BOOL, BYTE, INT, WORD, DINT, DWORD, REAL, STRING, ASCII
    length: int = 1    # byte count (or max_len for STRING/ASCII)

    @property
    def is_bit(self) -> bool:
        return self.dtype == "BOOL"

    @property
    def wire_byte_len(self) -> int:
        if self.dtype == "BOOL":
            return 1
        if self.dtype == "BYTE":
            return 1
        if self.dtype in ("INT", "WORD"):
            return 2
        if self.dtype in ("DINT", "DWORD", "REAL"):
            return 4
        if self.dtype == "STRING":
            return max(2, min(256, self.length + 2))
        if self.dtype == "ASCII":
            return max(1, min(254, self.length))
        return 1


_RE_DB_BIT = re.compile(r"^DB(\d+)\.(?:DBX)?(\d+)\.([0-7])$", re.IGNORECASE)
_RE_DB_STR = re.compile(r"^DB(\d+)\.(?:STR|STRING|ASCII)(\d+)(?:\.(\d+))?$", re.IGNORECASE)
_RE_DB_TYPED = re.compile(r"^DB(\d+)\.(DBB|DBW|DBD|REAL|INT|DINT|WORD|DWORD|BYTE)(\d+)$", re.IGNORECASE)
_RE_AREA_BIT = re.compile(r"^([IQMEA])(\d+)\.([0-7])$", re.IGNORECASE)
_RE_AREA_SIZE = re.compile(r"^([IQMEA])([BWD])(\d+)$", re.IGNORECASE)


def parse_s7_address(addr: str, dtype_override: str | None = None, length_override: int | None = None) -> S7Address:
    """Parse STEP7 / TIA Portal address syntax into S7Address."""
    s = addr.strip().upper().replace(" ", "")
    if not s:
        raise S7Error("地址不能为空，例如 DB1.DBW0 或 M0.0")

    ov = dtype_override.strip().upper() if dtype_override else ""
    if ov == "BIT":
        ov = "BOOL"

    m = _RE_DB_BIT.match(s)
    if m:
        db, bo, bit = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return S7Address("DB", AREA_CODES["DB"], db, bo, bit, "BOOL", 1)

    m = _RE_DB_STR.match(s)
    if m:
        db, bo = int(m.group(1)), int(m.group(2))
        mlen = int(m.group(3)) if m.group(3) else (length_override or 16)
        dt = ov if ov in ("STRING", "ASCII") else ("ASCII" if ".ASCII" in s else "STRING")
        return S7Address("DB", AREA_CODES["DB"], db, bo, 0, dt, max(1, min(254, mlen)))

    m = _RE_DB_TYPED.match(s)
    if m:
        db, kind, bo = int(m.group(1)), m.group(2).upper(), int(m.group(3))
        default_dt = {
            "DBB": "BYTE", "BYTE": "BYTE",
            "DBW": "INT", "INT": "INT", "WORD": "WORD",
            "DBD": "DINT", "DINT": "DINT", "DWORD": "DWORD",
            "REAL": "REAL",
        }[kind]
        dt = ov if ov in S7_TYPES else default_dt
        ln = length_override or (16 if dt in ("STRING", "ASCII") else 1)
        return S7Address("DB", AREA_CODES["DB"], db, bo, 0, dt, ln)

    m = _RE_AREA_BIT.match(s)
    if m:
        raw_a, bo, bit = m.group(1).upper(), int(m.group(2)), int(m.group(3))
        area = {"E": "I", "A": "Q"}.get(raw_a, raw_a)
        return S7Address(area, AREA_CODES[area], 0, bo, bit, "BOOL", 1)

    m = _RE_AREA_SIZE.match(s)
    if m:
        raw_a, sz, bo = m.group(1).upper(), m.group(2).upper(), int(m.group(3))
        area = {"E": "I", "A": "Q"}.get(raw_a, raw_a)
        default_dt = {"B": "BYTE", "W": "INT", "D": "DINT"}[sz]
        dt = ov if ov in S7_TYPES else default_dt
        ln = length_override or (16 if dt in ("STRING", "ASCII") else 1)
        return S7Address(area, AREA_CODES[area], 0, bo, 0, dt, ln)

    raise S7Error(f"无法解析 S7 地址 '{addr}'（示例: DB1.DBX0.0, DB1.DBW2, DB1.DBD4, M0.0, MW2, I0.0, Q0.1）")


def decode_s7_value(raw: bytes, spec: S7Address) -> Any:
    dt = spec.dtype.upper()
    if dt == "BOOL":
        return bool(raw[0] & 1) if raw else False
    if dt == "BYTE":
        return raw[0] if raw else 0
    if dt == "INT":
        return struct.unpack(">h", raw[:2])[0]
    if dt == "WORD":
        return struct.unpack(">H", raw[:2])[0]
    if dt == "DINT":
        return struct.unpack(">i", raw[:4])[0]
    if dt == "DWORD":
        return struct.unpack(">I", raw[:4])[0]
    if dt == "REAL":
        return round(struct.unpack(">f", raw[:4])[0], 6)
    if dt == "STRING":
        if len(raw) < 2:
            return ""
        max_len, cur_len = raw[0], raw[1]
        take = min(cur_len, max_len, len(raw) - 2)
        return raw[2:2 + take].decode("utf-8", errors="replace")
    if dt == "ASCII":
        return raw.rstrip(b"\x00").decode("utf-8", errors="replace")
    raise S7Error(f"不支持的数据类型: {dt}")


def encode_s7_value(value: Any, spec: S7Address) -> bytes:
    dt = spec.dtype.upper()
    if dt == "BOOL":
        s = str(value).strip().lower()
        if isinstance(value, bool):
            b = value
        elif isinstance(value, (int, float)):
            b = value != 0
        elif s in ("1", "true", "on", "yes", "t", "开"):
            b = True
        elif s in ("0", "false", "off", "no", "f", "关"):
            b = False
        else:
            raise S7Error(f"无效布尔值: {value}")
        return bytes([1 if b else 0])
    if dt == "BYTE":
        v = int(str(value).strip(), 0)
        if not 0 <= v <= 255:
            raise S7Error("BYTE 范围 0~255")
        return bytes([v])
    if dt == "INT":
        v = int(str(value).strip(), 0)
        if not -32768 <= v <= 32767:
            raise S7Error("INT 范围 -32768~32767")
        return struct.pack(">h", v)
    if dt == "WORD":
        v = int(str(value).strip(), 0)
        if not 0 <= v <= 65535:
            raise S7Error("WORD 范围 0~65535")
        return struct.pack(">H", v)
    if dt == "DINT":
        return struct.pack(">i", int(str(value).strip(), 0))
    if dt == "DWORD":
        return struct.pack(">I", int(str(value).strip(), 0))
    if dt == "REAL":
        return struct.pack(">f", float(str(value).strip()))
    if dt == "STRING":
        max_len = max(1, min(254, spec.length))
        encoded = str(value).encode("utf-8")[:max_len]
        return bytes([max_len, len(encoded)]) + encoded.ljust(max_len, b"\x00")
    if dt == "ASCII":
        max_len = max(1, min(254, spec.length))
        encoded = str(value).encode("utf-8")[:max_len]
        return encoded.ljust(max_len, b"\x00")
    raise S7Error(f"不支持的数据类型: {dt}")


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    chunks: list[bytes] = []
    got = 0
    while got < n:
        part = sock.recv(n - got)
        if not part:
            raise S7Error("S7 连接被对端关闭")
        chunks.append(part)
        got += len(part)
    return b"".join(chunks)


def _send_tpkt(sock: socket.socket, payload: bytes) -> None:
    hdr = struct.pack(">BBH", 3, 0, 4 + len(payload))
    sock.sendall(hdr + payload)


def _recv_tpkt(sock: socket.socket) -> bytes:
    hdr = _recv_exact(sock, 4)
    ver, _res, total = struct.unpack(">BBH", hdr)
    if ver != 3 or total < 4:
        raise S7Error(f"无效的 TPKT 报文头 (ver={ver}, len={total})")
    return _recv_exact(sock, total - 4)


class S7Client:
    def __init__(
        self,
        host: str,
        port: int = 102,
        rack: int = 0,
        slot: int = 1,
        model: str = "S7-1200/1500",
        timeout: float = 3.0,
    ) -> None:
        self.host = host.strip()
        self.port = int(port)
        self.rack = int(rack)
        self.slot = int(slot)
        self.model = model
        self.timeout = max(0.5, float(timeout))
        self._sock: socket.socket | None = None
        self._pdu_ref = 0
        self.pdu_length = 240

    def _tsaps(self) -> tuple[int, int]:
        preset = S7_MODELS.get(self.model)
        if preset and preset.get("tsap"):
            return preset["tsap"]
        src_tsap = 0x0100
        dst_tsap = 0x0100 | ((self.rack & 0x07) << 5) | (self.slot & 0x1F)
        return src_tsap, dst_tsap

    def connect(self) -> None:
        if self._sock is not None:
            return
        if not self.host:
            raise S7Error("请先填写 PLC IP 地址")
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            sock.settimeout(self.timeout)
            self._sock = sock
        except OSError as e:
            raise S7Error(f"连接 {self.host}:{self.port} 失败: {e}") from e

        try:
            # 1. COTP Connection Request (CR)
            src_tsap, dst_tsap = self._tsaps()
            cotp_body = (
                struct.pack(">BHHB", 0xE0, 0x0000, 0x0001, 0x00)
                + bytes([0xC0, 0x01, 0x0A])
                + bytes([0xC1, 0x02, (src_tsap >> 8) & 0xFF, src_tsap & 0xFF])
                + bytes([0xC2, 0x02, (dst_tsap >> 8) & 0xFF, dst_tsap & 0xFF])
            )
            _send_tpkt(self._sock, bytes([len(cotp_body)]) + cotp_body)
            cc = _recv_tpkt(self._sock)
            if len(cc) < 2 or cc[1] != 0xD0:
                raise S7Error(f"COTP 握手被拒绝（请检查机架号/槽号 Rack={self.rack} Slot={self.slot}）。{PUTGET_HINT}")

            # 2. S7 Setup Communication
            self._pdu_ref = 1
            param = struct.pack(">BBHHH", 0xF0, 0x00, 1, 1, 480)
            s7_hdr = struct.pack(">BBHHHH", 0x32, 0x01, 0x0000, self._pdu_ref, len(param), 0)
            _send_tpkt(self._sock, bytes([0x02, 0xF0, 0x80]) + s7_hdr + param)
            resp = _recv_tpkt(self._sock)
            if len(resp) < 3 or resp[1] != 0xF0:
                raise S7Error("S7 通信协商响应无效")
            s7 = resp[3:]
            if len(s7) < 12 or s7[0] != 0x32 or s7[1] != 0x03:
                raise S7Error(f"S7 通信协商被拒绝。{PUTGET_HINT}")
            err_cls, err_code = s7[10], s7[11]
            if err_cls != 0 or err_code != 0:
                raise S7Error(f"S7 协商错误 (class=0x{err_cls:02X}, code=0x{err_code:02X})。{PUTGET_HINT}")
            param_len = struct.unpack(">H", s7[6:8])[0]
            if param_len >= 8 and len(s7) >= 12 + 8:
                self.pdu_length = struct.unpack(">H", s7[12 + 6:12 + 8])[0]
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def __enter__(self) -> "S7Client":
        self.connect()
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _build_item(self, spec: S7Address) -> bytes:
        tsize = 0x01 if spec.is_bit else 0x02
        length = 1 if spec.is_bit else spec.wire_byte_len
        bit_addr = (spec.byte_offset << 3) | (spec.bit_offset & 0x07)
        return struct.pack(
            ">BBBBHHBBBB",
            0x12, 0x0A, 0x10, tsize,
            length,
            spec.db_number if spec.area == "DB" else 0,
            spec.area_code,
            (bit_addr >> 16) & 0xFF,
            (bit_addr >> 8) & 0xFF,
            bit_addr & 0xFF,
        )

    def _s7_job(self, param: bytes, data: bytes = b"") -> tuple[bytes, bytes]:
        self.connect()
        assert self._sock is not None
        self._pdu_ref = (self._pdu_ref + 1) & 0xFFFF or 1
        hdr = struct.pack(">BBHHHH", 0x32, 0x01, 0x0000, self._pdu_ref, len(param), len(data))
        try:
            _send_tpkt(self._sock, bytes([0x02, 0xF0, 0x80]) + hdr + param + data)
            resp = _recv_tpkt(self._sock)
        except OSError as e:
            self.close()
            raise S7Error(f"S7 通讯超时或断开: {e}") from e
        if len(resp) < 3 or resp[1] != 0xF0:
            raise S7Error("无效的 COTP DT 响应")
        s7 = resp[3:]
        if len(s7) < 12 or s7[0] != 0x32:
            raise S7Error("无效的 S7 响应头")
        err_cls, err_code = s7[10], s7[11]
        if err_cls != 0 or err_code != 0:
            hint = f" {PUTGET_HINT}" if err_cls in (0x81, 0x85) else ""
            raise S7Error(f"S7 协议错误 (class=0x{err_cls:02X}, code=0x{err_code:02X}){hint}", code=err_code)
        p_len, d_len = struct.unpack(">HH", s7[6:10])
        p_out = s7[12:12 + p_len]
        d_out = s7[12 + p_len:12 + p_len + d_len]
        return p_out, d_out

    def read_address(self, addr: str, dtype: str | None = None, length: int | None = None) -> tuple[Any, bytes, S7Address]:
        spec = parse_s7_address(addr, dtype_override=dtype, length_override=length)
        param = bytes([0x04, 0x01]) + self._build_item(spec)
        _p, d = self._s7_job(param)
        if len(d) < 4:
            raise S7Error("S7 读取响应数据为空")
        rc = d[0]
        if rc != 0xFF:
            msg = ITEM_RETURN_CODES.get(rc, f"返回码 0x{rc:02X}")
            raise S7Error(f"读取失败: {msg}", code=rc)
        tsize = d[1]
        dlen = struct.unpack(">H", d[2:4])[0]
        if tsize == 0x04:
            nbytes = dlen // 8
        elif tsize == 0x03:
            nbytes = max(1, dlen)
        else:
            nbytes = dlen
        raw = d[4:4 + nbytes]
        if len(raw) < spec.wire_byte_len and not spec.is_bit:
            raise S7Error(f"返回字节数不足 (期望 {spec.wire_byte_len}, 收到 {len(raw)})")
        return decode_s7_value(raw, spec), raw, spec

    def write_address(self, addr: str, value: Any, dtype: str | None = None, length: int | None = None) -> S7Address:
        spec = parse_s7_address(addr, dtype_override=dtype, length_override=length)
        raw = encode_s7_value(value, spec)
        param = bytes([0x05, 0x01]) + self._build_item(spec)
        if spec.is_bit:
            data = struct.pack(">BBH", 0x00, 0x03, 1) + raw[:1]
        else:
            data = struct.pack(">BBH", 0x00, 0x04, len(raw) * 8) + raw
        _p, d = self._s7_job(param, data)
        if not d:
            raise S7Error("S7 写入响应为空")
        rc = d[0]
        if rc != 0xFF:
            msg = ITEM_RETURN_CODES.get(rc, f"返回码 0x{rc:02X}")
            raise S7Error(f"写入失败: {msg}", code=rc)
        return spec


def read_s7_point(cfg: dict[str, Any], point: dict[str, Any]) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        with S7Client(
            host=str(cfg.get("host", "")),
            port=int(cfg.get("port", 102)),
            rack=int(cfg.get("rack", 0)),
            slot=int(cfg.get("slot", 1)),
            model=str(cfg.get("model", "S7-1200/1500")),
            timeout=float(cfg.get("timeout", 3.0)),
        ) as cli:
            val, raw, spec = cli.read_address(
                str(point.get("address", "")),
                dtype=point.get("dtype") or None,
                length=int(point.get("length", 16) or 16) if str(point.get("dtype", "")).upper() in ("STRING", "ASCII") else None,
            )
        return {
            "ok": True,
            "value": val,
            "display": ("TRUE" if val else "FALSE") if isinstance(val, bool) else str(val),
            "raw": raw.hex(" ").upper(),
            "dtype": spec.dtype,
            "rtt_ms": round((time.monotonic() - t0) * 1000, 1),
            "error": "",
        }
    except Exception as e:
        return {
            "ok": False,
            "value": None,
            "display": "ERR",
            "raw": "",
            "dtype": str(point.get("dtype", "")),
            "rtt_ms": round((time.monotonic() - t0) * 1000, 1),
            "error": str(e),
        }


def write_s7_point(cfg: dict[str, Any], point: dict[str, Any], value: Any) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        with S7Client(
            host=str(cfg.get("host", "")),
            port=int(cfg.get("port", 102)),
            rack=int(cfg.get("rack", 0)),
            slot=int(cfg.get("slot", 1)),
            model=str(cfg.get("model", "S7-1200/1500")),
            timeout=float(cfg.get("timeout", 3.0)),
        ) as cli:
            cli.write_address(
                str(point.get("address", "")),
                value,
                dtype=point.get("dtype") or None,
                length=int(point.get("length", 16) or 16) if str(point.get("dtype", "")).upper() in ("STRING", "ASCII") else None,
            )
        return {"ok": True, "error": "", "rtt_ms": round((time.monotonic() - t0) * 1000, 1)}
    except Exception as e:
        return {"ok": False, "error": str(e), "rtt_ms": round((time.monotonic() - t0) * 1000, 1)}


def poll_s7_points(cfg: dict[str, Any], points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not points:
        return out
    try:
        with S7Client(
            host=str(cfg.get("host", "")),
            port=int(cfg.get("port", 102)),
            rack=int(cfg.get("rack", 0)),
            slot=int(cfg.get("slot", 1)),
            model=str(cfg.get("model", "S7-1200/1500")),
            timeout=float(cfg.get("timeout", 3.0)),
        ) as cli:
            for pt in points:
                t0 = time.monotonic()
                try:
                    val, raw, spec = cli.read_address(
                        str(pt.get("address", "")),
                        dtype=pt.get("dtype") or None,
                        length=int(pt.get("length", 16) or 16) if str(pt.get("dtype", "")).upper() in ("STRING", "ASCII") else None,
                    )
                    out.append({
                        "ok": True,
                        "value": val,
                        "display": ("TRUE" if val else "FALSE") if isinstance(val, bool) else str(val),
                        "raw": raw.hex(" ").upper(),
                        "dtype": spec.dtype,
                        "rtt_ms": round((time.monotonic() - t0) * 1000, 1),
                        "error": "",
                    })
                except Exception as e:
                    out.append({"ok": False, "value": None, "display": "ERR", "raw": "", "dtype": str(pt.get("dtype", "")), "rtt_ms": 0.0, "error": str(e)})
    except Exception as e:
        for pt in points:
            out.append({"ok": False, "value": None, "display": "ERR", "raw": "", "dtype": str(pt.get("dtype", "")), "rtt_ms": 0.0, "error": str(e)})
    return out
