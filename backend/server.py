"""aiohttp backend API and static Mini App server for KOHLI OTP PANEL."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from aiohttp import web

from backend.auth import (
    InitDataError,
    SlidingWindowRateLimiter,
    check_telegram_channels_membership,
    fetch_bot_username,
    validate_telegram_init_data,
    verify_bot_channel_access,
)
from backend.firebase_sync import (
    normalize_firebase_url,
    probe_firebase_panel,
    refresh_firebase_metadata,
    split_firebase_url_and_auth,
)
from config.settings import Settings, get_settings
from database.db import DEFAULT_ONLINE_THRESHOLD_SEC, KohliDatabase

logger = logging.getLogger("KohliMiniAppAPI")

SETTINGS_KEY = web.AppKey("settings", Settings)
DB_KEY = web.AppKey("db", KohliDatabase)
FRONTEND_DIR_KEY = web.AppKey("frontend_dir", Path)
BOT_USERNAME_KEY = web.AppKey("bot_username", str)
RUNTIME_STATUS_KEY = web.AppKey("runtime_status", dict)
RATE_LIMITER_KEY = web.AppKey("rate_limiter", SlidingWindowRateLimiter)


def _format_remaining(user: Dict[str, Any]) -> str:
    if user.get("is_admin") or user.get("is_unlimited") or user.get("remaining_seconds") is None:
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


def _get_referral_hours(db: KohliDatabase, settings: Settings) -> float:
    raw = (db.get_bot_state("referral_hours", {}) or {}).get("hours", settings.referral_hours)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        val = float(settings.referral_hours)
    return max(0.5, min(val, 720.0))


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


def _client_ip(request: web.Request) -> str:
    fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return fwd or (request.remote or "unknown")


def _enforce_rate_limit(request: web.Request, bucket: str, *, limit: int, window_seconds: int) -> None:
    limiter: Optional[SlidingWindowRateLimiter] = request.app.get(RATE_LIMITER_KEY)
    if limiter is None:
        return
    key = f"{bucket}:{_client_ip(request)}"
    if not limiter.allow(key, limit=limit, window_seconds=window_seconds):
        raise web.HTTPTooManyRequests(reason="Too many requests. Please slow down.")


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
            code = "RATE_LIMITED" if http_exc.status == 429 else (
                "UNAUTHORIZED" if http_exc.status == 401 else (
                    "FORBIDDEN" if http_exc.status == 403 else "HTTP_ERROR"
                )
            )
            resp = _json_error(http_exc.status, code, http_exc.reason or "Request failed")
        except Exception as exc:
            logger.exception("Unhandled API error on %s %s", request.method, request.path)
            resp = _json_error(500, "INTERNAL_ERROR", "Internal server error.")

    if origin and (not allowed or origin in allowed):
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, X-Device-Token"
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
    db: KohliDatabase = request.app[DB_KEY]
    if not db.is_admin(ctx["user"]["user_id"]):
        raise web.HTTPForbidden(reason="Administrator permissions required.")
    return ctx


async def _issue_session_response(
    request: web.Request,
    user: Dict[str, Any],
    *,
    method_label: str,
) -> web.Response:
    db: KohliDatabase = request.app[DB_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    uid = int(user["user_id"])

    session = db.create_session(
        uid,
        ttl_seconds=settings.session_ttl_seconds,
        user_agent=request.headers.get("User-Agent", ""),
    )
    db.log_activity(
        user_id=uid,
        action=method_label,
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
    _enforce_rate_limit(request, "auth_tg", limit=20, window_seconds=60)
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
    is_admin = db.is_admin(uid)

    maint = bool((db.get_bot_state("maintenance_mode", {}) or {}).get("enabled", False))
    if maint and not is_admin:
        return _json_error(
            403,
            "MAINTENANCE_MODE",
            "System is currently in maintenance mode. Please try again later.",
        )

    channels = db.list_channels(include_private_links=False)
    joined_ok = True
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
    db.export_public_state()
    return await _issue_session_response(request, user, method_label="miniapp_login_initdata")


async def handle_auth_bot_key(request: web.Request) -> web.Response:
    """Authenticate using a single-use short-lived login key issued by the Telegram bot."""
    _enforce_rate_limit(request, "auth_key", limit=12, window_seconds=60)
    db: KohliDatabase = request.app[DB_KEY]
    settings: Settings = request.app[SETTINGS_KEY]

    try:
        payload = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Expected JSON body with key.")

    raw_key = str((payload or {}).get("key") or "").strip()
    if not raw_key:
        return _json_error(422, "VALIDATION_ERROR", "Bot login key is required.")

    user = db.consume_login_key(raw_key)
    if not user:
        return _json_error(401, "INVALID_BOT_KEY", "Login key is invalid, expired, or already used.")

    uid = int(user["user_id"])
    is_admin = db.is_admin(uid)
    maint = bool((db.get_bot_state("maintenance_mode", {}) or {}).get("enabled", False))
    if maint and not is_admin:
        return _json_error(
            403,
            "MAINTENANCE_MODE",
            "System is currently in maintenance mode. Please try again later.",
        )

    channels = db.list_channels(include_private_links=False)
    if channels and not is_admin and settings.bot_token:
        joined_ok, unjoined_channels = await check_telegram_channels_membership(
            settings.bot_token, uid, channels
        )
        if not joined_ok:
            return _json_error(
                403,
                "CHANNEL_JOIN_REQUIRED",
                "Join all required Telegram channels before signing in.",
                {"channels": unjoined_channels},
            )

    return await _issue_session_response(request, user, method_label="miniapp_login_bot_key")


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


async def handle_auth_issue_key(request: web.Request) -> web.Response:
    """Admin-only endpoint to issue a one-time short-lived Mini App login key."""
    ctx = _require_admin(request)
    _enforce_rate_limit(request, f"issue_key:{ctx['user']['user_id']}", limit=20, window_seconds=60)
    db: KohliDatabase = request.app[DB_KEY]
    admin_uid = int(ctx["user"]["user_id"])

    try:
        body = await request.json()
    except Exception:
        body = {}

    raw_target = (body or {}).get("user_id")
    if raw_target is None or str(raw_target).strip() == "":
        target_uid = admin_uid
    else:
        try:
            target_uid = int(raw_target)
        except (TypeError, ValueError):
            return _json_error(422, "VALIDATION_ERROR", "Valid numeric user_id is required.")
        if db.get_user(target_uid) is None:
            db.upsert_user(target_uid)

    issued = db.create_login_key(target_uid, ttl_seconds=600)
    db.log_activity(user_id=admin_uid, action="admin_issue_login_key", target=str(target_uid), source="miniapp")
    db.log_audit(actor_user_id=admin_uid, action="admin_issue_login_key", target=str(target_uid), source="miniapp")
    return web.json_response({"ok": True, "login_key": issued, "target_user_id": target_uid})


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
    settings: Settings = request.app[SETTINGS_KEY]
    user = dict(ctx["user"])
    user["remaining_label"] = _format_remaining(user)

    consented = db.list_consented_devices(
        viewer_user_id=user["user_id"],
        is_admin=user["is_admin"],
    )
    consented_online = sum(1 for d in consented if d["online"])
    consented_offline = len(consented) - consented_online
    bat_vals: List[int] = []
    for dev in consented:
        digits = "".join(ch for ch in str(dev.get("battery") or "") if ch.isdigit())
        if digits:
            val = int(digits)
            if 0 <= val <= 100:
                bat_vals.append(val)
    avg_battery = int(round(sum(bat_vals) / len(bat_vals))) if bat_vals else 0

    cache = db.get_bot_state("global_device_cache", {}) or {}
    firebases = db.get_bot_state("global_firebases", []) or []
    recent_activity = db.list_activity(
        user_id=None if user["is_admin"] else user["user_id"],
        limit=8,
    )
    unread_count = db.count_unread_notifications(user["user_id"])
    runtime_status = request.app.get(RUNTIME_STATUS_KEY) or {}

    return web.json_response(
        {
            "ok": True,
            "user": user,
            "referral_hours": _get_referral_hours(db, settings),
            "devices_preview": consented[:12],
            "stats": {
                "consented_total": len(consented),
                "consented_online": consented_online,
                "consented_offline": consented_offline,
                "avg_battery": avg_battery,
                "events_count": len(recent_activity),
                "pool_online": int(cache.get("raw_online_count") or cache.get("online_count") or 0),
                "pool_offline": int(cache.get("offline_count") or 0),
                "panels_count": len(firebases),
                "sync_ms": int(cache.get("sync_ms") or 0),
                "cache_updated_at": cache.get("updated_at") or "",
                "total_users": db.count_users() if user["is_admin"] else None,
                "active_sessions": db.count_active_sessions() if user["is_admin"] else None,
                "bot_running": bool(runtime_status.get("bot_running", False)),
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
    channels = db.list_channels(include_private_links=False)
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
    has_phone_param = str(q.get("has_phone") or "").strip().lower()
    only_phone_cfg = bool((db.get_bot_state("only_phone_devices", {}) or {}).get("enabled", False))
    has_phone_only = (
        True if has_phone_param in {"1", "true", "yes"}
        else False if has_phone_param in {"0", "false", "all"}
        else only_phone_cfg
    )

    devices = db.list_consented_devices(
        viewer_user_id=user["user_id"],
        is_admin=user["is_admin"],
        include_revoked_for_admin=include_revoked,
        search=search,
        status=status,
        panel=panel,
        has_phone_only=has_phone_only,
        sort_by=sort_by,
        order=order,
    )
    all_visible = db.list_consented_devices(
        viewer_user_id=user["user_id"],
        is_admin=user["is_admin"],
    )
    panels = sorted({d["panel_tag"] for d in all_visible if d["panel_tag"]})
    cache = db.get_bot_state("global_device_cache", {}) or {}
    pending_firebase_count = max(0, len(cache.get("devices") or {}) - len(all_visible))

    return web.json_response(
        {
            "ok": True,
            "devices": devices,
            "total": len(devices),
            "panels": panels,
            "has_phone_only": has_phone_only,
            "only_phone_devices_default": only_phone_cfg,
            "pending_firebase_count": pending_firebase_count if user["is_admin"] else 0,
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
    only_phone_cfg = bool((db.get_bot_state("only_phone_devices", {}) or {}).get("enabled", False))
    has_phone_only = str(request.query.get("has_phone") or "").strip().lower() in {"1", "true", "yes"} or only_phone_cfg
    candidates = []
    for key, info in list(raw_devices.items())[:200]:
        if not isinstance(info, dict) or key in enrolled:
            continue
        if has_phone_only and not str(info.get("phone") or "").strip():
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
    _enforce_rate_limit(request, f"enroll:{ctx['user']['user_id']}", limit=20, window_seconds=60)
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

    status_source = str(body.get("status_source") or "heartbeat").strip()
    if status_source not in ("heartbeat", "firebase"):
        status_source = "heartbeat"

    threshold_cfg = (db.get_bot_state("online_threshold_sec", {}) or {}).get(
        "seconds", DEFAULT_ONLINE_THRESHOLD_SEC
    )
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
        status_source=status_source,
        online_threshold_sec=int(threshold_cfg),
        issue_heartbeat_token=True,
    )
    db.log_activity(
        user_id=user["user_id"],
        action="device_enrolled",
        target=device["device_uid"],
        details={"scope": consent_scope, "device_key": device_key},
        source="miniapp",
    )
    db.log_audit(
        actor_user_id=user["user_id"],
        action="device_enrolled",
        target=device["device_uid"],
        details={"scope": consent_scope, "panel_tag": panel_tag},
        source="miniapp",
    )
    db.create_notification(
        user_id=user["user_id"],
        title="Device Enrolled",
        message=f"Device {device['name']} ({device['device_uid']}) enrolled with explicit consent.",
        category="success",
    )
    return web.json_response({"ok": True, "device": device}, status=201)


async def handle_device_heartbeat(request: web.Request) -> web.Response:
    """Authenticated device heartbeat endpoint updating server-side online status."""
    _enforce_rate_limit(request, "heartbeat", limit=120, window_seconds=60)
    db: KohliDatabase = request.app[DB_KEY]

    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    if not isinstance(body, dict):
        return _json_error(400, "INVALID_BODY", "Expected JSON object.")

    device_id_or_uid = str(body.get("device_uid") or body.get("device_key") or "").strip()
    hb_token = (
        request.headers.get("X-Device-Token", "").strip()
        or _extract_bearer_token(request)
        or str(body.get("heartbeat_token") or "").strip()
    )
    if not device_id_or_uid or not hb_token:
        return _json_error(401, "DEVICE_AUTH_REQUIRED", "device_uid and heartbeat token are required.")

    updated = db.record_device_heartbeat(
        device_uid_or_key=device_id_or_uid,
        heartbeat_token=hb_token,
        battery=body.get("battery"),
        network=body.get("network"),
        android_version=body.get("android_version"),
        name=body.get("name"),
    )
    if not updated:
        return _json_error(401, "INVALID_HEARTBEAT_CREDENTIALS", "Invalid device token or consent revoked.")
    return web.json_response({"ok": True, "device": updated})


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
        actor_user_id=user["user_id"],
        consent_scope=consent_scope,
        consent_note=str(consent_note)[:240] if consent_note is not None else None,
    )
    db.log_activity(
        user_id=user["user_id"],
        action="device_consent_updated",
        target=existing["device_uid"],
        details={"consent_granted": consent_granted},
        source="miniapp",
    )
    db.log_audit(
        actor_user_id=user["user_id"],
        action="device_consent_updated",
        target=existing["device_uid"],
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

    device_out = dict(device)
    if user["is_admin"]:
        fb_url = ""
        cache_dev = ((db.get_bot_state("global_device_cache", {}) or {}).get("devices") or {}).get(device["device_key"])
        if isinstance(cache_dev, dict) and cache_dev.get("fb_url"):
            fb_url = str(cache_dev["fb_url"]).strip()
        if not fb_url and device.get("panel_tag"):
            tag = str(device["panel_tag"]).strip().upper()
            for idx, fb in enumerate(db.get_bot_state("global_firebases", []) or [], start=1):
                if isinstance(fb, dict) and str(fb.get("tag") or f"FB{idx}").strip().upper() == tag:
                    fb_url = str(fb.get("url") or "").strip()
                    break
        device_out["fb_url"] = fb_url

    events = db.list_consent_records(device["device_uid"], limit=20)
    return web.json_response({"ok": True, "device": device_out, "events": events})


async def _perform_firebase_sync(db: KohliDatabase) -> Dict[str, Any]:
    """Refresh all configured Firebase panels and sync telemetry for consented devices."""
    firebases = db.get_bot_state("global_firebases", []) or []
    cache = await refresh_firebase_metadata(firebases)
    db.set_bot_state("global_device_cache", cache, mirror_filename="global_devices_cache.json")
    updated_enrolled = db.sync_telemetry_for_enrolled(cache.get("devices") or {})
    return {
        "panels_count": len(firebases),
        "updated_enrolled": updated_enrolled,
        "pool_online": cache.get("raw_online_count", cache.get("online_count", 0)),
        "pool_offline": cache.get("offline_count", 0),
        "sync_ms": int(cache.get("sync_ms") or 0),
        "updated_at": cache.get("updated_at", ""),
    }


async def handle_devices_refresh(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    _enforce_rate_limit(request, f"refresh:{ctx['user']['user_id']}", limit=15, window_seconds=60)
    db: KohliDatabase = request.app[DB_KEY]
    user = ctx["user"]

    sync_res = await _perform_firebase_sync(db)
    db.log_activity(
        user_id=user["user_id"],
        action="devices_refresh",
        target=f"{sync_res['panels_count']} panels",
        details={"updated_enrolled": sync_res["updated_enrolled"], "pool_online": sync_res["pool_online"]},
        source="miniapp",
    )
    return web.json_response({"ok": True, **sync_res})


async def handle_profile(request: web.Request) -> web.Response:
    ctx = _require_auth(request)
    db: KohliDatabase = request.app[DB_KEY]
    user = dict(ctx["user"])
    bot_username = request.app.get(BOT_USERNAME_KEY) or "KohliOTPBot"
    user["remaining_label"] = _format_remaining(user)
    channels = db.list_channels(include_private_links=user["is_admin"])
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
            "online_threshold_sec": int(
                (db.get_bot_state("online_threshold_sec", {}) or {}).get("seconds", DEFAULT_ONLINE_THRESHOLD_SEC)
            ),
            "required_channels": db.list_channels(include_private_links=True),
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
        if "online_threshold_sec" in ac:
            sec = max(30, min(int(ac["online_threshold_sec"]), 3600))
            db.set_bot_state("online_threshold_sec", {"seconds": sec})
        admin_controls = {
            "maintenance_mode": bool((db.get_bot_state("maintenance_mode", {}) or {}).get("enabled", False)),
            "captcha_enabled": bool((db.get_bot_state("captcha_enabled", {}) or {}).get("enabled", True)),
            "online_threshold_sec": int(
                (db.get_bot_state("online_threshold_sec", {}) or {}).get("seconds", DEFAULT_ONLINE_THRESHOLD_SEC)
            ),
        }
        db.log_audit(
            actor_user_id=user["user_id"],
            action="admin_config_updated",
            target="bot_controls",
            details=admin_controls,
            source="miniapp",
        )

    db.log_activity(
        user_id=user["user_id"],
        action="settings_updated",
        target="user_settings",
        details={"admin_updated": admin_controls is not None},
        source="miniapp",
    )
    return web.json_response({"ok": True, "settings": saved_prefs, "admin_controls": admin_controls})


# ======================================================================
# ADMIN PANEL API ROUTES
# ======================================================================
async def handle_admin_overview(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    runtime_status = request.app.get(RUNTIME_STATUS_KEY) or {}

    users = db.list_users()
    devices = db.list_consented_devices(
        viewer_user_id=ctx["user"]["user_id"],
        is_admin=True,
        include_revoked_for_admin=True,
    )
    cache = db.get_bot_state("global_device_cache", {}) or {}
    raw_fb_devices = cache.get("devices") or {}
    enrolled_keys = {d["device_key"] for d in devices}
    pending_count = sum(1 for k in raw_fb_devices.keys() if k not in enrolled_keys)
    channels = db.list_channels(include_private_links=True)
    firebases = db.get_bot_state("global_firebases", []) or []

    return web.json_response(
        {
            "ok": True,
            "overview": {
                "users_total": len(users),
                "admins_total": sum(1 for u in users if u["is_admin"]),
                "active_access_users": sum(1 for u in users if u["has_access"]),
                "consented_devices": sum(1 for d in devices if d["consent_granted"]),
                "consented_online": sum(1 for d in devices if d["consent_granted"] and d["online"]),
                "pending_firebase_devices": pending_count,
                "firebases_count": len(firebases),
                "channels_count": len(channels),
                "active_sessions": db.count_active_sessions(),
                "audit_count": len(db.list_audit_logs(limit=200)),
            },
            "system": {
                "db_ok": db.ping(),
                "db_backend": db.backend_name,
                "mode": runtime_status.get("mode", "web_only"),
                "bot_running": bool(runtime_status.get("bot_running", False)),
                "bot_status": runtime_status.get("bot_status", "not_started"),
                "webapp_url_configured": settings.is_https_webapp,
                "maintenance_mode": bool((db.get_bot_state("maintenance_mode", {}) or {}).get("enabled", False)),
                "captcha_enabled": bool((db.get_bot_state("captcha_enabled", {}) or {}).get("enabled", True)),
                "only_phone_devices": bool((db.get_bot_state("only_phone_devices", {}) or {}).get("enabled", False)),
                "referral_hours": _get_referral_hours(db, settings),
                "sync_ms": int((db.get_bot_state("global_device_cache", {}) or {}).get("sync_ms") or 0),
                "online_threshold_sec": int(
                    (db.get_bot_state("online_threshold_sec", {}) or {}).get("seconds", DEFAULT_ONLINE_THRESHOLD_SEC)
                ),
            },
        }
    )


async def handle_admin_users(request: web.Request) -> web.Response:
    _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    users = db.list_users()
    for u in users:
        u["remaining_label"] = _format_remaining(u)
    return web.json_response({"ok": True, "users": users})


async def handle_admin_user_role(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    try:
        target_uid = int(request.match_info["user_id"])
    except ValueError:
        return _json_error(422, "VALIDATION_ERROR", "Invalid numeric user_id.")
    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    role = str((body or {}).get("role") or "").strip().lower()
    if role not in ("admin", "user"):
        return _json_error(422, "VALIDATION_ERROR", "role must be 'admin' or 'user'.")
    try:
        updated = db.set_user_role(ctx["user"]["user_id"], target_uid, role)
    except ValueError as exc:
        return _json_error(403, "ROOT_ADMIN_PROTECTED", str(exc))
    return web.json_response({"ok": True, "user": updated})


async def handle_admin_devices(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    devices = db.list_consented_devices(
        viewer_user_id=ctx["user"]["user_id"],
        is_admin=True,
        include_revoked_for_admin=True,
    )
    cache = db.get_bot_state("global_device_cache", {}) or {}
    raw_devices = cache.get("devices") or {}
    enrolled_keys = {d["device_key"] for d in devices}
    candidates = []
    for key, info in list(raw_devices.items())[:250]:
        if not isinstance(info, dict) or key in enrolled_keys:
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
    return web.json_response({"ok": True, "devices": devices, "candidates": candidates})


def _enroll_cached_firebase_devices(
    db: KohliDatabase,
    *,
    actor_user_id: int,
    selected_keys: Optional[List[str]] = None,
    scope: str = "shared_pool",
    note: str = "Admin verified owner consent for Firebase panel",
) -> List[Dict[str, Any]]:
    cache = db.get_bot_state("global_device_cache", {}) or {}
    raw_devices = cache.get("devices") or {}
    keys_to_enroll = list(raw_devices.keys()) if not selected_keys else [str(k) for k in selected_keys]
    enrolled: List[Dict[str, Any]] = []
    for key in keys_to_enroll[:250]:
        info = raw_devices.get(key)
        if not isinstance(info, dict):
            continue
        raw = info.get("raw") or {}
        battery = raw.get("battery") or raw.get("batteryLevel") or "—"
        if isinstance(battery, (int, float)):
            battery = f"{int(battery)}%"
        network = (
            raw.get("network")
            or raw.get("operator")
            or raw.get("operatorName")
            or raw.get("simOperator")
            or raw.get("networkName")
            or "—"
        )
        android_ver = (
            raw.get("android")
            or raw.get("androidVersion")
            or raw.get("androidRelease")
            or raw.get("os")
            or raw.get("osVersion")
            or "—"
        )
        dev = db.enroll_device(
            device_key=key,
            panel_tag=str(info.get("fb_tag") or "FB"),
            device_id=str(info.get("real_cid") or key),
            name=str(info.get("name") or info.get("real_cid") or key),
            phone=str(info.get("phone") or ""),
            network=str(network),
            android_version=str(android_ver),
            battery=str(battery),
            online=bool(info.get("online")),
            owner_user_id=actor_user_id,
            consent_granted=True,
            consent_scope=scope,
            consent_note=note,
            enrolled_by=actor_user_id,
            status_source="firebase",
            issue_heartbeat_token=True,
        )
        enrolled.append(dev)
    return enrolled


async def handle_admin_approve_firebase_devices(request: web.Request) -> web.Response:
    """Admin explicitly records owner consent for Firebase-discovered devices."""
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        body = {}

    if not bool((body or {}).get("consent_confirmed", False)):
        return _json_error(422, "CONSENT_REQUIRED", "Explicit owner consent confirmation is required.")

    keys = (body or {}).get("device_keys")
    scope = str((body or {}).get("consent_scope") or "shared_pool").strip()
    if scope not in ("owner_only", "shared_pool"):
        scope = "shared_pool"
    note = str((body or {}).get("consent_note") or "Admin verified owner consent for Firebase panel").strip()[:240]

    enrolled = _enroll_cached_firebase_devices(
        db,
        actor_user_id=ctx["user"]["user_id"],
        selected_keys=[str(k) for k in keys] if keys else None,
        scope=scope,
        note=note,
    )

    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_approve_firebase_devices",
        target=f"{len(enrolled)} devices",
        details={"scope": scope},
        source="miniapp",
    )
    return web.json_response({"ok": True, "enrolled_count": len(enrolled), "devices": enrolled})


async def handle_admin_delete_device(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    device_key = request.match_info["device_key"]
    deleted = db.delete_device(device_key)
    if not deleted:
        return _json_error(404, "NOT_FOUND", "Device not found.")
    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_delete_device",
        target=device_key,
        source="miniapp",
    )
    return web.json_response({"ok": True, "deleted": True})


async def handle_admin_channels_list(request: web.Request) -> web.Response:
    _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    return web.json_response({"ok": True, "channels": db.list_channels(include_private_links=True)})


async def handle_admin_channels_add(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    settings: Settings = request.app[SETTINGS_KEY]

    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    raw_chat = str((body or {}).get("chat_id") or "").strip()
    title = str((body or {}).get("title") or "").strip()
    invite_link = str((body or {}).get("invite_link") or "").strip()
    is_default = bool((body or {}).get("is_default", False))

    if raw_chat.startswith("https://t.me/") and not raw_chat.startswith("https://t.me/+"):
        slug = raw_chat.rstrip("/").rsplit("/", 1)[-1].split("?", 1)[0]
        if slug and slug != "joinchat":
            raw_chat = f"@{slug}"

    is_public = bool(re.fullmatch(r"@[A-Za-z0-9_]{5,32}", raw_chat))
    is_private_id = bool(re.fullmatch(r"-100\d{5,20}", raw_chat))

    if not is_public and not is_private_id:
        return _json_error(
            422,
            "VALIDATION_ERROR",
            "Provide a public @username or a private channel ID (-100...).",
        )
    if is_private_id and invite_link and not invite_link.startswith("https://t.me/"):
        return _json_error(422, "VALIDATION_ERROR", "Private invite link must start with https://t.me/.")

    bot_verified = False
    if settings.bot_token and bool((body or {}).get("verify_bot", True)):
        check = await verify_bot_channel_access(settings.bot_token, raw_chat)
        if check.get("ok"):
            bot_verified = bool(check.get("verified"))
            if not title:
                title = str(check.get("title") or raw_chat)

    channel = db.upsert_channel(
        chat_id=raw_chat,
        title=title or raw_chat,
        is_private=is_private_id,
        invite_link=invite_link,
        is_default=is_default,
        bot_verified=bot_verified,
    )
    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_channel_added",
        target=raw_chat,
        details={"is_private": is_private_id, "is_default": is_default, "bot_verified": bot_verified},
        source="miniapp",
    )
    return web.json_response({"ok": True, "channel": channel}, status=201)


async def handle_admin_channel_patch(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    ch_id = request.match_info["channel_id"]

    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    existing = db.get_channel(ch_id, include_private_links=True)
    if not existing:
        return _json_error(404, "NOT_FOUND", "Channel not found.")

    if bool((body or {}).get("is_default")):
        updated = db.set_default_channel(ch_id)
        db.log_audit(
            actor_user_id=ctx["user"]["user_id"],
            action="admin_default_channel_changed",
            target=existing["chat_id"],
            source="miniapp",
        )
        return web.json_response({"ok": True, "channel": updated})

    updated = db.upsert_channel(
        chat_id=existing["chat_id"],
        title=str((body or {}).get("title") or existing["title"]),
        is_private=existing["is_private"],
        invite_link=str((body or {}).get("invite_link") if "invite_link" in (body or {}) else existing["invite_link"]),
        is_default=existing["is_default"],
        bot_verified=existing["bot_verified"],
    )
    return web.json_response({"ok": True, "channel": updated})


async def handle_admin_channel_verify(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    ch_id = request.match_info["channel_id"]

    existing = db.get_channel(ch_id, include_private_links=True)
    if not existing:
        return _json_error(404, "NOT_FOUND", "Channel not found.")

    check = await verify_bot_channel_access(settings.bot_token, existing["chat_id"])
    updated = db.mark_channel_verified(ch_id, bool(check.get("verified")))
    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_channel_verified",
        target=existing["chat_id"],
        details={"verified": bool(check.get("verified")), "error": check.get("error", "")},
        source="miniapp",
    )
    return web.json_response({"ok": True, "channel": updated, "check": check})


async def handle_admin_channel_delete(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    ch_id = request.match_info["channel_id"]
    existing = db.get_channel(ch_id, include_private_links=True)
    if not existing:
        return _json_error(404, "NOT_FOUND", "Channel not found.")
    db.delete_channel(ch_id)
    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_channel_deleted",
        target=existing["chat_id"],
        source="miniapp",
    )
    return web.json_response({"ok": True, "deleted": True})


def _public_firebases(firebases: List[dict]) -> List[Dict[str, Any]]:
    return [
        {
            "url": f.get("url", ""),
            "tag": f.get("tag", ""),
            "has_auth": bool(f.get("auth")),
        }
        for f in firebases
        if isinstance(f, dict) and f.get("url")
    ]


async def handle_admin_firebases_list(request: web.Request) -> web.Response:
    _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    firebases = db.get_bot_state("global_firebases", []) or []
    cache = db.get_bot_state("global_device_cache", {}) or {}
    return web.json_response(
        {"ok": True, "firebases": _public_firebases(firebases), "per_fb": cache.get("per_fb") or {}}
    )


async def handle_admin_firebases_add(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    url, fb_auth = split_firebase_url_and_auth(
        str((body or {}).get("url") or ""),
        (body or {}).get("auth"),
    )
    if not url:
        return _json_error(422, "VALIDATION_ERROR", "Valid HTTPS firebaseio.com or firebasedatabase.app URL required.")

    firebases = list(db.get_bot_state("global_firebases", []) or [])
    if any(str(f.get("url", "")).rstrip("/") == url for f in firebases if isinstance(f, dict)):
        return _json_error(409, "DUPLICATE_FIREBASE", "This Firebase panel is already registered.")

    probe = {"ok": True, "online": 0, "offline": 0}
    if not bool((body or {}).get("skip_probe", False)):
        probe = await probe_firebase_panel(url, auth=fb_auth)
        if not probe.get("ok"):
            return _json_error(422, "FIREBASE_UNREACHABLE", str(probe.get("error") or "Firebase unreachable."))

    new_tag = f"FB{len(firebases) + 1}"
    entry: Dict[str, Any] = {"url": url, "tag": new_tag}
    if fb_auth:
        entry["auth"] = fb_auth
    firebases.append(entry)
    db.set_bot_state("global_firebases", firebases, mirror_filename="global_firebases.json")
    cache = await refresh_firebase_metadata(firebases)
    db.set_bot_state("global_device_cache", cache, mirror_filename="global_devices_cache.json")
    db.sync_telemetry_for_enrolled(cache.get("devices") or {})

    panel_keys = [
        k for k, v in (cache.get("devices") or {}).items()
        if isinstance(v, dict) and v.get("fb_tag") == new_tag
    ]
    enrolled: List[Dict[str, Any]] = []
    if bool((body or {}).get("auto_approve", False)) and panel_keys:
        enrolled = _enroll_cached_firebase_devices(
            db,
            actor_user_id=ctx["user"]["user_id"],
            selected_keys=panel_keys,
            scope="shared_pool",
            note=f"Auto-enrolled during Firebase scan ({new_tag})",
        )

    scanned_devices = [
        {
            "device_key": k,
            "device_id": v.get("real_cid", k),
            "name": v.get("name", ""),
            "phone": v.get("phone", ""),
            "online": bool(v.get("online")),
            "panel_tag": v.get("fb_tag", new_tag),
            "battery": (v.get("raw") or {}).get("battery") or (v.get("raw") or {}).get("batteryLevel") or "—",
            "network": (v.get("raw") or {}).get("network") or (v.get("raw") or {}).get("operator") or "—",
            "android_version": (v.get("raw") or {}).get("androidVersion") or (v.get("raw") or {}).get("android") or "—",
            "enrolled": bool(db.get_enrolled_device_raw(k)),
        }
        for k, v in (cache.get("devices") or {}).items()
        if isinstance(v, dict) and v.get("fb_tag") == new_tag
    ]

    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_firebase_added",
        target=new_tag,
        details={"scanned": len(scanned_devices), "enrolled": len(enrolled)},
        source="miniapp",
    )
    return web.json_response(
        {
            "ok": True,
            "tag": new_tag,
            "probe": probe,
            "firebases": _public_firebases(firebases),
            "scanned_count": len(scanned_devices),
            "enrolled_count": len(enrolled),
            "devices": scanned_devices,
        },
        status=201,
    )


async def handle_admin_firebases_scan(request: web.Request) -> web.Response:
    """Add (if new) and immediately scan all devices on a Firebase panel."""
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    firebases = list(db.get_bot_state("global_firebases", []) or [])
    idx_raw = (body or {}).get("idx")
    if idx_raw is not None and str(idx_raw).strip() != "":
        try:
            idx = int(idx_raw)
        except (TypeError, ValueError):
            return _json_error(422, "VALIDATION_ERROR", "Invalid Firebase index.")
        if idx < 0 or idx >= len(firebases):
            return _json_error(404, "NOT_FOUND", "Firebase index out of range.")
        target_entry = firebases[idx]
        url = str(target_entry.get("url") or "").strip().rstrip("/")
        fb_auth = (body or {}).get("auth") or target_entry.get("auth")
        target_tag = str(target_entry.get("tag") or f"FB{idx + 1}")
    else:
        url, fb_auth = split_firebase_url_and_auth(
            str((body or {}).get("url") or ""),
            (body or {}).get("auth"),
        )
        if not url:
            return _json_error(422, "VALIDATION_ERROR", "Valid HTTPS firebaseio.com or firebasedatabase.app URL required.")
        probe = await probe_firebase_panel(url, auth=fb_auth)
        if not probe.get("ok"):
            return _json_error(422, "FIREBASE_UNREACHABLE", str(probe.get("error") or "Firebase unreachable."))

        existing = next(
            (f for f in firebases if isinstance(f, dict) and str(f.get("url", "")).rstrip("/") == url),
            None,
        )
        if existing:
            if fb_auth:
                existing["auth"] = fb_auth
            target_tag = str(existing.get("tag") or "FB1")
        else:
            target_tag = f"FB{len(firebases) + 1}"
            if bool((body or {}).get("save", True)):
                new_entry: Dict[str, Any] = {"url": url, "tag": target_tag}
                if fb_auth:
                    new_entry["auth"] = fb_auth
                firebases.append(new_entry)

    if bool((body or {}).get("save", True)):
        db.set_bot_state("global_firebases", firebases, mirror_filename="global_firebases.json")

    scan_list = firebases if any(str(f.get("url", "")).rstrip("/") == url for f in firebases if isinstance(f, dict)) else (
        firebases + [{"url": url, "tag": target_tag, **({"auth": fb_auth} if fb_auth else {})}]
    )
    cache = await refresh_firebase_metadata(scan_list)
    db.set_bot_state("global_device_cache", cache, mirror_filename="global_devices_cache.json")
    db.sync_telemetry_for_enrolled(cache.get("devices") or {})

    panel_keys = [
        k for k, v in (cache.get("devices") or {}).items()
        if isinstance(v, dict) and v.get("fb_tag") == target_tag
    ]
    enrolled: List[Dict[str, Any]] = []
    if bool((body or {}).get("auto_approve", True)) and panel_keys:
        enrolled = _enroll_cached_firebase_devices(
            db,
            actor_user_id=ctx["user"]["user_id"],
            selected_keys=panel_keys,
            scope="shared_pool",
            note=f"Scanned & enrolled from {target_tag}",
        )

    scanned_devices = [
        {
            "device_key": k,
            "device_id": v.get("real_cid", k),
            "name": v.get("name", ""),
            "phone": v.get("phone", ""),
            "online": bool(v.get("online")),
            "panel_tag": v.get("fb_tag", target_tag),
            "battery": (v.get("raw") or {}).get("battery") or (v.get("raw") or {}).get("batteryLevel") or "—",
            "network": (v.get("raw") or {}).get("network") or (v.get("raw") or {}).get("operator") or "—",
            "android_version": (v.get("raw") or {}).get("androidVersion") or (v.get("raw") or {}).get("android") or "—",
            "enrolled": bool(db.get_enrolled_device_raw(k)),
        }
        for k, v in (cache.get("devices") or {}).items()
        if isinstance(v, dict) and v.get("fb_tag") == target_tag
    ]
    online_cnt = sum(1 for d in scanned_devices if d["online"])
    offline_cnt = len(scanned_devices) - online_cnt

    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_firebase_scanned",
        target=target_tag,
        details={"total": len(scanned_devices), "online": online_cnt, "enrolled": len(enrolled)},
        source="miniapp",
    )
    return web.json_response(
        {
            "ok": True,
            "tag": target_tag,
            "url": url,
            "total": len(scanned_devices),
            "online": online_cnt,
            "offline": offline_cnt,
            "enrolled_count": len(enrolled),
            "devices": scanned_devices,
            "firebases": _public_firebases(firebases),
        }
    )


async def handle_admin_firebases_delete(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    try:
        idx = int(request.match_info["idx"])
    except ValueError:
        return _json_error(422, "VALIDATION_ERROR", "Invalid Firebase index.")

    firebases = list(db.get_bot_state("global_firebases", []) or [])
    if idx < 0 or idx >= len(firebases):
        return _json_error(404, "NOT_FOUND", "Firebase index out of range.")

    removed = firebases.pop(idx)
    retagged = [
        {
            "url": item["url"],
            "tag": f"FB{i + 1}",
            **({"auth": item["auth"]} if item.get("auth") else {}),
        }
        for i, item in enumerate(firebases)
    ]
    db.set_bot_state("global_firebases", retagged, mirror_filename="global_firebases.json")
    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_firebase_deleted",
        target=str(removed.get("tag") or idx),
        source="miniapp",
    )
    return web.json_response({"ok": True, "firebases": _public_firebases(retagged)})


async def handle_admin_audit_logs(request: web.Request) -> web.Response:
    _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    try:
        limit = max(1, min(int(request.query.get("limit", "100")), 200))
    except ValueError:
        limit = 100
    return web.json_response({"ok": True, "audit_logs": db.list_audit_logs(limit=limit)})


async def handle_admin_config_put(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")
    if not isinstance(body, dict):
        return _json_error(400, "INVALID_BODY", "Expected JSON object.")

    if "maintenance_mode" in body:
        db.set_bot_state("maintenance_mode", {"enabled": bool(body["maintenance_mode"])}, mirror_filename="maintenance_mode.json")
    if "captcha_enabled" in body:
        db.set_bot_state("captcha_enabled", {"enabled": bool(body["captcha_enabled"])}, mirror_filename="captcha_state.json")
    if "only_phone_devices" in body:
        db.set_bot_state("only_phone_devices", {"enabled": bool(body["only_phone_devices"])})
    if "referral_hours" in body:
        try:
            ref_h = float(body["referral_hours"])
        except (TypeError, ValueError):
            return _json_error(422, "VALIDATION_ERROR", "referral_hours must be numeric.")
        if ref_h < 0.5 or ref_h > 720:
            return _json_error(422, "VALIDATION_ERROR", "referral_hours must be between 0.5 and 720.")
        db.set_bot_state("referral_hours", {"hours": round(ref_h, 2)})
    if "online_threshold_sec" in body:
        sec = max(30, min(int(body["online_threshold_sec"]), 3600))
        db.set_bot_state("online_threshold_sec", {"seconds": sec})

    cfg_out = {
        "maintenance_mode": bool((db.get_bot_state("maintenance_mode", {}) or {}).get("enabled", False)),
        "captcha_enabled": bool((db.get_bot_state("captcha_enabled", {}) or {}).get("enabled", True)),
        "only_phone_devices": bool((db.get_bot_state("only_phone_devices", {}) or {}).get("enabled", False)),
        "referral_hours": _get_referral_hours(db, settings),
        "online_threshold_sec": int(
            (db.get_bot_state("online_threshold_sec", {}) or {}).get("seconds", DEFAULT_ONLINE_THRESHOLD_SEC)
        ),
    }
    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_config_updated",
        target="system_config",
        details=cfg_out,
        source="miniapp",
    )
    return web.json_response({"ok": True, "config": cfg_out})


async def handle_admin_gift(request: web.Request) -> web.Response:
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    admin_uid = ctx["user"]["user_id"]

    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    target = str((body or {}).get("target") or "").strip()
    is_unlimited = bool((body or {}).get("unlimited", False))
    try:
        hours = 0.0 if is_unlimited else float((body or {}).get("hours", 0))
    except (TypeError, ValueError):
        return _json_error(422, "VALIDATION_ERROR", "Valid numeric hours required.")

    if not is_unlimited and (hours <= 0 or hours > 8760):
        return _json_error(422, "VALIDATION_ERROR", "Hours must be between 0.1 and 8760 (or unlimited=true).")

    seconds = 0 if is_unlimited else int(hours * 3600)
    duration_label = "Unlimited" if is_unlimited else f"+{hours:g}h"
    if target.lower() == "all":
        users = db.list_users()
        for u in users:
            db.grant_user_access(u["user_id"], seconds, unlimited=is_unlimited)
        db.create_notification(
            user_id=None,
            title="Access Time Gifted",
            message=f"Admin gifted {duration_label} access to all users.",
            category="success",
        )
        db.log_audit(
            actor_user_id=admin_uid,
            action="admin_gift_all",
            target=f"{len(users)} users",
            details={"hours": hours, "unlimited": is_unlimited},
            source="miniapp",
        )
        return web.json_response({"ok": True, "gifted_count": len(users), "hours": hours, "unlimited": is_unlimited})

    try:
        target_uid = int(target)
    except ValueError:
        return _json_error(422, "VALIDATION_ERROR", "Target must be 'all' or a numeric Telegram user ID.")

    updated = db.grant_user_access(target_uid, seconds, unlimited=is_unlimited)
    db.create_notification(
        user_id=target_uid,
        title="Access Time Gifted",
        message=f"You received {duration_label} access from Admin.",
        category="success",
    )
    db.log_audit(
        actor_user_id=admin_uid,
        action="admin_gift_user",
        target=str(target_uid),
        details={"hours": hours, "unlimited": is_unlimited},
        source="miniapp",
    )
    return web.json_response({
        "ok": True,
        "gifted_count": 1,
        "user_id": target_uid,
        "unlimited": is_unlimited,
        "access_expires_at": updated["access_expires_at"],
    })


async def handle_admin_revoke_access(request: web.Request) -> web.Response:
    """Admin endpoint to revoke gifted or referral access from one user or all non-admin users."""
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    admin_uid = ctx["user"]["user_id"]

    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    target = str((body or {}).get("target") or "").strip()
    if not target:
        return _json_error(422, "VALIDATION_ERROR", "Target ('all' or numeric Telegram user ID) is required.")

    if target.lower() == "all":
        revoked_count = db.revoke_all_user_access(exclude_admins=True)
        db.create_notification(
            user_id=None,
            title="Panel Access Updated",
            message="Administrator cleared active temporary access windows.",
            category="warning",
        )
        db.log_audit(
            actor_user_id=admin_uid,
            action="admin_revoke_all_access",
            target=f"{revoked_count} users",
            source="miniapp",
        )
        return web.json_response({"ok": True, "revoked_count": revoked_count})

    try:
        target_uid = int(target)
    except ValueError:
        return _json_error(422, "VALIDATION_ERROR", "Target must be 'all' or a numeric Telegram user ID.")

    updated = db.revoke_user_access(target_uid)
    if not updated:
        return _json_error(404, "USER_NOT_FOUND", "Target user was not found.")
    db.create_notification(
        user_id=target_uid,
        title="Access Revoked",
        message="Your temporary/gifted access time was removed by Admin.",
        category="warning",
    )
    db.log_activity(user_id=target_uid, action="admin_access_revoked", target=str(target_uid), source="miniapp")
    db.log_audit(actor_user_id=admin_uid, action="admin_revoke_access", target=str(target_uid), source="miniapp")
    return web.json_response({"ok": True, "revoked_count": 1, "user_id": target_uid, "access_expires_at": 0.0})


async def handle_admin_firebases_sync(request: web.Request) -> web.Response:
    """Admin endpoint to immediately pull and refresh Firebase hardware metadata."""
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    sync_res = await _perform_firebase_sync(db)
    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_firebases_sync",
        target=f"{sync_res['panels_count']} panels",
        details=sync_res,
        source="miniapp",
    )
    return web.json_response({"ok": True, **sync_res})


async def handle_admin_broadcast(request: web.Request) -> web.Response:
    """Admin endpoint to post a global in-app announcement notification."""
    ctx = _require_admin(request)
    db: KohliDatabase = request.app[DB_KEY]
    try:
        body = await request.json()
    except Exception:
        return _json_error(400, "INVALID_JSON", "Invalid JSON payload.")

    title = str((body or {}).get("title") or "System Announcement").strip()[:80]
    message = str((body or {}).get("message") or "").strip()[:500]
    category = str((body or {}).get("category") or "info").strip().lower()
    if category not in ("info", "success", "warning", "danger"):
        category = "info"
    if not message:
        return _json_error(422, "VALIDATION_ERROR", "Announcement message is required.")

    notif = db.create_notification(user_id=None, title=title, message=message, category=category)
    db.log_audit(
        actor_user_id=ctx["user"]["user_id"],
        action="admin_broadcast_notification",
        target=title,
        details={"category": category},
        source="miniapp",
    )
    return web.json_response({"ok": True, "notification": notif}, status=201)


from backend import sms_api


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
    app[RATE_LIMITER_KEY] = SlidingWindowRateLimiter()

    # Core & Auth
    app.router.add_get("/api/health", handle_health)
    app.router.add_post("/api/auth/telegram", handle_auth_telegram)
    app.router.add_post("/api/auth/bot-key", handle_auth_bot_key)
    app.router.add_post("/api/auth/issue-key", handle_auth_issue_key)
    app.router.add_get("/api/auth/session", handle_auth_session)
    app.router.add_post("/api/auth/logout", handle_auth_logout)

    # User & Devices
    app.router.add_get("/api/dashboard", handle_dashboard)
    app.router.add_get("/api/stats", handle_stats)
    app.router.add_get("/api/devices", handle_devices_list)
    app.router.add_get("/api/devices/candidates", handle_device_candidates)
    app.router.add_post("/api/devices/enroll", handle_device_enroll)
    app.router.add_post("/api/devices/heartbeat", handle_device_heartbeat)
    app.router.add_post("/api/devices/refresh", handle_devices_refresh)
    app.router.add_patch("/api/devices/{device_key}/consent", handle_device_consent_patch)
    app.router.add_get("/api/devices/{device_key}", handle_device_detail)
    app.router.add_get("/api/profile", handle_profile)
    app.router.add_get("/api/notifications", handle_notifications_list)
    app.router.add_post("/api/notifications/read", handle_notifications_read)
    app.router.add_get("/api/activity", handle_activity_list)
    app.router.add_get("/api/settings", handle_settings_get)
    app.router.add_put("/api/settings", handle_settings_put)

    # Admin Panel Routes
    app.router.add_get("/api/admin/overview", handle_admin_overview)
    app.router.add_get("/api/admin/health", handle_admin_overview)
    app.router.add_get("/api/admin/users", handle_admin_users)
    app.router.add_patch("/api/admin/users/{user_id}/role", handle_admin_user_role)
    app.router.add_post("/api/admin/gift", handle_admin_gift)
    app.router.add_post("/api/admin/revoke-access", handle_admin_revoke_access)
    app.router.add_post("/api/admin/broadcast", handle_admin_broadcast)
    app.router.add_get("/api/admin/devices", handle_admin_devices)
    app.router.add_post("/api/admin/devices/approve-firebase", handle_admin_approve_firebase_devices)
    app.router.add_delete("/api/admin/devices/{device_key}", handle_admin_delete_device)
    app.router.add_get("/api/admin/channels", handle_admin_channels_list)
    app.router.add_post("/api/admin/channels", handle_admin_channels_add)
    app.router.add_patch("/api/admin/channels/{channel_id}", handle_admin_channel_patch)
    app.router.add_post("/api/admin/channels/{channel_id}/verify", handle_admin_channel_verify)
    app.router.add_delete("/api/admin/channels/{channel_id}", handle_admin_channel_delete)
    app.router.add_get("/api/admin/firebases", handle_admin_firebases_list)
    app.router.add_post("/api/admin/firebases", handle_admin_firebases_add)
    app.router.add_post("/api/admin/firebases/scan", handle_admin_firebases_scan)
    app.router.add_post("/api/admin/firebases/sync", handle_admin_firebases_sync)
    app.router.add_delete("/api/admin/firebases/{idx}", handle_admin_firebases_delete)
    app.router.add_get("/api/admin/audit-logs", handle_admin_audit_logs)
    app.router.add_put("/api/admin/config", handle_admin_config_put)

    # 🆕 SMS Inbox Routes
    app.router.add_post("/api/sms/fetch", sms_api.handle_sms_fetch)
    app.router.add_post("/api/sms/history", sms_api.handle_sms_history)
    app.router.add_post("/api/sms/numbers", sms_api.handle_sms_numbers)
    app.router.add_get("/api/sms/device/{dev_id}", sms_api.handle_sms_device)

    # 🆕 Device Management Routes (Telegram sessions)
    app.router.add_post("/api/tg/devices", sms_api.handle_devices_manage)
    app.router.add_post("/api/tg/devices/logout_one", sms_api.handle_devices_logout_one)
    app.router.add_post("/api/tg/devices/logout_all", sms_api.handle_devices_logout_all)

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
