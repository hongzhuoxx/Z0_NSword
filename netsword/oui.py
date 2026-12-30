"""Compact offline MAC OUI vendor lookup with randomized-MAC detection."""

from __future__ import annotations

import json
from pathlib import Path

_OUI_CACHE: dict[str, str] | None = None


def _load_oui_table() -> dict[str, str]:
    global _OUI_CACHE
    if _OUI_CACHE is not None:
        return _OUI_CACHE
    repo_root = Path(__file__).resolve().parent.parent
    candidates = [
        Path("/usr/share/netsword/oui_compact.json"),
        repo_root / "assets" / "oui_compact.json",
    ]
    for p in candidates:
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    _OUI_CACHE = {k.upper(): str(v) for k, v in data.items()}
                    return _OUI_CACHE
            except Exception:
                pass
    _OUI_CACHE = {}
    return _OUI_CACHE


def normalize_mac(mac: str) -> str:
    cleaned = "".join(c for c in mac.strip().upper() if c in "0123456789ABCDEF")
    if len(cleaned) != 12:
        return mac.strip().lower()
    return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2)).lower()


def is_randomized_mac(mac: str) -> bool:
    cleaned = "".join(c for c in mac.strip().upper() if c in "0123456789ABCDEF")
    if len(cleaned) < 2:
        return False
    first_byte = int(cleaned[:2], 16)
    return bool(first_byte & 0x02) and not bool(first_byte & 0x01)


def lookup_vendor(mac: str) -> str:
    if not mac:
        return "未知厂商"
    cleaned = "".join(c for c in mac.strip().upper() if c in "0123456789ABCDEF")
    if len(cleaned) < 6:
        return "未知厂商"
    prefix = cleaned[:6]
    table = _load_oui_table()
    vendor = table.get(prefix)
    if vendor:
        return vendor
    if is_randomized_mac(mac):
        return "随机MAC(隐私)"
    return "未知厂商"
