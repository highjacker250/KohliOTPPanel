#!/usr/bin/env python3
"""
KOHLI OTP BOT — Unified Production Bot
- Single-service compatible (run via `python -m backend.runner` or standalone)
- Shared PostgreSQL / SQLite repository (`KohliDatabase`)
- Force Join (Public + Private + Default channel) + Captcha Verification
- Referral System + Admin Gift Access + Broadcast + Maintenance Mode
- Bot-Issued Single-Use Login Keys (`/loginkey`) for Mini App Auth
- Consent-Based Device Status & Firebase Panel Sync (no SMS/OTP collection)
- Centralized Telegram Premium Custom Emoji IDs with Safe Fallbacks
"""

from __future__ import annotations

import asyncio
import gc
import json
import logging
import os
import random
import re
import time
from datetime import datetime
from html import escape as html_escape
from typing import Dict, List, Optional, Set

import aiohttp
from telegram import (
    Bot,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
    WebAppInfo,
)
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from backend.auth import verify_bot_channel_access
from backend.firebase_sync import (
    normalize_firebase_url,
    probe_firebase_panel,
    refresh_firebase_metadata,
)
from config.premium_emoji_ids import get_emoji_id, strip_tg_emoji_tags, tg_emoji
from config.settings import get_settings
from database.db import KohliDatabase, UNLIMITED_ACCESS_EPOCH

# ============================================================
# CONFIG & SHARED DATABASE
# ============================================================
SETTINGS = get_settings()
BOT_TOKEN = SETTINGS.bot_token
ADMIN_IDS = list(SETTINGS.admin_ids)
WEBAPP_URL = SETTINGS.webapp_url

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("KohliOTPBot")

FB_REQUEST_TIMEOUT = 10
MAX_FIREBASES = 400
CLEANUP_INTERVAL = 60
ADMIN_PANEL_EDIT_INTERVAL = 5
WELCOME_IMAGE_URL = SETTINGS.welcome_image_url
REFERRAL_HOURS = SETTINGS.referral_hours
REFERRAL_SECONDS = REFERRAL_HOURS * 3600
GIFT_ACCESS_MAX_HOURS = 24 * 365
ACCESS_CHECK_INTERVAL = 30
ADMIN_DEVICE_REFRESH_INTERVAL = 180
DEVICES_PER_PAGE = 6

FORCE_JOIN_FILE = os.getenv("FORCE_JOIN_FILE", str(SETTINGS.data_dir / "force_join_channels.json"))
USER_IDS_FILE = os.getenv("USER_IDS_FILE", str(SETTINGS.data_dir / "bot_users.json"))
MAINTENANCE_FILE = os.getenv("MAINTENANCE_FILE", str(SETTINGS.data_dir / "maintenance_mode.json"))
GLOBAL_FB_FILE = os.getenv("GLOBAL_FB_FILE", str(SETTINGS.data_dir / "global_firebases.json"))
GLOBAL_DEVICE_CACHE_FILE = os.getenv("GLOBAL_DEVICE_CACHE_FILE", str(SETTINGS.data_dir / "global_devices_cache.json"))
CAPTCHA_STATE_FILE = os.getenv("CAPTCHA_STATE_FILE", str(SETTINGS.data_dir / "captcha_state.json"))
REFERRAL_DB_FILE = os.getenv("REFERRAL_DB_FILE", str(SETTINGS.data_dir / "referrals.json"))

DEFAULT_CHANNELS = [
    {"id": "@alllootspro", "label": "@MAIN CHANNEL", "url": "https://t.me/alllootspro", "is_private": False, "is_default": True},
]

shared_db = KohliDatabase(
    SETTINGS.db_path,
    data_dir=SETTINGS.data_dir,
    admin_ids=ADMIN_IDS,
    database_url=SETTINGS.database_url,
    require_postgres=SETTINGS.require_postgres,
)
shared_db.sync_from_legacy_json()


# ============================================================
# SHARED STATE LOAD / SAVE HELPERS
# ============================================================
def _load_required_channels() -> List[dict]:
    channels = shared_db.list_channels(include_private_links=True)
    if channels:
        return [
            {
                "db_id": ch["id"],
                "id": ch["chat_id"],
                "label": ch["title"],
                "url": ch["invite_link"],
                "is_private": ch["is_private"],
                "is_default": ch["is_default"],
                "bot_verified": ch["bot_verified"],
            }
            for ch in channels
        ]
    db_val = shared_db.get_bot_state("required_channels")
    if isinstance(db_val, list) and db_val:
        return [item for item in db_val if isinstance(item, dict) and item.get("id")]
    for ch in DEFAULT_CHANNELS:
        shared_db.upsert_channel(
            chat_id=ch["id"],
            title=ch["label"],
            is_private=bool(ch.get("is_private", False)),
            invite_link=ch.get("url", ""),
            is_default=bool(ch.get("is_default", True)),
        )
    return list(DEFAULT_CHANNELS)


def _save_required_channels():
    shared_db.set_bot_state("required_channels", REQUIRED_CHANNELS)
    if shared_db.mirror_json:
        try:
            with open(FORCE_JOIN_FILE, "w", encoding="utf-8") as fh:
                json.dump(REQUIRED_CHANNELS, fh, ensure_ascii=False, indent=2)
        except OSError as exc:
            logger.warning("could not save force-join channels: %s", exc)


def _load_user_ids() -> Set[int]:
    db_users = shared_db.list_users()
    return {int(u["user_id"]) for u in db_users}


def _save_user_ids():
    for uid in list(known_users):
        if shared_db.get_user(uid) is None:
            shared_db.upsert_user(uid)
    shared_db.export_public_state()


def _load_maintenance_mode() -> bool:
    db_val = shared_db.get_bot_state("maintenance_mode")
    if isinstance(db_val, dict) and "enabled" in db_val:
        return bool(db_val["enabled"])
    return False


def _save_maintenance_mode():
    shared_db.set_bot_state(
        "maintenance_mode",
        {"enabled": maintenance_mode},
        mirror_filename="maintenance_mode.json",
    )


def _load_captcha_enabled() -> bool:
    db_val = shared_db.get_bot_state("captcha_enabled")
    if isinstance(db_val, dict) and "enabled" in db_val:
        return bool(db_val["enabled"])
    return True


def _save_captcha_enabled():
    shared_db.set_bot_state(
        "captcha_enabled",
        {"enabled": captcha_enabled},
        mirror_filename="captcha_state.json",
    )


def _load_global_firebases() -> List[tuple]:
    saved = shared_db.get_bot_state("global_firebases")
    if not isinstance(saved, list):
        return []
    out = []
    for i, item in enumerate(saved):
        if isinstance(item, dict) and item.get("url"):
            u = normalize_firebase_url(str(item["url"]))
            if u:
                tag = str(item.get("tag") or f"FB{i + 1}")
                out.append((u, tag))
    return out


def _save_global_firebases():
    payload = [{"url": url, "tag": tag} for url, tag in global_fb_list]
    shared_db.set_bot_state("global_firebases", payload, mirror_filename="global_firebases.json")


def _retag_global_firebases():
    global global_fb_list
    global_fb_list = [(url, f"FB{i + 1}") for i, (url, _) in enumerate(global_fb_list)]


def _load_global_device_cache() -> dict:
    saved = shared_db.get_bot_state("global_device_cache")
    if isinstance(saved, dict) and isinstance(saved.get("devices"), dict):
        saved.setdefault("per_fb", {})
        return saved
    return {"devices": {}, "online_count": 0, "offline_count": 0, "per_fb": {}, "updated_at": ""}


def _save_global_device_cache(cache: dict):
    shared_db.set_bot_state("global_device_cache", cache, mirror_filename="global_devices_cache.json")
    shared_db.sync_telemetry_for_enrolled((cache or {}).get("devices") or {})


def _load_referral_db() -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for u in shared_db.list_users():
        out[str(u["user_id"])] = {
            "access_expires_at": float(u.get("access_expires_at") or 0.0),
            "referrals": list(u.get("referrals") or []),
            "referred_by": u.get("referred_by"),
            "referral_count": int(u.get("referral_count") or 0),
            "expired_notified": False,
            "cooldown_until": 0.0,
            "captcha_verified": bool(u.get("captcha_verified")),
        }
    return out


def _save_referral_db():
    shared_db.export_public_state()


# ============================================================
# RUNTIME STATE
# ============================================================
REQUIRED_CHANNELS: List[dict] = _load_required_channels()
maintenance_mode: bool = _load_maintenance_mode()
captcha_enabled: bool = _load_captcha_enabled()
global_fb_list: List[tuple] = _load_global_firebases()
global_device_cache: dict = _load_global_device_cache()
_last_refresh_time: float = time.monotonic()

known_users: Set[int] = _load_user_ids()
user_access_state: Dict[int, bool] = {}
verified_access_users: Set[int] = {
    int(u["user_id"]) for u in shared_db.list_users() if u.get("captcha_verified")
}
REFERRAL_DB: Dict[str, dict] = _load_referral_db()
_referral_lock = asyncio.Lock()

user_sessions: Dict[int, dict] = {}
admin_panel_live_tasks: Dict[int, asyncio.Task] = {}
bot_instance: Optional[Bot] = None
BOT_USERNAME: str = "KohliOTPBot"


def _is_admin(uid: int) -> bool:
    return shared_db.is_admin(uid)


def _sync_runtime_flags_from_db():
    """Keep bot memory synchronized with updates made via the Mini App Admin Panel."""
    global maintenance_mode, captcha_enabled, REQUIRED_CHANNELS, global_fb_list, global_device_cache, REFERRAL_HOURS, REFERRAL_SECONDS
    maint = shared_db.get_bot_state("maintenance_mode")
    if isinstance(maint, dict) and "enabled" in maint:
        maintenance_mode = bool(maint["enabled"])
    cap = shared_db.get_bot_state("captcha_enabled")
    if isinstance(cap, dict) and "enabled" in cap:
        captcha_enabled = bool(cap["enabled"])
    ref_cfg = shared_db.get_bot_state("referral_hours")
    if isinstance(ref_cfg, dict) and "hours" in ref_cfg:
        try:
            REFERRAL_HOURS = max(0.5, min(float(ref_cfg["hours"]), 720.0))
            REFERRAL_SECONDS = int(REFERRAL_HOURS * 3600)
        except (TypeError, ValueError):
            pass
    REQUIRED_CHANNELS = _load_required_channels()
    global_fb_list = _load_global_firebases()
    global_device_cache = _load_global_device_cache()
    for u in shared_db.list_users():
        known_users.add(int(u["user_id"]))


# ============================================================
# REFERRAL & ACCESS HELPERS
# ============================================================
def _ensure_user_record(user_id: int) -> dict:
    uid = str(user_id)
    if uid not in REFERRAL_DB:
        db_u = shared_db.get_user(user_id)
        if db_u:
            REFERRAL_DB[uid] = {
                "access_expires_at": float(db_u.get("access_expires_at") or 0.0),
                "referrals": list(db_u.get("referrals") or []),
                "referred_by": db_u.get("referred_by"),
                "referral_count": int(db_u.get("referral_count") or 0),
                "expired_notified": False,
                "cooldown_until": 0.0,
                "captcha_verified": bool(db_u.get("captcha_verified")),
            }
        else:
            REFERRAL_DB[uid] = {
                "access_expires_at": 0.0,
                "referrals": [],
                "referred_by": None,
                "referral_count": 0,
                "expired_notified": False,
                "cooldown_until": 0.0,
                "captcha_verified": False,
            }
    return REFERRAL_DB[uid]


def get_remaining_seconds(user_id: int) -> float:
    if _is_admin(user_id):
        return float("inf")
    rec = _ensure_user_record(user_id)
    db_user = shared_db.get_user(user_id)
    if db_user is not None:
        db_exp = float(db_user.get("access_expires_at") or 0.0)
        if db_exp != float(rec.get("access_expires_at") or 0.0):
            rec["access_expires_at"] = db_exp
    return max(0.0, rec.get("access_expires_at", 0.0) - time.time())


def has_access(user_id: int) -> bool:
    if _is_admin(user_id):
        return True
    return get_remaining_seconds(user_id) > 0


def format_remaining_time(user_id: int) -> str:
    if _is_admin(user_id):
        return "Unlimited"
    rec = _ensure_user_record(user_id)
    if float(rec.get("access_expires_at") or 0.0) >= UNLIMITED_ACCESS_EPOCH:
        return "Unlimited"
    remaining = get_remaining_seconds(user_id)
    if remaining <= 0:
        return "Expired"
    total_minutes = int(remaining // 60)
    hours, minutes = divmod(total_minutes, 60)
    if hours > 0 and minutes > 0:
        return f"{hours}h {minutes}m"
    if hours > 0:
        return f"{hours}h"
    return f"{minutes}m"


def grant_access(user_id: int, seconds: int = 0, *, unlimited: bool = False):
    rec = _ensure_user_record(user_id)
    now = time.time()
    current = rec.get("access_expires_at", 0.0)
    if unlimited or current >= UNLIMITED_ACCESS_EPOCH:
        rec["access_expires_at"] = UNLIMITED_ACCESS_EPOCH
    else:
        rec["access_expires_at"] = (now + seconds) if current < now else (current + seconds)
    rec["expired_notified"] = False
    shared_db.upsert_user(
        user_id,
        access_expires_at=rec["access_expires_at"],
        referral_count=rec.get("referral_count", 0),
        referrals=rec.get("referrals", []),
    )
    shared_db.create_notification(
        user_id=user_id,
        title="Access Updated",
        message=f"Access extended. Remaining: {format_remaining_time(user_id)}.",
        category="success",
    )
    shared_db.log_activity(
        user_id=user_id,
        action="bot_access_granted",
        target="unlimited" if unlimited else f"+{seconds}s",
        source="bot",
    )
    _save_referral_db()


def revoke_access(user_id: int):
    rec = _ensure_user_record(user_id)
    rec["access_expires_at"] = 0.0
    rec["expired_notified"] = False
    shared_db.upsert_user(user_id, access_expires_at=0.0)
    shared_db.create_notification(
        user_id=user_id,
        title="Access Revoked",
        message="Your panel access was revoked.",
        category="warning",
    )
    shared_db.log_activity(user_id=user_id, action="bot_access_revoked", target=str(user_id), source="bot")
    _save_referral_db()


async def process_referral(referrer_id: int, referred_id: int) -> dict:
    async with _referral_lock:
        if referrer_id == referred_id:
            return {"success": False, "reason": "self_referral"}
        if _is_admin(referrer_id):
            return {"success": False, "reason": "admin_referrer"}
        if shared_db.get_user(referrer_id) is None and str(referrer_id) not in REFERRAL_DB:
            return {"success": False, "reason": "invalid_referrer"}
        ref_rec = _ensure_user_record(referrer_id)
        new_rec = _ensure_user_record(referred_id)
        if new_rec.get("referred_by") is not None:
            return {"success": False, "reason": "already_referred"}
        if referred_id in ref_rec.get("referrals", []):
            return {"success": False, "reason": "duplicate"}
        now = time.time()
        current_expiry = ref_rec.get("access_expires_at", 0.0)
        ref_rec["access_expires_at"] = (now + REFERRAL_SECONDS) if current_expiry < now else (current_expiry + REFERRAL_SECONDS)
        ref_rec["expired_notified"] = False
        ref_rec.setdefault("referrals", []).append(referred_id)
        ref_rec["referral_count"] = len(ref_rec["referrals"])
        new_rec["referred_by"] = referrer_id
        shared_db.upsert_user(
            referrer_id,
            access_expires_at=ref_rec["access_expires_at"],
            referral_count=ref_rec["referral_count"],
            referrals=ref_rec["referrals"],
        )
        shared_db.upsert_user(referred_id, referred_by=referrer_id)
        shared_db.create_notification(
            user_id=referrer_id,
            title="New Referral Joined",
            message=f"User {referred_id} joined using your referral link (+{REFERRAL_HOURS}h).",
            category="success",
        )
        shared_db.log_activity(
            user_id=referrer_id,
            action="bot_referral_reward",
            target=str(referred_id),
            source="bot",
        )
        _save_referral_db()
        return {"success": True, "reason": "ok", "referrer_remaining": format_remaining_time(referrer_id)}


async def check_referred_user_left(referred_id: int):
    try:
        rec = _ensure_user_record(referred_id)
        referrer_id = rec.get("referred_by")
        if not referrer_id:
            return None
        ref_rec = _ensure_user_record(int(referrer_id))
        if referred_id not in ref_rec.get("referrals", []):
            return None
        ref_rec["referrals"] = [r for r in ref_rec.get("referrals", []) if r != referred_id]
        ref_rec["referral_count"] = len(ref_rec["referrals"])
        revoke_access(int(referrer_id))
        rec["referred_by"] = None
        shared_db.upsert_user(
            int(referrer_id),
            referral_count=ref_rec["referral_count"],
            referrals=ref_rec["referrals"],
        )
        shared_db.upsert_user(referred_id, referred_by=None)
        _save_referral_db()
        return int(referrer_id)
    except Exception as exc:
        logger.error("check_referred_user_left error: %s", exc)
        return None


# ============================================================
# FIREBASE METADATA REFRESH (SHARED ENGINE)
# ============================================================
async def refresh_global_device_cache():
    global global_device_cache, _last_refresh_time
    _sync_runtime_flags_from_db()
    fb_entries = [{"url": url, "tag": tag} for url, tag in global_fb_list]
    try:
        cache = await refresh_firebase_metadata(fb_entries)
        global_device_cache = cache
        _save_global_device_cache(cache)
        _last_refresh_time = time.monotonic()
    except Exception as exc:
        logger.error("global device cache refresh failed: %s", exc)
    return global_device_cache


async def _global_device_refresh_loop():
    while True:
        try:
            await refresh_global_device_cache()
            await asyncio.sleep(ADMIN_DEVICE_REFRESH_INTERVAL)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("global device refresh loop: %s", exc)
            await asyncio.sleep(ADMIN_DEVICE_REFRESH_INTERVAL)


# ============================================================
# HTML & CUSTOM EMOJI SAFE RENDERERS
# ============================================================
def _bold_blockquote(text: str) -> str:
    """Format message text inside an HTML blockquote while preserving <code> and <tg-emoji>."""
    if str(text).lstrip().startswith("<blockquote>"):
        return str(text)
    raw = str(text)

    def convert_plain(value: str) -> str:
        converted = []
        for char in value.replace("*", ""):
            code = ord(char)
            if "A" <= char <= "Z":
                converted.append(chr(0x1D5D4 + (code - ord("A"))))
            elif "a" <= char <= "z":
                converted.append(chr(0x1D5EE + (code - ord("a"))))
            elif "0" <= char <= "9":
                converted.append(chr(0x1D7EC + (code - ord("0"))))
            else:
                converted.append(char)
        return html_escape("".join(converted), quote=False)

    pieces = []
    cursor = 0
    pattern = re.compile(
        r"(?P<tg_emoji><tg-emoji\s+emoji-id=\"[^\"]+\">.*?</tg-emoji>)"
        r"|(?P<html_code><code>(?P<html_inner>.*?)</code>)"
        r"|(?P<bt>`(?P<bt_inner>[^`]+)`)",
        re.DOTALL | re.IGNORECASE,
    )
    for match in pattern.finditer(raw):
        pieces.append(convert_plain(raw[cursor:match.start()]))
        if match.group("tg_emoji"):
            pieces.append(match.group("tg_emoji"))
        elif match.group("html_code"):
            pieces.append(f"<code>{html_escape(match.group('html_inner'), quote=False)}</code>")
        else:
            pieces.append(f"<code>{html_escape(match.group('bt_inner'), quote=False)}</code>")
        cursor = match.end()
    pieces.append(convert_plain(raw[cursor:]))
    return f"<blockquote>{''.join(pieces)}</blockquote>"


def _strip_markup_custom_emojis(markup: Optional[InlineKeyboardMarkup]) -> Optional[InlineKeyboardMarkup]:
    if markup is None:
        return None
    rows = []
    for row in markup.inline_keyboard:
        new_row = []
        for btn in row:
            new_row.append(
                InlineKeyboardButton(
                    text=btn.text,
                    url=btn.url,
                    callback_data=btn.callback_data,
                    web_app=btn.web_app,
                )
            )
        rows.append(new_row)
    return InlineKeyboardMarkup(rows)


async def _safe_send_html(bot: Bot, chat_id: int, html_text: str, reply_markup=None):
    try:
        return await bot.send_message(
            chat_id=chat_id,
            text=html_text,
            parse_mode="HTML",
            reply_markup=reply_markup,
        )
    except BadRequest:
        return await bot.send_message(
            chat_id=chat_id,
            text=strip_tg_emoji_tags(html_text),
            parse_mode="HTML",
            reply_markup=_strip_markup_custom_emojis(reply_markup),
        )


async def _safe_edit_callback_message(q, text: str, *, parse_mode: str = "HTML", reply_markup=None):
    msg = q.message
    is_photo = bool(getattr(msg, "photo", None))
    formatted = _bold_blockquote(text) if parse_mode == "HTML" else text
    try:
        if is_photo:
            await q.edit_message_caption(caption=formatted, parse_mode=parse_mode, reply_markup=reply_markup)
        else:
            await q.edit_message_text(formatted, parse_mode=parse_mode, reply_markup=reply_markup)
        return True
    except BadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return True
        # Safe fallback stripping custom emoji tags/icons
        fallback_text = strip_tg_emoji_tags(formatted)
        fallback_markup = _strip_markup_custom_emojis(reply_markup)
        try:
            if is_photo:
                await q.edit_message_caption(caption=fallback_text, parse_mode=parse_mode, reply_markup=fallback_markup)
            else:
                await q.edit_message_text(fallback_text, parse_mode=parse_mode, reply_markup=fallback_markup)
            return True
        except Exception:
            pass
    except Exception as exc:
        if "message is not modified" in str(exc).lower():
            return True

    try:
        await msg.delete()
    except Exception:
        pass
    try:
        await _safe_send_html(q.bot, msg.chat_id, strip_tg_emoji_tags(formatted), reply_markup=_strip_markup_custom_emojis(reply_markup))
        return True
    except Exception as exc2:
        logger.error("safe edit fallback failed: %s", exc2)
        return False


async def _call_bot_api_json(bot: Bot, method: str, payload: dict) -> dict:
    """Call Bot API HTTP JSON endpoint (used for Bot API 10.1-10.3 Rich Messages)."""
    token = getattr(bot, "token", None) or BOT_TOKEN
    if not token:
        raise RuntimeError("Missing bot token for Bot API call")
    base_url = str(getattr(bot, "base_url", "") or "").strip()
    if base_url and token in base_url:
        endpoint = f"{base_url.rstrip('/')}/{method}"
    else:
        endpoint = f"https://api.telegram.org/bot{token}/{method}"

    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(endpoint, json=payload) as resp:
            data = await resp.json(content_type=None)
            if resp.status != 200 or not isinstance(data, dict) or not data.get("ok"):
                desc = data.get("description") if isinstance(data, dict) else f"HTTP {resp.status}"
                raise RuntimeError(f"Telegram {method} failed ({resp.status}): {desc}")
            return data


async def _send_rich_html(
    bot: Bot,
    chat_id: int,
    rich_html: str,
    *,
    reply_markup=None,
    fallback_html: Optional[str] = None,
    media: Optional[List[dict]] = None,
    try_only: bool = False,
):
    """Send a Bot API 10.1+ InputRichMessage HTML card, falling back cleanly if unsupported."""
    payload: dict = {
        "chat_id": chat_id,
        "rich_message": {"html": rich_html},
    }
    if media:
        payload["rich_message"]["media"] = media
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup.to_dict() if hasattr(reply_markup, "to_dict") else reply_markup

    try:
        return await _call_bot_api_json(bot, "sendRichMessage", payload)
    except Exception as first_exc:
        stripped_html = strip_tg_emoji_tags(rich_html)
        stripped_markup = _strip_markup_custom_emojis(reply_markup)
        if stripped_html != rich_html or stripped_markup is not reply_markup:
            retry_payload: dict = {
                "chat_id": chat_id,
                "rich_message": {"html": stripped_html},
            }
            if media:
                retry_payload["rich_message"]["media"] = media
            if stripped_markup is not None:
                retry_payload["reply_markup"] = (
                    stripped_markup.to_dict() if hasattr(stripped_markup, "to_dict") else stripped_markup
                )
            try:
                return await _call_bot_api_json(bot, "sendRichMessage", retry_payload)
            except Exception as retry_exc:
                logger.debug("sendRichMessage retry failed (%s): %s", type(retry_exc).__name__, retry_exc)
        else:
            logger.debug("sendRichMessage unavailable (%s): %s", type(first_exc).__name__, first_exc)

    if try_only:
        return None
    fb = fallback_html if fallback_html is not None else _bold_blockquote(strip_tg_emoji_tags(rich_html))
    return await _safe_send_html(bot, chat_id, fb, reply_markup=reply_markup)


async def _safe_edit_rich_or_html(
    q,
    *,
    rich_html: Optional[str],
    fallback_html: str,
    reply_markup=None,
) -> bool:
    """Try Bot API 10.1+ editMessageText(rich_message=...), falling back to safe HTML edit."""
    msg = getattr(q, "message", None)
    is_photo = bool(getattr(msg, "photo", None)) if msg else False
    if rich_html and msg and not is_photo:
        payload: dict = {
            "chat_id": msg.chat_id,
            "message_id": msg.message_id,
            "rich_message": {"html": rich_html},
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup.to_dict() if hasattr(reply_markup, "to_dict") else reply_markup
        try:
            await _call_bot_api_json(q.bot, "editMessageText", payload)
            return True
        except Exception as exc:
            if "message is not modified" in str(exc).lower():
                return True
            stripped_html = strip_tg_emoji_tags(rich_html)
            if stripped_html != rich_html:
                retry_payload = {
                    "chat_id": msg.chat_id,
                    "message_id": msg.message_id,
                    "rich_message": {"html": stripped_html},
                }
                stripped_markup = _strip_markup_custom_emojis(reply_markup)
                if stripped_markup is not None:
                    retry_payload["reply_markup"] = (
                        stripped_markup.to_dict() if hasattr(stripped_markup, "to_dict") else stripped_markup
                    )
                try:
                    await _call_bot_api_json(q.bot, "editMessageText", retry_payload)
                    return True
                except Exception:
                    pass
    return await _safe_edit_callback_message(q, fallback_html, reply_markup=reply_markup)


def styled_button(
    text: str,
    callback_data: Optional[str] = None,
    style: Optional[str] = None,
    *,
    emoji_name: Optional[str] = None,
    url: Optional[str] = None,
    web_app: Optional[WebAppInfo] = None,
    disabled: Optional[bool] = None,
) -> InlineKeyboardButton:
    kwargs: dict = {}
    if url is not None:
        kwargs["url"] = url
    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if web_app is not None:
        kwargs["web_app"] = web_app

    api_extra: dict = {}
    if style:
        api_extra["style"] = style
    if disabled is not None:
        api_extra["disabled"] = bool(disabled)
    if emoji_name:
        eid = get_emoji_id(emoji_name)
        if eid:
            api_extra["icon_custom_emoji_id"] = eid
    if api_extra:
        kwargs["api_kwargs"] = api_extra

    try:
        return InlineKeyboardButton(text, **kwargs)
    except TypeError:
        kwargs.pop("api_kwargs", None)
        return InlineKeyboardButton(text, **kwargs)


# ============================================================
# FORCE JOIN HELPERS
# ============================================================
def _is_member_status(status: str) -> bool:
    return status in {"member", "administrator", "creator"}


async def get_unjoined_channels(bot, user_id: int) -> List[dict]:
    if _is_admin(user_id):
        return []
    unjoined = []
    for channel in REQUIRED_CHANNELS:
        try:
            member = await bot.get_chat_member(chat_id=channel["id"], user_id=user_id)
            if not _is_member_status(member.status):
                unjoined.append(channel)
        except Exception:
            unjoined.append(channel)
    return unjoined


async def check_force_join(bot, user_id: int) -> bool:
    if _is_admin(user_id) or not REQUIRED_CHANNELS:
        return True
    for channel in REQUIRED_CHANNELS:
        try:
            member = await bot.get_chat_member(chat_id=channel["id"], user_id=user_id)
            if not _is_member_status(member.status):
                return False
        except Exception:
            return False
    return True


async def _check_required_channels(bot, uid: int):
    missing = []
    for channel in REQUIRED_CHANNELS:
        try:
            member = await bot.get_chat_member(chat_id=channel["id"], user_id=uid)
            if not _is_member_status(member.status):
                missing.append(channel["label"])
        except Exception:
            missing.append(channel["label"])
    return not missing, missing


def build_dynamic_force_join_keyboard(unjoined_channels: List[dict]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for idx, ch in enumerate(unjoined_channels):
        style = "danger" if idx % 2 == 0 else "primary"
        url = ch.get("url") or ""
        label = str(ch.get("label") or ch.get("id"))[:26]
        if url:
            rows.append([styled_button(f"JOIN {label}", style=style, emoji_name="CHANNEL_LINK", url=url)])
        else:
            rows.append([styled_button(f"PRIVATE: {label}", "private_channel_notice", "primary", emoji_name="PRIVATE_SHIELD")])
    rows.append([styled_button("CHECK MEMBERSHIP", "force_verify", "success", emoji_name="VERIFY_OK")])
    return InlineKeyboardMarkup(rows)


def _force_join_kb():
    return build_dynamic_force_join_keyboard(REQUIRED_CHANNELS)


def build_forcejoin_caption(first_name: str = "User") -> str:
    return (
        f"{tg_emoji('CHANNEL_LINK')} CHANNEL JOIN REQUIRED\n\n"
        f"{tg_emoji('WAVE_GREET')} Hi {first_name}!\n\n"
        "Join all required channels below, then tap\n"
        f"{tg_emoji('VERIFY_OK')} CHECK MEMBERSHIP"
    )


def build_welcome_caption_joined(first_name: str, user_id: int) -> str:
    safe_name = (first_name or "User").strip()
    refer_link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}"
    remaining = format_remaining_time(user_id)
    rec = _ensure_user_record(user_id)
    ref_count = rec.get("referral_count", 0)
    consented_devs = shared_db.list_consented_devices(viewer_user_id=user_id, is_admin=_is_admin(user_id))
    online_devs = sum(1 for d in consented_devs if d["online"])

    return (
        f"{tg_emoji('BRAND_CROWN')} KOHLI OTP PANEL {tg_emoji('SPARK_BOLT')}\n\n"
        f"{tg_emoji('WAVE_GREET')} Welcome, {safe_name}\n"
        f"{tg_emoji('TIMER_CLOCK')} Access: {remaining}\n"
        f"{tg_emoji('STATUS_ONLINE')} Consented Devices Online: {online_devs}/{len(consented_devs)}\n"
        f"{tg_emoji('CHART_STATS')} Referrals: {ref_count} ({REFERRAL_HOURS}h per referral)\n\n"
        f"{tg_emoji('CHANNEL_LINK')} Referral Link:\n<code>{refer_link}</code>"
    )


def _get_welcome_slide_urls() -> List[str]:
    """Return HTTPS banner URLs for Bot API <tg-slideshow> carousels."""
    slides: List[str] = []
    current_webapp = (get_settings().webapp_url or WEBAPP_URL or "").strip().rstrip("/")
    if current_webapp.startswith("https://"):
        for asset in ("welcome-banner.jpg", "devices-banner.jpg", "login-hero.png"):
            slides.append(f"{current_webapp}/assets/{asset}")
    env_img = str(WELCOME_IMAGE_URL or "").strip()
    if env_img.startswith("https://") and env_img not in slides:
        slides.append(env_img)
    return slides


def _local_asset_file(filename: str) -> Optional[str]:
    candidate = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend", "assets", filename)
    return candidate if os.path.isfile(candidate) else None


def build_welcome_rich_html(first_name: str, user_id: int) -> str:
    """Build Bot API 10.1-10.3 Rich HTML welcome card with multi-slide carousel & expandable guide."""
    safe_name = html_escape((first_name or "User").strip(), quote=False)
    refer_link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}"
    remaining = html_escape(format_remaining_time(user_id), quote=False)
    rec = _ensure_user_record(user_id)
    ref_count = int(rec.get("referral_count", 0))
    consented_devs = shared_db.list_consented_devices(viewer_user_id=user_id, is_admin=_is_admin(user_id))
    online_devs = sum(1 for d in consented_devs if d["online"])

    slide_block = ""
    slide_urls = _get_welcome_slide_urls()
    if slide_urls:
        imgs = "".join(f"<img src=\"{html_escape(u, quote=True)}\"/>" for u in slide_urls[:4])
        slide_block = (
            "<tg-slideshow>"
            f"{imgs}"
            "<figcaption>KOHLI OTP PANEL • Control Center • Hardware Telemetry</figcaption>"
            "</tg-slideshow>"
        )

    return (
        f"<h2>{tg_emoji('BRAND_CROWN')} KOHLI OTP PANEL {tg_emoji('SPARK_BOLT')}</h2>"
        f"{slide_block}"
        "<blockquote>"
        f"{tg_emoji('WAVE_GREET')} <b>Welcome, {safe_name}</b><br/>"
        f"{tg_emoji('TIMER_CLOCK')} <b>Access:</b> {remaining}<br/>"
        f"{tg_emoji('STATUS_ONLINE')} <b>Consented Devices Online:</b> {online_devs}/{len(consented_devs)}<br/>"
        f"{tg_emoji('CHART_STATS')} <b>Referrals:</b> {ref_count} ({REFERRAL_HOURS}h per referral)"
        "<cite>KOHLI OTP CONTROL</cite></blockquote>"
        "<blockquote expandable>"
        f"{tg_emoji('CHANNEL_LINK')} <b>Referral Link:</b><br/><code>{html_escape(refer_link, quote=False)}</code><br/><br/>"
        f"{tg_emoji('KEY_LOGIN')} <b>Quick Guide:</b><br/>"
        "• Tap <b>OPEN PANEL</b> for live telemetry, consent tools &amp; Admin console<br/>"
        "• Run <code>/loginkey</code> for one-time desktop/browser login<br/>"
        "• Run <code>/profile</code>, <code>/status</code>, or <code>/help</code> anytime<br/>"
        "• Zero SMS/OTP capture — strict consent &amp; heartbeat status only"
        "</blockquote>"
    )


# ============================================================
# CAPTCHA & WELCOME PHOTO
# ============================================================
def _new_math_captcha():
    a = random.randint(2, 20)
    b = random.randint(2, 20)
    op = random.choice(("+", "-", "×"))
    answer = a + b if op == "+" else a - b if op == "-" else a * b
    return f"{a} {op} {b}", answer


async def _send_photo_asset_or_url(bot: Bot, chat_id: int, caption_html: str, *, asset_name: str, reply_markup=None) -> bool:
    local_file = _local_asset_file(asset_name)
    candidates: List[str] = []
    if local_file:
        candidates.append(f"file://{local_file}")
    env_img = str(WELCOME_IMAGE_URL or "").strip()
    if env_img.startswith("https://"):
        candidates.append(env_img)

    for src in candidates:
        for clean_mode in (False, True):
            cap = strip_tg_emoji_tags(caption_html) if clean_mode else caption_html
            mk = _strip_markup_custom_emojis(reply_markup) if clean_mode else reply_markup
            try:
                if src.startswith("file://"):
                    with open(src[7:], "rb") as fh:
                        await bot.send_photo(chat_id=chat_id, photo=fh, caption=cap, parse_mode="HTML", reply_markup=mk)
                else:
                    await bot.send_photo(chat_id=chat_id, photo=src, caption=cap, parse_mode="HTML", reply_markup=mk)
                return True
            except BadRequest:
                if not clean_mode:
                    continue
                break
            except Exception as exc:
                logger.warning("send_photo candidate failed (%s): %s", asset_name, exc)
                break
    return False


async def send_welcome_photo(
    chat_id: int,
    first_name: str,
    *,
    user_id: int = 0,
    show_force_join: bool,
    reply_markup=None,
    bot=None,
):
    caption = build_forcejoin_caption(first_name) if show_force_join else build_welcome_caption_joined(first_name, user_id)
    formatted = _bold_blockquote(caption)
    if bot:
        if not show_force_join and user_id:
            rich_res = await _send_rich_html(
                bot,
                chat_id,
                build_welcome_rich_html(first_name, user_id),
                reply_markup=reply_markup,
                try_only=True,
            )
            if rich_res is not None:
                return
        asset_name = "login-hero.png" if show_force_join else "welcome-banner.jpg"
        if await _send_photo_asset_or_url(bot, chat_id, formatted, asset_name=asset_name, reply_markup=reply_markup):
            return
        await _safe_send_html(bot, chat_id, formatted, reply_markup=reply_markup)


# ============================================================
# KEYBOARDS (NO GENERATE NUMBER)
# ============================================================
def open_panel_button(label: str = "OPEN PANEL") -> InlineKeyboardButton:
    """Return Telegram Mini App launch button when HTTPS WEBAPP_URL is configured."""
    current_url = get_settings().webapp_url or WEBAPP_URL
    if current_url.startswith("https://"):
        return styled_button(label, style="primary", emoji_name="PANEL_APP", web_app=WebAppInfo(url=current_url))
    return styled_button(label, "open_panel_unconfigured", "primary", emoji_name="PANEL_APP")


def connect_inline_kb(uid: Optional[int] = None) -> InlineKeyboardMarkup:
    is_adm = uid is not None and _is_admin(uid)
    rows = [
        [open_panel_button("OPEN PANEL")],
        [
            styled_button("DEVICES", "device_list", "primary", emoji_name="DEVICE_PHONE"),
            styled_button("PROFILE", "user_profile", "primary", emoji_name="USER_PROFILE"),
        ],
        [
            styled_button("BOT STATUS", "bot_status", "primary", emoji_name="HEALTH_PULSE"),
            styled_button("HELP & SUPPORT", "help_support", "primary", emoji_name="HELP_SUPPORT"),
        ],
    ]
    if is_adm:
        rows.append([
            styled_button("CREATE LOGIN KEY", "get_login_key", "success", emoji_name="KEY_LOGIN"),
            styled_button("ADMIN MENU", "admin_back", "danger", emoji_name="ADMIN_GEAR"),
        ])
    return InlineKeyboardMarkup(rows)


def admin_panel_kb() -> InlineKeyboardMarkup:
    maintenance_label = "TURN BOT ON" if maintenance_mode else "TURN BOT OFF"
    captcha_label = "CAPTCHA ON" if captcha_enabled else "CAPTCHA OFF"
    return InlineKeyboardMarkup([
        [open_panel_button("OPEN MINI APP ADMIN")],
        [
            styled_button("ADD FIREBASE", "admin_add_firebase", "success", emoji_name="ADD_PLUS"),
            styled_button("FIREBASES", "admin_manage_fb", "primary", emoji_name="FIRE_PANEL"),
        ],
        [
            styled_button("STATISTICS", "admin_stats", "primary", emoji_name="CHART_STATS"),
            styled_button("GIFT ACCESS", "admin_gift_access", "success", emoji_name="GIFT_ACCESS"),
        ],
        [
            styled_button("ADD CHANNEL", "admin_add_channel", "success", emoji_name="CHANNEL_LINK"),
            styled_button("CHANNELS", "admin_channels", "primary", emoji_name="LIST_VIEW"),
        ],
        [
            styled_button("BROADCAST", "admin_broadcast", "success", emoji_name="BROADCAST_MEGA"),
            styled_button("CONSENT DEVICES", "scan_active", "primary", emoji_name="DEVICE_PHONE"),
        ],
        [
            styled_button(maintenance_label, "admin_toggle_maintenance", "danger", emoji_name="MAINTENANCE_TOOL"),
            styled_button(captcha_label, "admin_toggle_captcha", "primary", emoji_name="CAPTCHA_LOCK"),
        ],
        [
            styled_button(
                "NUMBERED ONLY: ON" if bool((shared_db.get_bot_state("only_phone_devices", {}) or {}).get("enabled", False)) else "NUMBERED ONLY: OFF",
                "admin_toggle_phone_only",
                "primary",
                emoji_name="FILTER_ICON",
            ),
            styled_button("REFER HOURS", "admin_set_ref_hours", "primary", emoji_name="TIMER_CLOCK"),
        ],
        [
            styled_button("ISSUE LOGIN KEY", "admin_issue_key", "success", emoji_name="KEY_LOGIN"),
            styled_button("MAIN MENU", "menu_back", "primary", emoji_name="BACK_ARROW"),
        ],
    ])


def admin_gift_kb():
    return InlineKeyboardMarkup([
        [
            styled_button("GIFT SINGLE USER", "admin_gift_single", "primary", emoji_name="USER_PROFILE"),
            styled_button("GIFT ALL USERS", "admin_gift_all", "success", emoji_name="USERS_GROUP"),
        ],
        [
            styled_button("GIFT UNLIMITED", "admin_gift_unlimited", "success", emoji_name="SPARK_BOLT"),
            styled_button("REVOKE SINGLE", "admin_revoke_single", "danger", emoji_name="DELETE_TRASH"),
        ],
        [
            styled_button("REVOKE ALL ACCESS", "admin_revoke_all", "danger", emoji_name="ERROR_CROSS"),
            styled_button("ADMIN PANEL", "admin_back", "primary", emoji_name="BACK_ARROW"),
        ],
    ])


def admin_firebases_kb():
    rows = []
    if not global_fb_list:
        rows.append([styled_button("ADD FIREBASE", "admin_add_firebase", "success", emoji_name="ADD_PLUS")])
    else:
        for i, (_, tag) in enumerate(global_fb_list):
            rows.append([styled_button(f"{tag}", f"admin_fb_info:{i}", "primary", emoji_name="FIRE_PANEL")])
            rows.append([
                styled_button("REFRESH", f"admin_fb_refresh:{i}", "success", emoji_name="REFRESH_SYNC"),
                styled_button("APPROVE CONSENT", f"admin_fb_approve:{i}", "primary", emoji_name="VERIFY_OK"),
                styled_button("DELETE", f"admin_fb_delete:{i}", "danger", emoji_name="DELETE_TRASH"),
            ])
        if len(global_fb_list) < MAX_FIREBASES:
            rows.append([styled_button("ADD FIREBASE", "admin_add_firebase", "success", emoji_name="ADD_PLUS")])
    rows.append([styled_button("ADMIN PANEL", "admin_back", "danger", emoji_name="BACK_ARROW")])
    return InlineKeyboardMarkup(rows)


def admin_back_kb():
    return InlineKeyboardMarkup([[styled_button("ADMIN PANEL", "admin_back", "danger", emoji_name="BACK_ARROW")]])


def admin_channels_kb():
    rows = []
    for ch in REQUIRED_CHANNELS:
        db_id = ch.get("db_id") or ch.get("id")
        label = str(ch.get("label") or ch.get("id"))[:26]
        is_def = bool(ch.get("is_default"))
        prefix = "DEFAULT " if is_def else ""
        rows.append([styled_button(f"{prefix}{label}", f"admin_verify_channel:{db_id}", "primary", emoji_name="STAR_DEFAULT" if is_def else "CHANNEL_LINK")])
        action_row = []
        if not is_def:
            action_row.append(styled_button("SET DEFAULT", f"admin_set_default_channel:{db_id}", "success", emoji_name="STAR_DEFAULT"))
        action_row.append(styled_button("VERIFY", f"admin_verify_channel:{db_id}", "primary", emoji_name="VERIFY_OK"))
        action_row.append(styled_button("REMOVE", f"admin_remove_channel:{db_id}", "danger", emoji_name="DELETE_TRASH"))
        rows.append(action_row)
    rows.append([styled_button("ADD CHANNEL", "admin_add_channel", "success", emoji_name="ADD_PLUS")])
    rows.append([styled_button("ADMIN PANEL", "admin_back", "primary", emoji_name="BACK_ARROW")])
    return InlineKeyboardMarkup(rows)


def device_list_kb(devices: List[dict], page: int = 0, *, has_phone_only: bool = False) -> InlineKeyboardMarkup:
    total_pages = max(1, (len(devices) + DEVICES_PER_PAGE - 1) // DEVICES_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    start = page * DEVICES_PER_PAGE
    page_items = devices[start:start + DEVICES_PER_PAGE]
    rows = []
    for dev in page_items:
        phone_part = f" • {dev['phone']}" if dev.get("phone") else ""
        label = f"{'ON' if dev['online'] else 'OFF'} | {dev['name']}{phone_part} ({dev['device_uid']})"
        rows.append([
            styled_button(
                label[:58],
                f"dev:{dev['device_key']}",
                "success" if dev["online"] else "danger",
                emoji_name="STATUS_ONLINE" if dev["online"] else "STATUS_OFFLINE",
            )
        ])
    nav = []
    if page > 0:
        nav.append(styled_button("PREV", f"devpage:{page - 1}", "primary", emoji_name="PREV_ARROW"))
    nav.append(styled_button(f"{page + 1}/{total_pages}", "noop", emoji_name="PAGE_DOC"))
    if page < total_pages - 1:
        nav.append(styled_button("NEXT", f"devpage:{page + 1}", "primary", emoji_name="NEXT_ARROW"))
    rows.append(nav)
    filter_label = "SHOW ALL DEVICES" if has_phone_only else "ONLY WITH NUMBER"
    rows.append([
        styled_button("REFRESH", "scan_active", "primary", emoji_name="REFRESH_SYNC"),
        styled_button(filter_label, "toggle_phone_filter", "success" if has_phone_only else "primary", emoji_name="FILTER_ICON"),
    ])
    rows.append([styled_button("BACK", "menu_back", "danger", emoji_name="BACK_ARROW")])
    return InlineKeyboardMarkup(rows)


def device_actions_kb(device_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [open_panel_button("MANAGE IN MINI APP")],
        [styled_button("REFRESH STATUS", f"dev:{device_key}", "primary", emoji_name="REFRESH_SYNC")],
        [styled_button("BACK TO DEVICES", "device_list", "danger", emoji_name="BACK_ARROW")],
    ])


# ============================================================
# ACCESS MIDDLEWARE
# ============================================================
async def _require_access(update: Update, context: ContextTypes.DEFAULT_TYPE, *, edit_target=None):
    _sync_runtime_flags_from_db()
    user = update.effective_user
    uid = user.id
    is_adm = _is_admin(uid)

    if maintenance_mode and not is_adm:
        text = _bold_blockquote(f"{tg_emoji('MAINTENANCE_TOOL')} BOT MAINTENANCE MODE ON\n\nPlease try again shortly.")
        if edit_target is not None and update.callback_query:
            await _safe_edit_callback_message(update.callback_query, text)
        elif update.effective_message:
            await _safe_send_html(context.bot, update.effective_chat.id, text)
        return False

    if REQUIRED_CHANNELS and not is_adm:
        joined = await check_force_join(context.bot, uid)
        user_access_state[uid] = joined
        if not joined:
            verified_access_users.discard(uid)
            context.user_data.pop("force_join_captcha", None)
            context.user_data.pop("force_join_verified", None)
            unjoined = await get_unjoined_channels(context.bot, uid)
            kb = build_dynamic_force_join_keyboard(unjoined)
            if edit_target is not None and update.callback_query:
                await _safe_edit_callback_message(
                    update.callback_query,
                    build_forcejoin_caption(user.first_name or "User"),
                    reply_markup=kb,
                )
                return False
            chat_id = update.effective_chat.id if update.effective_chat else update.callback_query.message.chat_id
            await send_welcome_photo(
                chat_id=chat_id,
                first_name=user.first_name or "User",
                user_id=uid,
                show_force_join=True,
                reply_markup=kb,
                bot=context.bot,
            )
            return False

        if (
            captcha_enabled
            and uid not in verified_access_users
            and not context.user_data.get("force_join_verified")
        ):
            question, answer = _new_math_captcha()
            context.user_data["force_join_captcha"] = answer
            cap_text = _bold_blockquote(f"{tg_emoji('CAPTCHA_LOCK')} VERIFY CAPTCHA\n\nSolve: {question} = ?")
            if edit_target is not None and update.callback_query:
                await _safe_edit_callback_message(update.callback_query, cap_text)
                return False
            chat_id = update.effective_chat.id if update.effective_chat else update.callback_query.message.chat_id
            await _safe_send_html(context.bot, chat_id, cap_text)
            return False

    return True


async def _send_main_menu(context, chat_id: int, first_name: str, uid: int):
    kb = connect_inline_kb(uid)
    await send_welcome_photo(
        chat_id=chat_id,
        first_name=first_name,
        user_id=uid,
        show_force_join=False,
        reply_markup=kb,
        bot=context.bot,
    )


# ============================================================
# COMMAND HANDLERS
# ============================================================
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    first_name = update.effective_user.first_name or "User"
    username = update.effective_user.username or str(uid)

    known_users.add(uid)
    _ensure_user_record(uid)
    shared_db.upsert_user(
        uid,
        username=update.effective_user.username or "",
        first_name=first_name,
        last_name=update.effective_user.last_name or "",
        access_expires_at=_ensure_user_record(uid).get("access_expires_at", 0.0),
        referral_count=_ensure_user_record(uid).get("referral_count", 0),
        referrals=_ensure_user_record(uid).get("referrals", []),
    )
    shared_db.log_activity(user_id=uid, action="bot_start", target="start", source="bot")
    context.user_data.pop("force_join_captcha", None)
    context.user_data.pop("force_join_verified", None)

    if update.message and update.message.text and " " in update.message.text:
        parts = update.message.text.split(maxsplit=1)
        if len(parts) > 1 and parts[1].startswith("ref_"):
            try:
                referrer_id = int(parts[1][4:])
                result = await process_referral(referrer_id, uid)
                if result["success"]:
                    try:
                        ref_msg = _bold_blockquote(
                            f"{tg_emoji('CELEBRATE_REF')} REFERRAL SUCCESS\n\n"
                            f"{tg_emoji('USER_PROFILE')} @{username} joined using your link\n"
                            f"{tg_emoji('TIMER_CLOCK')} +{REFERRAL_HOURS} HOURS ADDED\n"
                            f"{tg_emoji('CHART_STATS')} Access: {result.get('referrer_remaining', 'N/A')}"
                        )
                        await _safe_send_html(context.bot, referrer_id, ref_msg)
                    except Exception as exc:
                        logger.warning("referral notify failed: %s", exc)
            except (ValueError, TypeError):
                pass

    if not await _require_access(update, context):
        return
    _stop_admin_panel_live_task(uid)
    await _send_main_menu(context, update.effective_chat.id, first_name, uid)


async def panel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not await _require_access(update, context):
        return
    shared_db.upsert_user(
        uid,
        username=update.effective_user.username or "",
        first_name=update.effective_user.first_name or "User",
        last_name=update.effective_user.last_name or "",
    )
    rows = [[open_panel_button("OPEN PANEL")]]
    if _is_admin(uid):
        rows.append([styled_button("CREATE LOGIN KEY", "get_login_key", "success", emoji_name="KEY_LOGIN")])
    kb = InlineKeyboardMarkup(rows)
    await _safe_send_html(
        context.bot,
        update.effective_chat.id,
        _bold_blockquote(
            f"{tg_emoji('PANEL_APP')} KOHLI OTP PANEL\n\n"
            "Tap OPEN PANEL to launch the Mini App."
        ),
        reply_markup=kb,
    )


async def login_key_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not _is_admin(uid):
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(f"{tg_emoji('LOCK_ACCESS')} Only Administrators can generate Mini App login keys."),
        )
        return

    target_uid = uid
    if update.message and update.message.text and " " in update.message.text:
        arg = update.message.text.split(maxsplit=1)[1].strip()
        if arg.lower() == "user":
            import secrets as _secrets
            target_uid = 9000000000 + _secrets.randbelow(900000000)
            while shared_db.is_admin(target_uid) or shared_db.get_user(target_uid) is not None:
                target_uid = 9000000000 + _secrets.randbelow(900000000)
            shared_db.upsert_user(target_uid, username=f"user_{target_uid % 100000}", first_name="Panel User")
            shared_db.grant_user_access(target_uid, 86400)
        else:
            try:
                target_uid = int(arg)
                if shared_db.get_user(target_uid) is None:
                    shared_db.upsert_user(target_uid)
            except ValueError:
                await _safe_send_html(
                    context.bot,
                    update.effective_chat.id,
                    _bold_blockquote("Usage: <code>/loginkey</code>, <code>/loginkey user</code>, or <code>/loginkey &lt;user_id&gt;</code>"),
                )
                return

    is_target_admin = _is_admin(target_uid)
    key_label = "ADMIN LOGIN KEY (Do NOT share!)" if is_target_admin else f"USER LOGIN KEY (UID {target_uid})"

    msg = await _safe_send_html(
        context.bot,
        update.effective_chat.id,
        _bold_blockquote(f"{tg_emoji('KEY_LOGIN')} [1/2] Issuing one-time login key for <code>{target_uid}</code>..."),
    )
    await asyncio.sleep(0.35)
    issued = shared_db.create_login_key(target_uid, ttl_seconds=600)
    shared_db.log_audit(actor_user_id=uid, action="bot_issue_login_key", target=str(target_uid), source="bot")
    kb = InlineKeyboardMarkup([[open_panel_button("OPEN PANEL")]])
    fallback = _bold_blockquote(
        f"{tg_emoji('KEY_LOGIN')} {key_label}\n\n"
        f"Target User: <code>{target_uid}</code>\n"
        f"Key: <code>{issued['key']}</code>\n"
        f"{tg_emoji('TIMER_CLOCK')} Valid for 10 minutes (single-use)"
    )
    rich = build_login_key_rich_html(issued["key"])
    try:
        await _call_bot_api_json(
            context.bot,
            "editMessageText",
            {
                "chat_id": update.effective_chat.id,
                "message_id": msg.message_id,
                "rich_message": {"html": rich},
                "reply_markup": kb.to_dict(),
            },
        )
        return
    except Exception:
        pass
    try:
        await msg.edit_text(fallback, parse_mode="HTML", reply_markup=kb)
    except BadRequest:
        await msg.edit_text(
            strip_tg_emoji_tags(fallback),
            parse_mode="HTML",
            reply_markup=_strip_markup_custom_emojis(kb),
        )


async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not await _require_access(update, context):
        return
    first_name = update.effective_user.first_name or "User"
    await _send_rich_html(
        context.bot,
        update.effective_chat.id,
        build_profile_rich_html(uid, first_name),
        reply_markup=connect_inline_kb(uid),
        fallback_html=_bold_blockquote(_build_profile_text(uid, first_name)),
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not await _require_access(update, context):
        return
    await _send_rich_html(
        context.bot,
        update.effective_chat.id,
        build_status_rich_html(),
        reply_markup=connect_inline_kb(uid),
        fallback_html=_bold_blockquote(_build_bot_status_text()),
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    await _send_rich_html(
        context.bot,
        update.effective_chat.id,
        build_help_rich_html(_is_admin(uid)),
        reply_markup=connect_inline_kb(uid),
        fallback_html=_bold_blockquote(_build_help_text(_is_admin(uid))),
    )


async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    _sync_runtime_flags_from_db()
    uid = update.effective_user.id
    if not _is_admin(uid):
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(f"{tg_emoji('LOCK_ACCESS')} Administrator access only."),
        )
        return
    _stop_admin_panel_live_task(uid)
    await _safe_send_html(
        context.bot,
        update.effective_chat.id,
        _bold_blockquote(f"{tg_emoji('ADMIN_GEAR')} KOHLI OTP ADMIN PANEL\n\nSelect an action below:"),
        reply_markup=admin_panel_kb(),
    )


def _build_profile_text(uid: int, first_name: str) -> str:
    rec = _ensure_user_record(uid)
    role = "Administrator" if _is_admin(uid) else "Member"
    refer_link = f"https://t.me/{BOT_USERNAME}?start=ref_{uid}"
    return (
        f"{tg_emoji('USER_PROFILE')} USER PROFILE\n\n"
        f"Name: {first_name}\n"
        f"ID: <code>{uid}</code>\n"
        f"Role: {role}\n"
        f"{tg_emoji('TIMER_CLOCK')} Access: {format_remaining_time(uid)}\n"
        f"{tg_emoji('CHART_STATS')} Referrals: {rec.get('referral_count', 0)}\n\n"
        f"{tg_emoji('CHANNEL_LINK')} Referral Link:\n<code>{refer_link}</code>"
    )


def _build_bot_status_text() -> str:
    db_ok = shared_db.ping()
    consented = shared_db.list_consented_devices(viewer_user_id=0, is_admin=True)
    online_cnt = sum(1 for d in consented if d["online"])
    return (
        f"{tg_emoji('HEALTH_PULSE')} SYSTEM & BOT STATUS\n\n"
        f"Database ({shared_db.backend_name}): {'Healthy' if db_ok else 'Error'}\n"
        f"Maintenance Mode: {'ON' if maintenance_mode else 'OFF'}\n"
        f"Captcha: {'ON' if captcha_enabled else 'OFF'}\n"
        f"Firebase Panels: {len(global_fb_list)}/{MAX_FIREBASES}\n"
        f"Consented Devices Online: {online_cnt}/{len(consented)}\n"
        f"Required Channels: {len(REQUIRED_CHANNELS)}"
    )


def _build_help_text(is_admin: bool) -> str:
    lines = [
        f"{tg_emoji('HELP_SUPPORT')} HELP & SUPPORT",
        "",
        "Commands:",
        "/start - Open welcome menu",
        "/panel - Launch KOHLI OTP Mini App",
        "/loginkey - Generate one-time Mini App login key",
        "/profile - View access & referral link",
        "/status - View system & device status",
    ]
    if is_admin:
        lines.append("/admin - Open administrator controls")
    lines.extend([
        "",
        "Device status is strictly consent-based and uses authenticated heartbeats or authorized Firebase hardware status.",
    ])
    return "\n".join(lines)


def build_login_key_rich_html(key_value: str) -> str:
    safe_key = html_escape(str(key_value or ""), quote=False)
    return (
        f"<h3>{tg_emoji('KEY_LOGIN')} MINI APP LOGIN KEY</h3>"
        "<blockquote>"
        f"<b>One-Time Key:</b> <code>{safe_key}</code><br/>"
        f"{tg_emoji('TIMER_CLOCK')} Valid for 10 minutes • Single-use"
        "<cite>KOHLI OTP AUTH</cite></blockquote>"
        "<blockquote expandable>"
        "<b>How to sign in:</b><br/>"
        "1. Tap <b>OPEN PANEL</b> below<br/>"
        "2. Paste your key in the <b>Bot Login Key</b> field<br/>"
        "3. Tap <b>Verify Key</b> to start your authenticated session"
        "</blockquote>"
    )


def build_profile_rich_html(uid: int, first_name: str) -> str:
    rec = _ensure_user_record(uid)
    is_adm = _is_admin(uid)
    role = "Administrator" if is_adm else "Member"
    refer_link = f"https://t.me/{BOT_USERNAME}?start=ref_{uid}"
    channels = shared_db.list_channels(include_private_links=is_adm)
    ch_lines = []
    for ch in channels[:10]:
        kind = "Private" if ch.get("is_private") else "Public"
        title = html_escape(str(ch.get("title") or ch.get("chat_id") or "Channel"), quote=False)
        flag = " (Default)" if ch.get("is_default") else ""
        if ch.get("is_private") and not is_adm:
            ch_lines.append(f"• {title} [{kind}{flag}] — invite managed in bot")
        else:
            ch_lines.append(f"• {title} [{kind}{flag}] — <code>{html_escape(str(ch.get('chat_id') or ''), quote=False)}</code>")
    channels_html = "<br/>".join(ch_lines) if ch_lines else "• No required channels configured"
    return (
        f"<h3>{tg_emoji('USER_PROFILE')} USER PROFILE</h3>"
        "<blockquote>"
        f"<b>Name:</b> {html_escape(first_name or 'User', quote=False)}<br/>"
        f"<b>Telegram ID:</b> <code>{uid}</code><br/>"
        f"<b>Role:</b> {role}<br/>"
        f"{tg_emoji('TIMER_CLOCK')} <b>Access:</b> {html_escape(format_remaining_time(uid), quote=False)}<br/>"
        f"{tg_emoji('CHART_STATS')} <b>Referrals:</b> {int(rec.get('referral_count', 0))}"
        "</blockquote>"
        "<blockquote expandable>"
        f"{tg_emoji('CHANNEL_LINK')} <b>Referral Link:</b><br/><code>{html_escape(refer_link, quote=False)}</code><br/><br/>"
        f"<b>Required Channels ({len(channels)}):</b><br/>{channels_html}"
        "</blockquote>"
    )


def build_status_rich_html() -> str:
    db_ok = shared_db.ping()
    consented = shared_db.list_consented_devices(viewer_user_id=0, is_admin=True)
    online_cnt = sum(1 for d in consented if d["online"])
    cache = shared_db.get_bot_state("global_device_cache", {}) or {}
    per_fb = cache.get("per_fb") or {}
    fb_lines = [
        f"• <b>{html_escape(str(tag), quote=False)}:</b> {int(st.get('online', 0))} online / {int(st.get('offline', 0))} offline"
        for tag, st in list(per_fb.items())[:12]
        if isinstance(st, dict)
    ]
    fb_detail = "<br/>".join(fb_lines) if fb_lines else "• No Firebase panel stats cached yet"
    return (
        f"<h3>{tg_emoji('HEALTH_PULSE')} SYSTEM &amp; BOT STATUS</h3>"
        "<blockquote>"
        f"<b>Database ({html_escape(shared_db.backend_name, quote=False)}):</b> {'Healthy' if db_ok else 'Error'}<br/>"
        f"<b>Maintenance Mode:</b> {'ON' if maintenance_mode else 'OFF'}<br/>"
        f"<b>Captcha:</b> {'ON' if captcha_enabled else 'OFF'}<br/>"
        f"<b>Firebase Panels:</b> {len(global_fb_list)}/{MAX_FIREBASES}<br/>"
        f"<b>Consented Devices Online:</b> {online_cnt}/{len(consented)}<br/>"
        f"<b>Required Channels:</b> {len(REQUIRED_CHANNELS)}"
        "</blockquote>"
        "<blockquote expandable>"
        f"<b>Panel Telemetry Breakdown:</b><br/>{fb_detail}"
        "</blockquote>"
    )


def build_help_rich_html(is_admin: bool) -> str:
    admin_row = "<br/>• <code>/admin</code> — Open administrator controls" if is_admin else ""
    return (
        f"<h3>{tg_emoji('HELP_SUPPORT')} KOHLI OTP HELP &amp; SUPPORT</h3>"
        "<blockquote>"
        "<b>Available Commands:</b><br/>"
        "• <code>/start</code> — Open welcome panel<br/>"
        "• <code>/panel</code> — Launch KOHLI OTP Mini App<br/>"
        "• <code>/loginkey</code> — Generate one-time Mini App login key<br/>"
        "• <code>/profile</code> — View access, role &amp; referral link<br/>"
        "• <code>/status</code> — View live DB &amp; device telemetry"
        f"{admin_row}"
        "</blockquote>"
        "<blockquote expandable>"
        "<b>Consent &amp; Security Policy:</b><br/>"
        "Device online status uses explicit owner-consented heartbeats or authorized Firebase hardware metadata. "
        "Private SMS messages, OTP codes, and personal data are never collected or forwarded."
        "</blockquote>"
    )


# ============================================================
# CAPTCHA & FORCE VERIFY CALLBACKS
# ============================================================
async def force_verify_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    _sync_runtime_flags_from_db()
    uid = q.from_user.id
    first_name = q.from_user.first_name or "User"

    if maintenance_mode and not _is_admin(uid):
        await _safe_edit_callback_message(q, f"{tg_emoji('MAINTENANCE_TOOL')} MAINTENANCE MODE ON")
        return

    joined = await check_force_join(context.bot, uid)
    user_access_state[uid] = joined

    if joined:
        verified_access_users.discard(uid)
        context.user_data.pop("force_join_captcha", None)
        context.user_data.pop("force_join_verified", None)
        try:
            await q.message.delete()
        except Exception:
            pass
        if captcha_enabled and not _is_admin(uid):
            question, answer = _new_math_captcha()
            context.user_data["force_join_captcha"] = answer
            await _safe_send_html(
                context.bot,
                q.message.chat_id,
                _bold_blockquote(f"{tg_emoji('CAPTCHA_LOCK')} VERIFY CAPTCHA\n\nSolve: {question} = ?"),
            )
        else:
            await _send_main_menu(context, q.message.chat_id, first_name, uid)
    else:
        unjoined = await get_unjoined_channels(context.bot, uid)
        try:
            await q.answer("Join all required channels first!", show_alert=True)
        except Exception:
            pass
        kb = build_dynamic_force_join_keyboard(unjoined)
        try:
            await q.message.delete()
        except Exception:
            pass
        await send_welcome_photo(
            chat_id=q.message.chat_id,
            first_name=first_name,
            user_id=uid,
            show_force_join=True,
            reply_markup=kb,
            bot=context.bot,
        )


async def captcha_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if "force_join_captcha" not in context.user_data:
        return
    raw = (update.message.text or "").strip()
    try:
        answer = int(re.sub(r"[^\d-]", "", raw))
    except ValueError:
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(f"{tg_emoji('ERROR_CROSS')} WRONG ANSWER\n\nSend a valid number."),
        )
        return
    if answer != context.user_data.get("force_join_captcha"):
        question, new_answer = _new_math_captcha()
        context.user_data["force_join_captcha"] = new_answer
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(f"{tg_emoji('ERROR_CROSS')} WRONG ANSWER\n\nTry: {question} = ?"),
        )
        return

    uid = update.effective_user.id
    context.user_data.pop("force_join_captcha", None)
    context.user_data["force_join_verified"] = True
    verified_access_users.add(uid)
    shared_db.upsert_user(uid, captcha_verified=True, force_join_verified=True)

    await _safe_send_html(
        context.bot,
        update.effective_chat.id,
        _bold_blockquote(f"{tg_emoji('VERIFY_OK')} CAPTCHA VERIFIED\n\nAccess granted."),
    )
    await _send_main_menu(context, update.effective_chat.id, update.effective_user.first_name or "User", uid)


# ============================================================
# ADMIN LIVE PANEL & TEXT ROUTER
# ============================================================
def _seconds_until_next_refresh() -> int:
    remaining = ADMIN_DEVICE_REFRESH_INTERVAL - (time.monotonic() - _last_refresh_time)
    return max(0, int(remaining))


def _build_admin_fb_text() -> str:
    if not global_fb_list:
        return (
            f"{tg_emoji('FIRE_PANEL')} MANAGE FIREBASES\n\n"
            "No Firebase panels configured yet.\n"
            "Tap ADD FIREBASE to connect a Firebase URL."
        )
    lines = [f"{tg_emoji('FIRE_PANEL')} MANAGE FIREBASES\n"]
    per_fb = global_device_cache.get("per_fb", {}) or {}
    for _, tag in global_fb_list:
        counts = per_fb.get(tag) or {}
        online = int(counts.get("online", 0))
        offline = int(counts.get("offline", 0))
        lines.append(f"{tag}: Online {online} | Offline {offline} | Total {online + offline}")
    lines.append(f"\nPanels: {len(global_fb_list)}/{MAX_FIREBASES}")
    lines.append(f"Cache: <code>{global_device_cache.get('updated_at') or 'not loaded'}</code>")
    mins, secs = divmod(_seconds_until_next_refresh(), 60)
    lines.append(f"{tg_emoji('TIMER_CLOCK')} Next auto-refresh: {mins}:{secs:02d}")
    return "\n".join(lines)


async def _admin_panel_live_loop(bot, uid: int, chat_id: int, message_id: int):
    last_rendered = ""
    try:
        while True:
            await asyncio.sleep(ADMIN_PANEL_EDIT_INTERVAL)
            if uid not in admin_panel_live_tasks:
                break
            text = _bold_blockquote(_build_admin_fb_text())
            if text == last_rendered:
                continue
            try:
                await bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=message_id,
                    text=text,
                    parse_mode="HTML",
                    reply_markup=admin_firebases_kb(),
                )
                last_rendered = text
            except BadRequest as exc:
                msg = str(exc).lower()
                if "message is not modified" in msg:
                    last_rendered = text
                    continue
                if "message to edit not found" in msg or "message can't be edited" in msg:
                    break
                try:
                    await bot.edit_message_text(
                        chat_id=chat_id,
                        message_id=message_id,
                        text=strip_tg_emoji_tags(text),
                        parse_mode="HTML",
                        reply_markup=_strip_markup_custom_emojis(admin_firebases_kb()),
                    )
                    last_rendered = text
                except Exception:
                    pass
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.error("admin panel live loop error: %s", exc)
    finally:
        admin_panel_live_tasks.pop(uid, None)


def _stop_admin_panel_live_task(uid: int):
    task = admin_panel_live_tasks.pop(uid, None)
    if task and not task.done():
        task.cancel()


async def _start_admin_panel_live_task(bot, uid: int, chat_id: int, message_id: int):
    _stop_admin_panel_live_task(uid)
    admin_panel_live_tasks[uid] = asyncio.create_task(_admin_panel_live_loop(bot, uid, chat_id, message_id))


async def admin_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global global_fb_list, REQUIRED_CHANNELS
    uid = update.effective_user.id
    action = context.user_data.get("admin_action")
    if not _is_admin(uid) or not action:
        return
    text = (update.message.text or "").strip()

    if action == "gift_single":
        parts = text.split()
        if len(parts) != 2:
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Format: <code>&lt;user_id&gt; &lt;hours&gt;</code>"), reply_markup=admin_gift_kb())
            return
        try:
            target_uid = int(parts[0])
            hours = float(parts[1])
        except ValueError:
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Invalid user ID or hours."), reply_markup=admin_gift_kb())
            return
        if hours <= 0 or hours > GIFT_ACCESS_MAX_HOURS:
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote(f"Hours must be between 1 and {GIFT_ACCESS_MAX_HOURS}."), reply_markup=admin_gift_kb())
            return
        grant_access(target_uid, int(hours * 3600))
        context.user_data.pop("admin_action", None)
        shared_db.log_audit(actor_user_id=uid, action="bot_gift_single", target=str(target_uid), details={"hours": hours}, source="bot")
        try:
            await _safe_send_html(
                context.bot,
                target_uid,
                _bold_blockquote(f"{tg_emoji('GIFT_ACCESS')} ACCESS GIFTED\n\nHours: {hours:g}\nAccess: {format_remaining_time(target_uid)}"),
            )
        except Exception:
            pass
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(f"{tg_emoji('VERIFY_OK')} Access gifted to {target_uid} ({hours:g}h)."),
            reply_markup=admin_panel_kb(),
        )
        return

    if action == "gift_all":
        try:
            hours = float(text)
        except ValueError:
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Invalid hours. Example: <code>5</code>"), reply_markup=admin_gift_kb())
            return
        if hours <= 0 or hours > GIFT_ACCESS_MAX_HOURS:
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Hours out of range."), reply_markup=admin_gift_kb())
            return
        seconds = int(hours * 3600)
        context.user_data.pop("admin_action", None)
        sent = 0
        for target_uid in list(known_users):
            grant_access(target_uid, seconds)
            try:
                await _safe_send_html(
                    context.bot,
                    target_uid,
                    _bold_blockquote(f"{tg_emoji('GIFT_ACCESS')} ACCESS GIFTED\n\nHours: {hours:g}\nAccess: {format_remaining_time(target_uid)}"),
                )
                sent += 1
            except Exception:
                pass
        shared_db.log_audit(actor_user_id=uid, action="bot_gift_all", target=f"{len(known_users)} users", details={"hours": hours}, source="bot")
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(f"{tg_emoji('GIFT_ACCESS')} Gift All Complete ({sent} notified)."),
            reply_markup=admin_panel_kb(),
        )
        return

    if action == "revoke_single":
        try:
            target_uid = int(text)
        except ValueError:
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Send numeric Telegram user ID.\nExample: <code>123456789</code>"), reply_markup=admin_gift_kb())
            return
        revoke_access(target_uid)
        context.user_data.pop("admin_action", None)
        shared_db.log_audit(actor_user_id=uid, action="bot_revoke_single", target=str(target_uid), source="bot")
        try:
            await _safe_send_html(
                context.bot,
                target_uid,
                _bold_blockquote(f"{tg_emoji('WARNING_ALERT')} ACCESS REVOKED\n\nYour gifted/temporary access was removed by Admin."),
            )
        except Exception:
            pass
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(f"{tg_emoji('VERIFY_OK')} Access revoked for user <code>{target_uid}</code>."),
            reply_markup=admin_panel_kb(),
        )
        return

    if action == "gift_unlimited":
        if text.lower() == "all":
            for t_uid in list(known_users):
                grant_access(t_uid, unlimited=True)
            context.user_data.pop("admin_action", None)
            shared_db.log_audit(actor_user_id=uid, action="bot_gift_unlimited_all", target=f"{len(known_users)} users", source="bot")
            await _safe_send_html(
                context.bot,
                update.effective_chat.id,
                _bold_blockquote(f"{tg_emoji('SPARK_BOLT')} Unlimited access granted to all {len(known_users)} users."),
                reply_markup=admin_panel_kb(),
            )
            return
        try:
            target_uid = int(text)
        except ValueError:
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Send numeric Telegram user ID or <code>all</code>."), reply_markup=admin_gift_kb())
            return
        grant_access(target_uid, unlimited=True)
        context.user_data.pop("admin_action", None)
        shared_db.log_audit(actor_user_id=uid, action="bot_gift_unlimited_user", target=str(target_uid), source="bot")
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(f"{tg_emoji('SPARK_BOLT')} Unlimited access granted to <code>{target_uid}</code>."),
            reply_markup=admin_panel_kb(),
        )
        return

    if action == "set_ref_hours":
        global REFERRAL_HOURS, REFERRAL_SECONDS
        try:
            val = float(text)
        except ValueError:
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Send numeric hours (e.g. <code>3</code> or <code>12</code>)."), reply_markup=admin_panel_kb())
            return
        if val < 0.5 or val > 720:
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Hours must be between 0.5 and 720."), reply_markup=admin_panel_kb())
            return
        REFERRAL_HOURS = round(val, 2)
        REFERRAL_SECONDS = int(REFERRAL_HOURS * 3600)
        shared_db.set_bot_state("referral_hours", {"hours": REFERRAL_HOURS})
        context.user_data.pop("admin_action", None)
        shared_db.log_audit(actor_user_id=uid, action="bot_referral_hours_changed", target=str(REFERRAL_HOURS), source="bot")
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(f"{tg_emoji('TIMER_CLOCK')} Referral reward updated to <b>{REFERRAL_HOURS:g}h</b> per referral."),
            reply_markup=admin_panel_kb(),
        )
        return

    if action == "issue_key_for":
        if text.lower() == "self":
            target_uid = uid
        else:
            try:
                target_uid = int(text)
            except ValueError:
                await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Send numeric user ID or <code>self</code>."), reply_markup=admin_back_kb())
                return
            if shared_db.get_user(target_uid) is None:
                shared_db.upsert_user(target_uid)
        issued = shared_db.create_login_key(target_uid, ttl_seconds=600)
        context.user_data.pop("admin_action", None)
        shared_db.log_audit(actor_user_id=uid, action="bot_issue_login_key", target=str(target_uid), source="bot")
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(
                f"{tg_emoji('KEY_LOGIN')} LOGIN KEY CREATED\n\n"
                f"User ID: <code>{target_uid}</code>\n"
                f"Key: <code>{issued['key']}</code>\n"
                "Valid 10 minutes (single-use)"
            ),
            reply_markup=admin_panel_kb(),
        )
        return

    if action == "add_firebase":
        url = normalize_firebase_url(text)
        if not url:
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote(f"{tg_emoji('ERROR_CROSS')} Invalid HTTPS Firebase URL."))
            return
        if any(u == url for u, _ in global_fb_list):
            context.user_data.pop("admin_action", None)
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Already added."), reply_markup=admin_panel_kb())
            return
        if len(global_fb_list) >= MAX_FIREBASES:
            context.user_data.pop("admin_action", None)
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote(f"Max {MAX_FIREBASES} allowed."), reply_markup=admin_panel_kb())
            return
        status_msg = await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote(f"{tg_emoji('REFRESH_SYNC')} Validating Firebase panel..."))
        probe = await probe_firebase_panel(url)
        if not probe.get("ok"):
            await status_msg.edit_text(
                strip_tg_emoji_tags(_bold_blockquote(f"{tg_emoji('ERROR_CROSS')} {probe.get('error', 'Firebase unreachable.')}")),
                parse_mode="HTML",
                reply_markup=admin_back_kb(),
            )
            return
        new_tag = f"FB{len(global_fb_list) + 1}"
        global_fb_list.append((url, new_tag))
        _save_global_firebases()
        context.user_data.pop("admin_action", None)
        await refresh_global_device_cache()
        shared_db.log_audit(actor_user_id=uid, action="bot_firebase_added", target=new_tag, source="bot")
        await status_msg.edit_text(
            strip_tg_emoji_tags(
                _bold_blockquote(
                    f"{tg_emoji('VERIFY_OK')} Firebase Added: {new_tag}\n"
                    f"Online: {probe.get('online', 0)} | Offline: {probe.get('offline', 0)}\n\n"
                    "Use APPROVE CONSENT in Manage Firebases or Mini App Admin Panel to publish consented devices."
                )
            ),
            parse_mode="HTML",
            reply_markup=admin_panel_kb(),
        )
        return

    if action == "add_channel":
        # Supports: "@public" OR "https://t.me/public" OR "-100123456|Private Name|https://t.me/+Invite"
        parts = [p.strip() for p in text.split("|", 2)]
        raw_id = parts[0]
        custom_title = parts[1] if len(parts) > 1 else ""
        invite_link = parts[2] if len(parts) > 2 else ""

        if raw_id.startswith("https://t.me/") and not raw_id.startswith("https://t.me/+"):
            raw_id = "@" + raw_id.rstrip("/").rsplit("/", 1)[-1].split("?", 1)[0]

        is_public = bool(re.fullmatch(r"@[A-Za-z0-9_]{5,32}", raw_id))
        is_private = bool(re.fullmatch(r"-100\d{5,20}", raw_id))
        if not is_public and not is_private:
            await _safe_send_html(
                context.bot,
                update.effective_chat.id,
                _bold_blockquote(
                    f"{tg_emoji('ERROR_CROSS')} Invalid format.\n\n"
                    "Public: <code>@mychannel</code>\n"
                    "Private: <code>-1001234567890|Title|https://t.me/+invite</code>"
                ),
            )
            return
        if is_private and invite_link and not invite_link.startswith("https://t.me/"):
            await _safe_send_html(context.bot, update.effective_chat.id, _bold_blockquote("Private invite link must start with https://t.me/."))
            return

        check = await verify_bot_channel_access(BOT_TOKEN, raw_id)
        title = custom_title or check.get("title") or raw_id
        shared_db.upsert_channel(
            chat_id=raw_id,
            title=title,
            is_private=is_private,
            invite_link=invite_link,
            is_default=(len(REQUIRED_CHANNELS) == 0),
            bot_verified=bool(check.get("verified")),
        )
        REQUIRED_CHANNELS = _load_required_channels()
        context.user_data.pop("admin_action", None)
        shared_db.log_audit(
            actor_user_id=uid,
            action="bot_channel_added",
            target=raw_id,
            details={"is_private": is_private, "verified": bool(check.get("verified"))},
            source="bot",
        )
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(
                f"{tg_emoji('VERIFY_OK')} Channel Added: {title}\n"
                f"Type: {'Private' if is_private else 'Public'}\n"
                f"Bot Admin Check: {'Verified' if check.get('verified') else 'Pending (make bot admin)'}"
            ),
            reply_markup=admin_panel_kb(),
        )
        return

    if action == "broadcast":
        context.user_data.pop("admin_action", None)
        sent = failed = 0
        for target_uid in list(known_users):
            try:
                await context.bot.send_message(chat_id=target_uid, text=text)
                sent += 1
            except Exception:
                failed += 1
        shared_db.log_audit(actor_user_id=uid, action="bot_broadcast", target=f"{sent} sent", source="bot")
        await _safe_send_html(
            context.bot,
            update.effective_chat.id,
            _bold_blockquote(f"{tg_emoji('BROADCAST_MEGA')} Broadcast Complete\n\nSent: {sent} | Failed: {failed}"),
            reply_markup=admin_panel_kb(),
        )


async def text_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("admin_action"):
        await admin_text_input(update, context)
    elif "force_join_captcha" in context.user_data:
        await captcha_input(update, context)


# ============================================================
# ADMIN & MENU CALLBACKS
# ============================================================
async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global global_fb_list, maintenance_mode, captcha_enabled, REQUIRED_CHANNELS, _last_refresh_time
    q = update.callback_query
    uid = q.from_user.id
    _sync_runtime_flags_from_db()
    if not _is_admin(uid):
        await q.answer("Administrator only.", show_alert=True)
        return
    await q.answer()
    data = q.data

    if not (data == "admin_manage_fb" or data.startswith("admin_fb_")):
        _stop_admin_panel_live_task(uid)

    if data == "admin_gift_access":
        await _safe_edit_callback_message(q, f"{tg_emoji('GIFT_ACCESS')} GIFT ACCESS\n\nChoose target mode:", reply_markup=admin_gift_kb())
        return

    if data == "admin_gift_single":
        context.user_data["admin_action"] = "gift_single"
        await _safe_edit_callback_message(q, "Send <code>&lt;user_id&gt; &lt;hours&gt;</code>\nExample: <code>123456789 5</code>", reply_markup=admin_gift_kb())
        return

    if data == "admin_gift_all":
        context.user_data["admin_action"] = "gift_all"
        await _safe_edit_callback_message(q, f"Send hours to gift all {len(known_users)} users.\nExample: <code>5</code>", reply_markup=admin_gift_kb())
        return

    if data == "admin_gift_unlimited":
        context.user_data["admin_action"] = "gift_unlimited"
        await _safe_edit_callback_message(q, f"{tg_emoji('SPARK_BOLT')} Send numeric Telegram user ID or <code>all</code> to grant Unlimited access.", reply_markup=admin_gift_kb())
        return

    if data == "admin_set_ref_hours":
        context.user_data["admin_action"] = "set_ref_hours"
        await _safe_edit_callback_message(
            q,
            f"{tg_emoji('TIMER_CLOCK')} Current reward: <b>{REFERRAL_HOURS:g}h</b> per referral.\nSend new hours (0.5 - 720), e.g. <code>6</code>:",
            reply_markup=admin_back_kb(),
        )
        return

    if data == "admin_revoke_single":
        context.user_data["admin_action"] = "revoke_single"
        await _safe_edit_callback_message(q, f"{tg_emoji('DELETE_TRASH')} Send Telegram user ID to revoke gifted access.\nExample: <code>123456789</code>", reply_markup=admin_gift_kb())
        return

    if data == "admin_revoke_all":
        await _safe_edit_callback_message(
            q,
            f"{tg_emoji('WARNING_ALERT')} Confirm revoking active gifted/temporary access for all non-admin users?",
            reply_markup=InlineKeyboardMarkup([
                [styled_button("CONFIRM REVOKE ALL", "admin_revoke_all_confirm", "danger", emoji_name="DELETE_TRASH")],
                [styled_button("CANCEL", "admin_gift_access", "primary", emoji_name="BACK_ARROW")],
            ]),
        )
        return

    if data == "admin_revoke_all_confirm":
        revoked_count = shared_db.revoke_all_user_access(exclude_admins=True)
        for u_rec_id, rec_obj in list(REFERRAL_DB.items()):
            try:
                if not _is_admin(int(u_rec_id)) and isinstance(rec_obj, dict):
                    rec_obj["access_expires_at"] = 0.0
                    rec_obj["expired_notified"] = True
            except Exception:
                pass
        _save_referral_db()
        shared_db.log_audit(actor_user_id=uid, action="bot_revoke_all_access", target=f"{revoked_count} users", source="bot")
        await _safe_edit_callback_message(
            q,
            f"{tg_emoji('VERIFY_OK')} Cleared temporary access for {revoked_count} non-admin users.",
            reply_markup=admin_panel_kb(),
        )
        return

    if data == "admin_toggle_maintenance":
        maintenance_mode = not maintenance_mode
        _save_maintenance_mode()
        shared_db.log_audit(actor_user_id=uid, action="bot_maintenance_toggled", target=str(maintenance_mode), source="bot")
        notice = _bold_blockquote(
            f"{tg_emoji('MAINTENANCE_TOOL')} MAINTENANCE MODE ON"
            if maintenance_mode
            else f"{tg_emoji('VERIFY_OK')} MAINTENANCE MODE OFF"
        )
        await _safe_edit_callback_message(q, notice, reply_markup=admin_panel_kb())
        return

    if data == "admin_toggle_captcha":
        captcha_enabled = not captcha_enabled
        _save_captcha_enabled()
        shared_db.log_audit(actor_user_id=uid, action="bot_captcha_toggled", target=str(captcha_enabled), source="bot")
        await _safe_edit_callback_message(q, f"{tg_emoji('CAPTCHA_LOCK')} Captcha: {'ON' if captcha_enabled else 'OFF'}", reply_markup=admin_panel_kb())
        return

    if data == "admin_toggle_phone_only":
        cur = bool((shared_db.get_bot_state("only_phone_devices", {}) or {}).get("enabled", False))
        nxt = not cur
        shared_db.set_bot_state("only_phone_devices", {"enabled": nxt})
        shared_db.log_audit(actor_user_id=uid, action="bot_only_phone_toggled", target=str(nxt), source="bot")
        await _safe_edit_callback_message(
            q,
            f"{tg_emoji('FILTER_ICON')} Numbered Devices Filter: {'ON (Only devices with numbers shown)' if nxt else 'OFF (All devices shown)'}",
            reply_markup=admin_panel_kb(),
        )
        return

    if data == "admin_back":
        context.user_data.pop("admin_action", None)
        await _safe_edit_callback_message(q, f"{tg_emoji('ADMIN_GEAR')} KOHLI OTP ADMIN PANEL\n\nSelect an action:", reply_markup=admin_panel_kb())
        return

    if data == "admin_stats":
        await _safe_edit_callback_message(q, _build_bot_status_text() + f"\nUsers: {len(known_users)}\nActive Sessions: {shared_db.count_active_sessions()}", reply_markup=admin_back_kb())
        return

    if data == "admin_add_firebase":
        if len(global_fb_list) >= MAX_FIREBASES:
            await q.answer(f"Max {MAX_FIREBASES} allowed.", show_alert=True)
            return
        context.user_data["admin_action"] = "add_firebase"
        await _safe_edit_callback_message(q, f"{tg_emoji('ADD_PLUS')} Send HTTPS Firebase Realtime Database URL.\nExample: <code>https://xxx-default-rtdb.firebaseio.com</code>", reply_markup=admin_back_kb())
        return

    if data == "admin_manage_fb":
        await _safe_edit_callback_message(q, _build_admin_fb_text(), reply_markup=admin_firebases_kb())
        await _start_admin_panel_live_task(q.bot, uid, q.message.chat_id, q.message.message_id)
        return

    if data.startswith("admin_fb_refresh:"):
        idx = int(data.split(":", 1)[1])
        if idx < 0 or idx >= len(global_fb_list):
            await q.answer("Invalid Firebase.", show_alert=True)
            return
        await _safe_edit_callback_message(q, f"{tg_emoji('REFRESH_SYNC')} Refreshing {global_fb_list[idx][1]}...")
        await refresh_global_device_cache()
        _last_refresh_time = time.monotonic()
        await _safe_edit_callback_message(q, _build_admin_fb_text(), reply_markup=admin_firebases_kb())
        await _start_admin_panel_live_task(context.bot, uid, q.message.chat_id, q.message.message_id)
        return

    if data.startswith("admin_fb_approve:"):
        idx = int(data.split(":", 1)[1])
        if idx < 0 or idx >= len(global_fb_list):
            await q.answer("Invalid Firebase.", show_alert=True)
            return
        _, tag = global_fb_list[idx]
        raw_devices = global_device_cache.get("devices") or {}
        count = 0
        for key, info in raw_devices.items():
            if isinstance(info, dict) and info.get("fb_tag") == tag:
                raw = info.get("raw") or {}
                bat = raw.get("battery") or raw.get("batteryLevel") or "—"
                if isinstance(bat, (int, float)):
                    bat = f"{int(bat)}%"
                shared_db.enroll_device(
                    device_key=key,
                    panel_tag=tag,
                    device_id=str(info.get("real_cid") or key),
                    name=str(info.get("name") or info.get("real_cid") or key),
                    phone=str(info.get("phone") or ""),
                    network=str(raw.get("network") or raw.get("operator") or "—"),
                    android_version=str(raw.get("android") or raw.get("androidVersion") or raw.get("os") or "—"),
                    battery=str(bat),
                    online=bool(info.get("online")),
                    owner_user_id=uid,
                    consent_granted=True,
                    consent_scope="shared_pool",
                    consent_note=f"Admin approved panel {tag} via bot",
                    enrolled_by=uid,
                    status_source="firebase",
                )
                count += 1
        shared_db.log_audit(actor_user_id=uid, action="bot_approve_fb_consent", target=tag, details={"count": count}, source="bot")
        await _safe_edit_callback_message(q, f"{tg_emoji('VERIFY_OK')} Approved consent for {count} device(s) on {tag}.", reply_markup=admin_firebases_kb())
        return

    if data.startswith("admin_fb_delete:"):
        idx = int(data.split(":", 1)[1])
        if idx < 0 or idx >= len(global_fb_list):
            await q.answer("Invalid Firebase.", show_alert=True)
            return
        removed = global_fb_list.pop(idx)
        _retag_global_firebases()
        _save_global_firebases()
        shared_db.log_audit(actor_user_id=uid, action="bot_firebase_deleted", target=removed[1], source="bot")
        await _safe_edit_callback_message(q, f"{tg_emoji('DELETE_TRASH')} Deleted {removed[1]}.", reply_markup=admin_firebases_kb())
        return

    if data.startswith("admin_fb_info:"):
        idx = int(data.split(":", 1)[1])
        if idx < 0 or idx >= len(global_fb_list):
            await q.answer("Invalid Firebase.", show_alert=True)
            return
        _, tag = global_fb_list[idx]
        counts = (global_device_cache.get("per_fb") or {}).get(tag) or {}
        on = int(counts.get("online", 0))
        off = int(counts.get("offline", 0))
        await _safe_edit_callback_message(q, f"{tg_emoji('FIRE_PANEL')} {tag}\n\nOnline: {on}\nOffline: {off}\nTotal: {on + off}", reply_markup=admin_firebases_kb())
        return

    if data == "admin_channels":
        lines = [f"{tg_emoji('LIST_VIEW')} FORCE-JOIN CHANNELS\n"]
        if REQUIRED_CHANNELS:
            for i, ch in enumerate(REQUIRED_CHANNELS, 1):
                tag = "Private" if ch.get("is_private") else "Public"
                dtag = " [Default]" if ch.get("is_default") else ""
                vtag = " (Verified)" if ch.get("bot_verified") else ""
                lines.append(f"{i}. {ch.get('label', ch.get('id'))} ({tag}){dtag}{vtag}")
        else:
            lines.append("No channels configured.")
        await _safe_edit_callback_message(q, "\n".join(lines), reply_markup=admin_channels_kb())
        return

    if data == "admin_add_channel":
        context.user_data["admin_action"] = "add_channel"
        await _safe_edit_callback_message(
            q,
            f"{tg_emoji('CHANNEL_LINK')} ADD FORCE-JOIN CHANNEL\n\n"
            "Public: <code>@mychannel</code>\n"
            "Private: <code>-1001234567890|Title|https://t.me/+invite</code>\n\n"
            "Bot must be an admin in the channel.",
            reply_markup=admin_back_kb(),
        )
        return

    if data.startswith("admin_set_default_channel:"):
        cid = data.split(":", 1)[1]
        shared_db.set_default_channel(cid)
        REQUIRED_CHANNELS = _load_required_channels()
        shared_db.log_audit(actor_user_id=uid, action="bot_default_channel_changed", target=cid, source="bot")
        await _safe_edit_callback_message(q, f"{tg_emoji('STAR_DEFAULT')} Default channel updated.", reply_markup=admin_channels_kb())
        return

    if data.startswith("admin_verify_channel:"):
        cid = data.split(":", 1)[1]
        ch = shared_db.get_channel(cid, include_private_links=True)
        if not ch:
            await q.answer("Channel not found.", show_alert=True)
            return
        res = await verify_bot_channel_access(BOT_TOKEN, ch["chat_id"])
        shared_db.mark_channel_verified(cid, bool(res.get("verified")))
        REQUIRED_CHANNELS = _load_required_channels()
        await _safe_edit_callback_message(
            q,
            f"{tg_emoji('VERIFY_OK') if res.get('verified') else tg_emoji('WARNING_SIGN')} "
            f"{ch['title']}: {'Bot Admin Verified' if res.get('verified') else res.get('error', 'Bot lacks admin permissions')}",
            reply_markup=admin_channels_kb(),
        )
        return

    if data.startswith("admin_remove_channel:"):
        cid = data.split(":", 1)[1]
        shared_db.delete_channel(cid)
        REQUIRED_CHANNELS = _load_required_channels()
        shared_db.log_audit(actor_user_id=uid, action="bot_channel_removed", target=cid, source="bot")
        await _safe_edit_callback_message(q, f"{tg_emoji('DELETE_TRASH')} Channel removed.", reply_markup=admin_channels_kb())
        return

    if data == "admin_broadcast":
        context.user_data["admin_action"] = "broadcast"
        await _safe_edit_callback_message(q, f"{tg_emoji('BROADCAST_MEGA')} Send the broadcast message to deliver to all users.", reply_markup=admin_back_kb())
        return

    if data == "admin_issue_key":
        context.user_data["admin_action"] = "issue_key_for"
        await _safe_edit_callback_message(
            q,
            f"{tg_emoji('KEY_LOGIN')} Send numeric Telegram user ID to issue a 10m login key (or send <code>self</code>).",
            reply_markup=admin_back_kb(),
        )
        return


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()

    if q.data == "force_verify":
        await force_verify_callback(update, context)
        return
    if q.data == "private_channel_notice":
        await q.answer("This is a private channel. Contact an admin for an invite.", show_alert=True)
        return
    if q.data == "open_panel_unconfigured":
        await q.answer("Set an HTTPS WEBAPP_URL in config/.env or Render Dashboard.", show_alert=True)
        return
    if not await _require_access(update, context, edit_target=q.message):
        return

    uid = q.from_user.id
    data = q.data
    is_adm = _is_admin(uid)

    if data == "menu_back":
        _stop_admin_panel_live_task(uid)
        await _safe_edit_callback_message(
            q,
            build_welcome_caption_joined(q.from_user.first_name or "User", uid),
            reply_markup=connect_inline_kb(uid),
        )
        return

    if data == "get_login_key":
        if not is_adm:
            await q.answer("Only Administrators can create login keys.", show_alert=True)
            return
        await _safe_edit_callback_message(q, f"{tg_emoji('KEY_LOGIN')} [1/2] Issuing one-time login key...")
        await asyncio.sleep(0.25)
        issued = shared_db.create_login_key(uid, ttl_seconds=600)
        await _safe_edit_rich_or_html(
            q,
            rich_html=build_login_key_rich_html(issued["key"]),
            fallback_html=(
                f"{tg_emoji('KEY_LOGIN')} MINI APP LOGIN KEY\n\n"
                f"Key: <code>{issued['key']}</code>\n"
                f"{tg_emoji('TIMER_CLOCK')} Expires in 10 minutes (single-use)"
            ),
            reply_markup=InlineKeyboardMarkup([
                [open_panel_button("OPEN PANEL")],
                [styled_button("BACK", "menu_back", "danger", emoji_name="BACK_ARROW")],
            ]),
        )
        return

    if data == "user_profile":
        fname = q.from_user.first_name or "User"
        await _safe_edit_rich_or_html(
            q,
            rich_html=build_profile_rich_html(uid, fname),
            fallback_html=_build_profile_text(uid, fname),
            reply_markup=InlineKeyboardMarkup([[styled_button("BACK", "menu_back", "danger", emoji_name="BACK_ARROW")]]),
        )
        return

    if data == "bot_status":
        await _safe_edit_rich_or_html(
            q,
            rich_html=build_status_rich_html(),
            fallback_html=_build_bot_status_text(),
            reply_markup=InlineKeyboardMarkup([
                [styled_button("REFRESH", "bot_status", "primary", emoji_name="REFRESH_SYNC")],
                [styled_button("BACK", "menu_back", "danger", emoji_name="BACK_ARROW")],
            ]),
        )
        return

    if data == "help_support":
        await _safe_edit_rich_or_html(
            q,
            rich_html=build_help_rich_html(is_adm),
            fallback_html=_build_help_text(is_adm),
            reply_markup=InlineKeyboardMarkup([[styled_button("BACK", "menu_back", "danger", emoji_name="BACK_ARROW")]]),
        )
        return

    if data in ("device_list", "scan_active", "toggle_phone_filter") or data.startswith("devpage:"):
        page = 0
        default_phone_only = bool((shared_db.get_bot_state("only_phone_devices", {}) or {}).get("enabled", False))
        if "has_phone_only" not in context.user_data:
            context.user_data["has_phone_only"] = default_phone_only
        if data == "toggle_phone_filter":
            context.user_data["has_phone_only"] = not bool(context.user_data["has_phone_only"])
        elif data == "scan_active":
            await _safe_edit_callback_message(q, f"{tg_emoji('REFRESH_SYNC')} Syncing consented devices...")
            await refresh_global_device_cache()
        elif data.startswith("devpage:"):
            page = int(data.split(":", 1)[1])

        has_phone_only = bool(context.user_data.get("has_phone_only", default_phone_only))
        devices = shared_db.list_consented_devices(
            viewer_user_id=uid,
            is_admin=is_adm,
            has_phone_only=has_phone_only,
        )
        online_cnt = sum(1 for d in devices if d["online"])
        filter_mode_label = "Only Devices With Number" if has_phone_only else "All Enrolled Devices"
        if not devices:
            await _safe_edit_callback_message(
                q,
                f"{tg_emoji('DEVICE_PHONE')} CONSENTED DEVICES\nFilter: {filter_mode_label}\n\n"
                "No matching consent-enrolled devices found yet.\n"
                "Enroll a device with a number in the Mini App or switch filter.",
                reply_markup=InlineKeyboardMarkup([
                    [open_panel_button("OPEN PANEL")],
                    [
                        styled_button("REFRESH", "scan_active", "primary", emoji_name="REFRESH_SYNC"),
                        styled_button("SHOW ALL DEVICES" if has_phone_only else "ONLY WITH NUMBER", "toggle_phone_filter", "primary", emoji_name="FILTER_ICON"),
                    ],
                    [styled_button("BACK", "menu_back", "danger", emoji_name="BACK_ARROW")],
                ]),
            )
            return
        await _safe_edit_callback_message(
            q,
            f"{tg_emoji('DEVICE_PHONE')} CONSENTED DEVICES\n"
            f"Filter: {filter_mode_label}\n"
            f"{tg_emoji('STATUS_ONLINE')} Online: {online_cnt} | {tg_emoji('STATUS_OFFLINE')} Offline: {len(devices) - online_cnt}",
            reply_markup=device_list_kb(devices, page=page, has_phone_only=has_phone_only),
        )
        return

    if data.startswith("dev:"):
        key = data.split(":", 1)[1]
        dev = shared_db.get_consented_device(key, viewer_user_id=uid, is_admin=is_adm)
        if not dev:
            await _safe_edit_callback_message(
                q,
                f"{tg_emoji('ERROR_CROSS')} Consented device not found.",
                reply_markup=InlineKeyboardMarkup([[styled_button("BACK", "device_list", "danger", emoji_name="BACK_ARROW")]]),
            )
            return
        phone_line = f"Number: <code>{dev['phone']}</code>\n" if dev.get("phone") else ""
        await _safe_edit_callback_message(
            q,
            f"{tg_emoji('DEVICE_PHONE')} {dev['name']}\n\n"
            f"UID: <code>{dev['device_uid']}</code>\n"
            f"{phone_line}"
            f"Panel: <code>{dev['panel_tag']}</code>\n"
            f"Status: {'ONLINE' if dev['online'] else 'OFFLINE'} ({dev['status_source']})\n"
            f"{tg_emoji('NETWORK_SIGNAL')} Network: {dev['network']}\n"
            f"{tg_emoji('ANDROID_OS')} Android: {dev['android_version']}\n"
            f"{tg_emoji('BATTERY_POWER')} Battery: {dev['battery']}\n"
            f"{tg_emoji('TIMER_CLOCK')} Last seen: {dev['last_seen_at']}",
            reply_markup=device_actions_kb(dev["device_key"]),
        )
        return

    if data == "noop":
        await q.answer("Current page")


# ============================================================
# BACKGROUND MAINTENANCE & SHUTDOWN
# ============================================================
async def _maintenance_loop(bot):
    loop_count = 0
    while True:
        try:
            await asyncio.sleep(ACCESS_CHECK_INTERVAL)
            _sync_runtime_flags_from_db()
            loop_count += 1
            if loop_count % max(1, CLEANUP_INTERVAL // ACCESS_CHECK_INTERVAL) == 0:
                gc.collect()
            for uid, task in list(admin_panel_live_tasks.items()):
                if task.done():
                    admin_panel_live_tasks.pop(uid, None)
            if REQUIRED_CHANNELS:
                for uid in list(known_users):
                    if _is_admin(uid):
                        continue
                    joined, _ = await _check_required_channels(bot, uid)
                    previous = user_access_state.get(uid)
                    user_access_state[uid] = joined
                    if previous is True and not joined:
                        verified_access_users.discard(uid)
                        shared_db.upsert_user(uid, captcha_verified=False, force_join_verified=False)
                        referrer_id = await check_referred_user_left(uid)
                        if referrer_id:
                            try:
                                await _safe_send_html(
                                    bot,
                                    referrer_id,
                                    _bold_blockquote(f"{tg_emoji('WARNING_SIGN')} ACCESS REVOKED\n\nA referred user left a required channel."),
                                )
                            except Exception:
                                pass
                        try:
                            await _safe_send_html(
                                bot,
                                uid,
                                _bold_blockquote(f"{tg_emoji('WARNING_SIGN')} ACCESS RESTRICTED\n\nRejoin required channels to continue."),
                                reply_markup=_force_join_kb(),
                            )
                        except Exception:
                            pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("maintenance loop error: %s", exc)


async def _post_stop():
    for task in list(admin_panel_live_tasks.values()):
        if not task.done():
            task.cancel()
    if admin_panel_live_tasks:
        await asyncio.gather(*admin_panel_live_tasks.values(), return_exceptions=True)
    admin_panel_live_tasks.clear()


async def _telegram_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    error = context.error
    logger.error(
        "telegram handler error update=%s: %s",
        type(update).__name__,
        error,
        exc_info=(type(error), error, error.__traceback__) if error else None,
    )


# ============================================================
# APPLICATION BUILDER & ASYNC RUNNER HOOKS
# ============================================================
async def _bot_post_init(application):
    global bot_instance, BOT_USERNAME
    bot_instance = application.bot
    try:
        me = await application.bot.get_me()
        BOT_USERNAME = me.username or "KohliOTPBot"
        logger.info("Bot username cached: @%s", BOT_USERNAME)
    except Exception as exc:
        logger.warning("could not cache bot username: %s", exc)
    application.bot_data["maintenance_task"] = asyncio.create_task(_maintenance_loop(application.bot))
    application.bot_data["device_refresh_task"] = asyncio.create_task(_global_device_refresh_loop())


async def _bot_post_stop(application, *, close_db: bool = True):
    for key in ("maintenance_task", "device_refresh_task"):
        task = application.bot_data.pop(key, None)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    await _post_stop()
    if close_db:
        shared_db.close()


def build_application(token: Optional[str] = None, *, close_db_on_shutdown: bool = True) -> Application:
    """Build and configure the python-telegram-bot Application with all handlers."""
    global bot_instance
    resolved_token = (token if token is not None else BOT_TOKEN).strip()
    if not resolved_token:
        raise RuntimeError("BOT_TOKEN is not set. Configure BOT_TOKEN in environment variables or config/.env.")

    app = Application.builder().token(resolved_token).build()
    bot_instance = app.bot

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("panel", panel_cmd))
    app.add_handler(CommandHandler("loginkey", login_key_cmd))
    app.add_handler(CommandHandler("profile", profile_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(
        CallbackQueryHandler(
            admin_callback,
            pattern=(
                r"^admin_(back|stats|channels|add_channel|add_firebase|manage_fb|broadcast|"
                r"toggle_maintenance|toggle_captcha|toggle_phone_only|remove_channel:.+|set_default_channel:.+|"
                r"verify_channel:.+|fb_refresh:.+|fb_approve:.+|fb_delete:.+|fb_info:.+|"
                r"gift_access|gift_single|gift_all|gift_unlimited|set_ref_hours|issue_key|revoke_single|revoke_all|revoke_all_confirm)$"
            ),
        )
    )
    app.add_handler(
        CallbackQueryHandler(
            menu_callback,
            pattern=(
                r"^(device_list|menu_back|dev:.+|force_verify|scan_active|toggle_phone_filter|noop|devpage:\d+|"
                r"get_login_key|user_profile|bot_status|help_support|private_channel_notice|"
                r"open_panel_unconfigured)$"
            ),
        )
    )
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, text_router))
    app.add_error_handler(_telegram_error_handler)

    app.post_init = _bot_post_init
    if close_db_on_shutdown:
        app.post_shutdown = _bot_post_stop
    else:
        async def _post_stop_keep_db(application):
            await _bot_post_stop(application, close_db=False)
        app.post_shutdown = _post_stop_keep_db
    return app


async def start_bot_async(app: Application, *, error_callback=None) -> None:
    """Start the Telegram bot non-blockingly inside an existing asyncio event loop."""
    await app.initialize()
    if app.post_init:
        await app.post_init(app)
    await app.start()
    if app.updater:
        await app.updater.start_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True,
            error_callback=error_callback,
        )
    logger.info("Telegram bot polling started.")


async def stop_bot_async(app: Application, *, close_db: bool = False) -> None:
    """Gracefully stop polling, handlers, background tasks, and bot HTTP sessions."""
    try:
        if app.updater and app.updater.running:
            await app.updater.stop()
    except Exception as exc:
        logger.warning("Error stopping bot updater: %s", exc)
    try:
        if app.running:
            await app.stop()
    except Exception as exc:
        logger.warning("Error stopping bot application: %s", exc)
    try:
        await _bot_post_stop(app, close_db=close_db)
    except Exception as exc:
        logger.warning("Error during bot post_stop: %s", exc)
    try:
        await app.shutdown()
    except Exception as exc:
        logger.warning("Error shutting down bot application: %s", exc)


def main():
    app = build_application()
    logger.info("Bot running standalone...")
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()
