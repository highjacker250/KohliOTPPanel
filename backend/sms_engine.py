import re
import aiohttp
from typing import List, Dict, Any

def extract_number_from_sms(msg_body: str, sender: str) -> str:
    """Airtel/Jio/BSNL/Vi SMS se number extract karta hai"""
    # 1. Sender check (agar sender hi number hai)
    if sender and re.match(r"^(\+91|91)?[6-9]\d{9}$", sender.strip()):
        return sender.strip()
        
    # 2. Message body patterns
    patterns = [
        r"(?:\+91|91)?[6-9]\d{9}",  # Direct 10 digit
        r"(?:Jio|Airtel|BSNL|Vi|Vodafone|Idea).*?(\d{10})", 
        r"(\d{10}).*?(?:Jio|Airtel|BSNL|Vi|Vodafone|Idea)"
    ]
    
    for pattern in patterns:
        match = re.search(pattern, msg_body, re.IGNORECASE)
        if match:
            num = match.group(1) if match.groups() else match.group(0)
            clean_num = re.sub(r"[^\d]", "", num)[-10:]
            if len(clean_num) == 10:
                return clean_num
    return "Unknown"

async def fetch_and_process_messages(firebase_url: str) -> List[Dict[str, Any]]:
    url = f"{firebase_url.rstrip('/')}/devices.json"
    async with aiohttp.ClientSession() as session:
        try:
            async with session.get(url) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
        except Exception:
            return []

    if not data:
        return []

    processed = []
    for device_id, device_data in data.items():
        if not isinstance(device_data, dict):
            continue
            
        # Inbox (otp_pin_*)
        for key, msg_obj in device_data.items():
            if key.startswith("otp_pin_") and isinstance(msg_obj, dict):
                sender = msg_obj.get("sender") or msg_obj.get("from") or "Unknown"
                body = msg_obj.get("body") or msg_obj.get("message") or ""
                num = extract_number_from_sms(body, sender)
                processed.append({
                    "device_id": device_id,
                    "type": "incoming",
                    "sender": sender,
                    "body": body,
                    "number": num,
                    "timestamp": msg_obj.get("timestamp") or msg_obj.get("dateTime")
                })
                
        # Outgoing (commands/sendSms)
        for key in ["commands", "sendSms", "command", "webhookEvent"]:
            if key in device_data and isinstance(device_data[key], dict):
                out = device_data[key]
                if "sendSms" in out and isinstance(out["sendSms"], dict):
                    out = out["sendSms"]
                processed.append({
                    "device_id": device_id,
                    "type": "outgoing",
                    "sender": "System",
                    "body": out.get("message", ""),
                    "number": out.get("to", ""),
                    "timestamp": "N/A"
                })
    return processed
