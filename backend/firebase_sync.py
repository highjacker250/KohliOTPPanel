"""Safe Firebase device metadata synchronization (no private SMS interception)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Dict, List, Tuple

import aiohttp

FB_REQUEST_TIMEOUT = 10


def _build_endpoint(base_url: str, path: str = "") -> str:
    base = base_url.rstrip("/")
    p = path.strip("/")
    return f"{base}/{p}/.json" if p else f"{base}/.json"


def _device_name(info: dict, cid: str) -> str:
    for key in ("modelName", "model", "deviceName", "name"):
        val = info.get(key)
        if val and str(val).strip() and str(val).strip() != "-":
            return str(val).strip()
    return cid


def _clean_phone(info: dict) -> str:
    raw = (
        info.get("mobNo")
        or info.get("mob_no")
        or info.get("mobile")
        or info.get("phoneNumber")
        or info.get("phone")
        or ""
    )
    digits = "".join(ch for ch in str(raw) if ch.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits if len(digits) == 10 and digits[0] in "6789" else ""


async def _fetch_json(session: aiohttp.ClientSession, url: str) -> Any:
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=FB_REQUEST_TIMEOUT)) as resp:
            if resp.status != 200:
                return None
            return await resp.json(content_type=None)
    except Exception:
        return None


async def _fetch_panel_clients(fb_url: str, fb_tag: str) -> Tuple[str, Dict[str, dict], int, int]:
    async with aiohttp.ClientSession() as session:
        clients = await _fetch_json(session, _build_endpoint(fb_url, "clients"))
        if not isinstance(clients, dict) or not clients:
            clients = await _fetch_json(session, _build_endpoint(fb_url, "devices"))
        if not isinstance(clients, dict):
            return fb_tag, {}, 0, 0

        online_count = 0
        offline_count = 0
        devices: Dict[str, dict] = {}
        for cid, info in clients.items():
            if not isinstance(info, dict):
                continue
            is_online = info.get("status") is True
            if is_online:
                online_count += 1
            else:
                offline_count += 1
            # Only copy non-SMS hardware/status metadata
            safe_raw = {
                k: info.get(k)
                for k in (
                    "modelName",
                    "model",
                    "deviceName",
                    "name",
                    "network",
                    "operator",
                    "android",
                    "androidVersion",
                    "os",
                    "battery",
                    "batteryLevel",
                    "status",
                    "consent",
                    "enrolled",
                )
                if k in info
            }
            key = f"{fb_tag}|{cid}"
            devices[key] = {
                "name": _device_name(info, str(cid)),
                "phone": _clean_phone(info),
                "raw": safe_raw,
                "online": is_online,
                "fb_url": fb_url,
                "fb_tag": fb_tag,
                "real_cid": str(cid),
            }
        return fb_tag, devices, online_count, offline_count


async def refresh_firebase_metadata(fb_entries: List[dict]) -> Dict[str, Any]:
    """Refresh device counts & hardware status across configured Firebase panels."""
    fb_list: List[Tuple[str, str]] = []
    for idx, item in enumerate(fb_entries or []):
        if isinstance(item, dict) and item.get("url"):
            url = str(item["url"]).strip().rstrip("/")
            tag = str(item.get("tag") or f"FB{idx + 1}")
            fb_list.append((url, tag))

    if not fb_list:
        return {
            "devices": {},
            "online_count": 0,
            "raw_online_count": 0,
            "offline_count": 0,
            "per_fb": {},
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    results = await asyncio.gather(
        *[_fetch_panel_clients(url, tag) for url, tag in fb_list],
        return_exceptions=True,
    )
    merged_devices: Dict[str, dict] = {}
    per_fb: Dict[str, dict] = {}
    total_online = 0
    total_offline = 0
    for res in results:
        if isinstance(res, Exception) or not isinstance(res, tuple):
            continue
        tag, devs, on_cnt, off_cnt = res
        per_fb[tag] = {"online": on_cnt, "offline": off_cnt}
        total_online += on_cnt
        total_offline += off_cnt
        for k, v in devs.items():
            merged_devices[k] = v

    return {
        "devices": merged_devices,
        "online_count": sum(1 for d in merged_devices.values() if d.get("online")),
        "raw_online_count": total_online,
        "offline_count": total_offline,
        "per_fb": per_fb,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
