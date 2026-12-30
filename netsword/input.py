"""Linux evdev keyboard reader for Cardputer Zero 46-key keyboard + USB keyboards."""

from __future__ import annotations

import glob
import os
import select
import struct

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
    KEY_ESC: "ESC", KEY_BACKSPACE: "BACK",
    KEY_SPACE: "SPACE", KEY_TAB: "TAB",
    KEY_1: "1", KEY_2: "2", KEY_3: "3", KEY_4: "4", KEY_5: "5", KEY_6: "6", KEY_7: "7",
    KEY_R: "R", KEY_P: "P", KEY_O: "O", KEY_H: "H", KEY_I: "I",
    KEY_S: "S", KEY_T: "T", KEY_E: "E", KEY_M: "M", KEY_D: "D", KEY_A: "A",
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
    KEY_L: ("l", "L"), KEY_SEMICOLON: (";", ":"), KEY_APOSTROPHE: ("'" , '"'),
    KEY_GRAVE: ("`", "~"), KEY_BACKSLASH: ("\\", "|"),
    KEY_Z: ("z", "Z"), KEY_X: ("x", "X"), KEY_C: ("c", "C"), KEY_V: ("v", "V"),
    KEY_B: ("b", "B"), KEY_N: ("n", "N"), KEY_M: ("m", "M"),
    KEY_COMMA: (",", "<"), KEY_DOT: (".", ">"), KEY_SLASH: ("/", "?"),
    KEY_SPACE: (" ", " "),
}

class KeyboardInput:
    def __init__(self) -> None:
        self.fds: list[int] = []
        self._ctrl_down = False
        self._shift_down = False
        self._open_devices()

    def _open_devices(self) -> None:
        for path in sorted(glob.glob("/dev/input/event*")):
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                self.fds.append(fd)
            except OSError:
                continue

    def read_event(self, timeout: float = 0.2, text_mode: bool = False) -> tuple[str, str] | None:
        if not self.fds:
            return None
        rlist, _, _ = select.select(self.fds, [], [], timeout)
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
                if value not in (1, 2):
                    continue
                if self._ctrl_down and code == KEY_Q:
                    return ("KEY", "QUIT")
                if text_mode:
                    if code in (KEY_ENTER, KEY_KPENTER):
                        return ("KEY", "ENTER")
                    if code == KEY_ESC:
                        return ("KEY", "ESC")
                    if code in (KEY_BACKSPACE, KEY_DELETE):
                        return ("KEY", "BACKSPACE")
                    if code == KEY_UP:
                        return ("KEY", "UP")
                    if code == KEY_DOWN:
                        return ("KEY", "DOWN")
                    if code == KEY_LEFT:
                        return ("KEY", "LEFT")
                    if code == KEY_RIGHT:
                        return ("KEY", "RIGHT")
                    if code == KEY_TAB:
                        return ("KEY", "TAB")
                    if code in CHAR_MAP:
                        ch = CHAR_MAP[code][1 if self._shift_down else 0]
                        return ("CHAR", ch)
                    continue
                mapped = NAV_MAP.get(code)
                if mapped:
                    return ("KEY", mapped)
        return None

    def close(self) -> None:
        for fd in self.fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self.fds.clear()
