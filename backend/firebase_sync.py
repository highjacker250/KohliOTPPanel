"""Safe Firebase device metadata synchronization (no private SMS/OTP collection).

Firebase stores external device hardware/online status nodes (`clients` / `devices`)
for panels registered by administrators. PostgreSQL (via `KohliDatabase`) remains the
single authoritative source of truth for users, consent records, channels, sessions,
and enrolled device visibility.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

FB_REQUEST_TIMEOUT = 10
FB_RETRY_MAX = 2
FB_RETRY_BACKOFF = 0.8


def normalize_firebase_url(url: str) -> Optional[str]:
    """Validate and normalize a Firebase Realtime Database root URL."""
    if not url or not isinstance(url, str):
        return None
    u = url.strip()
    if not u.startswith("https://"):
        return None
    if "firebaseio.com" not in u and "firebasedatabase.app" not in u:
        return None
    u = u.rstrip("/")
    while u.endswith(".json"):
        u = u[:-5].rstrip("/")
    return u


def _build_endpoint(base_url: str, path: str = "") -> str:
    base = base_url.rstrip("/")
    p = path.strip("/")
    return f"{base}/{p}/.json" if p else f"{base}/.json"


def _device_name(info: dict, cid: str) -> str:
    for key in ("modelName", "model", "deviceName", "name", "device"):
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
    return digits if len(digits) >= 10 else ""


def _parse_online_flag(info: dict) -> bool:
    val = info.get("status")
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in {"true", "1", "online", "active"}
    if isinstance(val, (int, float)):
        return val == 1
    return bool(info.get("online") is True)


async def _fetch_json_with_retry(
    session: aiohttp.ClientSession,
    url: str,
    *,
    retries: int = FB_RETRY_MAX,
) -> Tuple[Any, str]:
    """Fetch JSON from Firebase with bounded retry and backoff."""
    last_status = "ERROR"
    for attempt in range(retries + 1):
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=FB_REQUEST_TIMEOUT)) as resp:
                if resp.status in (401, 403):
                    return None, "ACCESS_DENIED"
                if resp.status == 404:
                    return None, "NOT_FOUND"
                if resp.status == 429 or resp.status >= 500:
                    last_status = f"HTTP_{resp.status}"
                    if attempt < retries:
                        await asyncio.sleep(FB_RETRY_BACKOFF * (attempt + 1))
                        continue
                    return None, last_status
                if resp.status != 200:
                    return None, f"HTTP_{resp.status}"
                data = await resp.json(content_type=None)
                return data, "SUCCESS"
        except asyncio.TimeoutError:
            last_status = "TIMEOUT"
            if attempt < retries:
                await asyncio.sleep(FB_RETRY_BACKOFF * (attempt + 1))
                continue
        except aiohttp.ClientError:
            last_status = "CONNECTION_ERROR"
            if attempt < retries:
                await asyncio.sleep(FB_RETRY_BACKOFF * (attempt + 1))
                continue
        except Exception:
            return None, "INVALID_JSON"
    return None, last_status


async def probe_firebase_panel(fb_url: str) -> Dict[str, Any]:
    """Verify a Firebase URL has readable clients/devices metadata without accessing messages."""
    clean = normalize_firebase_url(fb_url)
    if not clean:
        return {"ok": False, "error": "Invalid HTTPS Firebase Realtime Database URL."}
    async with aiohttp.ClientSession() as session:
        for node in ("clients", "devices"):
            data, status = await _fetch_json_with_retry(session, _build_endpoint(clean, node), retries=1)
            if status == "SUCCESS" and isinstance(data, dict) and data:
                online = sum(1 for v in data.values() if isinstance(v, dict) and _parse_online_flag(v))
                offline = sum(1 for v in data.values() if isinstance(v, dict) and not _parse_online_flag(v))
                return {"ok": True, "url": clean, "node": node, "online": online, "offline": offline}
        return {"ok": False, "error": "Firebase database has no readable clients/devices node."}


async def _fetch_panel_clients(
    fb_url: str,
    fb_tag: str,
    *,
    session: Optional[aiohttp.ClientSession] = None,
) -> Tuple[str, Dict[str, dict], int, int]:
    owns_session = session is None
    if owns_session:
        session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=FB_REQUEST_TIMEOUT))
    try:
        clients, st = await _fetch_json_with_retry(session, _build_endpoint(fb_url, "clients"))
        if st != "SUCCESS" or not isinstance(clients, dict) or not clients:
            clients, st = await _fetch_json_with_retry(session, _build_endpoint(fb_url, "devices"))
        if st != "SUCCESS" or not isinstance(clients, dict):
            return fb_tag, {}, 0, 0

        online_count = 0
        offline_count = 0
        devices: Dict[str, dict] = {}
        seen_ids: set = set()
        for cid, info in clients.items():
            cid_str = str(cid).strip()
            if not cid_str or cid_str in seen_ids or not isinstance(info, dict):
                continue
            seen_ids.add(cid_str)
            is_online = _parse_online_flag(info)
            if is_online:
                online_count += 1
            else:
                offline_count += 1
            # Strict whitelist: hardware/status/consent fields only (never private SMS/OTP/passwords)
            safe_raw = {
                k: info.get(k)
                for k in (
                    "modelName",
                    "model",
                    "deviceName",
                    "name",
                    "device",
                    "network",
                    "operator",
                    "android",
                    "androidVersion",
                    "os",
                    "battery",
                    "batteryLevel",
                    "status",
                    "online",
                    "consent",
                    "enrolled",
                )
                if k in info
            }
            key = f"{fb_tag}|{cid_str}"
            devices[key] = {
                "name": _device_name(info, cid_str),
                "phone": _clean_phone(info),
                "raw": safe_raw,
                "online": is_online,
                "fb_url": fb_url,
                "fb_tag": fb_tag,
                "real_cid": cid_str,
            }
        return fb_tag, devices, online_count, offline_count
    finally:
        if owns_session and session is not None:
            await session.close()


async def refresh_firebase_metadata(fb_entries: List[dict]) -> Dict[str, Any]:
    """Refresh device counts & hardware status concurrently using shared connection pooling."""
    t_start = time.monotonic()
    fb_list: List[Tuple[str, str]] = []
    seen_urls: set = set()
    for idx, item in enumerate(fb_entries or []):
        if isinstance(item, dict) and item.get("url"):
            url = str(item["url"]).strip().rstrip("/")
            if url in seen_urls:
                continue
            seen_urls.add(url)
            tag = str(item.get("tag") or f"FB{idx + 1}")
            fb_list.append((url, tag))

    if not fb_list:
        return {
            "devices": {},
            "online_count": 0,
            "raw_online_count": 0,
            "offline_count": 0,
            "per_fb": {},
            "sync_ms": 0,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    connector = aiohttp.TCPConnector(limit=16, ttl_dns_cache=300)
    timeout = aiohttp.ClientTimeout(total=FB_REQUEST_TIMEOUT)
    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as shared_session:
        results = await asyncio.gather(
            *[_fetch_panel_clients(url, tag, session=shared_session) for url, tag in fb_list],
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
        "sync_ms": max(1, int((time.monotonic() - t_start) * 1000)),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
