"""SMS Fetcher — Firebase devices/messages fetch + normalize."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any, Dict, List, Optional

import aiohttp

from services.sms_extractor import clean_number, detect_carrier, extract_best_number

log = logging.getLogger("SMSFetcher")
_IST = timezone(timedelta(hours=5, minutes=30))


def _clean_base_url(fb_url: str) -> str:
    """Strip trailing slashes and .json suffix from a Firebase root URL."""
    u = str(fb_url or "").strip().rstrip("/")
    while u.endswith(".json"):
        u = u[:-5].rstrip("/")
    return u


def _parse_timestamp(msg: Dict[str, Any]) -> int:
    """Safely extract numeric timestamp without crashing on non-integer IDs."""
    for key in ("id", "timestamp", "time"):
        val = msg.get(key)
        if val is None or val == "":
            continue
        try:
            return int(val)
        except (TypeError, ValueError):
            continue
    return 0


def _ts_sort_key(msg: Dict[str, Any]) -> int:
    """Normalize seconds and milliseconds timestamps to ms for consistent sorting."""
    ts = int(msg.get("timestamp") or 0)
    if 0 < ts < 10**11:
        return ts * 1000
    return ts


def _format_datetime(msg: Dict[str, Any], ts: int) -> str:
    """Return explicit dateTime string or format Unix timestamp in IST with seconds."""
    for key in ("dateTime", "datetime", "formattedTime", "createdAt", "date"):
        val = msg.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    if ts > 0:
        ts_sec = ts / 1000.0 if ts > 10**11 else float(ts)
        try:
            return datetime.fromtimestamp(ts_sec, tz=_IST).strftime("%d %b %Y | %I:%M:%S %p")
        except (OverflowError, OSError, ValueError):
            return ""
    return ""


def _normalize_message(dev_id: str, key: str, msg: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize a raw Firebase message record into a unified dict."""
    msg_type = msg.get("type") or "incoming"
    sender = msg.get("sender") or msg.get("from") or "Unknown"
    body = msg.get("message") or msg.get("body") or ""
    ts = _parse_timestamp(msg)

    if msg_type == "incoming":
        number = extract_best_number(msg)
        carrier = detect_carrier(f"{sender} {body}")
    else:
        number = clean_number(msg.get("to")) or "Unknown"
        carrier = detect_carrier(body)

    return {
        "device_id": dev_id,
        "type": msg_type,
        "sender": sender,
        "body": body,
        "number": number,
        "carrier": carrier,
        "timestamp": ts,
        "dateTime": _format_datetime(msg, ts),
        "raw_key": key,
        "is_pinned": bool(msg.get("isPinned") or msg.get("__pinned")),
    }


async def _fb_get(
    url: str,
    auth: Optional[str] = None,
    timeout: int = 10,
    session: Optional[aiohttp.ClientSession] = None,
) -> Optional[dict]:
    full = url
    if auth and str(auth).strip() and str(auth) != "None":
        full += f"&auth={auth}" if "?" in full else f"?auth={auth}"
    owns_session = session is None
    if owns_session:
        session = aiohttp.ClientSession()
    try:
        async with session.get(full, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            if resp.status != 200:
                return None
            txt = await resp.text()
            if not txt or txt.strip() == "null":
                return None
            return json.loads(txt)
    except Exception as e:
        log.debug("FB GET failed %s: %s", url, e)
        return None
    finally:
        if owns_session and session is not None:
            await session.close()


async def fetch_all_messages(fb_url: str, auth: Optional[str] = None) -> List[Dict[str, Any]]:
    base = _clean_base_url(fb_url)
    if not base:
        return []
    async with aiohttp.ClientSession() as session:
        devices = await _fb_get(f"{base}/devices.json", auth, session=session)
        if not devices or not isinstance(devices, dict):
            devices = await _fb_get(f"{base}/clients.json", auth, session=session)
        if not devices or not isinstance(devices, dict):
            return []

        device_keys = [k for k, v in devices.items() if isinstance(v, dict)]
        if not device_keys:
            return []

        tasks = [
            _fb_get(
                f"{base}/messages/{dev_id}.json?orderBy=%22%24key%22&limitToLast=300",
                auth,
                session=session,
            )
            for dev_id in device_keys
        ]
        msg_dicts = await asyncio.gather(*tasks, return_exceptions=True)

    results: List[Dict[str, Any]] = []
    for idx, dev_id in enumerate(device_keys):
        msgs_raw = msg_dicts[idx]
        if not isinstance(msgs_raw, dict):
            continue
        for key, msg in msgs_raw.items():
            if not isinstance(msg, dict):
                continue
            results.append(_normalize_message(dev_id, key, msg))

    results.sort(key=_ts_sort_key, reverse=True)
    return results


async def fetch_device_messages(
    fb_url: str,
    dev_id: str,
    auth: Optional[str] = None,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Fetch all messages (or last `limit` if given) for a single device ID."""
    base = _clean_base_url(fb_url)
    if not base or not dev_id:
        return []
    suffix = f'?orderBy=%22%24key%22&limitToLast={int(limit)}' if limit and int(limit) > 0 else ""
    async with aiohttp.ClientSession() as session:
        msgs_raw = await _fb_get(f"{base}/messages/{dev_id}.json{suffix}", auth, timeout=25, session=session)
        if not isinstance(msgs_raw, dict):
            msgs_raw = await _fb_get(f"{base}/devices/{dev_id}/messages.json{suffix}", auth, timeout=25, session=session)
        if not isinstance(msgs_raw, dict):
            msgs_raw = await _fb_get(f"{base}/clients/{dev_id}/messages.json{suffix}", auth, timeout=25, session=session)
    if not isinstance(msgs_raw, dict):
        return []
    results = [
        _normalize_message(dev_id, key, msg)
        for key, msg in msgs_raw.items()
        if isinstance(msg, dict)
    ]
    results.sort(key=_ts_sort_key, reverse=True)
    return results
