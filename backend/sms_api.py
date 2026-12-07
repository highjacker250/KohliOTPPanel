"""
SMS API Routes — aiohttp endpoints for messages / numbers / history.
Uses existing KohliDatabase (via db.get_bot_state / set_bot_state).
"""

import logging
from typing import Any, Dict

from aiohttp import web

from backend.sms_fetcher import fetch_all_messages, fetch_device_messages
from backend.server import DB_KEY, _require_auth, _require_admin, _json_error

log = logging.getLogger("SMSAPI")


def _store_history(db, fb_url: str, new_msgs: list) -> list:
    """Merge new messages into history; return only genuinely-new ones."""
    store_all = db.get_bot_state("sms_history", {}) or {}
    hist = store_all.get(fb_url, [])
    known = {(m.get("device_id"), m.get("raw_key")) for m in hist}

    genuinely_new = []
    for m in new_msgs:
        k = (m.get("device_id"), m.get("raw_key"))
        if k not in known:
            genuinely_new.append(m)
            known.add(k)

    if genuinely_new:
        store_all[fb_url] = (genuinely_new + hist)[:2000]
        db.set_bot_state("sms_history", store_all)
    return genuinely_new


async def handle_sms_fetch(request: web.Request) -> web.Response:
    """POST /api/sms/fetch — Firebase se fresh messages + store to history."""
    _require_auth(request)
    db = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON")

    fb_url = str((body or {}).get("fb_url") or "").strip()
    auth = (body or {}).get("auth")
    if not fb_url:
        return _json_error(422, "VALIDATION_ERROR", "fb_url is required")

    msgs = await fetch_all_messages(fb_url, auth)
    new_only = _store_history(db, fb_url, msgs)
    return web.json_response({
        "ok": True,
        "total": len(msgs),
        "new_count": len(new_only),
        "messages": msgs,
        "new_messages": new_only,
    })


async def handle_sms_history(request: web.Request) -> web.Response:
    """POST /api/sms/history — stored history return."""
    _require_auth(request)
    db = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        body = {}
    fb_url = str((body or {}).get("fb_url") or "").strip()
    if not fb_url:
        return _json_error(422, "VALIDATION_ERROR", "fb_url is required")
    store_all = db.get_bot_state("sms_history", {}) or {}
    hist = store_all.get(fb_url, [])
    return web.json_response({"ok": True, "count": len(hist), "history": hist[:500]})


async def handle_sms_numbers(request: web.Request) -> web.Response:
    """POST /api/sms/numbers — only messages with valid extracted numbers."""
    _require_auth(request)
    db = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        body = {}
    fb_url = str((body or {}).get("fb_url") or "").strip()
    auth = (body or {}).get("auth")
    if not fb_url:
        return _json_error(422, "VALIDATION_ERROR", "fb_url is required")

    msgs = await fetch_all_messages(fb_url, auth)
    with_nums = [
        m for m in msgs
        if m.get("type") == "incoming" and m.get("number") and m["number"] != "Unknown"
    ]
    unique_nums = sorted({m["number"] for m in with_nums})
    by_carrier = {}
    for m in with_nums:
        c = m.get("carrier") or "Unknown"
        by_carrier[c] = by_carrier.get(c, 0) + 1

    return web.json_response({
        "ok": True,
        "total": len(with_nums),
        "unique_numbers": unique_nums,
        "by_carrier": by_carrier,
        "messages": with_nums,
    })


async def handle_sms_device(request: web.Request) -> web.Response:
    """GET /api/sms/device/{dev_id}?fb_url=...&auth=..."""
    _require_auth(request)
    dev_id = request.match_info["dev_id"]
    fb_url = request.query.get("fb_url", "").strip()
    auth = request.query.get("auth") or None
    if not fb_url:
        return _json_error(422, "VALIDATION_ERROR", "fb_url query param required")
    msgs = await fetch_device_messages(fb_url, dev_id, auth)
    return web.json_response({"ok": True, "device_id": dev_id, "messages": msgs})
