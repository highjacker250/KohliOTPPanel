import re
import aiohttp
from typing import List, Dict, Any, Optional

def extract_number_from_sms(msg_body: str, sender: str) -> str:
    """Airtel/Jio/BSNL/Vi SMS se number extract karta hai. Number na mile toh 'Unknown'."""
    if not msg_body and not sender:
        return "Unknown"

    # 1. Sender hi direct number ho
    if sender:
        s_clean = re.sub(r"[^\d]", "", sender)
        if re.match(r"^(\+91|91)?[6-9]\d{9}$", sender.strip()):
            return s_clean[-10:]

    if not msg_body:
        return "Unknown"

    # 2. Indian operator + direct 10-digit patterns
    patterns = [
        r"(?:\+91|91)?[6-9]\d{9}",                              # 10-digit Indian
        r"(?:Jio|Airtel|BSNL|Vi|Vodafone|Idea|JIO|AIRTEL).*?(\d{10})",
        r"(\d{10}).*?(?:Jio|Airtel|BSNL|Vi|Vodafone|Idea|JIO|AIRTEL)",
        r"(?:number|no|mobile|mob)[\s:is]*(\d{10})",
    ]

    for pattern in patterns:
        match = re.search(pattern, msg_body, re.IGNORECASE)
        if match:
            num = match.group(1) if match.groups() else match.group(0)
            clean_num = re.sub(r"[^\d]", "", num)[-10:]
            if len(clean_num) == 10 and clean_num[0] in "6789":
                return clean_num

    return "Unknown"


async def fetch_and_process_messages(firebase_url: str) -> List[Dict[str, Any]]:
    """Firebase se devices+inbox+outbox fetch karta hai aur normalize karta hai."""
    url = f"{firebase_url.rstrip('/')}/devices.json"
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json(content_type=None)
    except Exception:
        return []

    if not isinstance(data, dict):
        return []

    processed: List[Dict[str, Any]] = []

    for device_id, device_data in data.items():
        if not isinstance(device_data, dict):
            continue

        # --- INBOX (otp_pin_*) ---
        for key, msg_obj in device_data.items():
            if not (key.startswith("otp_pin_") or key.startswith("inbox_")):
                continue
            if not isinstance(msg_obj, dict):
                continue

            sender = msg_obj.get("sender") or msg_obj.get("from") or "Unknown"
            body = msg_obj.get("body") or msg_obj.get("message") or ""
            num = extract_number_from_sms(body, sender)

            processed.append({
                "device_id": device_id,
                "type": "incoming",
                "sender": sender,
                "body": body,
                "number": num,
                "timestamp": msg_obj.get("timestamp") or msg_obj.get("dateTime") or "N/A",
                "raw_key": key,
            })

        # --- OUTBOX (commands / sendSms / command / webhookEvent) ---
        for key in ["commands", "sendSms", "command", "webhookEvent"]:
            if key not in device_data or not isinstance(device_data[key], dict):
                continue
            out = device_data[key]
            if "sendSms" in out and isinstance(out["sendSms"], dict):
                out = out["sendSms"]

            to_num = str(out.get("to") or "").strip()
            body = str(out.get("message") or out.get("body") or "")

            if not to_num and not body:
                continue

            # Number ko clean karo (sender-operator logic same as incoming)
            clean_to = re.sub(r"[^\d]", "", to_num)[-10:] if to_num else "Unknown"

            processed.append({
                "device_id": device_id,
                "type": "outgoing",
                "sender": "System",
                "body": body,
                "number": clean_to if len(clean_to) == 10 else to_num or "Unknown",
                "timestamp": "N/A",
                "raw_key": key,
            })

    # Latest pehle
    processed.sort(
        key=lambda m: str(m.get("timestamp") or "0"),
        reverse=True,
    )
    return processed
