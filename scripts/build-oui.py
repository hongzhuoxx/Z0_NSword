#!/usr/bin/env python3
"""Build the offline, memory-mappable IEEE MA-L/MA-M/MA-S vendor database.

Usage:
  python3 scripts/build-oui.py                 # download official IEEE CSVs
  python3 scripts/build-oui.py --input-dir DIR # use oui.csv, mam.csv, oui36.csv
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import re
import struct
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = [
    # Most specific assignments first.
    ("MA-S", 9, "https://standards-oui.ieee.org/oui36/oui36.csv", "oui36.csv"),
    ("MA-M", 7, "https://standards-oui.ieee.org/oui28/mam.csv", "mam.csv"),
    ("MA-L", 6, "https://standards-oui.ieee.org/oui/oui.csv", "oui.csv"),
]
MAGIC = b"NSOUI001"
HEADER = struct.Struct("<8s4I")


def key_bytes(width: int) -> int:
    return (width + 1) // 2


# Matched against the beginning of normalized official organization names.
ALIASES = [
    (r"apple(,| inc|$)", "Apple"),
    (r"espressif\b", "Espressif"),
    (r"(huawei technologies|huawei device)\b", "Huawei"),
    (r"(xiaomi communications|beijing xiaomi mobile|xiaomi inc)\b", "Xiaomi"),
    (r"samsung electronics\b", "Samsung"),
    (r"tp-?link\b", "TP-Link"),
    (r"intel corporate\b|intel corporation\b", "Intel"),
    (r"asustek\b|asus\b", "ASUS"),
    (r"dell\b", "Dell"),
    (r"ubiquiti\b", "Ubiquiti"),
    (r"hewlett packard enterprise\b|hewlett-packard enterprise\b", "HPE"),
    (r"hewlett[- ]packard\b|hp inc\b", "HP"),
    (r"lenovo\b", "Lenovo"),
    (r"netgear\b", "NETGEAR"),
    (r"routerboard\.com\b|mikrotik", "MikroTik"),
    (r"hangzhou hikvision\b|hikvision\b", "Hikvision"),
    (r"zhejiang dahua\b|dahua technology\b", "Dahua"),
    (r"synology\b", "Synology"),
    (r"qnap\b", "QNAP"),
    (r"tuya\b", "Tuya"),
    (r"lumi united technology\b", "Lumi/Aqara"),
    (r"new h3c\b|hangzhou h3c\b|h3c\b", "H3C"),
    (r"raspberry pi\b", "Raspberry Pi"),
    (r"(guangdong )?oppo\b", "OPPO"),
    (r"vivo mobile\b", "vivo"),
    (r"oneplus\b", "OnePlus"),
    (r"microsoft corporation\b", "Microsoft"),
    (r"google(,| inc| llc|$)", "Google"),
    (r"amazon technologies\b", "Amazon"),
    (r"sony corporation\b", "Sony"),
    (r"nintendo\b", "Nintendo"),
    (r"lg electronics\b", "LG"),
    (r"canon\b", "Canon"),
    (r"seiko epson\b|epson\b", "Epson"),
    (r"brother industries\b", "Brother"),
    (r"sonos\b", "Sonos"),
    (r"vmware\b", "VMware"),
    (r"realtek\b", "Realtek"),
    (r"zte corporation\b", "ZTE"),
    (r"cisco systems\b", "Cisco"),
    (r"philips lighting\b|signify\b", "Philips Hue"),
    (r"(shenzhen )?tenda\b", "Tenda"),
    (r"(fujian )?ruijie\b", "Ruijie"),
    (r"bambu lab\b|shenzhen bambu\b", "Bambu Lab"),
    (r"axis communications\b", "Axis"),
    (r"d-link\b", "D-Link"),
    (r"zyxel\b", "Zyxel"),
]
ALIAS_RE = [(re.compile(p), n) for p, n in ALIASES]

SUFFIX = re.compile(
    r"(?:[\s,，.、&-]+|\s*&\s*)?"
    r"(?:\b(?:co|company|corp|corporation|corporate|inc|incorporated|ltd|limited|llc|l\.l\.c|gmbh|ag|s\.a|sa|sas|s\.p\.a|spa|bv|b\.v|plc|pte|pty|oy|oyj|ab|as|a/s|kk|k\.k|srl|s\.r\.l|nv|kg|mbh|sdn|bhd)\b)"
    r"[\s,，.]*$",
    re.IGNORECASE,
)


def short_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name or name.lower() in ("ieee registration authority",):
        return ""
    if name.lower() == "private":
        return "未公开厂商"
    low = name.lower()
    for pattern, alias in ALIAS_RE:
        if pattern.match(low):
            return alias
    prev = None
    while prev != name:
        prev = name
        m = SUFFIX.search(name)
        if m and m.start() > 0:
            # Require a separator before the suffix so names ending in e.g. "Visa" stay intact.
            if m.start() == 0:
                break
            candidate = name[: m.start()].rstrip(" ,，.-&、")
            if candidate:
                name = candidate
    return name.rstrip(" ,，") or " ".join(raw.split())


def build(input_dir: Path | None, output: Path) -> None:
    tables: list[dict[int, list[str]]] = []
    for reg, width, url, filename in SOURCES:
        if input_dir:
            raw = (input_dir / filename).read_bytes()
        else:
            req = urllib.request.Request(url, headers={"User-Agent": "Z0_NetSword-OUI-builder"})
            with urllib.request.urlopen(req, timeout=90) as resp:
                raw = resp.read()
        table: dict[int, list[str]] = {}
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
        count = 0
        for row in reader:
            assignment = row["Assignment"].strip().upper()
            if row["Registry"].strip() != reg or len(assignment) != width:
                raise ValueError(f"Unexpected {reg} row: {row}")
            key = int(assignment, 16)
            count += 1
            name = short_name(row["Organization Name"])
            names = table.setdefault(key, [])
            if name and name not in names:
                names.append(name)
        if not count:
            raise ValueError(f"Empty registry: {reg}")
        table = {k: v for k, v in table.items() if v}
        tables.append(table)
        print(f"{reg}: {count} rows, {len(table)} indexed prefixes, sha256={hashlib.sha256(raw).hexdigest()}")

    vendors = sorted({ " / ".join(v) for t in tables for v in t.values() })
    if len(vendors) > 65536:
        raise ValueError("Too many vendors for 16-bit indexes")
    ids = {v: i for i, v in enumerate(vendors)}
    out = bytearray(HEADER.pack(MAGIC, *(len(t) for t in tables), len(vendors)))
    for (_, width, _, _), table in zip(SOURCES, tables):
        size = key_bytes(width)
        for key in sorted(table):
            out += key.to_bytes(size, "big")
            out += struct.pack("<H", ids[" / ".join(table[key])])
    blob = bytearray()
    offsets = [0]
    for v in vendors:
        blob += v.encode("utf-8")
        offsets.append(len(blob))
    for off in offsets:
        out += off.to_bytes(3, "little")
    out += blob
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_suffix(output.suffix + ".tmp")
    tmp.write_bytes(out)
    tmp.chmod(0o644)
    tmp.replace(output)
    print(f"Wrote {output}: {len(out)} bytes, {len(vendors)} vendor names")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input-dir", type=Path)
    ap.add_argument("--output", type=Path, default=ROOT / "assets" / "oui.bin")
    args = ap.parse_args()
    build(args.input_dir, args.output)


if __name__ == "__main__":
    main()
