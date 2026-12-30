"""Direct Linux framebuffer (/dev/fb0) writer with automatic geometry and pixel-format detection."""

from __future__ import annotations

import array
import fcntl
import mmap
import os
import struct
from typing import Any

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602


class Framebuffer:
    def __init__(self, device: str = "/dev/fb0") -> None:
        self.device = device
        self.fd = os.open(device, os.O_RDWR)
        self.width = 320
        self.height = 170
        self.bpp = 16
        self.line_length = 320 * 2
        self.r_off, self.r_len = 11, 5
        self.g_off, self.g_len = 5, 6
        self.b_off, self.b_len = 0, 5
        self._mm: mmap.mmap | None = None
        self._detect()

    def _detect(self) -> None:
        vinfo = bytearray(160)
        fcntl.ioctl(self.fd, FBIOGET_VSCREENINFO, vinfo)
        # xres, yres, xres_virtual, yres_virtual, xoffset, yoffset, bits_per_pixel, grayscale
        xres, yres, _, _, _, _, bpp, _ = struct.unpack_from("<8I", vinfo, 0)
        # fb_bitfield red (offset, length, msb_right) at byte 32, green at 44, blue at 56
        r_off, r_len, _ = struct.unpack_from("<3I", vinfo, 32)
        g_off, g_len, _ = struct.unpack_from("<3I", vinfo, 44)
        b_off, b_len, _ = struct.unpack_from("<3I", vinfo, 56)

        finfo = bytearray(80)
        fcntl.ioctl(self.fd, FBIOGET_FSCREENINFO, finfo)
        # On 64-bit Linux: char id[16], ulong smem_start (8), u32 smem_len (4), u32 type (4),
        # u32 type_aux (4), u32 visual (4), u16 xpanstep, u16 ypanstep, u16 ywrapstep, pad(2), u32 line_length
        # Read line_length safely from sysfs first, fallback to finfo
        stride = 0
        try:
            with open("/sys/class/graphics/fb0/stride", "r", encoding="utf-8") as f:
                stride = int(f.read().strip())
        except Exception:
            try:
                stride = struct.unpack_from("<I", finfo, 48)[0]
            except Exception:
                stride = 0

        self.width = int(xres) or 320
        self.height = int(yres) or 170
        self.bpp = int(bpp) or 16
        self.r_off, self.r_len = int(r_off), int(r_len)
        self.g_off, self.g_len = int(g_off), int(g_len)
        self.b_off, self.b_len = int(b_off), int(b_len)
        self.line_length = stride if stride >= self.width * (self.bpp // 8) else self.width * (self.bpp // 8)
        self.fb_size = self.line_length * self.height
        try:
            self._mm = mmap.mmap(self.fd, self.fb_size, mmap.MAP_SHARED, mmap.PROT_WRITE | mmap.PROT_READ, offset=0)
        except Exception:
            self._mm = None

    def blit_pil(self, img: Any) -> None:
        """Write a PIL.Image (RGB) directly to /dev/fb0."""
        rgb = img.convert("RGB")
        if rgb.size != (self.width, self.height):
            rgb = rgb.resize((self.width, self.height))

        raw = rgb.tobytes()
        bytes_per_px = self.bpp // 8
        row_bytes = self.width * bytes_per_px
        pad = self.line_length - row_bytes

        if self.bpp == 16:
            # Fast RGB888 -> RGB565 conversion using Pillow channel operations.
            from PIL import Image, ImageChops
            import sys
            red, green, blue = rgb.split()
            if self.b_off > self.r_off:
                red, blue = blue, red
            low = ImageChops.add(
                green.point([((v >> 2) & 0x07) << 5 for v in range(256)]),
                blue.point([v >> 3 for v in range(256)]),
            )
            high = ImageChops.add(
                red.point([v & 0xF8 for v in range(256)]),
                green.point([v >> 5 for v in range(256)]),
            )
            if sys.byteorder == "big":
                low, high = high, low
            packed = Image.merge("LA", (low, high)).tobytes()
            if pad == 0:
                buf = packed
            else:
                out = bytearray(self.fb_size)
                for y in range(self.height):
                    src = y * row_bytes
                    dst = y * self.line_length
                    out[dst:dst + row_bytes] = packed[src:src + row_bytes]
                buf = bytes(out)
        elif self.bpp == 32:
            # 32-bit XRGB8888 or XBGR8888
            rgba = rgb.convert("RGBA")
            r_ch, g_ch, b_ch, a_ch = rgba.split()
            from PIL import Image
            if self.b_off == 0 and self.r_off == 16:
                packed = Image.merge("RGBA", (b_ch, g_ch, r_ch, a_ch)).tobytes()
            else:
                packed = rgba.tobytes()
            if pad == 0:
                buf = packed
            else:
                out = bytearray(self.fb_size)
                for y in range(self.height):
                    s = y * row_bytes
                    d = y * self.line_length
                    out[d : d + row_bytes] = packed[s : s + row_bytes]
                buf = bytes(out)
        else:
            # 24-bit RGB888 / BGR888
            if self.b_off == 0 and self.r_off == 16:
                r_ch, g_ch, b_ch = rgb.split()
                from PIL import Image
                packed = Image.merge("RGB", (b_ch, g_ch, r_ch)).tobytes()
            else:
                packed = raw
            if pad == 0:
                buf = packed
            else:
                out = bytearray(self.fb_size)
                for y in range(self.height):
                    s = y * row_bytes
                    d = y * self.line_length
                    out[d : d + row_bytes] = packed[s : s + row_bytes]
                buf = bytes(out)

        if self._mm is not None:
            self._mm.seek(0)
            self._mm.write(buf)
        else:
            os.lseek(self.fd, 0, os.SEEK_SET)
            os.write(self.fd, buf)

    def close(self) -> None:
        if self._mm is not None:
            try:
                self._mm.close()
            except Exception:
                pass
            self._mm = None
        if self.fd >= 0:
            try:
                os.close(self.fd)
            except Exception:
                pass
            self.fd = -1
