import os
import tempfile
import unittest
from unittest.mock import patch

from PIL import ImageChops

from netsword import cyber_logo, i18n
from netsword.ui import NetSwordUI


class HomeLogoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="netsword-logo-")
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": self.tmp.name})
        self.env.start()
        self.ui = NetSwordUI(preview=True)
        self.ui.set_language("zh", persist=False)

    def tearDown(self):
        i18n.set_lang("zh")
        self.tmp.cleanup()

    def test_home_logo_uses_circular_desktop_emblem(self):
        cyber_logo._card_emblem_frame.cache_clear()
        cyber_logo._card_emblem_layers.cache_clear()
        with patch("netsword.cyber_logo.draw_circular_emblem", wraps=cyber_logo.draw_circular_emblem) as draw:
            first = self.ui.render(phase=0.0)
            second = self.ui.render(phase=0.5)
        self.assertEqual(draw.call_count, 2)
        box = ImageChops.difference(first, second).getbbox()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box[0], 97)
        self.assertLessEqual(box[2], 184)
        self.assertGreaterEqual(box[1], 51)
        self.assertLessEqual(box[3], 144)
        hits = cyber_logo._card_emblem_frame.cache_info().hits
        self.assertEqual(first.tobytes(), self.ui.render(phase=0.0).tobytes())
        self.assertGreater(cyber_logo._card_emblem_frame.cache_info().hits, hits)

    def test_cached_home_menu_updates_language_and_navigation(self):
        zh = self.ui.render(phase=0.2)
        self.ui.handle_key("ENTER")
        self.ui.toast_msg = ""
        en = self.ui.render(phase=0.2)
        self.assertNotEqual(zh.tobytes(), en.tobytes())
        fresh = NetSwordUI(preview=True)
        fresh.set_language("en", persist=False)
        self.assertEqual(en.tobytes(), fresh.render(phase=0.2).tobytes())
        self.ui.handle_key("RIGHT")
        self.assertEqual(self.ui._menu_sid(), "lan")
        self.ui.render(phase=0.2)
        self.ui.handle_key("0")
        self.ui.set_language("zh", persist=False)
        self.assertEqual(zh.tobytes(), self.ui.render(phase=0.2).tobytes())
