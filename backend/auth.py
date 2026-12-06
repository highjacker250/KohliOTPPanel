"""Telegram WebApp initData validation, channel checks, and rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl

import aiohttp


class InitDataError(ValueError):
    """Raised when Telegram WebApp initData fails validation."""


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)

    def allow(self, key: str, *, limit: int, window_seconds: int) -> bool:
        now = time.monotonic()
        cutoff = now - max(1, window_seconds)
        with self._lock:
            q = self._buckets[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


def validate_telegram_init_data(
    init_data: str,
    bot_token: str,
    *,
    max_age_seconds: int = 600,
    now_ts: Optional[int] = None,
) -> Dict[str, Any]:
    """Validate Telegram WebApp initData using HMAC-SHA256 per Telegram spec."""
    if not init_data or not isinstance(init_data, str):
        raise InitDataError("Missing Telegram initData.")
    if not bot_token:
        raise InitDataError("Server bot token is not configured.")

    pairs = parse_qsl(init_data, keep_blank_values=True)
    if not pairs:
        raise InitDataError("Malformed initData query string.")

    data: Dict[str, str] = {}
    received_hash = ""
    for key, value in pairs:
        if key == "hash":
            received_hash = value
        else:
            data[key] = value

    if not received_hash:
        raise InitDataError("Missing hash in initData.")

    auth_date_raw = data.get("auth_date")
    if not auth_date_raw:
        raise InitDataError("Missing auth_date in initData.")
    try:
        auth_date = int(auth_date_raw)
    except ValueError as exc:
        raise InitDataError("Invalid auth_date in initData.") from exc

    current_ts = int(now_ts if now_ts is not None else time.time())
    if current_ts - auth_date > max_age_seconds:
        raise InitDataError("Telegram session data has expired. Reopen the Mini App.")
    if auth_date - current_ts > 120:
        raise InitDataError("Invalid future auth_date in initData.")

    data_check_string = "\n".join(f"{k}={data[k]}" for k in sorted(data.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(expected_hash, received_hash):
        raise InitDataError("Invalid Telegram initData signature.")

    user_raw = data.get("user")
    if not user_raw:
        raise InitDataError("Missing user payload in initData.")
    try:
        user_obj = json.loads(user_raw)
    except json.JSONDecodeError as exc:
        raise InitDataError("Invalid user JSON in initData.") from exc

    if not isinstance(user_obj, dict) or not user_obj.get("id"):
        raise InitDataError("Invalid user object in initData.")

    return {
        "user": user_obj,
        "auth_date": auth_date,
        "query_id": data.get("query_id", ""),
        "start_param": data.get("start_param", ""),
    }


async def check_telegram_channels_membership(
    bot_token: str,
    user_id: int,
    channels: List[Dict[str, Any]],
) -> Tuple[bool, List[Dict[str, Any]]]:
    """Verify user membership in required channels without exposing private invite links."""
    if not channels or not bot_token:
        return True, []

    allowed_statuses = {"member", "administrator", "creator"}
    unjoined: List[Dict[str, Any]] = []
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for ch in channels:
            chat_id = ch.get("chat_id") or ch.get("id")
            if not chat_id:
                continue
            is_private = bool(ch.get("is_private"))
            safe_ch = {
                "id": chat_id,
                "label": ch.get("title") or ch.get("label") or chat_id,
                "is_private": is_private,
                "url": "" if is_private else (ch.get("url") or ch.get("invite_link") or ""),
            }
            url = f"https://api.telegram.org/bot{bot_token}/getChatMember"
            try:
                async with session.get(url, params={"chat_id": chat_id, "user_id": user_id}) as resp:
                    payload = await resp.json()
                    status = ((payload.get("result") or {}).get("status") or "").lower()
                    if not payload.get("ok") or status not in allowed_statuses:
                        unjoined.append(safe_ch)
            except Exception:
                unjoined.append(safe_ch)
    return len(unjoined) == 0, unjoined


async def verify_bot_channel_access(bot_token: str, chat_id: str) -> Dict[str, Any]:
    """Verify the bot can inspect a public or private Telegram channel."""
    if not bot_token:
        return {"ok": False, "verified": False, "error": "BOT_TOKEN not configured."}
    timeout = aiohttp.ClientTimeout(total=8)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                f"https://api.telegram.org/bot{bot_token}/getChat",
                params={"chat_id": chat_id},
            ) as resp:
                chat_payload = await resp.json()
            if not chat_payload.get("ok"):
                return {
                    "ok": False,
                    "verified": False,
                    "error": chat_payload.get("description") or "Bot cannot access channel.",
                }
            chat = chat_payload.get("result") or {}
            async with session.get(f"https://api.telegram.org/bot{bot_token}/getMe") as resp_me:
                me_payload = await resp_me.json()
            bot_id = ((me_payload.get("result") or {}).get("id")) if me_payload.get("ok") else None
            bot_can_check = False
            if bot_id:
                async with session.get(
                    f"https://api.telegram.org/bot{bot_token}/getChatMember",
                    params={"chat_id": chat_id, "user_id": bot_id},
                ) as resp_m:
                    m_payload = await resp_m.json()
                    status = ((m_payload.get("result") or {}).get("status") or "").lower()
                    bot_can_check = bool(m_payload.get("ok") and status in {"administrator", "creator"})
            return {
                "ok": True,
                "verified": bot_can_check,
                "title": chat.get("title") or chat_id,
                "username": chat.get("username") or "",
                "type": chat.get("type") or "",
            }
    except Exception as exc:
        return {"ok": False, "verified": False, "error": str(exc)}


async def fetch_bot_username(bot_token: str) -> str:
    """Fetch bot username using Telegram getMe, returning fallback on network error."""
    if not bot_token:
        return "KohliOTPBot"
    timeout = aiohttp.ClientTimeout(total=6)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(f"https://api.telegram.org/bot{bot_token}/getMe") as resp:
                payload = await resp.json()
                if payload.get("ok") and isinstance(payload.get("result"), dict):
                    return payload["result"].get("username") or "KohliOTPBot"
    except Exception:
        pass
    return "KohliOTPBot"
