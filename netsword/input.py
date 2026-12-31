"""Linux evdev keyboard reader for Cardputer Zero 46-key keyboard + USB keyboards.

Supports short-press vs long-press Esc:
- Short-press Esc (release before long_press_s): emits ("KEY", "ESC_SHORT")
- Long-press Esc (held >= long_press_s): emits ("KEY", "ESC_LONG") immediately while held
- Ctrl+Q: emits ("KEY", "QUIT")
"""

from __future__ import annotations

import glob
import os
import select
import struct
import time
from typing import Callable

EVENT_FMT = "<qqHHi"
EVENT_SIZE = struct.calcsize(EVENT_FMT)
EV_KEY = 0x01

KEY_ESC = 1
KEY_1, KEY_2, KEY_3, KEY_4, KEY_5, KEY_6, KEY_7, KEY_8, KEY_9, KEY_0 = 2, 3, 4, 5, 6, 7, 8, 9, 10, 11
KEY_MINUS, KEY_EQUAL, KEY_BACKSPACE, KEY_TAB = 12, 13, 14, 15
KEY_Q, KEY_W, KEY_E, KEY_R, KEY_T, KEY_Y, KEY_U, KEY_I, KEY_O, KEY_P = 16, 17, 18, 19, 20, 21, 22, 23, 24, 25
KEY_LEFTBRACE, KEY_RIGHTBRACE, KEY_ENTER, KEY_LEFTCTRL = 26, 27, 28, 29
KEY_A, KEY_S, KEY_D, KEY_F, KEY_G, KEY_H, KEY_J, KEY_K, KEY_L = 30, 31, 32, 33, 34, 35, 36, 37, 38
KEY_SEMICOLON, KEY_APOSTROPHE, KEY_GRAVE, KEY_LEFTSHIFT, KEY_BACKSLASH = 39, 40, 41, 42, 43
KEY_Z, KEY_X, KEY_C, KEY_V, KEY_B, KEY_N, KEY_M = 44, 45, 46, 47, 48, 49, 50
KEY_COMMA, KEY_DOT, KEY_SLASH, KEY_RIGHTSHIFT, KEY_SPACE = 51, 52, 53, 54, 57
KEY_KPENTER, KEY_RIGHTCTRL = 96, 97
KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_DOWN, KEY_DELETE = 103, 105, 106, 108, 111

NAV_MAP = {
    KEY_UP: "UP", KEY_F: "UP",
    KEY_DOWN: "DOWN", KEY_X: "DOWN",
    KEY_LEFT: "LEFT", KEY_Z: "LEFT",
    KEY_RIGHT: "RIGHT", KEY_C: "RIGHT",
    KEY_ENTER: "ENTER", KEY_KPENTER: "ENTER",
    KEY_BACKSPACE: "BACK",
    KEY_SPACE: "SPACE", KEY_TAB: "TAB",
    KEY_1: "1", KEY_2: "2", KEY_3: "3", KEY_4: "4", KEY_5: "5",
    KEY_6: "6", KEY_7: "7", KEY_8: "8", KEY_9: "9", KEY_0: "0",
    KEY_A: "A", KEY_B: "B", KEY_D: "D", KEY_E: "E", KEY_G: "G",
    KEY_H: "H", KEY_I: "I", KEY_K: "K", KEY_L: "L", KEY_M: "M",
    KEY_N: "N", KEY_O: "O", KEY_P: "P", KEY_R: "R", KEY_S: "S",
    KEY_T: "T", KEY_U: "U", KEY_V: "V", KEY_W: "W",
}

CHAR_MAP: dict[int, tuple[str, str]] = {
    KEY_1: ("1", "!"), KEY_2: ("2", "@"), KEY_3: ("3", "#"), KEY_4: ("4", "$"),
    KEY_5: ("5", "%"), KEY_6: ("6", "^"), KEY_7: ("7", "&"), KEY_8: ("8", "*"),
    KEY_9: ("9", "("), KEY_0: ("0", ")"), KEY_MINUS: ("-", "_"), KEY_EQUAL: ("=", "+"),
    KEY_Q: ("q", "Q"), KEY_W: ("w", "W"), KEY_E: ("e", "E"), KEY_R: ("r", "R"),
    KEY_T: ("t", "T"), KEY_Y: ("y", "Y"), KEY_U: ("u", "U"), KEY_I: ("i", "I"),
    KEY_O: ("o", "O"), KEY_P: ("p", "P"), KEY_LEFTBRACE: ("[", "{"), KEY_RIGHTBRACE: ("]", "}"),
    KEY_A: ("a", "A"), KEY_S: ("s", "S"), KEY_D: ("d", "D"), KEY_F: ("f", "F"),
    KEY_G: ("g", "G"), KEY_H: ("h", "H"), KEY_J: ("j", "J"), KEY_K: ("k", "K"),
    KEY_L: ("l", "L"), KEY_SEMICOLON: (";", ":"), KEY_APOSTROPHE: ("'", '"'),
    KEY_GRAVE: ("`", "~"), KEY_BACKSLASH: ("\\", "|"),
    KEY_Z: ("z", "Z"), KEY_X: ("x", "X"), KEY_C: ("c", "C"), KEY_V: ("v", "V"),
    KEY_B: ("b", "B"), KEY_N: ("n", "N"), KEY_M: ("m", "M"),
    KEY_COMMA: (",", "<"), KEY_DOT: (".", ">"), KEY_SLASH: ("/", "?"),
    KEY_SPACE: (" ", " "),
}


# Official Cardputer Zero symbol layer:
# /usr/share/keymaps/tca8418_keypad_m5stack_keymap.map
CARDPUTER_SYMBOLS = {
    26: "!", 27: "@", 39: "#", 40: "$", 41: "%", 43: "^", 51: "&",
    52: "*", 53: "(", 94: ")",
    55: "~", 69: "`", 70: "_", 71: "-", 72: "+", 73: "=",
    74: "[", 75: "]", 76: "{", 77: "}",
    79: ";", 80: ":", 81: "'", 82: '"', 83: "<", 85: ">",
    86: chr(92), 89: "|",
    90: ",", 91: ".", 92: "/", 93: "?",
}

EXTERNAL_KEYPAD = {
    55: "*", 71: "7", 72: "8", 73: "9", 74: "-", 75: "4",
    76: "5", 77: "6", 78: "+", 79: "1", 80: "2", 81: "3",
    82: "0", 83: ".", 91: ".", 98: "/", 121: ".",
}


def translate_char(code: int, shift: bool = False, cardputer: bool = False) -> str | None:
    if cardputer and code in CARDPUTER_SYMBOLS:
        return CARDPUTER_SYMBOLS[code]
    if not cardputer and code in EXTERNAL_KEYPAD:
        return EXTERNAL_KEYPAD[code]
    pair = CHAR_MAP.get(code)
    return pair[1 if shift else 0] if pair else None


class EscHoldTracker:
    """Deterministic state machine for short-press vs long-press Esc."""

    def __init__(self, long_press_s: float = 0.75, now_fn: Callable[[], float] | None = None) -> None:
        self.long_press_s = max(0.2, float(long_press_s))
        self._now = now_fn or time.monotonic
        self._down_at: float | None = None
        self._long_fired = False

    @property
    def is_holding(self) -> bool:
        return self._down_at is not None and not self._long_fired

    def progress(self) -> float:
        if self._down_at is None or self._long_fired:
            return 0.0
        elapsed = max(0.0, self._now() - self._down_at)
        return min(1.0, elapsed / self.long_press_s)

    def on_key(self, value: int) -> str | None:
        """Feed evdev KEY_ESC value: 1=press, 2=repeat, 0=release."""
        now = self._now()
        if value == 1:
            if self._down_at is None:
                self._down_at = now
                self._long_fired = False
            return None
        if value == 2:
            if self._down_at is not None and not self._long_fired:
                if (now - self._down_at) >= self.long_press_s:
                    self._long_fired = True
                    return "ESC_LONG"
            return None
        if value == 0:
            if self._down_at is None:
                return None
            was_long = self._long_fired
            elapsed = now - self._down_at
            self._down_at = None
            self._long_fired = False
            if was_long:
                return None
            if elapsed >= self.long_press_s:
                return "ESC_LONG"
            return "ESC_SHORT"
        return None

    def tick(self) -> str | None:
        """Check whether an ongoing hold has reached the long-press threshold."""
        if self._down_at is not None and not self._long_fired:
            if (self._now() - self._down_at) >= self.long_press_s:
                self._long_fired = True
                return "ESC_LONG"
        return None

    def reset(self) -> None:
        self._down_at = None
        self._long_fired = False


class KeyboardInput:
    def __init__(self, long_press_s: float = 0.75) -> None:
        self.fds: list[int] = []
        self._ctrl_down = False
        self._shift_down = False
        self.esc_tracker = EscHoldTracker(long_press_s=long_press_s)
        self._pending: list[tuple[str, str]] = []
        self._cardputer_fds: set[int] = set()
        self._open_devices()

    def _open_devices(self) -> None:
        for path in sorted(glob.glob("/dev/input/event*")):
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                try:
                    with open(f"/sys/class/input/{os.path.basename(path)}/device/name", encoding="utf-8") as name_file:
                        if "tca8418" in name_file.read().lower():
                            self._cardputer_fds.add(fd)
                except OSError:
                    pass
                self.fds.append(fd)
            except OSError:
                continue

    def esc_hold_progress(self) -> float:
        return self.esc_tracker.progress()

    def read_event(self, timeout: float = 0.16, text_mode: bool = False) -> tuple[str, str] | None:
        if self._pending:
            return self._pending.pop(0)
        fired = self.esc_tracker.tick()
        if fired:
            return ("KEY", fired)
        if not self.fds:
            return None
        wait = min(timeout, 0.04) if self.esc_tracker.is_holding else timeout
        rlist, _, _ = select.select(self.fds, [], [], wait)
        for fd in rlist:
            try:
                data = os.read(fd, EVENT_SIZE * 16)
            except (BlockingIOError, OSError):
                continue
            for offset in range(0, len(data) - (len(data) % EVENT_SIZE), EVENT_SIZE):
                _, _, ev_type, code, value = struct.unpack_from(EVENT_FMT, data, offset)
                if ev_type != EV_KEY:
                    continue
                if code in (KEY_LEFTCTRL, KEY_RIGHTCTRL):
                    self._ctrl_down = value != 0
                    continue
                if code in (KEY_LEFTSHIFT, KEY_RIGHTSHIFT):
                    self._shift_down = value != 0
                    continue
                if code == KEY_ESC:
                    ev = self.esc_tracker.on_key(value)
                    if ev:
                        self._pending.append(("KEY", ev))
                    continue
                if value not in (1, 2):
                    continue
                if self._ctrl_down and code == KEY_Q:
                    self._pending.append(("KEY", "QUIT"))
                    continue
                if text_mode:
                    if code in (KEY_ENTER, KEY_KPENTER):
                        self._pending.append(("KEY", "ENTER"))
                    elif code in (KEY_BACKSPACE, KEY_DELETE):
                        self._pending.append(("KEY", "BACKSPACE"))
                    elif code == KEY_UP:
                        self._pending.append(("KEY", "UP"))
                    elif code == KEY_DOWN:
                        self._pending.append(("KEY", "DOWN"))
                    elif code == KEY_LEFT:
                        self._pending.append(("KEY", "LEFT"))
                    elif code == KEY_RIGHT:
                        self._pending.append(("KEY", "RIGHT"))
                    elif code == KEY_TAB:
                        self._pending.append(("KEY", "TAB"))
                    else:
                        ch = translate_char(code, self._shift_down, fd in getattr(self, "_cardputer_fds", ()))
                        if ch is not None:
                            self._pending.append(("CHAR", ch))
                    continue
                mapped = NAV_MAP.get(code)
                if mapped:
                    self._pending.append(("KEY", mapped))
        if self._pending:
            return self._pending.pop(0)
        fired = self.esc_tracker.tick()
        if fired:
            return ("KEY", fired)
        return None

    def has_pending(self, text_mode: bool = False) -> bool:
        """Check for queued input without consuming it; ignore releases and sync events."""
        if self._pending or self.esc_tracker.is_holding:
            return True
        ev = self.read_event(timeout=0, text_mode=text_mode)
        if ev is not None:
            self._pending.insert(0, ev)
            return True
        return self.esc_tracker.is_holding

    def close(self) -> None:
        for fd in self.fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self.fds.clear()
