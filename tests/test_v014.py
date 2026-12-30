"""Tests for reliable multicast discovery and persistent identification evidence."""

from __future__ import annotations

import json
import socket
import struct
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from netsword import discovery, multicast
from netsword.evidence import evidence_key
from netsword.storage import Store

GATEWAY = "urn:schemas-upnp-org:device:InternetGatewayDevice:1"
PRIVATE = "da:a1:19:11:22:33"
HUAWEI = "00:11:22:33:44:55"


def dns_name(name: str) -> bytes:
    return b"".join(bytes([len(p.encode())]) + p.encode() for p in name.split(".")) + b"\x00"


def record(name: str, rtype: int, data: bytes, ttl: int = 120) -> bytes:
    return dns_name(name) + struct.pack("!HHIH", rtype, 1, ttl, len(data)) + data


def dns_response(*records: bytes) -> bytes:
    return struct.pack("!HHHHHH", 0, 0x8400, 0, len(records), 0, 0) + b"".join(records)


def reverse_response(ip: str, hostname: str) -> bytes:
    return dns_response(record(multicast.reverse_name(ip), 12, dns_name(hostname + ".local")))


def ssdp_response(st: str = GATEWAY) -> bytes:
    return (
        "HTTP/1.1 200 OK\r\n"
        f"ST: {st}\r\n"
        "SERVER: Linux UPnP/1.0 Huawei\r\n"
        "LOCATION: http://192.168.2.12:3729/desc.xml\r\n\r\n"
    ).encode()


class FakeNetwork:
    def __init__(self):
        self.lock = threading.Lock()
        self.sent = []
        self.sockets = []
        self.on_send = None

    def socket(self, *args, **kwargs):
        s = FakeSocket(self)
        with self.lock:
            self.sockets.append(s)
        return s

    def select(self, socks, w, x, timeout):
        deadline = time.monotonic() + timeout
        while True:
            with self.lock:
                ready = [s for s in socks if s.queue]
            if ready:
                return ready, [], []
            if time.monotonic() >= deadline:
                return [], [], []
            time.sleep(0.002)

    def deliver(self, data: bytes, ip: str, kind: str):
        with self.lock:
            for s in self.sockets:
                if s.kind == kind and not s.closed:
                    s.queue.append((data, (ip, 5353 if kind == "mdns" else 1900)))
                    return
    # A socket is identified when it first sends.


class FakeSocket:
    def __init__(self, env):
        self.env = env
        self.queue = []
        self.kind = ""
        self.closed = False

    def setsockopt(self, *args): pass
    def bind(self, *args): pass
    def setblocking(self, *args): pass

    def close(self):
        self.closed = True

    def sendto(self, data, dest):
        self.kind = "mdns" if dest[1] == 5353 else "ssdp"
        with self.env.lock:
            self.env.sent.append((time.monotonic(), data, dest))
        if self.env.on_send:
            self.env.on_send(data, dest)

    def recvfrom(self, size):
        with self.env.lock:
            if self.queue:
                return self.queue.pop(0)
        raise BlockingIOError()


def fake_env(env):
    stack = ExitStack()
    attrs = {k: getattr(socket, k) for k in dir(socket) if not k.startswith("__")}
    attrs["socket"] = env.socket
    stack.enter_context(mock.patch.object(multicast, "socket", SimpleNamespace(**attrs)))
    stack.enter_context(mock.patch.object(multicast, "select", SimpleNamespace(select=env.select)))
    return stack


class TestMulticast(unittest.TestCase):
    def test_repeated_queries_enumeration_and_reverse_lookup(self):
        env = FakeNetwork()
        c = multicast.DiscoveryCollector(passive=False)
        answered = set()

        def on_send(data, dest):
            if dest[1] == 5353 and dns_name(multicast.ENUMERATION) in data and "enum" not in answered:
                answered.add("enum")
                env.deliver(b"bad", "192.168.2.20", "mdns")
                env.deliver(dns_response(record(multicast.ENUMERATION, 12, dns_name("_custom._tcp.local"))), "192.168.2.20", "mdns")
            elif dest[1] == 5353 and dns_name("_custom._tcp.local") in data:
                env.deliver(dns_response(record("_custom._tcp.local", 12, dns_name("Device._custom._tcp.local"))), "192.168.2.20", "mdns")
            elif dest[1] == 5353 and dns_name(multicast.reverse_name("192.168.2.169")) in data:
                env.deliver(reverse_response("192.168.2.169", "ZxMacBookAir"), "192.168.2.169", "mdns")
            elif dest[1] == 1900:
                env.deliver(ssdp_response(), "192.168.2.12", "ssdp")

        env.on_send = on_send
        c.request_reverse("192.168.2.169")
        with fake_env(env), mock.patch.object(multicast, "SEND_OFFSETS", (0.0, 0.04, 0.08)):
            threads = [
                threading.Thread(target=c.run, args=(kind, time.monotonic() + 2))
                for kind in ("mdns", "ssdp")
            ]
            for t in threads: t.start()
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                md, sd = c.snapshot()
                with env.lock:
                    counts = (
                        sum(d == multicast.MDNS_GROUP and dns_name(multicast.ENUMERATION) in p for _, p, d in env.sent),
                        sum(d == multicast.SSDP_GROUP and b"ST: ssdp:all" in p for _, p, d in env.sent),
                    )
                if counts == (3, 3) and "192.168.2.169" in md and "Device._custom._tcp.local" in md.get("192.168.2.20", {}).get("services", []):
                    break
                time.sleep(0.01)
            c.stop_event.set()
            for t in threads: t.join(1)
        self.assertEqual(counts, (3, 3))
        md, sd = c.snapshot()
        self.assertEqual(md["192.168.2.169"]["hostname"], "ZxMacBookAir")
        self.assertNotIn("ZxMacBookAir.local", md["192.168.2.169"]["services"])
        self.assertIn("Device._custom._tcp.local", md["192.168.2.20"]["services"])
        self.assertIn(GATEWAY, sd["192.168.2.12"]["services"])
        self.assertTrue(all(s.closed for s in env.sockets))

    def test_queries_and_goodbye_records_are_ignored(self):
        found = {}
        multicast.parse_mdns_packet(multicast._build_mdns_query(multicast.ENUMERATION), "192.168.2.2", found)
        multicast.parse_mdns_packet(
            dns_response(record("Old.local", 1, socket.inet_aton("192.168.2.2"), ttl=0)),
            "192.168.2.2", found,
        )
        self.assertEqual(found, {})
        multicast.parse_mdns_packet(
            dns_response(
                record("Other.local", 1, socket.inet_aton("192.168.2.99")),
                record("Correct.local", 1, socket.inet_aton("192.168.2.2")),
            ),
            "192.168.2.2", found,
        )
        self.assertEqual(found["192.168.2.2"]["hostname"], "Correct")


class ScanHarness:
    def __init__(self, test, store=None):
        self.test = test
        self.store = store
        self.initial = True
        self.collectors = []
        self.ports_seen_listening = []
        self.cancel = None
        self.iface = {
            "iface": "wlan0",
            "ip": "192.168.2.172",
            "subnet": "192.168.2.0/24",
            "gateway": "192.168.2.1",
            "mac": "3c:22:fb:08:4d:e2",
        }

    def run(self):
        initial = self.initial

        def listener(kind):
            def run(timeout_s=1.0, collector=None):
                if collector not in self.collectors:
                    self.collectors.append(collector)
                collector.stop_event.wait(timeout_s)
                return {}
            return run

        def ports(ip):
            c = self.collectors[-1]
            self.ports_seen_listening.append(not c.stop_event.is_set())
            if initial:
                # Simulate replies arriving only during the final enrichment phase.
                with c.lock:
                    multicast.parse_mdns_packet(reverse_response("192.168.2.169", "ZxMacBookAir"), "192.168.2.169", c.mdns)
                    multicast.parse_ssdp_packet(ssdp_response(), "192.168.2.12", c.ssdp)
            if self.cancel is not None:
                self.cancel.set()
            return [80] if ip == "192.168.2.12" else []

        neigh = {"192.168.2.169": PRIVATE, "192.168.2.12": HUAWEI}
        original_vendor = discovery.lookup_vendor

        def vendor(mac):
            return "Huawei" if mac == HUAWEI else original_vendor(mac)

        with mock.patch.multiple(
            discovery,
            probe_mdns=listener("mdns"),
            probe_ssdp=listener("ssdp"),
            _ping_one=lambda ip: None,
            read_neighbor_table=lambda iface=None: dict(neigh),
            probe_netbios_name=lambda ip: "",
            probe_key_ports=ports,
            lookup_vendor=vendor,
            MIN_DISCOVERY_S=0,
        ), mock.patch.object(discovery.socket, "gethostbyaddr", side_effect=OSError), \
             mock.patch.object(discovery.socket, "gethostname", return_value="zx-zero"):
            result = discovery.scan_lan(self.iface, cancel_event=self.cancel, store=self.store)
        if self.store is not None and not (self.cancel and self.cancel.is_set()):
            self.store.record_scan("wlan0", "192.168.2.0/24", result)
        return {d["ip"]: d for d in result}


class TestScanEvidence(unittest.TestCase):
    def test_late_replies_and_persistent_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            store = Store(Path(td))
            h = ScanHarness(self, store)
            began = time.monotonic()
            first = h.run()
            self.assertLess(time.monotonic() - began, 3)
            self.assertTrue(all(h.ports_seen_listening))
            self.assertTrue(h.collectors[0].stop_event.is_set())
            self.assertEqual(first["192.168.2.169"]["category"], "电脑")
            self.assertEqual(first["192.168.2.12"]["category"], "路由器/网关")
            self.assertNotIn("历史记录", first["192.168.2.12"]["reason"])

            h2 = ScanHarness(self, Store(Path(td)))
            h2.initial = False
            second = h2.run()
            mac = second["192.168.2.169"]
            router = second["192.168.2.12"]
            self.assertEqual((mac["hostname"], mac["hostname_source"], mac["category"]), ("ZxMacBookAir", "mdns", "电脑"))
            self.assertEqual(router["category"], "路由器/网关")
            self.assertIn(GATEWAY, router["services"])
            self.assertEqual(router["ssdp_server"], "Linux UPnP/1.0 Huawei")
            self.assertIn("历史记录", mac["reason"])
            self.assertIn("历史记录", router["reason"])
            self.assertEqual(second["192.168.2.172"]["category"], "本机")

            h3 = ScanHarness(self, Store(Path(td)))
            third = h3.run()
            self.assertNotIn("历史记录", third["192.168.2.169"]["reason"])
            self.assertNotIn("历史记录", third["192.168.2.12"]["reason"])

    def test_cancelled_scan_stops_listeners(self):
        with tempfile.TemporaryDirectory() as td:
            store = Store(Path(td))
            h = ScanHarness(self, store)
            h.cancel = threading.Event()
            self.assertEqual(h.run(), {})
            self.assertTrue(h.collectors[0].stop_event.is_set())
            self.assertNotIn("device_evidence", store.state)

    def test_fresh_values_override_and_key_policy(self):
        from netsword.evidence import merge_evidence

        now = time.mktime((2026, 12, 30, 12, 0, 0, 0, 0, -1))
        cache = {}
        old = {"hostname": "OldMacBook", "hostname_source": "mdns", "ssdp_server": "old server"}
        merge_evidence(cache, "192.168.2.20", HUAWEI, old, now)
        new = merge_evidence(cache, "192.168.2.30", HUAWEI, {"hostname": "New-PC", "hostname_source": "netbios", "ssdp_server": "new server"}, now + 10)
        self.assertEqual((new["hostname"], new["hostname_source"], new["ssdp_server"]), ("New-PC", "netbios", "new server"))
        self.assertEqual(new["historical"], [])

        merge_evidence(cache, "192.168.2.169", PRIVATE, {"hostname": "ZxMacBookAir", "hostname_source": "mdns"}, now)
        same = merge_evidence(cache, "192.168.2.169", "02:00:00:00:00:01", {}, now + 60)
        self.assertEqual(same["hostname"], "ZxMacBookAir")
        other = merge_evidence(cache, "192.168.2.170", PRIVATE, {}, now + 60)
        self.assertEqual(other["hostname"], "")
        tomorrow = merge_evidence(cache, "192.168.2.169", PRIVATE, {}, now + 86400)
        self.assertEqual(tomorrow["hostname"], "")
        self.assertNotEqual(evidence_key("192.168.2.169", PRIVATE, now), evidence_key("192.168.2.169", PRIVATE, now + 86400))

        # Reusing historical evidence must not indefinitely extend its lifetime.
        later = merge_evidence(cache, "192.168.2.30", HUAWEI, {}, now + 31 * 86400)
        self.assertEqual(later["hostname"], "")

    def test_upgrade_seeds_memory_from_existing_scans(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            ts = time.strftime("%Y-%m-%d %H:%M:%S")
            scans = [
                {"timestamp": ts, "identification_version": 3, "devices": [
                    {"ip": "192.168.2.169", "mac": PRIVATE, "hostname": "ZxMacBookAir", "hostname_source": "", "services": [], "reason": ""},
                    {"ip": "192.168.2.12", "mac": HUAWEI, "hostname": "", "services": [GATEWAY], "ssdp_server": "Huawei", "reason": ""},
                ]},
                {"timestamp": ts, "identification_version": 3, "devices": [
                    {"ip": "192.168.2.169", "mac": PRIVATE, "hostname": "", "services": [], "reason": ""},
                    {"ip": "192.168.2.12", "mac": HUAWEI, "hostname": "", "services": [], "reason": ""},
                ]},
            ]
            (d / "scans.json").write_text(json.dumps(scans))
            h = ScanHarness(self, Store(d))
            h.initial = False
            result = h.run()
            self.assertEqual(result["192.168.2.169"]["category"], "电脑")
            self.assertEqual(result["192.168.2.12"]["category"], "路由器/网关")


if __name__ == "__main__":
    unittest.main()
