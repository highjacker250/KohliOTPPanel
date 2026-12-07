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
from urllib.parse import parse_qs, urlparse

import aiohttp

FB_REQUEST_TIMEOUT = 10
FB_RETRY_MAX = 2
FB_RETRY_BACKOFF = 0.8


def split_firebase_url_and_auth(
    url: str,
    explicit_auth: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Validate and split a Firebase RTDB URL and optional ?auth= secret."""
    if not url or not isinstance(url, str):
        return None, None
    raw = url.strip()
    fb_auth = str(explicit_auth).strip() if explicit_auth and str(explicit_auth).strip() != "None" else None
    if "?" in raw:
        parsed = urlparse(raw)
        qs = parse_qs(parsed.query)
        if not fb_auth and qs.get("auth"):
            fb_auth = str(qs["auth"][0]).strip() or None
        raw = f"{parsed.scheme}://{parsed.netloc}{parsed.path}" if parsed.scheme else raw.split("?", 1)[0]
    u = raw.strip()
    if not u.startswith("https://"):
        return None, None
    if "firebaseio.com" not in u and "firebasedatabase.app" not in u:
        return None, None
    u = u.rstrip("/")
    while u.endswith(".json"):
        u = u[:-5].rstrip("/")
    return u, fb_auth


def normalize_firebase_url(url: str) -> Optional[str]:
    """Validate and normalize a Firebase Realtime Database root URL."""
    clean, _ = split_firebase_url_and_auth(url)
    return clean


def _build_endpoint(base_url: str, path: str = "", auth: Optional[str] = None) -> str:
    base = base_url.rstrip("/")
    p = path.strip("/")
    ep = f"{base}/{p}/.json" if p else f"{base}/.json"
    if auth and str(auth).strip() and str(auth) != "None":
        ep = f"{ep}?auth={auth}"
    return ep


def _device_name(info: dict, cid: str) -> str:
    for key in ("modelName", "model", "deviceName", "name", "displayName", "device", "phoneName"):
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
    if not raw and isinstance(info.get("sims"), list):
        for sim in info["sims"]:
            if isinstance(sim, dict) and (sim.get("phoneNumber") or sim.get("number")):
                raw = sim.get("phoneNumber") or sim.get("number")
                break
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


def _valid_device_entries(node_data: Any) -> Dict[str, dict]:
    """Filter out non-dict items and synthetic 'commands' keys from Firebase device nodes."""
    if not isinstance(node_data, dict):
        return {}
    out: Dict[str, dict] = {}
    for cid, info in node_data.items():
        cid_str = str(cid).strip()
        if not cid_str or cid_str == "commands" or not isinstance(info, dict):
            continue
        out[cid_str] = info
    return out


async def probe_firebase_panel(fb_url: str, auth: Optional[str] = None) -> Dict[str, Any]:
    """Verify a Firebase URL has readable clients/devices metadata without accessing messages."""
    clean, fb_auth = split_firebase_url_and_auth(fb_url, auth)
    if not clean:
        return {"ok": False, "error": "Invalid HTTPS Firebase Realtime Database URL."}
    async with aiohttp.ClientSession() as session:
        merged: Dict[str, dict] = {}
        nodes_found: List[str] = []
        last_status = ""
        for node in ("devices", "clients"):
            data, status = await _fetch_json_with_retry(
                session,
                _build_endpoint(clean, node, auth=fb_auth),
                retries=1,
            )
            last_status = status
            valid = _valid_device_entries(data)
            if status == "SUCCESS" and valid:
                nodes_found.append(node)
                for cid_str, info in valid.items():
                    merged.setdefault(cid_str, info)
        if merged:
            online = sum(1 for v in merged.values() if _parse_online_flag(v))
            offline = sum(1 for v in merged.values() if not _parse_online_flag(v))
            return {
                "ok": True,
                "url": clean,
                "node": "+".join(nodes_found),
                "total": len(merged),
                "online": online,
                "offline": offline,
            }
        if last_status == "ACCESS_DENIED":
            return {"ok": False, "error": "Permission denied — provide Firebase auth secret."}
        return {"ok": False, "error": "Firebase database has no readable clients/devices node."}


async def _fetch_panel_clients(
    fb_url: str,
    fb_tag: str,
    *,
    auth: Optional[str] = None,
    session: Optional[aiohttp.ClientSession] = None,
) -> Tuple[str, Dict[str, dict], int, int]:
    owns_session = session is None
    if owns_session:
        session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=FB_REQUEST_TIMEOUT))
    try:
        clients, st = await _fetch_json_with_retry(
            session, _build_endpoint(fb_url, "clients", auth=auth)
        )
        raw_merged = _valid_device_entries(clients) if st == "SUCCESS" else {}
        if not raw_merged:
            devices_node, st_dev = await _fetch_json_with_retry(
                session, _build_endpoint(fb_url, "devices", auth=auth)
            )
            if st_dev == "SUCCESS":
                raw_merged = _valid_device_entries(devices_node)
        if not raw_merged:
            return fb_tag, {}, 0, 0

        online_count = 0
        offline_count = 0
        devices: Dict[str, dict] = {}
        for cid_str, info in raw_merged.items():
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
                    "displayName",
                    "device",
                    "network",
                    "networkName",
                    "operator",
                    "operatorName",
                    "simOperator",
                    "android",
                    "androidVersion",
                    "androidRelease",
                    "os",
                    "osVersion",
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
    fb_list: List[Tuple[str, str, Optional[str]]] = []
    seen_urls: set = set()
    for idx, item in enumerate(fb_entries or []):
        if isinstance(item, dict) and item.get("url"):
            clean_url, inline_auth = split_firebase_url_and_auth(
                str(item["url"]),
                item.get("auth"),
            )
            url = clean_url or str(item["url"]).strip().rstrip("/")
            if url in seen_urls:
                continue
            seen_urls.add(url)
            tag = str(item.get("tag") or f"FB{idx + 1}")
            fb_list.append((url, tag, inline_auth or item.get("auth")))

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
            *[
                _fetch_panel_clients(url, tag, auth=fb_auth, session=shared_session)
                for url, tag, fb_auth in fb_list
            ],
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
