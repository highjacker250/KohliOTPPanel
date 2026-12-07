"""SMS Fetcher — Firebase devices/messages fetch + normalize."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import aiohttp

from services.sms_extractor import clean_number, detect_carrier, extract_best_number

log = logging.getLogger("SMSFetcher")
_IST = timezone(timedelta(hours=5, minutes=30))
_PUSH_CHARS = "-0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_abcdefghijklmnopqrstuvwxyz"


def _split_url_and_auth(fb_url: str, auth: Optional[str] = None) -> Tuple[str, Optional[str]]:
    """Separate base Firebase URL and optional ?auth=... query token."""
    raw = str(fb_url or "").strip()
    extracted_auth = auth
    if "?" in raw:
        parsed = urlparse(raw)
        qs = parse_qs(parsed.query)
        if not extracted_auth and qs.get("auth"):
            extracted_auth = qs["auth"][0]
        raw = f"{parsed.scheme}://{parsed.netloc}{parsed.path}" if parsed.scheme else raw.split("?", 1)[0]
    u = raw.strip().rstrip("/")
    while u.endswith(".json"):
        u = u[:-5].rstrip("/")
    return u, extracted_auth


def _clean_base_url(fb_url: str) -> str:
    """Strip query params, trailing slashes, and .json suffix from a Firebase root URL."""
    base, _ = _split_url_and_auth(fb_url)
    return base


def _decode_push_id_ms(raw_key: str) -> int:
    """Decode 48-bit millisecond timestamp from a standard 20-char Firebase Push ID."""
    if not raw_key or not isinstance(raw_key, str) or len(raw_key) < 8 or not raw_key.startswith("-"):
        return 0
    ts = 0
    for ch in raw_key[:8]:
        idx = _PUSH_CHARS.find(ch)
        if idx < 0:
            return 0
        ts = ts * 64 + idx
    # Sanity check: between 2015 and 2040 in ms
    if 1420070400000 <= ts <= 2208988800000:
        return ts
    return 0


def _parse_numeric_ts(val: Any) -> int:
    """Parse int, float, numeric string, or ISO datetime string into epoch int."""
    if val is None or isinstance(val, bool):
        return 0
    if isinstance(val, (int, float)):
        return int(val) if val > 0 else 0
    s = str(val).strip()
    if not s:
        return 0
    try:
        num = int(float(s))
        return num if num > 0 else 0
    except (TypeError, ValueError):
        pass
    try:
        iso = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_IST)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return 0


def _parse_timestamp(msg: Dict[str, Any], raw_key: str = "") -> int:
    """Safely extract numeric timestamp from common SMS keys or Firebase Push ID."""
    for key in (
        "timestamp",
        "id",
        "ts",
        "timeStamp",
        "sentAt",
        "receivedAt",
        "dateSent",
        "date_sent",
        "createdAt",
        "updatedAt",
        "time",
        "date",
    ):
        ts = _parse_numeric_ts(msg.get(key))
        if ts > 0:
            return ts
    key_ts = _parse_numeric_ts(raw_key)
    if key_ts > 0:
        return key_ts
    return _decode_push_id_ms(raw_key)


def _ts_sort_key(msg: Dict[str, Any]) -> int:
    """Normalize seconds and milliseconds timestamps to ms for consistent sorting."""
    ts = int(msg.get("timestamp") or 0)
    if 0 < ts < 10**11:
        return ts * 1000
    return ts


def _format_datetime(msg: Dict[str, Any], ts: int) -> str:
    """Return explicit dateTime string, combined date+time, or formatted Unix timestamp."""
    for key in (
        "dateTime",
        "datetime",
        "date_time",
        "formattedTime",
        "formattedDate",
        "sentDateTime",
        "receivedDateTime",
    ):
        val = msg.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()

    date_part = str(msg.get("date") or "").strip()
    time_part = str(msg.get("time") or "").strip()
    if date_part and time_part and not date_part.isdigit() and not time_part.isdigit():
        return f"{date_part} {time_part}"
    if date_part and not date_part.isdigit():
        return date_part
    if time_part and not time_part.isdigit():
        return time_part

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
    body = msg.get("message") or msg.get("body") or msg.get("text") or ""
    ts = _parse_timestamp(msg, raw_key=str(key))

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


def _collect_device_messages(
    dev_id: str,
    raw_dicts: List[Any],
) -> List[Dict[str, Any]]:
    """Collect and deduplicate normalized messages from candidate Firebase node payloads."""
    seen_keys: set = set()
    collected: List[Dict[str, Any]] = []
    for msgs_raw in raw_dicts:
        if not isinstance(msgs_raw, dict):
            continue
        for key, msg in msgs_raw.items():
            if not isinstance(msg, dict) or key in seen_keys:
                continue
            seen_keys.add(key)
            collected.append(_normalize_message(dev_id, str(key), msg))
    return collected


async def fetch_all_messages(fb_url: str, auth: Optional[str] = None) -> List[Dict[str, Any]]:
    base, auth = _split_url_and_auth(fb_url, auth)
    if not base:
        return []
    async with aiohttp.ClientSession() as session:
        devices, clients, msg_shallow, sms_shallow = await asyncio.gather(
            _fb_get(f"{base}/devices.json?shallow=true", auth, session=session),
            _fb_get(f"{base}/clients.json?shallow=true", auth, session=session),
            _fb_get(f"{base}/messages.json?shallow=true", auth, session=session),
            _fb_get(f"{base}/sms.json?shallow=true", auth, session=session),
        )
        key_set: set = set()
        for node in (devices, clients, msg_shallow, sms_shallow):
            if isinstance(node, dict):
                for k in node.keys():
                    if k and k != "commands":
                        key_set.add(str(k))
        device_keys = sorted(key_set)
        if not device_keys:
            return []

        msg_tasks = [
            _fb_get(
                f"{base}/messages/{dev_id}.json?orderBy=%22%24key%22&limitToLast=300",
                auth,
                session=session,
            )
            for dev_id in device_keys
        ]
        sms_tasks = [
            _fb_get(
                f"{base}/sms/{dev_id}.json?orderBy=%22%24key%22&limitToLast=300",
                auth,
                session=session,
            )
            for dev_id in device_keys
        ]
        msg_dicts, sms_dicts = await asyncio.gather(
            asyncio.gather(*msg_tasks, return_exceptions=True),
            asyncio.gather(*sms_tasks, return_exceptions=True),
        )

    results: List[Dict[str, Any]] = []
    for idx, dev_id in enumerate(device_keys):
        results.extend(_collect_device_messages(dev_id, [msg_dicts[idx], sms_dicts[idx]]))

    results.sort(key=_ts_sort_key, reverse=True)
    return results


async def fetch_device_messages(
    fb_url: str,
    dev_id: str,
    auth: Optional[str] = None,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Fetch all messages (or last `limit` if given) for a single device ID."""
    base, auth = _split_url_and_auth(fb_url, auth)
    if not base or not dev_id:
        return []
    suffix = f'?orderBy=%22%24key%22&limitToLast={int(limit)}' if limit and int(limit) > 0 else ""
    candidate_urls = [
        f"{base}/messages/{dev_id}.json{suffix}",
        f"{base}/sms/{dev_id}.json{suffix}",
        f"{base}/devices/{dev_id}/messages.json{suffix}",
        f"{base}/devices/{dev_id}/sms.json{suffix}",
        f"{base}/clients/{dev_id}/messages.json{suffix}",
        f"{base}/clients/{dev_id}/sms.json{suffix}",
    ]
    async with aiohttp.ClientSession() as session:
        payloads = await asyncio.gather(
            *(_fb_get(u, auth, timeout=25, session=session) for u in candidate_urls),
            return_exceptions=True,
        )
    results = _collect_device_messages(dev_id, list(payloads))
    results.sort(key=_ts_sort_key, reverse=True)
    return results
