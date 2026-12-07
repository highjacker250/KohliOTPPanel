from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from backend.sms_engine import fetch_and_process_messages
from backend.auth import validate_telegram_init_data
from config.settings import get_settings

router = APIRouter()
settings = get_settings()

class MsgReq(BaseModel):
    init_data: str
    firebase_url: str

@router.post("/api/mini/get_messages")
async def get_msgs(req: MsgReq):
    try:
        validate_telegram_init_data(req.init_data, settings.bot_token)
    except Exception as e:
        raise HTTPException(status_code=401, detail=str(e))
    
    msgs = await fetch_and_process_messages(req.firebase_url)
    return {"status": "success", "total": len(msgs), "messages": msgs}
