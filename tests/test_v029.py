"""TCP server replies and UDP replies using real sockets."""

import json
import os
import socket
import tempfile
import time
import unittest
import urllib.request
from unittest.mock import patch

from PIL import ImageDraw

from netsword import i18n
from netsword.tools import TcpUdpManager
from netsword.ui import NetSwordUI


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ReplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="netsword-v029-")
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": self.tmp.name})
        self.env.start()
        self.ui = NetSwordUI(preview=True)
        self.ui.set_language("zh", persist=False)
        self.ui.nav_stack = ["menu", "tcp"]
        self.mgr = self.ui.tcp_mgr
        self.ui.tcp_crlf = False
        self.clients = []
        self.port = free_port()

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.mgr.close_all()
        self.ui.web_srv.stop()
        i18n.set_lang("zh")
        self.env.stop()
        self.tmp.cleanup()

    def wait(self, predicate):
        end = time.monotonic() + 3
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(.01)
        self.fail("Timed out waiting for network event")

    def connect(self):
        c = socket.create_connection(("127.0.0.1", self.port), timeout=2)
        c.settimeout(2)
        self.clients.append(c)
        peer = f"{c.getsockname()[0]}:{c.getsockname()[1]}"
        self.wait(lambda: peer in self.mgr.status()["tcp_server_peers"])
        return c, peer

    def no_data(self, c):
        c.settimeout(.12)
        with self.assertRaises(socket.timeout):
            c.recv(1024)
        c.settimeout(2)

    def drawn(self):
        out = []
        original = ImageDraw.ImageDraw.text

        def capture(d, xy, text, *a, **kw):
            out.append(str(text))
            return original(d, xy, text, *a, **kw)

        with patch.object(ImageDraw.ImageDraw, "text", capture):
            self.ui.render()
        return "\n".join(out)

    def start_tcp(self):
        self.ui.tcp_submode = 1
        self.ui.tcp_port = self.port
        self.ui.handle_key("ENTER")
        self.assertTrue(self.mgr.status()["server_listening"])

    def send(self, text):
        self.ui.tcp_payload = text
        self.ui.handle_key("S")
        return self.ui.toast_msg

    def test_server_replies_to_all_and_selected_client(self):
        self.start_tcp()
        self.assertEqual(self.send("none"), "暂无客户端连接")
        self.assertIn("暂无客户端连接", self.drawn())
        a, ap = self.connect()
        b, bp = self.connect()
        a.sendall(b"hello from a")
        b.sendall(b"hello from b")
        self.wait(lambda: sum(x["dir"] == "RX" for x in self.mgr.status()["logs"]) == 2)

        self.assertEqual(self.send("all"), "已回复 2 个客户端")
        self.assertEqual(a.recv(1024), b"all")
        self.assertEqual(b.recv(1024), b"all")

        self.ui.handle_key("N")
        self.assertEqual(self.mgr.status()["tcp_server_target"], ap)
        self.send("only a")
        self.assertEqual(a.recv(1024), b"only a")
        self.no_data(b)

        self.ui.handle_key("N")
        self.assertEqual(self.mgr.status()["tcp_server_target"], bp)
        self.ui.tcp_hex = True
        self.send("41 42")
        self.assertEqual(b.recv(1024), b"AB")
        self.no_data(a)
        self.ui.tcp_hex = False

        for lang in ("zh", "en"):
            self.ui.set_language(lang, persist=False)
            text = self.drawn()
            self.assertIn(bp, text)
            self.assertIn("客户端数 2" if lang == "zh" else "Clients 2", text)
        self.ui.set_language("zh", persist=False)

        b.close()
        self.wait(lambda: bp not in self.mgr.status()["tcp_server_peers"])
        self.assertEqual(self.mgr.status()["tcp_server_target"], "*")
        self.ui.handle_key("N")
        self.ui.handle_key("N")
        self.assertEqual(self.mgr.status()["tcp_server_target"], "*")
        a.close()
        self.wait(lambda: not self.mgr.status()["tcp_server_peers"])
        self.assertEqual(self.send("gone"), "暂无客户端连接")
        self.ui.set_language("en", persist=False)
        self.assertIn("No clients connected", self.drawn())

        logs = self.mgr.status()["logs"]
        for peer in (ap, bp):
            self.assertEqual(sum(x["peer"] == peer and x["text"] == "客户端已接入" for x in logs), 1)
            self.assertEqual(sum(x["peer"] == peer and x["text"] == "客户端断开" for x in logs), 1)

        self.ui.set_language("zh", persist=False)
        self.ui.tcp_submode = 0
        self.assertEqual(self.send("client"), "未连接TCP")

    def test_client_mode_and_abrupt_disconnect(self):
        self.start_tcp()
        a, ap = self.connect()
        # The device can also act as a client while its server remains available.
        self.assertTrue(self.mgr.tcp_connect("127.0.0.1", self.port)[0])
        self.wait(lambda: len(self.mgr.status()["tcp_server_peers"]) == 2)
        self.ui.tcp_submode = 0
        self.assertTrue(self.send("from client").startswith("已发送"))
        self.wait(lambda: any(x["dir"] == "RX" and x["text"] == "from client"
                              for x in self.mgr.status()["logs"]))

        remaining = self.mgr.status()["tcp_server_peers"]
        self.ui.tcp_submode = 1
        a.close()
        self.wait(lambda: ap not in self.mgr.status()["tcp_server_peers"])
        self.ui.handle_key("ENTER")
        self.assertFalse(self.mgr.status()["server_listening"])
        self.assertEqual(self.mgr.status()["tcp_server_peers"], [])
        for peer in remaining:
            self.assertEqual(sum(x["peer"] == peer and x["text"] == "客户端断开"
                                 for x in self.mgr.status()["logs"]), 1)

    def udp_pair(self, family=socket.AF_INET, host="127.0.0.1"):
        u = socket.socket(family, socket.SOCK_DGRAM)
        u.bind((host, 0))
        u.settimeout(2)
        self.clients.append(u)
        addr = u.getsockname()
        peer = f"[{addr[0]}]:{addr[1]}" if family == socket.AF_INET6 else f"{addr[0]}:{addr[1]}"
        return u, peer

    def test_udp_replies_to_latest_sender_from_listening_port(self):
        self.ui.tcp_submode = 2
        self.ui.tcp_port = self.port
        self.assertTrue(self.mgr.udp_listen(self.port)[0])
        a, ap = self.udp_pair()
        b, bp = self.udp_pair()
        a.sendto(b"a", ("127.0.0.1", self.port))
        self.wait(lambda: self.mgr.status()["udp_last_peer"] == ap)
        b.sendto(b"b", ("127.0.0.1", self.port))
        self.wait(lambda: self.mgr.status()["udp_last_peer"] == bp)

        self.send("reply b")
        data, addr = b.recvfrom(1024)
        self.assertEqual((data, addr[1]), (b"reply b", self.port))
        self.no_data(a)

        self.ui.handle_key("N")  # other known sender
        self.assertEqual(self.mgr.status()["udp_target"], ap)
        self.send("reply a")
        self.assertEqual(a.recvfrom(1024)[0], b"reply a")

        self.ui.handle_key("N")
        self.assertEqual(self.mgr.status()["udp_target"], "*")
        self.send("both")
        self.assertEqual(a.recvfrom(1024)[0], b"both")
        self.assertEqual(b.recvfrom(1024)[0], b"both")

        self.ui.handle_key("T")
        while self.ui.edit_buf:
            self.ui.handle_edit_event("KEY", "BACKSPACE")
        for ch in ap:
            self.ui.handle_edit_event("CHAR", ch)
        self.ui.handle_edit_event("KEY", "ENTER")
        self.assertEqual(self.mgr.status()["udp_target"], "manual")
        # Avoid waiting for the manual UDP sender's response timeout.
        self.send("manual")
        self.assertEqual(a.recvfrom(1024)[0], b"manual")

        self.mgr.udp_stop()
        if socket.has_ipv6:
            self.assertTrue(self.mgr.udp_listen(self.port)[0])
            self.assertEqual(self.mgr.status()["udp_last_peer"], "")
            try:
                v6, vp = self.udp_pair(socket.AF_INET6, "::1")
            except OSError:
                return
            v6.sendto(b"v6", ("::1", self.port))
            self.wait(lambda: self.mgr.status()["udp_last_peer"] == vp)
            self.send("reply v6")
            self.assertEqual(v6.recvfrom(1024)[0], b"reply v6")

    def test_web_server_replies(self):
        web = self.ui.web_srv
        web.port = free_port()
        self.assertTrue(web.start())
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def post(action, **kw):
            body = dict(action=action, port=self.port, **kw)
            req = urllib.request.Request(f"http://127.0.0.1:{web.port}/api/tcp",
                                         data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with opener.open(req, timeout=3) as r:
                return json.loads(r.read())

        self.start_tcp()
        self.assertEqual(post("server_send", data="x")["msg"], "暂无客户端连接")
        a, ap = self.connect()
        b, bp = self.connect()
        self.assertTrue(post("server_send", data="all", crlf=True)["ok"])
        self.assertEqual(a.recv(1024), b"all\r\n")
        self.assertEqual(b.recv(1024), b"all\r\n")

        self.assertTrue(post("server_target", target=bp)["ok"])
        self.assertEqual(self.mgr.status()["tcp_server_target"], bp)
        self.assertTrue(post("server_send", data="b", target=bp)["ok"])
        self.assertEqual(b.recv(1024), b"b")
        self.no_data(a)

        with opener.open(f"http://127.0.0.1:{web.port}/api/state", timeout=2) as r:
            state = json.loads(r.read())
        self.assertEqual(state["tcp_status"]["tcp_server_peers"], [ap, bp])

        b.close()
        self.wait(lambda: bp not in self.mgr.status()["tcp_server_peers"])
        self.assertFalse(post("server_send", data="stale", target=bp)["ok"])
        self.no_data(a)

        u, up = self.udp_pair()
        self.assertTrue(post("udp_listen")["ok"])
        self.assertEqual(post("udp_reply", data="none")["msg"], "暂无 UDP 来信")
        u.sendto(b"udp", ("127.0.0.1", self.port))
        self.wait(lambda: self.mgr.status()["udp_last_peer"] == up)
        self.assertTrue(post("udp_reply", data="pong", target="last")["ok"])
        data, addr = u.recvfrom(1024)
        self.assertEqual((data, addr[1]), (b"pong", self.port))

    def test_footer_translations(self):
        for mode in (1, 2):
            self.ui.tcp_submode = mode
            self.ui.set_language("en", persist=False)
            text = self.drawn()
            self.assertIn("N Target", text)

if __name__ == "__main__":
    unittest.main()
