"""
SMS Fetcher — Firebase devices/messages se saare inbox/outbox fetch karta hai.
Purane messages bhi, naye bhi. Normalized dict return karta hai.
"""

import aiohttp
import asyncio
import json
import logging
from typing import List, Dict, Any, Optional

from services.sms_extractor import extract_best_number, detect_carrier, clean_number

log = logging.getLogger("SMSFetcher")


async def _fb_get(url: str, auth: Optional[str] = None, timeout: int = 10) -> Optional[dict]:
    full = url
    if auth and str(auth).strip() and str(auth) != "None":
        full += f"&auth={auth}" if "?" in full else f"?auth={auth}"
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(full, timeout=timeout) as resp:
                if resp.status != 200:
                    return None
                txt = await resp.text()
                if not txt or txt.strip() == "null":
                    return None
                return json.loads(txt)
    except Exception as e:
        log.debug(f"FB GET failed {url}: {e}")
        return None


async def fetch_all_messages(fb_url: str, auth: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Saare devices ke saare messages fetch karo.
    Returns: [{device_id, type, sender, body, number, carrier, timestamp, dateTime, raw_key, is_pinned}]
    """
    devices = await _fb_get(f"{fb_url.rstrip('/')}/devices.json", auth)
    if not devices or not isinstance(devices, dict):
        return []

    device_keys = [k for k, v in devices.items() if isinstance(v, dict)]
    tasks = [
        _fb_get(
            f"{fb_url.rstrip('/')}/messages/{dev_id}.json?orderBy=%22%24key%22&limitToLast=300",
            auth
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
            msg_type = msg.get('type') or 'incoming'
            sender = msg.get('sender') or msg.get('from') or 'Unknown'
            body = msg.get('message') or msg.get('body') or ''

            if msg_type == 'incoming':
                number = extract_best_number(msg)
                carrier = detect_carrier(sender + " " + body)
            else:
                number = clean_number(msg.get('to')) or "Unknown"
                carrier = detect_carrier(body)

            results.append({
                "device_id": dev_id,
                "type": msg_type,
                "sender": sender,
                "body": body,
                "number": number,
                "carrier": carrier,
                "timestamp": int(msg.get('id', 0)) or msg.get('timestamp', 0),
                "dateTime": msg.get('dateTime', ''),
                "raw_key": key,
                "is_pinned": bool(msg.get('isPinned') or msg.get('__pinned')),
            })

    results.sort(key=lambda x: x.get('timestamp') or 0, reverse=True)
    return results


async def fetch_device_messages(fb_url: str, dev_id: str, auth: Optional[str] = None, limit: int = 300) -> List[Dict[str, Any]]:
    msgs_raw = await _fb_get(
        f"{fb_url.rstrip('/')}/messages/{dev_id}.json?orderBy=%22%24key%22&limitToLast={limit}",
        auth
    )
    if not isinstance(msgs_raw, dict):
        return []
    results = []
    for key, msg in msgs_raw.items():
        if not isinstance(msg, dict):
            continue
        msg_type = msg.get('type') or 'incoming'
        sender = msg.get('sender') or msg.get('from') or 'Unknown'
        body = msg.get('message') or msg.get('body') or ''
        if msg_type == 'incoming':
            number = extract_best_number(msg)
        else:
            number = clean_number(msg.get('to')) or "Unknown"
        results.append({
            "device_id": dev_id,
            "type": msg_type,
            "sender": sender,
            "body": body,
            "number": number,
            "carrier": detect_carrier(sender + " " + body),
            "timestamp": int(msg.get('id', 0)) or msg.get('timestamp', 0),
            "dateTime": msg.get('dateTime', ''),
            "raw_key": key,
            "is_pinned": bool(msg.get('isPinned') or msg.get('__pinned')),
        })
    results.sort(key=lambda x: x.get('timestamp') or 0, reverse=True)
    return results
