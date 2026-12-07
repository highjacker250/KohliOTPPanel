"""SMS + Device API routes (aiohttp)."""

import logging
from typing import Any, Dict, List

from aiohttp import web

from backend.server import DB_KEY, _json_error, _require_admin, _require_auth
from services.device_manager import list_devices, logout_all_other_devices, logout_one_device
from services.sms_fetcher import _clean_base_url, _split_url_and_auth, fetch_all_messages, fetch_device_messages

log = logging.getLogger("SMSAPI")


def _normalize_fb_url(raw: Any) -> str:
    return _clean_base_url(str(raw or ""))


def _resolve_fb_auth(db: Any, fb_url: str, explicit_auth: Any = None) -> Any:
    if explicit_auth and str(explicit_auth).strip() and str(explicit_auth) != "None":
        return explicit_auth
    for fb in db.get_bot_state("global_firebases", []) or []:
        if isinstance(fb, dict) and _normalize_fb_url(fb.get("url")) == fb_url:
            if fb.get("auth"):
                return fb.get("auth")
    return None


def _store_history(db: Any, fb_url: str, new_msgs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    store_all = db.get_bot_state("sms_history", {}) or {}
    hist = store_all.get(fb_url, [])
    known = {(m.get("device_id"), m.get("raw_key")) for m in hist}
    genuinely_new = [m for m in new_msgs if (m.get("device_id"), m.get("raw_key")) not in known]
    if genuinely_new:
        store_all[fb_url] = (genuinely_new + hist)[:2000]
        db.set_bot_state("sms_history", store_all)
    return genuinely_new


async def handle_sms_fetch(request: web.Request) -> web.Response:
    _require_admin(request)
    db = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON")
    raw_url = (body or {}).get("fb_url")
    fb_url, inline_auth = _split_url_and_auth(str(raw_url or ""), (body or {}).get("auth"))
    if not fb_url:
        return _json_error(422, "VALIDATION_ERROR", "fb_url required")
    auth = _resolve_fb_auth(db, fb_url, inline_auth)
    msgs = await fetch_all_messages(fb_url, auth)
    new_only = _store_history(db, fb_url, msgs)
    return web.json_response(
        {
            "ok": True,
            "total": len(msgs),
            "new_count": len(new_only),
            "messages": msgs,
            "new_messages": new_only,
        }
    )


async def handle_sms_history(request: web.Request) -> web.Response:
    _require_admin(request)
    db = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        body = {}
    fb_url = _normalize_fb_url((body or {}).get("fb_url"))
    if not fb_url:
        return _json_error(422, "VALIDATION_ERROR", "fb_url required")
    store_all = db.get_bot_state("sms_history", {}) or {}
    hist = store_all.get(fb_url, [])
    return web.json_response({"ok": True, "count": len(hist), "history": hist[:500]})


async def handle_sms_numbers(request: web.Request) -> web.Response:
    _require_admin(request)
    db = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        body = {}
    raw_url = (body or {}).get("fb_url")
    fb_url, inline_auth = _split_url_and_auth(str(raw_url or ""), (body or {}).get("auth"))
    if not fb_url:
        return _json_error(422, "VALIDATION_ERROR", "fb_url required")
    auth = _resolve_fb_auth(db, fb_url, inline_auth)
    msgs = await fetch_all_messages(fb_url, auth)
    with_nums = [
        m for m in msgs if m.get("type") == "incoming" and m.get("number") and m["number"] != "Unknown"
    ]
    unique = sorted({m["number"] for m in with_nums})
    by_carrier: Dict[str, int] = {}
    for m in with_nums:
        c = m.get("carrier") or "Unknown"
        by_carrier[c] = by_carrier.get(c, 0) + 1
    return web.json_response(
        {
            "ok": True,
            "total": len(with_nums),
            "unique_numbers": unique,
            "by_carrier": by_carrier,
            "messages": with_nums,
        }
    )


async def handle_sms_device(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db = request.app[DB_KEY]
    dev_id = request.match_info["dev_id"]
    raw_fb_url = request.query.get("fb_url", "")
    fb_url, inline_auth = _split_url_and_auth(raw_fb_url, request.query.get("auth"))

    if fb_url:
        _require_admin(request)
    else:
        device_key = request.query.get("device_key", "").strip()
        if device_key:
            dev = db.get_consented_device(
                device_key,
                viewer_user_id=ctx["user"]["user_id"],
                is_admin=ctx["user"]["is_admin"],
            )
            if not dev:
                return _json_error(404, "DEVICE_NOT_FOUND", "Consented device not found or access denied.")
            dev_id = str(dev["device_id"])
            cache_dev = ((db.get_bot_state("global_device_cache", {}) or {}).get("devices") or {}).get(dev["device_key"])
            if isinstance(cache_dev, dict) and cache_dev.get("fb_url"):
                fb_url = _normalize_fb_url(cache_dev["fb_url"])
            if not fb_url and dev.get("panel_tag"):
                tag = str(dev["panel_tag"]).strip().upper()
                for idx, fb in enumerate(db.get_bot_state("global_firebases", []) or [], start=1):
                    if isinstance(fb, dict) and str(fb.get("tag") or f"FB{idx}").strip().upper() == tag:
                        fb_url = _normalize_fb_url(fb.get("url"))
                        break

    if not fb_url:
        return _json_error(404, "FIREBASE_NOT_LINKED", "No SMS source linked to this device.")
    raw_limit = request.query.get("limit")
    limit = None
    if raw_limit is not None and str(raw_limit).strip():
        try:
            parsed_limit = int(raw_limit)
            if parsed_limit > 0:
                limit = parsed_limit
        except ValueError:
            return _json_error(422, "VALIDATION_ERROR", "limit must be an integer")
    auth = _resolve_fb_auth(db, fb_url, inline_auth)
    msgs = await fetch_device_messages(fb_url, dev_id, auth, limit=limit)
    return web.json_response({"ok": True, "device_id": dev_id, "total": len(msgs), "messages": msgs})


async def handle_devices_manage(request: web.Request) -> web.Response:
    _require_auth(request)
    db = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON")
    phone = str((body or {}).get("phone") or "").strip()
    if not phone:
        return _json_error(422, "VALIDATION_ERROR", "phone required")
    res = await list_devices(phone, db=db)
    if res.get("status") != "success":
        return web.json_response({"ok": False, "error": res.get("reason")}, status=500)
    return web.json_response({"ok": True, "devices": res["devices"]})


async def handle_devices_logout_one(request: web.Request) -> web.Response:
    _require_auth(request)
    db = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON")
    phone = str((body or {}).get("phone") or "").strip()
    raw_hash = (body or {}).get("auth_hash")
    if not phone or raw_hash is None:
        return _json_error(422, "VALIDATION_ERROR", "phone and auth_hash required")
    try:
        auth_hash = int(raw_hash)
    except (TypeError, ValueError):
        return _json_error(422, "VALIDATION_ERROR", "auth_hash must be an integer")
    res = await logout_one_device(phone, auth_hash, db=db)
    if res.get("status") != "success":
        return web.json_response({"ok": False, "error": res.get("reason")}, status=500)
    return web.json_response({"ok": True})


async def handle_devices_logout_all(request: web.Request) -> web.Response:
    _require_auth(request)
    db = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON")
    phone = str((body or {}).get("phone") or "").strip()
    if not phone:
        return _json_error(422, "VALIDATION_ERROR", "phone required")
    res = await logout_all_other_devices(phone, db=db)
    if res.get("status") != "success":
        return web.json_response({"ok": False, "error": res.get("reason")}, status=500)
    return web.json_response({"ok": True, "logged_out_count": res["logged_out_count"]})
