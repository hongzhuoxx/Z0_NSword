"""Compact offline MAC OUI vendor lookup with randomized-MAC detection."""

from __future__ import annotations

import mmap
import re
import struct
import threading
from pathlib import Path

PRIVATE_MAC_LABEL = "随机MAC（隐私地址）"
_MAGIC = b"NSOUI001"
_HEADER = struct.Struct("<8s4I")
# (prefix hex digits, stored key bytes), most specific first: MA-S, MA-M, MA-L
_KINDS = ((9, 5), (7, 4), (6, 3))
_MAC_RE = re.compile(r"(?:[0-9A-Fa-f]{12}|[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}|[0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5}|[0-9A-Fa-f]{4}(?:\.[0-9A-Fa-f]{4}){2})")

_DB: "VendorDB | None" = None
_LOADED = False
_LOCK = threading.Lock()


class VendorDB:
    """Sorted binary tables searched directly in a read-only memory map."""

    def __init__(self, path: Path):
        with open(path, "rb") as f:
            mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            magic, s, m, l, vendors = _HEADER.unpack_from(mm, 0)
            if magic != _MAGIC:
                raise ValueError("Invalid OUI database")
            self.counts = {"MA-S": s, "MA-M": m, "MA-L": l}
            self.vendor_count = vendors
            self.tables = []
            pos = _HEADER.size
            for count, (width, size) in zip((s, m, l), _KINDS):
                self.tables.append((pos, count, width, size))
                pos += count * (size + 2)
            self.index = pos
            self.strings = pos + (vendors + 1) * 3
            if self.strings > len(mm):
                raise ValueError("Truncated OUI database")
            end = int.from_bytes(mm[self.index + vendors * 3 : self.strings], "little")
            if self.strings + end != len(mm):
                raise ValueError("Invalid OUI database length")
            if hasattr(mm, "madvise") and hasattr(mmap, "MADV_RANDOM"):
                try:
                    mm.madvise(mmap.MADV_RANDOM)
                except (OSError, ValueError):
                    pass
            self.mm = mm
        except Exception:
            mm.close()
            raise

    def lookup(self, cleaned: str) -> str:
        mm = self.mm
        for start, count, width, size in self.tables:
            if len(cleaned) < width:
                continue
            key = int(cleaned[:width], 16).to_bytes(size, "big")
            stride = size + 2
            lo, hi = 0, count - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                off = start + mid * stride
                current = mm[off : off + size]
                if current < key:
                    lo = mid + 1
                elif current > key:
                    hi = mid - 1
                else:
                    vid = mm[off + size] | (mm[off + size + 1] << 8)
                    if vid >= self.vendor_count:
                        return ""
                    p = self.index + vid * 3
                    a = int.from_bytes(mm[p : p + 3], "little")
                    b = int.from_bytes(mm[p + 3 : p + 6], "little")
                    return mm[self.strings + a : self.strings + b].decode("utf-8", errors="replace")
        return ""


def _get_db() -> VendorDB | None:
    global _DB, _LOADED
    if _LOADED:
        return _DB
    with _LOCK:
        if not _LOADED:
            repo_root = Path(__file__).resolve().parent.parent
            candidates = [
                repo_root / "assets" / "oui.bin",
                Path("/usr/share/netsword/oui.bin"),
            ]
            for p in candidates:
                if p.exists():
                    try:
                        _DB = VendorDB(p)
                        break
                    except (OSError, ValueError, struct.error):
                        continue
            _LOADED = True
    return _DB


def normalize_mac(mac: str) -> str:
    cleaned = "".join(c for c in mac.strip().upper() if c in "0123456789ABCDEF")
    if len(cleaned) != 12:
        return mac.strip().lower()
    return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2)).lower()


def is_randomized_mac(mac: str) -> bool:
    """Unicast locally administered addresses: second hex digit is 2, 6, A or E."""
    if not mac:
        return False
    value = mac.strip()
    if not _MAC_RE.fullmatch(value):
        return False
    return value[1].upper() in "26AE"


def lookup_vendor(mac: str) -> str:
    if not mac:
        return "未知厂商"
    value = mac.strip().upper()
    if _MAC_RE.fullmatch(value):
        cleaned = value.replace(":", "").replace("-", "").replace(".", "")
    elif len(value) in (6, 7, 9) and all(c in "0123456789ABCDEF" for c in value):
        # Preserve support for looking up a bare prefix.
        cleaned = value
    else:
        return "未知厂商"
    if cleaned[1] in "26AE":
        return PRIVATE_MAC_LABEL
    db = _get_db()
    if db is not None:
        vendor = db.lookup(cleaned)
        if vendor:
            return vendor
    return "未知厂商"
