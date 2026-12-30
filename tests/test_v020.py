"""Comprehensive tests for Z0_NSword v0.2.0: Modbus TCP, Siemens S7, Serial PTY, Esc & UI nav."""

from __future__ import annotations

import json
import os
import pty
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from netsword.input import EscHoldTracker
from netsword.modbus import (
    BYTE_ORDERS,
    ModbusError,
    ModbusTCPClient,
    decode_registers,
    encode_registers,
    parse_modbus_address,
    poll_modbus_points,
    read_modbus_point,
    write_modbus_point,
)
from netsword.s7 import (
    S7Client,
    S7Error,
    parse_s7_address,
    poll_s7_points,
    read_s7_point,
    write_s7_point,
)
from netsword.serial_tool import SerialManager, configure_fd
from netsword.storage import Store
from netsword.tools import TcpUdpManager
from netsword.ui import NetSwordUI
from netsword.web import EphemeralWebServer


# ----------------------------------------------------------------------
# Localhost Mock Modbus TCP Server
# ----------------------------------------------------------------------
class MockModbusServer:
    def __init__(self) -> None:
        self.coils = [False] * 64
        self.discrete = [i % 2 == 0 for i in range(64)]
        self.holding = [0] * 64
        self.input_regs = [100 + i for i in range(64)]
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(5)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _recv_exact(self, conn: socket.socket, n: int) -> bytes | None:
        buf = b""
        while len(buf) < n:
            part = conn.recv(n - len(buf))
            if not part:
                return None
            buf += part
        return buf

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(1.0)
            while not self._stop.is_set():
                try:
                    hdr = self._recv_exact(conn, 7)
                    if not hdr:
                        return
                    tx, _proto, length, uid = struct.unpack(">HHHB", hdr)
                    pdu = self._recv_exact(conn, length - 1)
                    if not pdu:
                        return
                    resp_pdu = self._process(pdu)
                    out = struct.pack(">HHHB", tx, 0, len(resp_pdu) + 1, uid) + resp_pdu
                    conn.sendall(out)
                except OSError:
                    return

    def _process(self, pdu: bytes) -> bytes:
        fc = pdu[0]
        if fc in (1, 2):
            addr, cnt = struct.unpack(">HH", pdu[1:5])
            src = self.coils if fc == 1 else self.discrete
            if addr + cnt > len(src):
                return bytes([fc | 0x80, 0x02])
            bc = (cnt + 7) // 8
            buf = bytearray(bc)
            for i in range(cnt):
                if src[addr + i]:
                    buf[i // 8] |= (1 << (i % 8))
            return bytes([fc, bc]) + bytes(buf)
        if fc in (3, 4):
            addr, cnt = struct.unpack(">HH", pdu[1:5])
            src = self.holding if fc == 3 else self.input_regs
            if addr + cnt > len(src):
                return bytes([fc | 0x80, 0x02])
            return bytes([fc, cnt * 2]) + struct.pack(f">{cnt}H", *src[addr:addr + cnt])
        if fc == 5:
            addr, val = struct.unpack(">HH", pdu[1:5])
            if addr >= len(self.coils):
                return bytes([fc | 0x80, 0x02])
            self.coils[addr] = (val == 0xFF00)
            return pdu[:5]
        if fc == 6:
            addr, val = struct.unpack(">HH", pdu[1:5])
            if addr >= len(self.holding):
                return bytes([fc | 0x80, 0x02])
            self.holding[addr] = val
            return pdu[:5]
        if fc == 15:
            addr, cnt, _bc = struct.unpack(">HHB", pdu[1:6])
            if addr + cnt > len(self.coils):
                return bytes([fc | 0x80, 0x02])
            data = pdu[6:]
            for i in range(cnt):
                self.coils[addr + i] = bool(data[i // 8] & (1 << (i % 8)))
            return struct.pack(">BHH", 15, addr, cnt)
        if fc == 16:
            addr, cnt, _bc = struct.unpack(">HHB", pdu[1:6])
            if addr + cnt > len(self.holding):
                return bytes([fc | 0x80, 0x02])
            vals = struct.unpack(f">{cnt}H", pdu[6:6 + cnt * 2])
            for i, v in enumerate(vals):
                self.holding[addr + i] = v
            return struct.pack(">BHH", 16, addr, cnt)
        return bytes([fc | 0x80, 0x01])

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass


# ----------------------------------------------------------------------
# Localhost Mock Siemens S7 ISO-on-TCP Server
# ----------------------------------------------------------------------
class MockS7Server:
    def __init__(self) -> None:
        self.areas: dict[tuple[int, int], bytearray] = {
            (0x84, 1): bytearray(128),  # DB1
            (0x83, 0): bytearray(64),   # M
            (0x81, 0): bytearray(32),   # I
            (0x82, 0): bytearray(32),   # Q
        }
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(5)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _recv_exact(self, conn: socket.socket, n: int) -> bytes | None:
        buf = b""
        while len(buf) < n:
            part = conn.recv(n - len(buf))
            if not part:
                return None
            buf += part
        return buf

    def _send_tpkt(self, conn: socket.socket, payload: bytes) -> None:
        conn.sendall(struct.pack(">BBH", 3, 0, 4 + len(payload)) + payload)

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(1.0)
            while not self._stop.is_set():
                try:
                    hdr = self._recv_exact(conn, 4)
                    if not hdr:
                        return
                    _v, _r, total = struct.unpack(">BBH", hdr)
                    payload = self._recv_exact(conn, total - 4)
                    if not payload:
                        return
                    # COTP CR -> CC
                    if len(payload) >= 2 and payload[1] == 0xE0:
                        cc = bytes([0x06, 0xD0, 0x00, 0x01, 0x00, 0x01, 0x00])
                        self._send_tpkt(conn, cc)
                        continue
                    # COTP DT + S7 Job
                    if len(payload) >= 15 and payload[1] == 0xF0 and payload[3] == 0x32:
                        s7 = payload[3:]
                        pdu_ref, p_len, d_len = struct.unpack(">HHH", s7[4:10])
                        param = s7[10:10 + p_len]
                        data = s7[10 + p_len:10 + p_len + d_len]
                        func = param[0]
                        if func == 0xF0:  # Setup Comm
                            resp_p = struct.pack(">BBHHH", 0xF0, 0x00, 1, 1, 480)
                            resp_h = struct.pack(">BBHHHHBB", 0x32, 0x03, 0, pdu_ref, len(resp_p), 0, 0, 0)
                            self._send_tpkt(conn, bytes([0x02, 0xF0, 0x80]) + resp_h + resp_p)
                        elif func == 0x04:  # Read Var
                            item = param[2:14]
                            tsize = item[3]
                            length = struct.unpack(">H", item[4:6])[0]
                            db_num = struct.unpack(">H", item[6:8])[0]
                            area = item[8]
                            bit_addr = (item[9] << 16) | (item[10] << 8) | item[11]
                            byte_off, bit_off = bit_addr >> 3, bit_addr & 7
                            mem = self.areas.get((area, db_num if area == 0x84 else 0))
                            if mem is None:
                                resp_d = bytes([0x0A, 0x00, 0x00, 0x00])
                            elif byte_off + length > len(mem):
                                resp_d = bytes([0x05, 0x00, 0x00, 0x00])
                            elif tsize == 0x01:
                                bval = 1 if (mem[byte_off] & (1 << bit_off)) else 0
                                resp_d = struct.pack(">BBH", 0xFF, 0x03, 1) + bytes([bval])
                            else:
                                raw = bytes(mem[byte_off:byte_off + length])
                                resp_d = struct.pack(">BBH", 0xFF, 0x04, len(raw) * 8) + raw
                            resp_p = bytes([0x04, 0x01])
                            resp_h = struct.pack(">BBHHHHBB", 0x32, 0x03, 0, pdu_ref, len(resp_p), len(resp_d), 0, 0)
                            self._send_tpkt(conn, bytes([0x02, 0xF0, 0x80]) + resp_h + resp_p + resp_d)
                        elif func == 0x05:  # Write Var
                            item = param[2:14]
                            tsize = item[3]
                            length = struct.unpack(">H", item[4:6])[0]
                            db_num = struct.unpack(">H", item[6:8])[0]
                            area = item[8]
                            bit_addr = (item[9] << 16) | (item[10] << 8) | item[11]
                            byte_off, bit_off = bit_addr >> 3, bit_addr & 7
                            mem = self.areas.get((area, db_num if area == 0x84 else 0))
                            raw = data[4:]
                            if mem is None:
                                rc = 0x0A
                            elif byte_off + length > len(mem):
                                rc = 0x05
                            elif tsize == 0x01:
                                if raw and raw[0]:
                                    mem[byte_off] |= (1 << bit_off)
                                else:
                                    mem[byte_off] &= ~(1 << bit_off)
                                rc = 0xFF
                            else:
                                mem[byte_off:byte_off + length] = raw[:length]
                                rc = 0xFF
                            resp_p = bytes([0x05, 0x01])
                            resp_d = bytes([rc])
                            resp_h = struct.pack(">BBHHHHBB", 0x32, 0x03, 0, pdu_ref, len(resp_p), len(resp_d), 0, 0)
                            self._send_tpkt(conn, bytes([0x02, 0xF0, 0x80]) + resp_h + resp_p + resp_d)
                except OSError:
                    return

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass


class TestV020(unittest.TestCase):
    def test_modbus_mock_all_fcs_types_and_orders(self) -> None:
        srv = MockModbusServer()
        try:
            cfg = {"host": "127.0.0.1", "port": srv.port, "unit_id": 1, "byte_order": "ABCD"}
            # FC05 & FC01
            with ModbusTCPClient("127.0.0.1", srv.port, 1) as cli:
                cli.write_single_coil(3, True)
                self.assertEqual(cli.read_coils(0, 5), [False, False, False, True, False])
                # FC15 multiple coils
                cli.write_multiple_coils(10, [True, False, True, True])
                self.assertEqual(cli.read_coils(10, 4), [True, False, True, True])
                # FC02 discrete inputs
                self.assertEqual(cli.read_discrete_inputs(0, 4), [True, False, True, False])
                # FC06 & FC03
                cli.write_single_register(0, 12345)
                self.assertEqual(cli.read_holding_registers(0, 1), [12345])
                # FC04 input registers
                self.assertEqual(cli.read_input_registers(0, 3), [100, 101, 102])
                # Exception 02 (illegal data address)
                with self.assertRaises(ModbusError) as ctx:
                    cli.read_holding_registers(200, 1)
                self.assertEqual(ctx.exception.code, 0x02)
                self.assertIn("非法数据地址", str(ctx.exception))

            # All 4 byte orders for FLOAT32 / INT32 / UINT32
            for order in BYTE_ORDERS:
                regs = encode_registers(-12.75, "FLOAT32", order)
                val = decode_registers(regs, "FLOAT32", order)
                self.assertAlmostEqual(val, -12.75, places=4)
                regs_i = encode_registers(-987654, "INT32", order)
                self.assertEqual(decode_registers(regs_i, "INT32", order), -987654)
                regs_u = encode_registers(3000000000, "UINT32", order)
                self.assertEqual(decode_registers(regs_u, "UINT32", order), 3000000000)

            # High-level point read/write + Modicon 40001 + STRING + poll
            self.assertEqual(parse_modbus_address("40001"), (3, 0))
            self.assertEqual(parse_modbus_address("30005"), (4, 4))
            pt_f = {"fc": 3, "address": 10, "dtype": "FLOAT32", "byte_order": "CDAB"}
            self.assertTrue(write_modbus_point(cfg, pt_f, "42.5")["ok"])
            r_f = read_modbus_point(cfg, pt_f)
            self.assertTrue(r_f["ok"])
            self.assertAlmostEqual(r_f["value"], 42.5, places=3)

            pt_s = {"fc": 3, "address": 20, "dtype": "STRING", "count": 4}
            self.assertTrue(write_modbus_point(cfg, pt_s, "PLC-OK")["ok"])
            self.assertEqual(read_modbus_point(cfg, pt_s)["value"], "PLC-OK")

            # Read-only FC04 write rejected
            self.assertFalse(write_modbus_point(cfg, {"fc": 4, "address": 0, "dtype": "UINT16"}, "1")["ok"])

            # Batch poll
            polled = poll_modbus_points(cfg, [pt_f, pt_s])
            self.assertEqual(len(polled), 2)
            self.assertTrue(all(x["ok"] for x in polled))
        finally:
            srv.close()

    def test_s7_mock_parse_read_write_and_errors(self) -> None:
        # Address parser coverage
        s1 = parse_s7_address("DB1.DBX0.3")
        self.assertEqual((s1.area, s1.db_number, s1.byte_offset, s1.bit_offset, s1.dtype), ("DB", 1, 0, 3, "BOOL"))
        s2 = parse_s7_address("DB1.DBW2")
        self.assertEqual((s2.area, s2.db_number, s2.byte_offset, s2.dtype), ("DB", 1, 2, "INT"))
        s3 = parse_s7_address("DB1.DBD4", dtype_override="REAL")
        self.assertEqual((s3.area, s3.byte_offset, s3.dtype), ("DB", 4, "REAL"))
        s4 = parse_s7_address("MW10")
        self.assertEqual((s4.area, s4.byte_offset, s4.dtype), ("M", 10, "INT"))
        s5 = parse_s7_address("I0.1")
        self.assertEqual((s5.area, s5.byte_offset, s5.bit_offset, s5.dtype), ("I", 0, 1, "BOOL"))
        s6 = parse_s7_address("Q0.2")
        self.assertEqual((s6.area, s6.byte_offset, s6.bit_offset, s6.dtype), ("Q", 0, 2, "BOOL"))

        srv = MockS7Server()
        try:
            cfg = {"host": "127.0.0.1", "port": srv.port, "model": "S7-1200/1500", "rack": 0, "slot": 1}
            # Round-trip BOOL, INT, REAL, STRING, M/Q
            self.assertTrue(write_s7_point(cfg, {"address": "DB1.DBX0.3", "dtype": "BOOL"}, "true")["ok"])
            self.assertTrue(read_s7_point(cfg, {"address": "DB1.DBX0.3", "dtype": "BOOL"})["value"])

            self.assertTrue(write_s7_point(cfg, {"address": "DB1.DBW2", "dtype": "INT"}, "-321")["ok"])
            self.assertEqual(read_s7_point(cfg, {"address": "DB1.DBW2", "dtype": "INT"})["value"], -321)

            self.assertTrue(write_s7_point(cfg, {"address": "DB1.DBD4", "dtype": "REAL"}, "36.75")["ok"])
            self.assertAlmostEqual(read_s7_point(cfg, {"address": "DB1.DBD4", "dtype": "REAL"})["value"], 36.75, places=3)

            self.assertTrue(write_s7_point(cfg, {"address": "DB1.STR16.12", "dtype": "STRING", "length": 12}, "SIEMENS")["ok"])
            self.assertEqual(read_s7_point(cfg, {"address": "DB1.STR16.12", "dtype": "STRING", "length": 12})["value"], "SIEMENS")

            self.assertTrue(write_s7_point(cfg, {"address": "MW10", "dtype": "WORD"}, "512")["ok"])
            self.assertEqual(read_s7_point(cfg, {"address": "MW10", "dtype": "WORD"})["value"], 512)

            self.assertTrue(write_s7_point(cfg, {"address": "Q0.2", "dtype": "BOOL"}, "1")["ok"])
            self.assertTrue(read_s7_point(cfg, {"address": "Q0.2", "dtype": "BOOL"})["value"])

            # Error: DB99 does not exist (0x0A) & out-of-range (0x05)
            r_no_db = read_s7_point(cfg, {"address": "DB99.DBW0", "dtype": "INT"})
            self.assertFalse(r_no_db["ok"])
            self.assertIn("0x0A", r_no_db["error"])

            r_oob = read_s7_point(cfg, {"address": "DB1.DBW500", "dtype": "INT"})
            self.assertFalse(r_oob["ok"])
            self.assertIn("0x05", r_oob["error"])

            # Batch poll
            polled = poll_s7_points(cfg, [
                {"address": "DB1.DBX0.3", "dtype": "BOOL"},
                {"address": "DB1.DBD4", "dtype": "REAL"},
            ])
            self.assertEqual(len(polled), 2)
            self.assertTrue(all(x["ok"] for x in polled))
        finally:
            srv.close()

    def test_serial_pty_roundtrip(self) -> None:
        master_fd, slave_fd = pty.openpty()
        slave_name = os.ttyname(slave_fd)
        mgr = SerialManager()
        try:
            configure_fd(slave_fd, baudrate=115200, databits=8, parity="N", stopbits=1)
            ok, msg = mgr.open(slave_name, baudrate=115200, databits=8, parity="N", stopbits=1)
            self.assertTrue(ok, msg)

            # Send ASCII with CRLF -> read from master_fd
            ok_tx, _ = mgr.send("AT", is_hex=False, line_ending="crlf")
            self.assertTrue(ok_tx)
            got = os.read(master_fd, 64)
            self.assertEqual(got, b"AT\r\n")

            # Write from master_fd -> SerialManager reader logs RX
            os.write(master_fd, b"OK\r\n")
            time.sleep(0.15)
            st = mgr.status()
            self.assertGreaterEqual(st["rx_bytes"], 4)
            self.assertTrue(any(l["dir"] == "RX" and "OK" in l["ascii"] for l in st["logs"]))

            # Send HEX -> read exact bytes from master_fd
            ok_hx, _ = mgr.send("01 03 00 00", is_hex=True, line_ending="none")
            self.assertTrue(ok_hx)
            self.assertEqual(os.read(master_fd, 64), b"\x01\x03\x00\x00")
        finally:
            mgr.close()
            os.close(slave_fd)
            os.close(master_fd)

    def test_esc_short_vs_long_and_nav_stack(self) -> None:
        # 1. EscHoldTracker deterministic timing
        now = [10.0]
        tr = EscHoldTracker(long_press_s=0.75, now_fn=lambda: now[0])
        self.assertIsNone(tr.on_key(1))
        now[0] = 10.30
        self.assertAlmostEqual(tr.progress(), 0.4, places=2)
        self.assertEqual(tr.on_key(0), "ESC_SHORT")
        self.assertEqual(tr.progress(), 0.0)

        # Long press fires during hold before release, and release does NOT re-fire
        now[0] = 20.0
        self.assertIsNone(tr.on_key(1))
        now[0] = 20.80
        self.assertEqual(tr.tick(), "ESC_LONG")
        self.assertIsNone(tr.on_key(0))

        # 2. UI navigation stack & Esc rules
        ui = NetSwordUI(preview=True)
        ui.load_sample_data()
        self.assertEqual(ui.current_screen(), "menu")

        # Short-press Esc on Main Menu does NOT exit, shows toast
        self.assertTrue(ui.handle_key("ESC_SHORT"))
        self.assertEqual(ui.current_screen(), "menu")
        self.assertIn("长按", ui.toast_msg)

        # Enter LAN -> Devices -> Detail -> Modbus -> Esc pops cleanly step-by-step
        ui.handle_key("RIGHT")  # card #1 is the logo; LAN is card #2
        self.assertTrue(ui.handle_key("ENTER"))
        self.assertEqual(ui.current_screen(), "lan")
        ui.lan_view = 1
        self.assertTrue(ui.handle_key("ENTER"))
        self.assertEqual(ui.current_screen(), "lan_detail")
        self.assertTrue(ui.handle_key("M"))
        self.assertEqual(ui.current_screen(), "modbus")

        # Read-only lock blocks write until unlocked, then triggers confirm modal
        ui.mb_readonly = True
        self.assertTrue(ui.handle_key("W"))
        self.assertFalse(ui.confirm_active)
        ui.mb_readonly = False
        ui._mb_write_with_confirm(ui.mb_points[0], "1")
        self.assertTrue(ui.confirm_active)
        # Short Esc cancels confirm modal
        self.assertTrue(ui.handle_key("ESC_SHORT"))
        self.assertFalse(ui.confirm_active)
        self.assertEqual(ui.current_screen(), "modbus")

        # Short Esc pops: modbus -> lan_detail -> lan -> menu
        self.assertTrue(ui.handle_key("ESC_SHORT"))
        self.assertEqual(ui.current_screen(), "lan_detail")
        self.assertTrue(ui.handle_key("ESC_SHORT"))
        self.assertEqual(ui.current_screen(), "lan")
        self.assertTrue(ui.handle_key("ESC_SHORT"))
        self.assertEqual(ui.current_screen(), "menu")

        # Long-press Esc exits immediately from ANY screen
        ui.push_screen("s7")
        self.assertFalse(ui.handle_key("ESC_LONG"))

    def test_web_plc_and_serial_apis(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Store(Path(td))
            tcp_mgr = TcpUdpManager()
            serial_mgr = SerialManager()
            srv = EphemeralWebServer(lambda: {}, lambda _i="": None, store, tcp_mgr, port=0)
            srv.serial_mgr = serial_mgr
            # Pick a free port
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            srv.port = s.getsockname()[1]
            s.close()
            self.assertTrue(srv.start())
            try:
                base = f"http://127.0.0.1:{srv.port}"
                with urlopen(f"{base}/api/modbus/config") as r:
                    mb = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(mb["readonly_lock"])
                # Write while locked must fail
                req = Request(
                    f"{base}/api/modbus/write",
                    data=json.dumps({"fc": 3, "address": 0, "value": 1, "confirm": True}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(req) as r:
                    res = json.loads(r.read().decode("utf-8"))
                    self.assertFalse(res["ok"])
                    self.assertIn("只读锁", res["error"])
                with urlopen(f"{base}/api/serial/status") as r:
                    sr = json.loads(r.read().decode("utf-8"))
                    self.assertIn("ports", sr)
                    self.assertIn("status", sr)
            finally:
                srv.stop()
                serial_mgr.close()
                tcp_mgr.close_all()


if __name__ == "__main__":
    unittest.main()
