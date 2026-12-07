"""SMS Watcher — 2 min loop: fetch new messages, push OTPs to telegram_accounts."""

import asyncio
import logging
import time
from typing import Any

from services.sms_extractor import extract_otp, extract_service_name
from services.sms_fetcher import _clean_base_url, fetch_all_messages

log = logging.getLogger("SMSWatcher")
WATCH_INTERVAL = 120


def _push_otp_to_account(accounts: dict, phone_number: str, service: str, otp: str, raw_text: str) -> bool:
    if not phone_number or phone_number == "Unknown":
        return False
    clean = "".join(filter(str.isdigit, str(phone_number)))[-10:]
    if len(clean) != 10:
        return False
    matched_key = None
    for key in accounts.keys():
        key_clean = "".join(filter(str.isdigit, str(key)))[-10:]
        if key_clean == clean:
            matched_key = key
            break
    if not matched_key:
        return False
    acc = accounts[matched_key]
    otps = acc.setdefault("otps", [])
    otps.insert(
        0,
        {
            "service": service,
            "otp": otp,
            "number": clean,
            "time": int(time.time()),
            "text": (raw_text or "")[:120],
        },
    )
    acc["otps"] = otps[:20]
    return True


async def sms_watcher_once(db: Any) -> None:
    """Execute one watcher polling cycle across configured global_firebases."""
    firebases = db.get_bot_state("global_firebases", []) or []
    if not firebases:
        return

    store_all = db.get_bot_state("sms_history", {}) or {}
    accounts = db.get_bot_state("telegram_accounts", {}) or {}
    history_changed = False
    accounts_changed = False

    for fb in firebases:
        try:
            raw_url = fb.get("url") if isinstance(fb, dict) else str(fb)
            fb_url = _clean_base_url(raw_url)
            if not fb_url:
                continue
            auth = fb.get("auth") if isinstance(fb, dict) else None
            msgs = await fetch_all_messages(fb_url, auth)
            if not msgs:
                continue

            hist = store_all.get(fb_url, [])
            known = {(m.get("device_id"), m.get("raw_key")) for m in hist}
            new_ones = [m for m in msgs if (m.get("device_id"), m.get("raw_key")) not in known]
            if new_ones:
                store_all[fb_url] = (new_ones + hist)[:2000]
                history_changed = True
                for m in new_ones:
                    if m.get("type") != "incoming":
                        continue
                    num = m.get("number")
                    if not num or num == "Unknown":
                        continue
                    otp_text = m.get("body", "")
                    otp = extract_otp(otp_text)
                    if not otp:
                        continue
                    service = extract_service_name(otp_text, m.get("sender", ""))
                    if _push_otp_to_account(accounts, num, service, otp, otp_text):
                        accounts_changed = True
        except Exception as e:
            log.warning("sms_watcher fb err %s: %s", fb, e)

    if history_changed:
        db.set_bot_state("sms_history", store_all)
    if accounts_changed:
        db.set_bot_state("telegram_accounts", accounts)


async def sms_watcher_loop(
    db: Any,
    settings: Any,
    stop_event: asyncio.Event,
    watch_interval: float = WATCH_INTERVAL,
) -> None:
    log.info("SMS watcher loop started")
    while not stop_event.is_set():
        try:
            await sms_watcher_once(db)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error("sms_watcher_loop err: %s", e)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=watch_interval)
        except asyncio.TimeoutError:
            pass
    log.info("SMS watcher loop stopped")
