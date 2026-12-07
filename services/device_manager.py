"""Device Manager — Pyrogram based (GetAuthorizations)."""

import logging
from typing import Dict, Any, Optional

from pyrogram import Client
from pyrogram.raw.functions.account import GetAuthorizations, ResetAuthorization

import config
import database as db

log = logging.getLogger("DeviceManager")


async def _get_client(phone: str) -> Optional[Client]:
    d = db.load_data()
    acc = d.get("telegram_accounts", {}).get(phone)
    if not acc or not acc.get("session"):
        return None
    return Client(
        f"dev_mgr_{phone.replace('+', '')}",
        api_id=config.TG_API_ID, api_hash=config.TG_API_HASH,
        session_string=acc["session"], in_memory=True,
    )


def _label(auth) -> str:
    parts = []
    for attr in ("app_name", "device_model", "platform"):
        val = getattr(auth, attr, None)
        if val: parts.append(val)
    label = " · ".join(parts) or "Unknown device"
    if getattr(auth, "country", None): label += f"  ({auth.country})"
    if getattr(auth, "current", False): label += "  ← THIS SESSION"
    return label


async def list_devices(phone: str) -> Dict[str, Any]:
    app = await _get_client(phone)
    if not app:
        return {"status": "failed", "reason": "Session not found"}
    try:
        await app.connect()
        res = await app.invoke(GetAuthorizations())
        devices = [{
            "app_name": a.app_name or "Unknown",
            "device_model": a.device_model or "Unknown",
            "platform": a.platform or "Unknown",
            "country": a.country or "Unknown",
            "date_created": getattr(a, "date_created", 0),
            "hash": a.hash,
            "current": bool(getattr(a, "current", False)),
            "label": _label(a),
        } for a in res.authorizations]
        await app.disconnect()
        return {"status": "success", "devices": devices}
    except Exception as e:
        try: await app.disconnect()
        except: pass
        return {"status": "failed", "reason": str(e)}


async def logout_one_device(phone: str, auth_hash: int) -> Dict[str, Any]:
    app = await _get_client(phone)
    if not app:
        return {"status": "failed", "reason": "Session not found"}
    try:
        await app.connect()
        await app.invoke(ResetAuthorization(hash=auth_hash))
        await app.disconnect()
        return {"status": "success"}
    except Exception as e:
        try: await app.disconnect()
        except: pass
        return {"status": "failed", "reason": str(e)}


async def logout_all_other_devices(phone: str) -> Dict[str, Any]:
    app = await _get_client(phone)
    if not app:
        return {"status": "failed", "reason": "Session not found"}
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
            except: pass
        await app.disconnect()
        return {"status": "success", "logged_out_count": count}
    except Exception as e:
        try: await app.disconnect()
        except: pass
        return {"status": "failed", "reason": str(e)}
