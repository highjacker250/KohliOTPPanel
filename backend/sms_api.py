"""SMS + Device API routes (aiohttp)."""

import logging
from aiohttp import web

from services.sms_fetcher import fetch_all_messages, fetch_device_messages
from backend.server import DB_KEY, _require_auth, _json_error
from services.device_manager import list_devices, logout_one_device, logout_all_other_devices

log = logging.getLogger("SMSAPI")


def _store_history(db, fb_url, new_msgs):
    store_all = db.get_bot_state("sms_history", {}) or {}
    hist = store_all.get(fb_url, [])
    known = {(m.get("device_id"), m.get("raw_key")) for m in hist}
    genuinely_new = [m for m in new_msgs if (m.get("device_id"), m.get("raw_key")) not in known]
    if genuinely_new:
        store_all[fb_url] = (genuinely_new + hist)[:2000]
        db.set_bot_state("sms_history", store_all)
    return genuinely_new


async def handle_sms_fetch(request):
    _require_auth(request)
    db = request.app[DB_KEY]
    try: body = await request.json()
    except: return _json_error(400, "INVALID_JSON", "Invalid JSON")
    fb_url = str((body or {}).get("fb_url") or "").strip()
    auth = (body or {}).get("auth")
    if not fb_url: return _json_error(422, "VALIDATION_ERROR", "fb_url required")
    msgs = await fetch_all_messages(fb_url, auth)
    new_only = _store_history(db, fb_url, msgs)
    return web.json_response({"ok": True, "total": len(msgs), "new_count": len(new_only), "messages": msgs, "new_messages": new_only})


async def handle_sms_history(request):
    _require_auth(request)
    db = request.app[DB_KEY]
    try: body = await request.json()
    except: body = {}
    fb_url = str((body or {}).get("fb_url") or "").strip()
    if not fb_url: return _json_error(422, "VALIDATION_ERROR", "fb_url required")
    store_all = db.get_bot_state("sms_history", {}) or {}
    return web.json_response({"ok": True, "count": len(store_all.get(fb_url, [])), "history": store_all.get(fb_url, [])[:500]})


async def handle_sms_numbers(request):
    _require_auth(request)
    db = request.app[DB_KEY]
    try: body = await request.json()
    except: body = {}
    fb_url = str((body or {}).get("fb_url") or "").strip()
    auth = (body or {}).get("auth")
    if not fb_url: return _json_error(422, "VALIDATION_ERROR", "fb_url required")
    msgs = await fetch_all_messages(fb_url, auth)
    with_nums = [m for m in msgs if m.get("type") == "incoming" and m.get("number") and m["number"] != "Unknown"]
    unique = sorted({m["number"] for m in with_nums})
    by_carrier = {}
    for m in with_nums:
        c = m.get("carrier") or "Unknown"
        by_carrier[c] = by_carrier.get(c, 0) + 1
    return web.json_response({"ok": True, "total": len(with_nums), "unique_numbers": unique, "by_carrier": by_carrier, "messages": with_nums})


async def handle_sms_device(request):
    _require_auth(request)
    dev_id = request.match_info["dev_id"]
    fb_url = request.query.get("fb_url", "").strip()
    auth = request.query.get("auth") or None
    if not fb_url: return _json_error(422, "VALIDATION_ERROR", "fb_url required")
    msgs = await fetch_device_messages(fb_url, dev_id, auth)
    return web.json_response({"ok": True, "device_id": dev_id, "messages": msgs})


async def handle_devices_manage(request):
    _require_auth(request)
    try: body = await request.json()
    except: return _json_error(400, "INVALID_JSON", "Invalid JSON")
    phone = str((body or {}).get("phone") or "").strip()
    if not phone: return _json_error(422, "VALIDATION_ERROR", "phone required")
    res = await list_devices(phone)
    if res.get("status") != "success":
        return web.json_response({"ok": False, "error": res.get("reason")}, status=500)
    return web.json_response({"ok": True, "devices": res["devices"]})


async def handle_devices_logout_one(request):
    _require_auth(request)
    try: body = await request.json()
    except: return _json_error(400, "INVALID_JSON", "Invalid JSON")
    phone = str((body or {}).get("phone") or "").strip()
    auth_hash = (body or {}).get("auth_hash")
    if not phone or auth_hash is None:
        return _json_error(422, "VALIDATION_ERROR", "phone and auth_hash required")
    res = await logout_one_device(phone, int(auth_hash))
    if res.get("status") != "success":
        return web.json_response({"ok": False, "error": res.get("reason")}, status=500)
    return web.json_response({"ok": True})


async def handle_devices_logout_all(request):
    _require_auth(request)
    try: body = await request.json()
    except: return _json_error(400, "INVALID_JSON", "Invalid JSON")
    phone = str((body or {}).get("phone") or "").strip()
    if not phone: return _json_error(422, "VALIDATION_ERROR", "phone required")
    res = await logout_all_other_devices(phone)
    if res.get("status") != "success":
        return web.json_response({"ok": False, "error": res.get("reason")}, status=500)
    return web.json_response({"ok": True, "logged_out_count": res["logged_out_count"]})2
