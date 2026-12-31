"""Configurable HTTP test server listen address."""

import json
import os
import shutil
import socket
import subprocess
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from PIL import ImageDraw

from netsword import i18n
from netsword.http_bind import device_addresses
from netsword.ui import NetSwordUI


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
    return 18080 if p == 8089 else p


class HttpBindTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="netsword-v028-")
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": self.tmp.name})
        self.env.start()
        self.uis = []
        self.ui = self.make_ui()
        self.srv = self.ui.http_wb.server
        self.port = free_port()
        self.srv.port = self.port
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def make_ui(self):
        ui = NetSwordUI(preview=True)
        ui.nav_stack = ["menu", "http"]
        ui.http_mode = 1
        self.uis.append(ui)
        return ui

    def tearDown(self):
        for ui in self.uis:
            ui.http_wb.server.stop()
            ui.web_srv.stop()
        i18n.set_lang("zh")
        self.env.stop()
        self.tmp.cleanup()

    def edit(self, value, key="T"):
        self.ui.handle_key(key)
        self.assertTrue(self.ui.edit_active)
        while self.ui.edit_buf:
            self.ui.handle_edit_event("KEY", "BACKSPACE")
        for ch in value:
            self.ui.handle_edit_event("CHAR", ch)
        self.ui.handle_edit_event("KEY", "ENTER")

    def get(self, host):
        h = f"[{host}]" if ":" in host else host
        with self.opener.open(f"http://{h}:{self.port}/", timeout=2) as r:
            return r.status

    def drawn(self):
        lines = []
        original = ImageDraw.ImageDraw.text

        def capture(draw, xy, text, *args, **kwargs):
            lines.append(str(text))
            return original(draw, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", capture):
            self.ui.render()
        return "\n".join(lines)

    def test_default_and_wildcard_values(self):
        self.assertEqual(self.srv.host, "*")
        for value in ("*", "0.0.0.0", ""):
            with self.subTest(value=value):
                self.edit("127.0.0.1")
                self.assertEqual(self.srv.host, "127.0.0.1")
                self.edit(value)
                self.assertEqual(self.srv.host, "*")
                ok, msg = self.srv.start()
                self.assertTrue(ok, msg)
                self.assertIn(self.srv._srv.server_address[0], ("::", "0.0.0.0"))
                self.assertEqual(self.get("127.0.0.1"), 200)
                self.assertIn(f"http://127.0.0.1:{self.port}", self.srv.urls())
                self.srv.stop()

    def test_specific_addresses_are_exclusive(self):
        addresses = [x["ip"] for x in device_addresses()]
        lan = [ip for ip in addresses if ":" not in ip and not ip.startswith("127.")]
        self.edit(f"127.0.0.1:{self.port}", key="B")
        ok, msg = self.srv.start()
        self.assertTrue(ok, msg)
        self.assertEqual(self.srv._srv.server_address[0], "127.0.0.1")
        self.assertEqual(self.get("127.0.0.1"), 200)
        self.assertEqual(self.srv.urls(), [f"http://127.0.0.1:{self.port}"])
        for ip in lan:
            with self.assertRaises(OSError):
                with socket.create_connection((ip, self.port), timeout=.5):
                    pass
        self.srv.stop()

        for ip in lan[:1] + [ip for ip in addresses if ":" in ip][:2]:
            with self.subTest(ip=ip):
                self.edit(ip)
                ok, msg = self.srv.start()
                self.assertTrue(ok, msg)
                self.assertEqual(self.srv._srv.server_address[0], ip.split("%")[0])
                self.assertEqual(self.get(ip), 200)
                with self.assertRaises(OSError):
                    with socket.create_connection(("127.0.0.1", self.port), timeout=.5):
                        pass
                self.srv.stop()

    def test_invalid_and_nonlocal_addresses(self):
        self.edit("127.0.0.1")
        for value, message in (
            ("192.0.2.123", "本机不存在此 IP"),
            ("999.1.1.1", "无效的监听 IP"),
            ("example.com", "无效的监听 IP"),
            ("127.0.0.1:8089", "8089"),
        ):
            with self.subTest(value=value):
                self.edit(value)
                self.assertIn(message, self.ui.toast_msg)
                self.assertEqual(self.srv.host, "127.0.0.1")
                self.assertEqual(self.make_ui().http_wb.server.host, "127.0.0.1")

    def test_cycle_persistence_and_pending_restart(self):
        addresses = [x["ip"] for x in device_addresses() if ":" not in x["ip"]]
        seen = []
        for _ in range(len(addresses) + 1):
            self.ui.handle_key("N")
            seen.append(self.srv.host)
        self.assertEqual(seen, addresses + ["*"])

        self.ui.handle_key("T")
        self.ui.handle_edit_event("KEY", "UP")
        self.assertEqual(self.ui.edit_buf, "*")
        self.ui.handle_edit_event("KEY", "UP")
        self.assertEqual(self.ui.edit_buf, addresses[0])
        self.ui.handle_edit_event("KEY", "ESC_SHORT")

        self.assertTrue(self.srv.start()[0])
        self.edit("127.0.0.1")
        self.assertEqual(self.srv.active_host, "*")
        self.assertIn(self.srv._srv.server_address[0], ("::", "0.0.0.0"))
        self.assertIn("127.0.0.1", self.drawn())
        self.assertEqual(self.make_ui().http_wb.server.host, "127.0.0.1")
        self.srv.stop()
        self.assertTrue(self.srv.start()[0])
        self.assertEqual(self.srv._srv.server_address[0], "127.0.0.1")
        self.srv.stop()

        # A saved address that disappeared must not silently become a wildcard.
        with patch("netsword.http_bind.device_addresses", return_value=[]):
            ok, msg = self.srv.start()
        self.assertFalse(ok)
        self.assertFalse(self.srv.running)
        self.assertIn("127.0.0.1", msg)
        self.assertEqual(self.srv.host, "127.0.0.1")

    def test_render_and_footer_in_both_languages(self):
        for lang, all_text, listen in (("zh", "所有地址", "监听"), ("en", "all addresses", "Listening")):
            self.ui.set_language(lang, persist=False)
            self.srv.set_host("*")
            text = self.drawn()
            self.assertIn(f"*:{self.port}", text)
            self.assertIn(all_text, text)
            self.assertIn("T", self.ui._http_footer())
            self.assertNotRegex(i18n.tr(self.ui._http_footer(), "en"), r"[\u4e00-\u9fff]")
            self.assertTrue(self.srv.start()[0])
            self.srv.stop()
            self.srv.set_host("127.0.0.1")
            self.assertTrue(self.srv.start()[0])
            text = self.drawn()
            self.assertIn(f"127.0.0.1:{self.port}", text)
            self.assertIn(f"http://127.0.0.1:{self.port}", text)
            self.assertIn(listen, text)
            self.srv.stop()
        for s in ("本机不存在此 IP: 192.0.2.1", "监听 IP: * = 所有地址，或输入本机 IP",
                  "已保存，重新启动监听后生效", "监听 IP: 127.0.0.1"):
            self.assertNotRegex(i18n.tr(s, "en"), r"[\u4e00-\u9fff]")

    def test_web_api(self):
        web = self.ui.web_srv
        web.port = free_port()
        self.assertTrue(web.start())

        def call(path, body=None):
            data = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(f"http://127.0.0.1:{web.port}/api/http/{path}", data=data,
                                         headers={"Content-Type": "application/json"})
            with self.opener.open(req, timeout=3) as r:
                return json.loads(r.read())

        state = call("state")
        self.assertEqual(state["server"]["host"], "*")
        self.assertIn("127.0.0.1", [x["ip"] for x in state["listen_addresses"]])

        for host in ("*", "0.0.0.0", "", None, "127.0.0.1"):
            d = call("server/start", {"port": self.port, "host": host})
            self.assertTrue(d["ok"], d)
            expected = "127.0.0.1" if host == "127.0.0.1" else "*"
            self.assertEqual(d["server"]["active_host"], expected)
            if expected == "127.0.0.1":
                self.assertEqual(d["server"]["urls"], [f"http://127.0.0.1:{self.port}"])
            call("server/stop", {})

        self.assertTrue(call("server/config", {"host": "127.0.0.1"})["ok"])
        bad = call("server/start", {"port": self.port, "host": "192.0.2.123"})
        self.assertFalse(bad["ok"])
        self.assertFalse(self.srv.running)
        bad = call("server/config", {"host": "bad", "port": 18081})
        self.assertFalse(bad["ok"])
        self.assertEqual(self.srv.port, self.port)
        self.assertEqual(self.srv.host, "127.0.0.1")
        self.assertEqual(self.make_ui().http_wb.server.host, "127.0.0.1")
        # Saving unrelated settings keeps the selected address.
        self.assertTrue(call("server/config", {"status": 201})["ok"])
        self.assertEqual(call("state")["server"]["host"], "127.0.0.1")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_web_start_stops_when_saving_invalid_address(self):
        html = (Path(__file__).resolve().parents[1] / "netsword/web_index.html").read_text()
        self.assertIn('id="hsHost"', html)
        start = html.index("function hsCfgFromForm()")
        end = html.index("async function hsClear()")
        js = """
const els={};
const document={getElementById:id=>els[id]||(els[id]={value:id==="hsHost"?"192.0.2.123":"",checked:false,dataset:{}})};
var HSHOSTDIRTY=true,HSLOADED=true;
let calls=[],alerts=[];
const fetch=async(path,opt)=>{calls.push({path,body:JSON.parse(opt.body)});return {json:async()=>({ok:false,msg:"invalid"})};};
const alert=m=>alerts.push(m);
const loadHttpState=()=>{};
""" + html[start:end] + """
hsToggle().then(()=>{
 if(calls.length!==1||calls[0].path!=="/api/http/server/config"||calls[0].body.host!=="192.0.2.123"||alerts.length!==1){
   console.error(JSON.stringify({calls,alerts}));process.exit(1);
 }
});
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
