"""
SMS Watcher — background loop jo har 2 min mein fresh Firebase messages fetch karta hai,
history store karta hai, aur OTPs ko telegram_accounts me push karta hai.
"""

import asyncio
import logging
import time

log = logging.getLogger("SMSWatcher")

WATCH_INTERVAL = 120  # seconds


async def sms_watcher_loop(db, settings, stop_event: asyncio.Event) -> None:
    from backend.sms_fetcher import fetch_all_messages
    import firebase_utils as fbu

    log.info("SMS watcher loop started")
    while not stop_event.is_set():
        try:
            firebases = db.get_bot_state("global_firebases", []) or []
            if not firebases:
                await asyncio.sleep(WATCH_INTERVAL)
                continue

            store_all = db.get_bot_state("sms_history", {}) or {}

            for fb in firebases:
                try:
                    fb_url = fb.get("url") if isinstance(fb, dict) else str(fb)
                    if not fb_url:
                        continue

                    msgs = await fetch_all_messages(fb_url, fb.get("auth") if isinstance(fb, dict) else None)
                    if not msgs:
                        continue

                    hist = store_all.get(fb_url, [])
                    known = {(m.get("device_id"), m.get("raw_key")) for m in hist}
                    new_ones = [m for m in msgs if (m.get("device_id"), m.get("raw_key")) not in known]

                    if new_ones:
                        store_all[fb_url] = (new_ones + hist)[:2000]

                        # Push OTPs into telegram_accounts
                        accounts = db.get_bot_state("telegram_accounts", {}) or {}
                        for m in new_ones:
                            if m.get("type") != "incoming":
                                continue
                            num = m.get("number")
                            if not num or num == "Unknown":
                                continue
                            otp_text = m.get("body", "")
                            otp = fbu.extract_otp(otp_text)
                            if not otp:
                                continue
                            service = fbu.extract_service_name(otp_text, m.get("sender", ""))
                            for phone_key in accounts.keys():
                                if phone_key.endswith(num):
                                    acc_otps = accounts[phone_key].setdefault("otps", [])
                                    acc_otps.insert(0, {
                                        "service": service,
                                        "otp": otp,
                                        "number": num,
                                        "time": int(time.time()),
                                        "text": otp_text[:120],
                                    })
                                    accounts[phone_key]["otps"] = acc_otps[:20]
                                    break
                        db.set_bot_state("telegram_accounts", accounts)

                except Exception as e:
                    log.warning(f"sms_watcher fb err {fb}: {e}")

            db.set_bot_state("sms_history", store_all)

        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error(f"sms_watcher_loop err: {e}")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=WATCH_INTERVAL)
        except asyncio.TimeoutError:
            pass
    log.info("SMS watcher loop stopped")
