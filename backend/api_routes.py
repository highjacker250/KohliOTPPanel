from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from backend.sms_engine import fetch_and_process_messages
from backend.auth import validate_telegram_init_data
from config.settings import get_settings

router = APIRouter(prefix="/api/mini", tags=["mini"])
settings = get_settings()


class GetMessagesReq(BaseModel):
    init_data: str
    firebase_url: str


class GetOnlyNumbersReq(BaseModel):
    init_data: str
    firebase_url: str
    only_extracted: bool = True


@router.post("/get_messages")
async def get_messages(req: GetMessagesReq):
    try:
        validate_telegram_init_data(req.init_data, settings.bot_token)
    except Exception as e:
        raise HTTPException(status_code=401, detail=str(e))

    msgs = await fetch_and_process_messages(req.firebase_url)
    return {"status": "success", "total": len(msgs), "messages": msgs}


@router.post("/get_numbers")
async def get_only_numbers(req: GetOnlyNumbersReq):
    try:
        validate_telegram_init_data(req.init_data, settings.bot_token)
    except Exception as e:
        raise HTTPException(status_code=401, detail=str(e))

    msgs = await fetch_and_process_messages(req.firebase_url)
    if req.only_extracted:
        msgs = [m for m in msgs if m.get("number") and m["number"] != "Unknown"]

    return {"status": "success", "total": len(msgs), "numbers": msgs}
