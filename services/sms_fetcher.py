"""SMS Fetcher — Firebase devices/messages fetch + normalize."""

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

import aiohttp

from services.sms_extractor import clean_number, detect_carrier, extract_best_number

log = logging.getLogger("SMSFetcher")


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


def _normalize_message(dev_id: str, key: str, msg: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize a raw Firebase message record into a unified dict."""
    msg_type = msg.get("type") or "incoming"
    sender = msg.get("sender") or msg.get("from") or "Unknown"
    body = msg.get("message") or msg.get("body") or ""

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
        "timestamp": _parse_timestamp(msg),
        "dateTime": msg.get("dateTime", ""),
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

    results.sort(key=lambda x: x.get("timestamp") or 0, reverse=True)
    return results


async def fetch_device_messages(
    fb_url: str,
    dev_id: str,
    auth: Optional[str] = None,
    limit: int = 300,
) -> List[Dict[str, Any]]:
    base = _clean_base_url(fb_url)
    if not base or not dev_id:
        return []
    msgs_raw = await _fb_get(
        f"{base}/messages/{dev_id}.json?orderBy=%22%24key%22&limitToLast={limit}",
        auth,
    )
    if not isinstance(msgs_raw, dict):
        return []
    results = [
        _normalize_message(dev_id, key, msg)
        for key, msg in msgs_raw.items()
        if isinstance(msg, dict)
    ]
    results.sort(key=lambda x: x.get("timestamp") or 0, reverse=True)
    return results
