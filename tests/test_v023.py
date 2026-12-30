"""Tests for Z0_NSword v0.2.3: CD-rack menu, animated logo card, ZH/EN switching."""

import json
import os
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from netsword import i18n
from netsword.storage import Store
from netsword.ui import NetSwordUI


class V023Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="netsword-v023-")
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": self.tmp.name})
        self.env.start()
        self.ui = NetSwordUI(preview=True)
        self.ui.load_sample_data()
        self.ui.load_wifi_sample()
        self.ui.set_language("zh", persist=False)

    def tearDown(self):
        i18n.set_lang("zh")
        self.env.stop()
        self.tmp.cleanup()

    def test_starts_on_logo_card_with_13_cards(self):
        self.assertEqual(self.ui._menu_index(), 0)
        self.assertEqual(self.ui._menu_sid(), "home_logo")
        cards = self.ui._deck_cards()
        self.assertEqual(len(cards), 13)
        self.assertEqual(cards[0][3][0], "home_logo")

    def test_logo_render_phases_differ_and_default_is_deterministic(self):
        self.ui._set_menu_index(0)
        a = self.ui.render(phase=0.0).tobytes()
        b = self.ui.render(phase=0.3).tobytes()
        c = self.ui.render(phase=0.6).tobytes()
        self.assertNotEqual(a, b)
        self.assertNotEqual(b, c)
        self.assertEqual(self.ui.render().tobytes(), self.ui.render(phase=0.22).tobytes())
        self.assertEqual(self.ui.render(phase=1.22).tobytes(), self.ui.render(phase=0.22).tobytes())

    def test_enter_and_space_toggle_language_on_logo_card(self):
        self.ui._set_menu_index(0)
        zh = self.ui.render().tobytes()
        self.ui.handle_key("ENTER")
        self.assertEqual(self.ui.lang, "en")
        self.assertEqual(self.ui.current_screen(), "menu")
        en = self.ui.render().tobytes()
        self.assertNotEqual(zh, en)
        self.ui.handle_key("SPACE")
        self.assertEqual(self.ui.lang, "zh")
        self.ui.toast_msg = ""
        self.assertEqual(self.ui.render().tobytes(), zh)

    def test_enter_on_tool_card_does_not_change_language(self):
        self.ui._set_menu_index(1)
        self.ui.handle_key("ENTER")
        self.assertEqual(self.ui.current_screen(), "lan")
        self.assertEqual(self.ui.lang, "zh")

    def test_language_persists_across_reload(self):
        self.ui.preview = False
        try:
            self.ui._set_menu_index(0)
            self.ui.handle_key("ENTER")
        finally:
            self.ui.preview = True
        self.assertEqual(self.ui.lang, "en")
        state = json.loads((Path(self.tmp.name) / "netsword" / "state.json").read_text())
        self.assertEqual(state["lang"], "en")
        again = NetSwordUI(preview=True)
        self.assertEqual(again.lang, "en")
        self.assertEqual(Store().state.get("lang"), "en")

    def test_wrap_around_all_13_cards(self):
        seen = [self.ui._menu_sid()]
        for _ in range(13):
            self.ui.handle_key("RIGHT")
            seen.append(self.ui._menu_sid())
        self.assertEqual(len(set(seen[:-1])), 13)
        self.assertEqual(seen[0], seen[-1])
        self.ui.handle_key("LEFT")
        self.assertEqual(self.ui._menu_sid(), "s7")

    def test_escape_returns_to_origin_card_and_short_escape_toast_translated(self):
        self.ui._set_menu_index(12)
        self.ui.handle_key("ENTER")
        self.assertEqual(self.ui.current_screen(), "s7")
        self.ui.handle_key("ESC_SHORT")
        self.assertEqual(self.ui.current_screen(), "menu")
        self.assertEqual(self.ui._menu_sid(), "s7")
        self.ui.set_language("en", persist=False)
        self.ui.handle_key("ESC_SHORT")
        self.assertEqual(self.ui.toast_msg, "Hold Esc to exit")

    def test_english_rendering_of_menu_and_tools(self):
        self.ui.set_language("en", persist=False)
        self.ui.nav_stack = ["menu"]
        for i in range(13):
            self.ui._set_menu_index(i)
            self.assertEqual(self.ui.render().size, (320, 170))
        for screen in ("lan", "wifi", "netconfig", "ping", "port", "trace", "dns",
                       "http", "serial", "modbus", "s7"):
            self.ui.nav_stack = ["menu", screen]
            if screen == "netconfig":
                self.ui.nc_enter()
            im = self.ui.render(esc_progress=0.5)
            self.assertEqual(im.size, (320, 170))
        self.ui.nav_stack = ["menu", "lan", "lan_detail"]
        self.assertEqual(self.ui.render().size, (320, 170))

    def test_translation_helper(self):
        self.assertEqual(i18n.tr("端口扫描", "en"), "Port Scan")
        self.assertEqual(i18n.tr("端口扫描", "zh"), "端口扫描")
        self.assertEqual(i18n.tr("筛选[S]: 全部 (6台)", "en"), "Filter[S]: All (6)")
        i18n.set_lang("en")
        self.assertEqual(i18n.get_lang(), "en")
        self.assertEqual(i18n.t("长按 Esc 退出"), "Hold Esc to exit")
        i18n.set_lang("zh")

    def test_web_language_api_syncs_with_device(self):
        srv = self.ui.web_srv
        srv.port = 18123
        self.assertTrue(srv.start())
        try:
            meta = json.load(urllib.request.urlopen("http://127.0.0.1:18123/api/meta"))
            self.assertEqual(meta["lang"], "zh")
            req = urllib.request.Request(
                "http://127.0.0.1:18123/api/lang",
                data=json.dumps({"lang": "en"}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            self.assertEqual(json.load(urllib.request.urlopen(req))["lang"], "en")
            self.assertEqual(self.ui.lang, "en")
            self.ui._set_menu_index(0)
            self.ui.handle_key("ENTER")
            meta = json.load(urllib.request.urlopen("http://127.0.0.1:18123/api/meta"))
            self.assertEqual(meta["lang"], "zh")
            html = urllib.request.urlopen("http://127.0.0.1:18123/").read().decode()
            self.assertIn("langBtn", html)
            self.assertIn("Z0_NSword", html)
            self.assertNotIn("Z0_" + "NetSword", html)
            self.assertNotIn("/*__I18N__*/{}", html)
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()
