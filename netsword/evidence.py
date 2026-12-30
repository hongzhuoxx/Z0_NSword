"""Persistent identification evidence shared across LAN scans."""

from __future__ import annotations

import time
from typing import Any

from .oui import is_randomized_mac, normalize_mac

MAX_ENTRIES = 1000
STABLE_TTL_S = 30 * 24 * 3600
MAX_SERVICES = 64


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def evidence_key(ip: str, mac: str, now: float) -> str:
    mac = normalize_mac(mac or "")
    if not mac or mac == "00:00:00:00:00:00":
        return f"ip:{_day(now)}:{ip}"
    if is_randomized_mac(mac):
        return f"private:{_day(now)}:{ip}"
    return f"mac:{mac}"


def _expired(key: str, seen: float, now: float) -> bool:
    if key.startswith(("private:", "ip:")):
        return key.split(":", 2)[1] != _day(now)
    return now - seen > STABLE_TTL_S


def _is_ssdp(service: str) -> bool:
    low = service.lower()
    return low.startswith(("urn:", "upnp:", "uuid:", "ssdp:", "http://schemas"))


def _gateway(service: str) -> bool:
    low = service.lower()
    return any(k in low for k in ("internetgatewaydevice", "wanipconnection", "wanpppconnection"))


def order_services(services: list[str], limit: int | None = None) -> list[str]:
    unique = list(dict.fromkeys(s for s in services if s))
    unique.sort(key=lambda s: not _gateway(s))
    return unique if limit is None else unique[:limit]


def prune(cache: dict[str, Any], now: float) -> None:
    for key in list(cache):
        e = cache[key]
        if not isinstance(e, dict) or _expired(key, float(e.get("updated", 0)), now):
            del cache[key]
            continue
        for group in ("mdns_services", "ssdp_services"):
            values = e.get(group, {})
            if not isinstance(values, dict):
                e[group] = {}
                continue
            e[group] = {s: ts for s, ts in values.items() if not _expired(key, float(ts), now)}
        for field in ("hostname", "ssdp_server", "ssdp_location"):
            if e.get(field) and _expired(key, float(e.get(field + "_seen", e.get("updated", 0))), now):
                e[field] = ""
                if field == "hostname":
                    e["hostname_source"] = ""
    if len(cache) > MAX_ENTRIES:
        oldest = sorted(cache, key=lambda k: float(cache[k].get("updated", 0)))
        for key in oldest[: len(cache) - MAX_ENTRIES]:
            del cache[key]


def merge_evidence(cache: dict[str, Any], ip: str, mac: str, fresh: dict[str, Any], now: float) -> dict[str, Any]:
    """Merge fresh observations into the cache. Fresh values override historical ones."""
    key = evidence_key(ip, mac, now)
    old = dict(cache.get(key) or {})
    if old and _expired(key, float(old.get("updated", 0)), now):
        old = {}

    new: dict[str, Any] = {"updated": now}
    historical: list[str] = []

    for field in ("hostname", "ssdp_server", "ssdp_location"):
        value = fresh.get(field) or ""
        if value:
            new[field] = value
            new[field + "_seen"] = now
            if field == "hostname":
                new["hostname_source"] = fresh.get("hostname_source") or ""
        elif old.get(field) and not _expired(key, float(old.get(field + "_seen", old.get("updated", 0))), now):
            new[field] = old[field]
            new[field + "_seen"] = old.get(field + "_seen", old.get("updated", now))
            if field == "hostname":
                new["hostname_source"] = old.get("hostname_source") or ""
            historical.append(field)
        else:
            new[field] = ""
            if field == "hostname":
                new["hostname_source"] = ""

    for group in ("mdns_services", "ssdp_services"):
        values: dict[str, float] = {}
        for s in fresh.get(group) or []:
            if s:
                values[s] = now
        previous = old.get(group) or {}
        added = False
        for s, ts in sorted(previous.items(), key=lambda item: float(item[1]), reverse=True):
            if s in values or _expired(key, float(ts), now):
                continue
            values[s] = ts
            added = True
        ordered = order_services(list(values))
        # Keep fresh services before historical ones unless historical evidence identifies a gateway.
        ordered.sort(key=lambda s: (not _gateway(s), values[s] != now))
        retained = ordered[:MAX_SERVICES]
        new[group] = {s: values[s] for s in retained}
        if added and any(values[s] != now for s in retained):
            historical.append(group)

    has_fresh = any(bool(fresh.get(f)) for f in (
        "hostname", "ssdp_server", "ssdp_location", "mdns_services", "ssdp_services"
    ))
    if not has_fresh and old:
        new["updated"] = old.get("updated", now)
    if has_fresh or old:
        cache[key] = new

    return {
        "hostname": new["hostname"],
        "hostname_source": new.get("hostname_source", ""),
        "services": order_services(list(new["mdns_services"]) + list(new["ssdp_services"])),
        "ssdp_server": new["ssdp_server"],
        "ssdp_location": new["ssdp_location"],
        "historical": historical,
    }


def legacy_evidence(d: dict[str, Any]) -> dict[str, Any]:
    services = [s for s in (d.get("services") or []) if isinstance(s, str)]
    return {
        "hostname": d.get("hostname") or "",
        "hostname_source": d.get("hostname_source") or ("legacy" if d.get("hostname") else ""),
        "mdns_services": [s for s in services if not _is_ssdp(s)],
        "ssdp_services": [s for s in services if _is_ssdp(s)],
        "ssdp_server": d.get("ssdp_server") or "",
        "ssdp_location": d.get("ssdp_location") or "",
    }


def ensure_cache(store: Any, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    cache = store.state.get("device_evidence")
    if not isinstance(cache, dict):
        cache = {}
        for scan in store.scans:
            if not isinstance(scan, dict):
                continue
            try:
                ts = time.mktime(time.strptime(scan.get("timestamp", ""), "%Y-%m-%d %H:%M:%S"))
            except (ValueError, TypeError, OverflowError):
                continue
            for d in scan.get("devices") or []:
                if isinstance(d, dict) and d.get("ip"):
                    merge_evidence(cache, d["ip"], d.get("mac") or "", legacy_evidence(d), ts)
        store.state["device_evidence"] = cache
    prune(cache, now)
    return cache
