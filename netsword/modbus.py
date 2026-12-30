"""Pure-Python Modbus TCP client and data codec (no external dependencies)."""

from __future__ import annotations

import socket
import struct
import time
from typing import Any

MODBUS_FUNCTIONS: dict[int, str] = {
    1: "FC01 读线圈 (0x)",
    2: "FC02 读离散输入 (1x)",
    3: "FC03 读保持寄存器 (4x)",
    4: "FC04 读输入寄存器 (3x)",
    5: "FC05 写单线圈",
    6: "FC06 写单寄存器",
    15: "FC15 写多线圈",
    16: "FC16 写多寄存器",
}

MODBUS_READ_FCS = [3, 4, 1, 2]
MODBUS_TYPES = ["UINT16", "INT16", "UINT32", "INT32", "FLOAT32", "BOOL", "HEX", "STRING"]
BYTE_ORDERS = ["ABCD", "CDAB", "BADC", "DCBA"]

EXCEPTION_CODES: dict[int, str] = {
    0x01: "01 非法功能码（从站不支持该功能）",
    0x02: "02 非法数据地址（寄存器/线圈地址越界）",
    0x03: "03 非法数据值（写入值或数量超出范围）",
    0x04: "04 从站设备故障",
    0x05: "05 已确认（从站正在处理）",
    0x06: "06 从站设备忙",
    0x08: "08 存储奇偶校验错误",
    0x0A: "0A 网关路径不可用",
    0x0B: "0B 网关目标设备无响应",
}


class ModbusError(Exception):
    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


def decode_exception(code: int) -> str:
    return EXCEPTION_CODES.get(code, f"0x{code:02X} 未知 Modbus 异常")


def parse_modbus_address(raw: str | int, default_fc: int = 3) -> tuple[int, int]:
    """Parse 0-based address or Modicon 5/6-digit notation (e.g. 40001 -> FC03 addr 0)."""
    if isinstance(raw, int):
        return default_fc, max(0, raw)
    s = str(raw).strip()
    if not s:
        return default_fc, 0
    if s.lower().startswith("0x"):
        return default_fc, max(0, int(s, 16))
    val = int(s)
    if val >= 400001:
        return 3, val - 400001
    if val >= 300001:
        return 4, val - 300001
    if val >= 100001:
        return 2, val - 100001
    if val >= 40001:
        return 3, val - 40001
    if val >= 30001:
        return 4, val - 30001
    if val >= 10001:
        return 2, val - 10001
    return default_fc, max(0, val)


def _reorder_4bytes(b: bytes, order: str) -> bytes:
    """Reorder 4 bytes between wire order and big-endian ABCD (self-inverse)."""
    if len(b) != 4:
        raise ValueError("需要4字节")
    o = order.upper()
    if o == "ABCD":
        return b
    if o == "CDAB":
        return bytes([b[2], b[3], b[0], b[1]])
    if o == "BADC":
        return bytes([b[1], b[0], b[3], b[2]])
    if o == "DCBA":
        return bytes([b[3], b[2], b[1], b[0]])
    raise ValueError(f"不支持的字节序: {order}")


def registers_needed(dtype: str, count: int = 1) -> int:
    dt = dtype.upper()
    if dt in ("INT32", "UINT32", "FLOAT32"):
        return 2
    if dt == "STRING":
        return max(1, count)
    if dt == "HEX":
        return max(1, count)
    return 1


def decode_registers(regs: list[int], dtype: str = "UINT16", byte_order: str = "ABCD") -> Any:
    dt = dtype.upper()
    if not regs:
        return None
    if dt == "BOOL":
        return bool(regs[0])
    if dt == "UINT16":
        return regs[0] & 0xFFFF
    if dt == "INT16":
        return struct.unpack(">h", struct.pack(">H", regs[0] & 0xFFFF))[0]
    if dt in ("UINT32", "INT32", "FLOAT32"):
        if len(regs) < 2:
            raise ValueError(f"{dt} 需要至少2个寄存器")
        raw = struct.pack(">HH", regs[0] & 0xFFFF, regs[1] & 0xFFFF)
        be = _reorder_4bytes(raw, byte_order)
        if dt == "UINT32":
            return struct.unpack(">I", be)[0]
        if dt == "INT32":
            return struct.unpack(">i", be)[0]
        return round(struct.unpack(">f", be)[0], 6)
    if dt == "HEX":
        return " ".join(f"{r & 0xFFFF:04X}" for r in regs)
    if dt == "STRING":
        raw = b"".join(struct.pack(">H", r & 0xFFFF) for r in regs)
        return raw.rstrip(b"\x00").decode("utf-8", errors="replace")
    raise ValueError(f"不支持的数据类型: {dtype}")


def encode_registers(value: Any, dtype: str = "UINT16", byte_order: str = "ABCD", count: int = 1) -> list[int]:
    dt = dtype.upper()
    if dt == "BOOL":
        b = _parse_bool(value)
        return [1 if b else 0]
    if dt == "UINT16":
        v = int(str(value).strip(), 0)
        if not 0 <= v <= 0xFFFF:
            raise ValueError("UINT16 范围 0~65535")
        return [v]
    if dt == "INT16":
        v = int(str(value).strip(), 0)
        if not -32768 <= v <= 32767:
            raise ValueError("INT16 范围 -32768~32767")
        return [struct.unpack(">H", struct.pack(">h", v))[0]]
    if dt in ("UINT32", "INT32", "FLOAT32"):
        if dt == "UINT32":
            v = int(str(value).strip(), 0)
            be = struct.pack(">I", v)
        elif dt == "INT32":
            v = int(str(value).strip(), 0)
            be = struct.pack(">i", v)
        else:
            v = float(str(value).strip())
            be = struct.pack(">f", v)
        wire = _reorder_4bytes(be, byte_order)
        r0, r1 = struct.unpack(">HH", wire)
        return [r0, r1]
    if dt == "HEX":
        cleaned = str(value).replace("0x", "").replace("0X", "").replace(",", " ").split()
        if len(cleaned) == 1 and len(cleaned[0]) > 4:
            hx = cleaned[0]
            if len(hx) % 4 != 0:
                hx = hx.ljust(((len(hx) + 3) // 4) * 4, "0")
            return [int(hx[i:i + 4], 16) for i in range(0, len(hx), 4)]
        return [int(tok, 16) & 0xFFFF for tok in cleaned if tok]
    if dt == "STRING":
        raw = str(value).encode("utf-8")
        target_bytes = max(len(raw), max(1, count) * 2)
        if target_bytes % 2 == 1:
            target_bytes += 1
        raw = raw.ljust(target_bytes, b"\x00")[:target_bytes]
        return [struct.unpack(">H", raw[i:i + 2])[0] for i in range(0, len(raw), 2)]
    raise ValueError(f"不支持的数据类型: {dtype}")


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    s = str(val).strip().lower()
    if s in ("1", "true", "on", "yes", "t", "开"):
        return True
    if s in ("0", "false", "off", "no", "f", "关"):
        return False
    raise ValueError(f"无效布尔值: {val}")


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    chunks: list[bytes] = []
    got = 0
    while got < n:
        part = sock.recv(n - got)
        if not part:
            raise ModbusError("连接已关闭（读取不完整）")
        chunks.append(part)
        got += len(part)
    return b"".join(chunks)


class ModbusTCPClient:
    def __init__(self, host: str, port: int = 502, unit_id: int = 1, timeout: float = 2.5) -> None:
        self.host = host.strip()
        self.port = int(port)
        self.unit_id = max(0, min(255, int(unit_id)))
        self.timeout = max(0.3, float(timeout))
        self._sock: socket.socket | None = None
        self._tx_id = 0

    def connect(self) -> None:
        if self._sock is not None:
            return
        if not self.host:
            raise ModbusError("请先填写目标 IP")
        try:
            self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            self._sock.settimeout(self.timeout)
        except OSError as e:
            raise ModbusError(f"连接 {self.host}:{self.port} 失败: {e}") from e

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def __enter__(self) -> "ModbusTCPClient":
        self.connect()
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _transact(self, pdu: bytes, unit_id: int | None = None) -> bytes:
        self.connect()
        assert self._sock is not None
        uid = self.unit_id if unit_id is None else unit_id
        self._tx_id = (self._tx_id + 1) & 0xFFFF or 1
        mbap = struct.pack(">HHHB", self._tx_id, 0, len(pdu) + 1, uid)
        try:
            self._sock.sendall(mbap + pdu)
            hdr = _recv_exact(self._sock, 7)
            r_tx, r_proto, r_len, _r_uid = struct.unpack(">HHHB", hdr)
            if r_proto != 0 or r_len < 2:
                raise ModbusError("无效的 Modbus MBAP 报文头")
            resp_pdu = _recv_exact(self._sock, r_len - 1)
        except ModbusError:
            self.close()
            raise
        except OSError as e:
            self.close()
            raise ModbusError(f"通讯超时或断开: {e}") from e
        if r_tx != self._tx_id:
            raise ModbusError(f"事务号不匹配 (期望 {self._tx_id}, 收到 {r_tx})")
        req_fc = pdu[0]
        resp_fc = resp_pdu[0]
        if resp_fc == (req_fc | 0x80):
            exc = resp_pdu[1] if len(resp_pdu) > 1 else 0
            raise ModbusError(f"从站异常: {decode_exception(exc)}", code=exc)
        if resp_fc != req_fc:
            raise ModbusError(f"功能码不匹配 (期望 {req_fc}, 收到 {resp_fc})")
        return resp_pdu

    def read_coils(self, address: int, count: int = 1, unit_id: int | None = None) -> list[bool]:
        return self._read_bits(1, address, count, unit_id)

    def read_discrete_inputs(self, address: int, count: int = 1, unit_id: int | None = None) -> list[bool]:
        return self._read_bits(2, address, count, unit_id)

    def _read_bits(self, fc: int, address: int, count: int, unit_id: int | None) -> list[bool]:
        count = max(1, min(2000, int(count)))
        resp = self._transact(struct.pack(">BHH", fc, address & 0xFFFF, count), unit_id)
        if len(resp) < 2:
            raise ModbusError("位读取响应长度不足")
        byte_count = resp[1]
        data = resp[2:2 + byte_count]
        out: list[bool] = []
        for i in range(count):
            byte_i = i // 8
            bit_i = i % 8
            out.append(bool(data[byte_i] & (1 << bit_i)) if byte_i < len(data) else False)
        return out

    def read_holding_registers(self, address: int, count: int = 1, unit_id: int | None = None) -> list[int]:
        return self._read_regs(3, address, count, unit_id)

    def read_input_registers(self, address: int, count: int = 1, unit_id: int | None = None) -> list[int]:
        return self._read_regs(4, address, count, unit_id)

    def _read_regs(self, fc: int, address: int, count: int, unit_id: int | None) -> list[int]:
        count = max(1, min(125, int(count)))
        resp = self._transact(struct.pack(">BHH", fc, address & 0xFFFF, count), unit_id)
        if len(resp) < 2:
            raise ModbusError("寄存器读取响应长度不足")
        byte_count = resp[1]
        data = resp[2:2 + byte_count]
        if len(data) < count * 2:
            raise ModbusError("寄存器响应数据不完整")
        return list(struct.unpack(f">{count}H", data[:count * 2]))

    def write_single_coil(self, address: int, value: bool, unit_id: int | None = None) -> bool:
        raw = 0xFF00 if _parse_bool(value) else 0x0000
        self._transact(struct.pack(">BHH", 5, address & 0xFFFF, raw), unit_id)
        return True

    def write_single_register(self, address: int, value: int, unit_id: int | None = None) -> bool:
        self._transact(struct.pack(">BHH", 6, address & 0xFFFF, int(value) & 0xFFFF), unit_id)
        return True

    def write_multiple_coils(self, address: int, values: list[bool], unit_id: int | None = None) -> bool:
        bools = [_parse_bool(v) for v in values]
        count = len(bools)
        byte_count = (count + 7) // 8
        buf = bytearray(byte_count)
        for i, b in enumerate(bools):
            if b:
                buf[i // 8] |= (1 << (i % 8))
        pdu = struct.pack(">BHHB", 15, address & 0xFFFF, count, byte_count) + bytes(buf)
        self._transact(pdu, unit_id)
        return True

    def write_multiple_registers(self, address: int, values: list[int], unit_id: int | None = None) -> bool:
        regs = [int(v) & 0xFFFF for v in values]
        pdu = struct.pack(">BHHB", 16, address & 0xFFFF, len(regs), len(regs) * 2) + struct.pack(f">{len(regs)}H", *regs)
        self._transact(pdu, unit_id)
        return True


def read_modbus_point(cfg: dict[str, Any], point: dict[str, Any]) -> dict[str, Any]:
    t0 = time.monotonic()
    fc = int(point.get("fc", 3))
    addr_raw = point.get("address", 0)
    parsed_fc, addr = parse_modbus_address(addr_raw, default_fc=fc)
    if str(addr_raw).strip().isdigit() and int(str(addr_raw).strip()) >= 10001:
        fc = parsed_fc
    dtype = str(point.get("dtype", "BOOL" if fc in (1, 2) else "UINT16")).upper()
    byte_order = str(point.get("byte_order") or cfg.get("byte_order") or "ABCD").upper()
    count = int(point.get("count", 1) or 1)
    unit_id = int(point.get("unit_id", cfg.get("unit_id", 1)))
    try:
        with ModbusTCPClient(
            host=str(cfg.get("host", "")),
            port=int(cfg.get("port", 502)),
            unit_id=unit_id,
            timeout=float(cfg.get("timeout", 2.5)),
        ) as cli:
            if fc in (1, 2):
                bits = cli.read_coils(addr, count) if fc == 1 else cli.read_discrete_inputs(addr, count)
                val: Any = bits[0] if count == 1 else bits
                raw_hex = " ".join("1" if b else "0" for b in bits)
            else:
                nregs = registers_needed(dtype, count)
                regs = cli.read_holding_registers(addr, nregs) if fc == 3 else cli.read_input_registers(addr, nregs)
                val = decode_registers(regs, dtype=dtype, byte_order=byte_order)
                raw_hex = " ".join(f"{r:04X}" for r in regs)
        return {
            "ok": True,
            "value": val,
            "display": ("ON" if val else "OFF") if isinstance(val, bool) else str(val),
            "raw": raw_hex,
            "rtt_ms": round((time.monotonic() - t0) * 1000, 1),
            "error": "",
        }
    except Exception as e:
        return {
            "ok": False,
            "value": None,
            "display": "ERR",
            "raw": "",
            "rtt_ms": round((time.monotonic() - t0) * 1000, 1),
            "error": str(e),
        }


def write_modbus_point(cfg: dict[str, Any], point: dict[str, Any], value: Any) -> dict[str, Any]:
    t0 = time.monotonic()
    fc = int(point.get("fc", 3))
    addr_raw = point.get("address", 0)
    parsed_fc, addr = parse_modbus_address(addr_raw, default_fc=fc)
    if str(addr_raw).strip().isdigit() and int(str(addr_raw).strip()) >= 10001:
        fc = parsed_fc
    dtype = str(point.get("dtype", "BOOL" if fc in (1, 5, 15) else "UINT16")).upper()
    byte_order = str(point.get("byte_order") or cfg.get("byte_order") or "ABCD").upper()
    count = int(point.get("count", 1) or 1)
    unit_id = int(point.get("unit_id", cfg.get("unit_id", 1)))
    if fc in (2, 4):
        return {"ok": False, "error": f"FC0{fc} 是只读输入区，不能写入", "rtt_ms": 0.0}
    try:
        with ModbusTCPClient(
            host=str(cfg.get("host", "")),
            port=int(cfg.get("port", 502)),
            unit_id=unit_id,
            timeout=float(cfg.get("timeout", 2.5)),
        ) as cli:
            if fc in (1, 5, 15) or (fc == 1 and dtype == "BOOL"):
                if isinstance(value, str) and "," in value:
                    vals = [_parse_bool(x) for x in value.split(",") if x.strip() != ""]
                    cli.write_multiple_coils(addr, vals)
                elif isinstance(value, list):
                    cli.write_multiple_coils(addr, value)
                else:
                    cli.write_single_coil(addr, _parse_bool(value))
            else:
                regs = encode_registers(value, dtype=dtype, byte_order=byte_order, count=count)
                if len(regs) == 1 and fc != 16:
                    cli.write_single_register(addr, regs[0])
                else:
                    cli.write_multiple_registers(addr, regs)
        return {"ok": True, "error": "", "rtt_ms": round((time.monotonic() - t0) * 1000, 1)}
    except Exception as e:
        return {"ok": False, "error": str(e), "rtt_ms": round((time.monotonic() - t0) * 1000, 1)}


def poll_modbus_points(cfg: dict[str, Any], points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if not points:
        return results
    try:
        with ModbusTCPClient(
            host=str(cfg.get("host", "")),
            port=int(cfg.get("port", 502)),
            unit_id=int(cfg.get("unit_id", 1)),
            timeout=float(cfg.get("timeout", 2.5)),
        ) as cli:
            for pt in points:
                t0 = time.monotonic()
                fc = int(pt.get("fc", 3))
                addr_raw = pt.get("address", 0)
                parsed_fc, addr = parse_modbus_address(addr_raw, default_fc=fc)
                if str(addr_raw).strip().isdigit() and int(str(addr_raw).strip()) >= 10001:
                    fc = parsed_fc
                dtype = str(pt.get("dtype", "BOOL" if fc in (1, 2) else "UINT16")).upper()
                byte_order = str(pt.get("byte_order") or cfg.get("byte_order") or "ABCD").upper()
                count = int(pt.get("count", 1) or 1)
                uid = int(pt.get("unit_id", cfg.get("unit_id", 1)))
                try:
                    if fc in (1, 2):
                        bits = cli.read_coils(addr, count, uid) if fc == 1 else cli.read_discrete_inputs(addr, count, uid)
                        val: Any = bits[0] if count == 1 else bits
                        raw = " ".join("1" if b else "0" for b in bits)
                    else:
                        nregs = registers_needed(dtype, count)
                        regs = cli.read_holding_registers(addr, nregs, uid) if fc == 3 else cli.read_input_registers(addr, nregs, uid)
                        val = decode_registers(regs, dtype=dtype, byte_order=byte_order)
                        raw = " ".join(f"{r:04X}" for r in regs)
                    results.append({
                        "ok": True,
                        "value": val,
                        "display": ("ON" if val else "OFF") if isinstance(val, bool) else str(val),
                        "raw": raw,
                        "rtt_ms": round((time.monotonic() - t0) * 1000, 1),
                        "error": "",
                    })
                except Exception as e:
                    results.append({"ok": False, "value": None, "display": "ERR", "raw": "", "rtt_ms": 0.0, "error": str(e)})
    except Exception as e:
        for _ in points:
            results.append({"ok": False, "value": None, "display": "ERR", "raw": "", "rtt_ms": 0.0, "error": str(e)})
    return results
