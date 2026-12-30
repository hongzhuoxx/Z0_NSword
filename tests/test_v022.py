"""Tests for the v0.2.2 horizontal stacked-card main menu."""

import io
import os
import struct
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from netsword.fb import Framebuffer
from netsword.input import EVENT_FMT, KEY_C, KEY_ESC, KeyboardInput
from netsword.ui import MENU_CATEGORIES, NetSwordUI


class CardMenuTests(unittest.TestCase):
    def setUp(self):
        self.ui = NetSwordUI(preview=True)
        self.ui.load_sample_data()
        self.ui.load_wifi_sample()
        self.ui.set_language("zh", persist=False)
        self.expected = [
            "home_logo", "lan", "wifi", "netconfig",
            "ping", "port", "trace", "dns",
            "tcp", "http", "serial",
            "modbus", "s7",
        ]

    def selected(self):
        return self.ui._menu_sid()

    def test_horizontal_navigation_wraps_across_all_cards(self):
        for forward, backward in (("RIGHT", "LEFT"), ("C", "Z")):
            self.ui._set_menu_index(0)
            seen = [self.selected()]
            for _ in range(13):
                self.assertTrue(self.ui.handle_key(forward))
                seen.append(self.selected())
            self.assertEqual(seen, self.expected + [self.expected[0]])

            self.ui.handle_key(backward)
            self.assertEqual(self.selected(), "s7")
            for expected in reversed(self.expected[:-1]):
                self.ui.handle_key(backward)
                self.assertEqual(self.selected(), expected)

    def test_number_keys_jump_to_first_card_of_category(self):
        for key, expected in (("4", "modbus"), ("2", "ping"), ("3", "tcp"), ("1", "lan"), ("0", "home_logo")):
            self.ui.handle_key("RIGHT")
            self.ui.handle_key(key)
            self.assertEqual(self.selected(), expected)
            if expected != "home_logo":
                self.assertEqual(self.ui.menu_item_idx, 0)

    def test_vertical_navigation_jumps_between_categories_and_wraps(self):
        for forward, backward in (("DOWN", "UP"), ("X", "F")):
            self.ui.handle_key("0")
            for expected in ("lan", "ping", "tcp", "modbus", "home_logo"):
                self.ui.handle_key(forward)
                self.assertEqual(self.selected(), expected)
            for expected in ("modbus", "tcp", "ping", "lan", "home_logo"):
                self.ui.handle_key(backward)
                self.assertEqual(self.selected(), expected)
            # From a later card inside a category, jump goes to category starts.
            self.ui._set_menu_index(3)  # netconfig
            self.ui.handle_key(forward)
            self.assertEqual(self.selected(), "ping")
            self.ui._set_menu_index(3)
            self.ui.handle_key(backward)
            self.assertEqual(self.selected(), "home_logo")
            self.ui._set_menu_index(2)
            self.ui.handle_key(backward)
            self.assertEqual(self.selected(), "home_logo")

    def test_every_card_opens_and_escape_returns_to_same_card(self):
        for i, screen in enumerate(self.expected):
            if screen == "home_logo":
                continue
            with self.subTest(screen=screen):
                self.ui._set_menu_index(i)
                before = self.ui.render().tobytes()
                self.assertTrue(self.ui.handle_key("ENTER"))
                self.assertEqual(self.ui.nav_stack, ["menu", screen])
                for _ in range(5):
                    if self.ui.current_screen() == "menu":
                        break
                    self.assertTrue(self.ui.handle_key("ESC_SHORT"))
                self.assertEqual(self.ui.nav_stack, ["menu"])
                self.assertEqual(self.selected(), screen)
                self.ui.toast_msg = ""
                self.assertEqual(self.ui.render().tobytes(), before)

    def test_cross_tool_navigation_preserves_origin_card(self):
        self.ui.handle_key("RIGHT")
        self.ui.handle_key("ENTER")
        self.ui.push_screen("lan_detail")
        with patch("netsword.ui.PingSession") as ping:
            self.ui.ping_sess = None
            self.ui.handle_key("P")
            ping.assert_called_once()
            self.assertEqual(ping.call_args.kwargs["tcp_port"], self.ui.ping_tcp_port)
            self.ui.ping_sess.running = False
        self.assertEqual(self.ui.current_screen(), "ping")
        for screen in ("lan_detail", "lan", "menu"):
            self.ui.handle_key("ESC_SHORT")
            self.assertEqual(self.ui.current_screen(), screen)
        self.assertEqual(self.selected(), "lan")

    def test_short_escape_on_menu_shows_toast(self):
        self.ui.handle_key("4")
        self.ui.handle_key("RIGHT")
        before = self.ui.render()
        self.assertTrue(self.ui.handle_key("ESC_SHORT"))
        self.assertEqual(self.ui.current_screen(), "menu")
        self.assertIn(self.ui.toast_msg, ("长按 Esc 退出", "Hold Esc to exit"))
        self.assertEqual(self.selected(), "s7")
        after = self.ui.render()
        # The toast uses the footer and leaves all cards visible.
        self.assertEqual(before.crop((0, 0, 320, 152)).tobytes(),
                         after.crop((0, 0, 320, 152)).tobytes())
        self.assertNotEqual(before.crop((0, 152, 320, 170)).tobytes(),
                            after.crop((0, 152, 320, 170)).tobytes())

    def test_long_escape_exits_from_menu_and_feature(self):
        self.assertFalse(self.ui.handle_key("ESC_LONG"))
        held = self.ui.render(esc_progress=0.5)
        self.assertEqual(held.getpixel((0, 169)), (239, 68, 68))
        self.ui.handle_key("4")
        self.ui.handle_key("ENTER")
        self.assertFalse(self.ui.handle_key("ESC_LONG"))

    def test_render_all_cards_is_deterministic_and_offline_is_supported(self):
        images = set()
        for i in range(13):
            self.ui._set_menu_index(i)
            im = self.ui.render()
            self.assertEqual(im.size, (320, 170))
            self.assertEqual(im.tobytes(), self.ui.render().tobytes())
            images.add(im.tobytes())
        self.assertEqual(len(images), 13)
        self.ui.ifaces = []
        self.assertEqual(self.ui._deck_iface(), {})
        self.ui.handle_key("1")
        self.ui.handle_key("RIGHT")
        self.ui.handle_key("RIGHT")
        self.assertIn(("未联网 · 可设静态 IP", (245, 190, 90)), self.ui._tool_lines("netconfig"))
        self.assertEqual(self.ui.render().size, (320, 170))

    def test_animation_skips_and_interrupts_for_queued_input(self):
        fb = Mock()
        kb = Mock()
        kb.has_pending.return_value = True
        self.ui._animate_menu(fb, kb, 1)
        fb.blit_pil.assert_not_called()

        kb.has_pending.side_effect = [False, False, True]
        self.ui._animate_menu(fb, kb, 1)
        self.assertLessEqual(fb.blit_pil.call_count, 1)

        self.ui._deck_anim_retry = 0
        kb.has_pending.side_effect = None
        kb.has_pending.return_value = False
        fb.reset_mock()
        clock = [100.0]
        fake_time = Mock()
        fake_time.monotonic.side_effect = lambda: clock[0]
        def advance(seconds):
            clock[0] += seconds
        fake_time.sleep.side_effect = advance
        with patch("netsword.card_menu.time", fake_time):
            self.ui._animate_menu(fb, kb, -1)
        self.assertEqual(fb.blit_pil.call_count, 3)

    def test_keyboard_pending_check_preserves_events_and_ignores_releases(self):
        rd, wr = os.pipe()
        self.addCleanup(os.close, rd)
        self.addCleanup(os.close, wr)
        os.set_blocking(rd, False)
        with patch.object(KeyboardInput, "_open_devices", lambda self: None):
            kb = KeyboardInput()
        kb.fds = [rd]

        os.write(wr, struct.pack(EVENT_FMT, 0, 0, 1, KEY_C, 0))
        self.assertFalse(kb.has_pending())
        os.write(wr, struct.pack(EVENT_FMT, 0, 0, 1, KEY_C, 1))
        self.assertTrue(kb.has_pending())
        self.assertEqual(kb.read_event(timeout=0), ("KEY", "RIGHT"))
        os.write(wr, struct.pack(EVENT_FMT, 0, 0, 1, KEY_ESC, 1))
        self.assertTrue(kb.has_pending())
        kb.fds = []

    def test_live_loop_animates_and_ends_at_rest(self):
        ui = self.ui
        fb = Mock()
        frames = []
        fb.blit_pil.side_effect = lambda im: frames.append(im.tobytes())
        kb = Mock()
        kb.esc_hold_progress.return_value = 0.0
        kb.has_pending.return_value = False
        kb.read_event.side_effect = [("KEY", "RIGHT"), ("KEY", "ENTER"), ("KEY", "ESC_LONG")]
        with patch("netsword.ui.Framebuffer", return_value=fb), \
             patch("netsword.ui.KeyboardInput", return_value=kb), \
             patch.object(ui.web_srv, "start"), \
             patch.object(ui.web_srv, "stop"), \
             patch("netsword.card_menu.time.sleep"):
            ui.run()
        self.assertEqual(ui.current_screen(), "lan")
        ui.nav_stack = ["menu"]
        self.assertIn(ui.render().tobytes(), frames[1:])

    def test_rgb565_conversion_matches_reference_with_padding(self):
        im = Image.new("RGB", (3, 2))
        pixels = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (12, 34, 56), (255, 255, 255), (0, 0, 0)]
        im.putdata(pixels)
        for bgr in (False, True):
            for pad in (0, 2):
                fb = Framebuffer.__new__(Framebuffer)
                fb.width, fb.height, fb.bpp = 3, 2, 16
                fb.line_length = 6 + pad
                fb.fb_size = fb.line_length * 2
                fb.r_off, fb.b_off = (0, 11) if bgr else (11, 0)
                fb._mm = io.BytesIO(bytearray(fb.fb_size))
                fb.blit_pil(im)
                expected = bytearray()
                for y in range(2):
                    for r, g, b in pixels[y*3:y*3+3]:
                        if bgr:
                            r, b = b, r
                        value = ((r & 248) << 8) | ((g & 252) << 3) | (b >> 3)
                        expected += struct.pack("=H", value)
                    expected += bytes(pad)
                self.assertEqual(fb._mm.getvalue(), bytes(expected))


if __name__ == "__main__":
    unittest.main()
