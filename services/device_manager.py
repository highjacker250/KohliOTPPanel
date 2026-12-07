"""Device Manager — Pyrogram based (GetAuthorizations / ResetAuthorization)."""

import logging
import os
from typing import Any, Dict, Optional

try:
    from pyrogram import Client  # type: ignore[import-not-found]
    from pyrogram.raw.functions.account import (  # type: ignore[import-not-found]
        GetAuthorizations,
        ResetAuthorization,
    )
    HAS_PYROGRAM = True
except ImportError:
    Client = None  # type: ignore[assignment]
    GetAuthorizations = None  # type: ignore[assignment]
    ResetAuthorization = None  # type: ignore[assignment]
    HAS_PYROGRAM = False

import config

log = logging.getLogger("DeviceManager")


def _resolve_tg_credentials() -> tuple[Optional[int], str]:
    """Read TG_API_ID and TG_API_HASH from config module or environment."""
    raw_id = getattr(config, "TG_API_ID", None) or os.getenv("TG_API_ID", "")
    raw_hash = getattr(config, "TG_API_HASH", None) or os.getenv("TG_API_HASH", "")
    try:
        api_id = int(raw_id) if str(raw_id).strip() else None
    except (TypeError, ValueError):
        api_id = None
    return api_id, str(raw_hash or "").strip()


def _find_account(accounts: Dict[str, Any], phone: str) -> Optional[Dict[str, Any]]:
    """Lookup Telegram account session by exact phone or last-10-digit match."""
    if not isinstance(accounts, dict) or not phone:
        return None
    if phone in accounts and isinstance(accounts[phone], dict):
        return accounts[phone]
    target_clean = "".join(ch for ch in str(phone) if ch.isdigit())[-10:]
    if len(target_clean) == 10:
        for key, acc in accounts.items():
            if not isinstance(acc, dict):
                continue
            key_clean = "".join(ch for ch in str(key) if ch.isdigit())[-10:]
            if key_clean == target_clean:
                return acc
    return None


def _load_accounts(db: Optional[Any]) -> Dict[str, Any]:
    """Load telegram_accounts mapping from KohliDatabase bot_state."""
    if db is not None and hasattr(db, "get_bot_state"):
        return db.get_bot_state("telegram_accounts", {}) or {}
    return {}


async def _get_client(phone: str, db: Optional[Any] = None) -> tuple[Optional[Any], Optional[str]]:
    if not HAS_PYROGRAM or Client is None:
        return None, "Pyrogram is not installed on this server."
    api_id, api_hash = _resolve_tg_credentials()
    if not api_id or not api_hash:
        return None, "TG_API_ID and TG_API_HASH are not configured."
    accounts = _load_accounts(db)
    acc = _find_account(accounts, phone)
    if not acc or not acc.get("session"):
        return None, "Session not found"
    client = Client(
        f"dev_mgr_{phone.replace('+', '')}",
        api_id=api_id,
        api_hash=api_hash,
        session_string=acc["session"],
        in_memory=True,
    )
    return client, None


def _label(auth: Any) -> str:
    parts = []
    for attr in ("app_name", "device_model", "platform"):
        val = getattr(auth, attr, None)
        if val:
            parts.append(val)
    label = " · ".join(parts) or "Unknown device"
    if getattr(auth, "country", None):
        label += f"  ({auth.country})"
    if getattr(auth, "current", False):
        label += "  ← THIS SESSION"
    return label


async def _safe_disconnect(app: Any) -> None:
    if app is None:
        return
    try:
        await app.disconnect()
    except Exception:
        pass


async def list_devices(phone: str, db: Optional[Any] = None) -> Dict[str, Any]:
    app, err = await _get_client(phone, db=db)
    if err or app is None:
        return {"status": "failed", "reason": err or "Session not found"}
    try:
        await app.connect()
        res = await app.invoke(GetAuthorizations())
        devices = [
            {
                "app_name": a.app_name or "Unknown",
                "device_model": a.device_model or "Unknown",
                "platform": a.platform or "Unknown",
                "country": a.country or "Unknown",
                "date_created": getattr(a, "date_created", 0),
                # String preserves 64-bit integer precision across JS JSON.parse
                "hash": str(a.hash),
                "current": bool(getattr(a, "current", False)),
                "label": _label(a),
            }
            for a in res.authorizations
        ]
        return {"status": "success", "devices": devices}
    except Exception as e:
        log.warning("list_devices failed for %s: %s", phone, e)
        return {"status": "failed", "reason": str(e)}
    finally:
        await _safe_disconnect(app)


async def logout_one_device(phone: str, auth_hash: int, db: Optional[Any] = None) -> Dict[str, Any]:
    app, err = await _get_client(phone, db=db)
    if err or app is None:
        return {"status": "failed", "reason": err or "Session not found"}
    try:
        await app.connect()
        await app.invoke(ResetAuthorization(hash=int(auth_hash)))
        return {"status": "success"}
    except Exception as e:
        log.warning("logout_one_device failed for %s: %s", phone, e)
        return {"status": "failed", "reason": str(e)}
    finally:
        await _safe_disconnect(app)


async def logout_all_other_devices(phone: str, db: Optional[Any] = None) -> Dict[str, Any]:
    app, err = await _get_client(phone, db=db)
    if err or app is None:
        return {"status": "failed", "reason": err or "Session not found"}
    try:
        await app.connect()
        res = await app.invoke(GetAuthorizations())
        count = 0
        for auth in res.authorizations:
            if getattr(auth, "current", False):
                continue
            try:
                await app.invoke(ResetAuthorization(hash=auth.hash))
                count += 1
            except Exception:
                pass
        return {"status": "success", "logged_out_count": count}
    except Exception as e:
        log.warning("logout_all_other_devices failed for %s: %s", phone, e)
        return {"status": "failed", "reason": str(e)}
    finally:
        await _safe_disconnect(app)
