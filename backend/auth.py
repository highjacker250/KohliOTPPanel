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


async def verify_bot_channel_access(bot_token: str, chat_id: str) -> dict:
    """Check karta hai ki bot us channel ka admin hai ya nahi."""
    if not bot_token or not chat_id:
        return {"verified": False, "error": "Missing token/chat_id", "title": None}

    url = f"https://api.telegram.org/bot{bot_token}/getChat"
    payload = {"chat_id": chat_id}

    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=payload) as resp:
                data = await resp.json(content_type=None)
                if not data.get("ok"):
                    return {
                        "verified": False,
                        "error": data.get("description", "Bot API error"),
                        "title": None,
                    }
                chat_info = data.get("result", {})
                return {
                    "verified": True,
                    "title": chat_info.get("title"),
                    "type": chat_info.get("type"),
                    "username": chat_info.get("username"),
                }
    except Exception as e:
        return {"verified": False, "error": str(e), "title": None}
