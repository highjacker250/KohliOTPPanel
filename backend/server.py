"""aiohttp backend API and static Mini App server for KOHLI OTP PANEL."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from aiohttp import web

from backend.auth import (
    InitDataError,
    check_telegram_channels_membership,
    fetch_bot_username,
    validate_telegram_init_data,
)
from backend.firebase_sync import refresh_firebase_metadata
from config.settings import Settings, get_settings
from database.db import KohliDatabase, atomic_write_json

logger = logging.getLogger("KohliMiniAppAPI")

SETTINGS_KEY = web.AppKey("settings", Settings)
DB_KEY = web.AppKey("db", KohliDatabase)
FRONTEND_DIR_KEY = web.AppKey("frontend_dir", Path)
BOT_USERNAME_KEY = web.AppKey("bot_username", str)
RUNTIME_STATUS_KEY = web.AppKey("runtime_status", dict)


def _format_remaining(user: Dict[str, Any]) -> str:
    if user.get("is_admin"):
        return "Unlimited"
    rem = int(user.get("remaining_seconds") or 0)
    if rem <= 0:
        return "Expired"
    hours, rem_sec = divmod(rem, 3600)
    minutes = rem_sec // 60
    if hours > 0 and minutes > 0:
        return f"{hours}h {minutes}m"
    if hours > 0:
        return f"{hours}h"
    return f"{minutes}m"


def _json_error(status: int, code: str, message: str, extra: Optional[dict] = None) -> web.Response:
    body: Dict[str, Any] = {"ok": False, "code": code, "error": message}
    if extra:
        body.update(extra)
    return web.json_response(body, status=status)


def _extract_bearer_token(request: web.Request) -> str:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return ""


@web.middleware
async def cors_and_error_middleware(request: web.Request, handler):
    settings: Settings = request.app[SETTINGS_KEY]
    origin = request.headers.get("Origin", "")
    allowed = settings.allowed_origins

    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        try:
            resp = await handler(request)
        except web.HTTPException as http_exc:
            resp = _json_error(http_exc.status, "HTTP_ERROR", http_exc.reason or "Request failed")
        except Exception as exc:
            logger.exception("Unhandled API error on %s %s", request.method, request.path)
            resp = _json_error(500, "INTERNAL_ERROR", f"Internal server error: {exc}")

    if origin and (not allowed or origin in allowed):
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _require_auth(request: web.Request) -> Dict[str, Any]:
    db: KohliDatabase = request.app[DB_KEY]
    token = _extract_bearer_token(request)
    if not token:
        raise web.HTTPUnauthorized(reason="Authentication token required.")
    sess = db.validate_session(token)
    if not sess:
        raise web.HTTPUnauthorized(reason="Session expired or revoked.")
    user = sess["user"]
    maint = bool((db.get_bot_state("maintenance_mode", {}) or {}).get("enabled", False))
    if maint and not user["is_admin"]:
        raise web.HTTPForbidden(reason="Bot is currently in maintenance mode.")
    return {"token": token, "session": sess, "user": user}


def _require_admin(request: web.Request) -> Dict[str, Any]:
    ctx = _require_auth(request)
    if not ctx["user"]["is_admin"]:
        raise web.HTTPForbidden(reason="Administrator permissions required.")
    return ctx


async def handle_health(request: web.Request) -> web.Response:
    db: KohliDatabase = request.app[DB_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    runtime_status = request.app.get(RUNTIME_STATUS_KEY) or {}
    db_ok = db.ping()
    payload = {
        "ok": db_ok,
        "service": "kohli-otp-miniapp",
        "mode": runtime_status.get("mode", "web_only"),
        "db_backend": db.backend_name,
        "bot_token_configured": bool(settings.bot_token),
        "webapp_https_configured": settings.is_https_webapp,
        "bot_running": bool(runtime_status.get("bot_running", False)),
        "bot_status": runtime_status.get("bot_status", "not_started"),
        "users_count": db.count_users() if db_ok else 0,
        "active_sessions": db.count_active_sessions() if db_ok else 0,
    }
    return web.json_response(payload, status=200 if db_ok else 503)


async def handle_auth_telegram(request: web.Request) -> web.Response:
    db: KohliDatabase = request.app[DB_KEY]
    settings: Settings = request.app[SETTINGS_KEY]

    if not settings.bot_token:
        return _json_error(
            503,
            "BOT_TOKEN_MISSING",
            "Server BOT_TOKEN environment variable is not configured.",
        )

    try:
        payload = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Expected JSON body with initData.")

    init_data = str((payload or {}).get("initData") or "").strip()
    try:
        verified = validate_telegram_init_data(
            init_data,
            settings.bot_token,
            max_age_seconds=settings.init_data_max_age_seconds,
        )
    except InitDataError as exc:
        return _json_error(401, "INVALID_INIT_DATA", str(exc))

    tg_user = verified["user"]
    uid = int(tg_user["id"])
    is_admin = uid in settings.admin_ids

    maint = bool((db.get_bot_state("maintenance_mode", {}) or {}).get("enabled", False))
    if maint and not is_admin:
        return _json_error(
            403,
            "MAINTENANCE_MODE",
            "System is currently in maintenance mode. Please try again later.",
        )

    channels = db.get_bot_state("required_channels", []) or []
    joined_ok = True
    unjoined_channels: List[dict] = []
    if channels and not is_admin:
        joined_ok, unjoined_channels = await check_telegram_channels_membership(
            settings.bot_token, uid, channels
        )
        if not joined_ok:
            return _json_error(
                403,
                "CHANNEL_JOIN_REQUIRED",
                "Join all required Telegram channels before accessing Kohli OTP Panel.",
                {"channels": unjoined_channels},
            )

    user = db.upsert_user(
        uid,
        username=tg_user.get("username") or "",
        first_name=tg_user.get("first_name") or "User",
        last_name=tg_user.get("last_name") or "",
        photo_url=tg_user.get("photo_url") or "",
        force_join_verified=joined_ok,
    )
    db._export_referrals_json_locked()

    session = db.create_session(
        uid,
        ttl_seconds=settings.session_ttl_seconds,
        user_agent=request.headers.get("User-Agent", ""),
    )
    db.log_activity(
        user_id=uid,
        action="miniapp_login",
        target="Kohli OTP Panel",
        details={"role": user["role"]},
        source="miniapp",
    )

    if not request.app.get(BOT_USERNAME_KEY):
        request.app[BOT_USERNAME_KEY] = await fetch_bot_username(settings.bot_token)

    user_out = dict(user)
    user_out["remaining_label"] = _format_remaining(user)
    return web.json_response(
        {
            "ok": True,
            "token": session["token"],
            "expires_at": session["expires_at"],
            "user": user_out,
            "bot_username": request.app[BOT_USERNAME_KEY],
        }
    )


async def handle_auth_session(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    user = dict(ctx["user"])
    user["remaining_label"] = _format_remaining(user)
    return web.json_response(
        {
            "ok": True,
            "user": user,
            "expires_at": ctx["session"]["expires_at"],
            "bot_username": request.app.get(BOT_USERNAME_KEY) or "KohliOTPBot",
        }
    )


async def handle_auth_logout(request: web.Request) -> web.Response:
    db: KohliDatabase = request.app[DB_KEY]
    token = _extract_bearer_token(request)
    if not token:
        return _json_error(401, "NO_TOKEN", "No active session token provided.")
    sess = db.validate_session(token)
    revoked = db.revoke_session(token)
    if sess:
        db.log_activity(
            user_id=sess["user"]["user_id"],
            action="miniapp_logout",
            target="session",
            source="miniapp",
        )
    return web.json_response({"ok": True, "revoked": revoked})


async def handle_dashboard(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = dict(ctx["user"])
    user["remaining_label"] = _format_remaining(user)

    consented = db.list_consented_devices(
        viewer_user_id=user["user_id"],
        is_admin=user["is_admin"],
    )
    consented_online = sum(1 for d in consented if d["online"])
    consented_offline = len(consented) - consented_online

    cache = db.get_bot_state("global_device_cache", {}) or {}
    firebases = db.get_bot_state("global_firebases", []) or []
    recent_activity = db.list_activity(
        user_id=None if user["is_admin"] else user["user_id"],
        limit=8,
    )
    unread_count = db.count_unread_notifications(user["user_id"])

    return web.json_response(
        {
            "ok": True,
            "user": user,
            "stats": {
                "consented_total": len(consented),
                "consented_online": consented_online,
                "consented_offline": consented_offline,
                "pool_online": int(cache.get("raw_online_count") or cache.get("online_count") or 0),
                "pool_offline": int(cache.get("offline_count") or 0),
                "panels_count": len(firebases),
                "cache_updated_at": cache.get("updated_at") or "",
                "total_users": db.count_users() if user["is_admin"] else None,
                "active_sessions": db.count_active_sessions() if user["is_admin"] else None,
            },
            "per_fb": cache.get("per_fb") or {},
            "recent_activity": recent_activity,
            "unread_notifications": unread_count,
            "maintenance_mode": bool((db.get_bot_state("maintenance_mode", {}) or {}).get("enabled", False)),
            "captcha_enabled": bool((db.get_bot_state("captcha_enabled", {}) or {}).get("enabled", True)),
        }
    )


async def handle_stats(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = ctx["user"]

    consented = db.list_consented_devices(
        viewer_user_id=user["user_id"],
        is_admin=user["is_admin"],
    )
    cache = db.get_bot_state("global_device_cache", {}) or {}
    firebases = db.get_bot_state("global_firebases", []) or []
    channels = db.get_bot_state("required_channels", []) or []
    activities = db.list_activity(
        user_id=None if user["is_admin"] else user["user_id"],
        limit=100,
    )

    by_panel: Dict[str, Dict[str, int]] = {}
    for dev in consented:
        tag = dev["panel_tag"] or "LOCAL"
        bucket = by_panel.setdefault(tag, {"online": 0, "offline": 0, "total": 0})
        bucket["total"] += 1
        if dev["online"]:
            bucket["online"] += 1
        else:
            bucket["offline"] += 1

    return web.json_response(
        {
            "ok": True,
            "user_stats": {
                "referral_count": user["referral_count"],
                "has_access": user["has_access"],
                "remaining_seconds": user["remaining_seconds"],
                "remaining_label": _format_remaining(user),
                "recent_actions_count": len(activities),
            },
            "device_stats": {
                "consented_total": len(consented),
                "consented_online": sum(1 for d in consented if d["online"]),
                "consented_offline": sum(1 for d in consented if not d["online"]),
                "consented_by_panel": by_panel,
                "pool_online": int(cache.get("raw_online_count") or cache.get("online_count") or 0),
                "pool_offline": int(cache.get("offline_count") or 0),
                "per_fb": cache.get("per_fb") or {},
                "cache_updated_at": cache.get("updated_at") or "",
            },
            "system_stats": {
                "panels_count": len(firebases),
                "channels_count": len(channels),
                "total_users": db.count_users() if user["is_admin"] else None,
                "active_sessions": db.count_active_sessions() if user["is_admin"] else None,
            },
        }
    )


async def handle_devices_list(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = ctx["user"]

    q = request.query
    search = q.get("search", "")
    status = q.get("status", "all")
    panel = q.get("panel", "all")
    sort_by = q.get("sort", "status")
    order = q.get("order", "desc")
    include_revoked = q.get("include_revoked", "false").lower() == "true"

    devices = db.list_consented_devices(
        viewer_user_id=user["user_id"],
        is_admin=user["is_admin"],
        include_revoked_for_admin=include_revoked,
        search=search,
        status=status,
        panel=panel,
        sort_by=sort_by,
        order=order,
    )
    all_visible = db.list_consented_devices(
        viewer_user_id=user["user_id"],
        is_admin=user["is_admin"],
    )
    panels = sorted({d["panel_tag"] for d in all_visible if d["panel_tag"]})

    return web.json_response(
        {
            "ok": True,
            "devices": devices,
            "total": len(devices),
            "panels": panels,
        }
    )


async def handle_device_candidates(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    cache = db.get_bot_state("global_device_cache", {}) or {}
    raw_devices = cache.get("devices") or {}
    enrolled = {
        d["device_key"]
        for d in db.list_consented_devices(
            viewer_user_id=ctx["user"]["user_id"],
            is_admin=True,
            include_revoked_for_admin=True,
        )
    }
    candidates = []
    for key, info in list(raw_devices.items())[:100]:
        if not isinstance(info, dict) or key in enrolled:
            continue
        raw = info.get("raw") or {}
        candidates.append(
            {
                "device_key": key,
                "panel_tag": info.get("fb_tag", ""),
                "device_id": info.get("real_cid", key),
                "name": info.get("name", key),
                "phone": info.get("phone", ""),
                "online": bool(info.get("online")),
                "network": raw.get("network") or raw.get("operator") or "—",
                "android_version": raw.get("android") or raw.get("androidVersion") or raw.get("os") or "—",
                "battery": str(raw.get("battery") or raw.get("batteryLevel") or "—"),
            }
        )
    return web.json_response({"ok": True, "candidates": candidates})


async def handle_device_enroll(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = ctx["user"]

    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    if not isinstance(body, dict):
        return _json_error(400, "INVALID_BODY", "Expected JSON object.")

    device_id = str(body.get("device_id") or "").strip()
    panel_tag = str(body.get("panel_tag") or "ENROLLED").strip()[:24]
    device_key = str(body.get("device_key") or "").strip() or (f"{panel_tag}|{device_id}" if device_id else "")
    name = str(body.get("name") or device_id).strip()[:80]
    consent_granted = bool(body.get("consent_granted", False))
    consent_note = str(body.get("consent_note") or "").strip()[:240]

    if not device_key or not device_id:
        return _json_error(422, "VALIDATION_ERROR", "device_id and consent confirmation are required.")
    if not consent_granted:
        return _json_error(422, "CONSENT_REQUIRED", "Explicit owner consent is required to enroll a device.")

    consent_scope = str(body.get("consent_scope") or "owner_only").strip()
    if consent_scope not in ("owner_only", "shared_pool"):
        consent_scope = "owner_only"
    if consent_scope == "shared_pool" and not user["is_admin"]:
        consent_scope = "owner_only"

    device = db.enroll_device(
        device_key=device_key,
        panel_tag=panel_tag,
        device_id=device_id,
        name=name,
        phone=str(body.get("phone") or "").strip()[:20],
        network=str(body.get("network") or "—").strip()[:40],
        android_version=str(body.get("android_version") or "—").strip()[:30],
        battery=str(body.get("battery") or "—").strip()[:16],
        online=bool(body.get("online", True)),
        owner_user_id=user["user_id"],
        consent_granted=True,
        consent_scope=consent_scope,
        consent_note=consent_note or "Explicitly enrolled via Kohli OTP Panel",
        enrolled_by=user["user_id"],
    )
    db.log_activity(
        user_id=user["user_id"],
        action="device_enrolled",
        target=device_key,
        details={"scope": consent_scope},
        source="miniapp",
    )
    db.create_notification(
        user_id=user["user_id"],
        title="Device Enrolled",
        message=f"Device {device['name']} ({device_key}) enrolled with explicit consent.",
        category="success",
    )
    return web.json_response({"ok": True, "device": device}, status=201)


async def handle_device_consent_patch(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = ctx["user"]
    device_key = request.match_info["device_key"]

    existing = db.get_enrolled_device_raw(device_key)
    if not existing:
        return _json_error(404, "NOT_FOUND", "Device not found.")
    if not user["is_admin"] and existing["owner_user_id"] != user["user_id"]:
        return _json_error(403, "FORBIDDEN", "Only the device owner or an admin can modify consent.")

    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    if "consent_granted" not in (body or {}):
        return _json_error(422, "VALIDATION_ERROR", "consent_granted boolean is required.")

    consent_granted = bool(body["consent_granted"])
    consent_scope = body.get("consent_scope")
    if consent_scope is not None:
        if consent_scope not in ("owner_only", "shared_pool"):
            return _json_error(422, "VALIDATION_ERROR", "Invalid consent_scope.")
        if consent_scope == "shared_pool" and not user["is_admin"]:
            consent_scope = "owner_only"
    consent_note = body.get("consent_note")

    updated = db.set_device_consent(
        device_key,
        consent_granted=consent_granted,
        consent_scope=consent_scope,
        consent_note=str(consent_note)[:240] if consent_note is not None else None,
    )
    db.log_activity(
        user_id=user["user_id"],
        action="device_consent_updated",
        target=device_key,
        details={"consent_granted": consent_granted},
        source="miniapp",
    )
    return web.json_response({"ok": True, "device": updated})


async def handle_device_detail(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = ctx["user"]
    device_key = request.match_info["device_key"]

    device = db.get_consented_device(
        device_key,
        viewer_user_id=user["user_id"],
        is_admin=user["is_admin"],
    )
    if not device:
        return _json_error(404, "DEVICE_NOT_FOUND", "Consented device not found or access denied.")

    events = [
        item
        for item in db.list_activity(user_id=None if user["is_admin"] else user["user_id"], limit=50)
        if item.get("target") == device_key
    ][:10]
    return web.json_response({"ok": True, "device": device, "events": events})


async def handle_devices_refresh(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = ctx["user"]

    firebases = db.get_bot_state("global_firebases", []) or []
    cache = await refresh_firebase_metadata(firebases)
    db.set_bot_state("global_device_cache", cache, mirror_filename="global_devices_cache.json")
    updated_enrolled = db.sync_telemetry_for_enrolled(cache.get("devices") or {})
    db.log_activity(
        user_id=user["user_id"],
        action="devices_refresh",
        target=f"{len(firebases)} panels",
        details={"updated_enrolled": updated_enrolled, "pool_online": cache.get("online_count", 0)},
        source="miniapp",
    )
    return web.json_response(
        {
            "ok": True,
            "updated_enrolled": updated_enrolled,
            "pool_online": cache.get("raw_online_count", cache.get("online_count", 0)),
            "pool_offline": cache.get("offline_count", 0),
            "updated_at": cache.get("updated_at", ""),
        }
    )


async def handle_profile(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = dict(ctx["user"])
    bot_username = request.app.get(BOT_USERNAME_KEY) or "KohliOTPBot"
    user["remaining_label"] = _format_remaining(user)
    channels = db.get_bot_state("required_channels", []) or []
    return web.json_response(
        {
            "ok": True,
            "profile": user,
            "referral_link": f"https://t.me/{bot_username}?start=ref_{user['user_id']}",
            "required_channels": channels,
        }
    )


async def handle_notifications_list(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    uid = ctx["user"]["user_id"]
    items = db.list_notifications(uid, limit=50)
    unread = db.count_unread_notifications(uid)
    return web.json_response({"ok": True, "notifications": items, "unread_count": unread})


async def handle_notifications_read(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    uid = ctx["user"]["user_id"]
    try:
        body = await request.json()
    except Exception:
        body = {}

    notif_id = (body or {}).get("id")
    mark_all = bool((body or {}).get("all", False))
    if not mark_all and notif_id is None:
        return _json_error(422, "VALIDATION_ERROR", "Provide notification id or all=true.")

    count = db.mark_notifications_read(uid, None if mark_all else int(notif_id))
    return web.json_response(
        {
            "ok": True,
            "marked": count,
            "unread_count": db.count_unread_notifications(uid),
        }
    )


async def handle_activity_list(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = ctx["user"]

    source = request.query.get("source", "all")
    if source not in ("all", "bot", "miniapp"):
        source = "all"
    scope = request.query.get("scope", "mine")
    target_uid = None if (user["is_admin"] and scope == "all") else user["user_id"]
    try:
        limit = max(1, min(int(request.query.get("limit", "50")), 200))
    except ValueError:
        limit = 50

    items = db.list_activity(user_id=target_uid, source=source, limit=limit)
    return web.json_response({"ok": True, "activities": items})


async def handle_settings_get(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = ctx["user"]
    prefs = db.get_user_settings(user["user_id"])
    resp: Dict[str, Any] = {"ok": True, "settings": prefs, "is_admin": user["is_admin"]}
    if user["is_admin"]:
        resp["admin_controls"] = {
            "maintenance_mode": bool((db.get_bot_state("maintenance_mode", {}) or {}).get("enabled", False)),
            "captcha_enabled": bool((db.get_bot_state("captcha_enabled", {}) or {}).get("enabled", True)),
            "required_channels": db.get_bot_state("required_channels", []) or [],
        }
    return web.json_response(resp)


async def handle_settings_put(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = ctx["user"]

    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    if not isinstance(body, dict):
        return _json_error(400, "INVALID_BODY", "Expected JSON object.")

    saved_prefs = db.update_user_settings(user["user_id"], body.get("settings") or body)
    admin_controls = None

    if user["is_admin"] and isinstance(body.get("admin_controls"), dict):
        ac = body["admin_controls"]
        if "maintenance_mode" in ac:
            val = {"enabled": bool(ac["maintenance_mode"])}
            db.set_bot_state("maintenance_mode", val, mirror_filename="maintenance_mode.json")
        if "captcha_enabled" in ac:
            val = {"enabled": bool(ac["captcha_enabled"])}
            db.set_bot_state("captcha_enabled", val, mirror_filename="captcha_state.json")
        admin_controls = {
            "maintenance_mode": bool((db.get_bot_state("maintenance_mode", {}) or {}).get("enabled", False)),
            "captcha_enabled": bool((db.get_bot_state("captcha_enabled", {}) or {}).get("enabled", True)),
        }

    db.log_activity(
        user_id=user["user_id"],
        action="settings_updated",
        target="user_settings",
        details={"admin_updated": admin_controls is not None},
        source="miniapp",
    )
    return web.json_response({"ok": True, "settings": saved_prefs, "admin_controls": admin_controls})


async def handle_admin_gift(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    admin_uid = ctx["user"]["user_id"]

    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    target = str((body or {}).get("target") or "").strip()
    try:
        hours = float((body or {}).get("hours", 0))
    except (TypeError, ValueError):
        return _json_error(422, "VALIDATION_ERROR", "Valid numeric hours required.")

    if hours <= 0 or hours > 8760:
        return _json_error(422, "VALIDATION_ERROR", "Hours must be between 0.1 and 8760.")

    seconds = int(hours * 3600)
    if target.lower() == "all":
        users = db.list_users()
        for u in users:
            db.grant_user_access(u["user_id"], seconds)
        db.create_notification(
            user_id=None,
            title="Access Time Gifted",
            message=f"Admin gifted +{hours:g}h access to all users.",
            category="success",
        )
        db.log_activity(
            user_id=admin_uid,
            action="admin_gift_all",
            target=f"{len(users)} users",
            details={"hours": hours},
            source="miniapp",
        )
        return web.json_response({"ok": True, "gifted_count": len(users), "hours": hours})

    try:
        target_uid = int(target)
    except ValueError:
        return _json_error(422, "VALIDATION_ERROR", "Target must be 'all' or a numeric Telegram user ID.")

    updated = db.grant_user_access(target_uid, seconds)
    db.create_notification(
        user_id=target_uid,
        title="Access Time Gifted",
        message=f"You received +{hours:g}h access from Admin.",
        category="success",
    )
    db.log_activity(
        user_id=admin_uid,
        action="admin_gift_user",
        target=str(target_uid),
        details={"hours": hours},
        source="miniapp",
    )
    return web.json_response({"ok": True, "gifted_count": 1, "user_id": target_uid, "access_expires_at": updated["access_expires_at"]})


def create_app(
    *,
    settings: Optional[Settings] = None,
    db: Optional[KohliDatabase] = None,
    frontend_dir: Optional[Path] = None,
) -> web.Application:
    """Create and configure the aiohttp web application for Kohli OTP Panel."""
    cfg = settings or get_settings()
    database = db or KohliDatabase(
        cfg.db_path,
        data_dir=cfg.data_dir,
        admin_ids=cfg.admin_ids,
        database_url=cfg.database_url,
        require_postgres=cfg.require_postgres,
    )
    database.sync_from_legacy_json()

    static_dir = frontend_dir or (Path(__file__).resolve().parent.parent / "frontend")
    app = web.Application(middlewares=[cors_and_error_middleware])
    app[SETTINGS_KEY] = cfg
    app[DB_KEY] = database
    app[FRONTEND_DIR_KEY] = static_dir
    app[BOT_USERNAME_KEY] = ""
    app[RUNTIME_STATUS_KEY] = {"mode": "web_only", "bot_running": False, "bot_status": "disabled"}

    app.router.add_get("/api/health", handle_health)
    app.router.add_post("/api/auth/telegram", handle_auth_telegram)
    app.router.add_get("/api/auth/session", handle_auth_session)
    app.router.add_post("/api/auth/logout", handle_auth_logout)
    app.router.add_get("/api/dashboard", handle_dashboard)
    app.router.add_get("/api/stats", handle_stats)
    app.router.add_get("/api/devices", handle_devices_list)
    app.router.add_get("/api/devices/candidates", handle_device_candidates)
    app.router.add_post("/api/devices/enroll", handle_device_enroll)
    app.router.add_post("/api/devices/refresh", handle_devices_refresh)
    app.router.add_patch("/api/devices/{device_key}/consent", handle_device_consent_patch)
    app.router.add_get("/api/devices/{device_key}", handle_device_detail)
    app.router.add_get("/api/profile", handle_profile)
    app.router.add_get("/api/notifications", handle_notifications_list)
    app.router.add_post("/api/notifications/read", handle_notifications_read)
    app.router.add_get("/api/activity", handle_activity_list)
    app.router.add_get("/api/settings", handle_settings_get)
    app.router.add_put("/api/settings", handle_settings_put)
    app.router.add_post("/api/admin/gift", handle_admin_gift)

    async def handle_index(request: web.Request) -> web.FileResponse:
        return web.FileResponse(static_dir / "index.html")

    if static_dir.is_dir():
        app.router.add_get("/", handle_index)
        app.router.add_static("/", static_dir, show_index=False)

    async def _on_startup(application: web.Application) -> None:
        if cfg.bot_token and not application.get(BOT_USERNAME_KEY):
            application[BOT_USERNAME_KEY] = await fetch_bot_username(cfg.bot_token)

    async def _on_cleanup(application: web.Application) -> None:
        if db is None:
            database.close()

    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    return app


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    cfg = get_settings()
    app = create_app(settings=cfg)
    logger.info("Starting KOHLI OTP PANEL server on %s:%s", cfg.miniapp_host, cfg.miniapp_port)
    web.run_app(app, host=cfg.miniapp_host, port=cfg.miniapp_port)


if __name__ == "__main__":
    main()
