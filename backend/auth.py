"""Telegram WebApp initData validation and bot membership verification."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl

import aiohttp


class InitDataError(ValueError):
    """Raised when Telegram WebApp initData fails validation."""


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
    """Verify user membership in required Telegram channels via Bot API."""
    if not channels or not bot_token:
        return True, []

    allowed_statuses = {"member", "administrator", "creator"}
    unjoined: List[Dict[str, Any]] = []
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for ch in channels:
            chat_id = ch.get("id")
            if not chat_id:
                continue
            url = f"https://api.telegram.org/bot{bot_token}/getChatMember"
            try:
                async with session.get(url, params={"chat_id": chat_id, "user_id": user_id}) as resp:
                    payload = await resp.json()
                    status = ((payload.get("result") or {}).get("status") or "").lower()
                    if not payload.get("ok") or status not in allowed_statuses:
                        unjoined.append(ch)
            except Exception:
                unjoined.append(ch)
    return len(unjoined) == 0, unjoined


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
