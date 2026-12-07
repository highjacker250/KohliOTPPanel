"""
SMS Extractor — Wraps `firebase_utils` functions when present, with tested fallbacks.
"""

import re
from typing import Any, Dict, List, Optional, Tuple


def _fallback_clean_mobile(raw: Any) -> Optional[str]:
    """Normalize an Indian 10-digit mobile number from raw input."""
    if raw is None:
        return None
    digits = "".join(ch for ch in str(raw) if ch.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in "6789":
        return digits
    return None


def _fallback_extract_otp(text: str) -> Optional[str]:
    """Extract a 4-8 digit OTP code from SMS text."""
    if not text:
        return None
    # Prefer numbers near OTP keywords
    ctx_match = re.search(
        r"(?i)(?:otp|code|pin|passcode|verification(?:\s+code)?|login(?:\s+code)?)\s*(?:is|:|-)?\s*(\d{4,8})\b",
        text,
    )
    if ctx_match:
        return ctx_match.group(1)
    rev_match = re.search(
        r"(?i)\b(\d{4,8})\s*(?:is\s+(?:your\s+)?)?(?:otp|code|pin|verification|passcode)\b",
        text,
    )
    if rev_match:
        return rev_match.group(1)
    # Fallback to standalone 4-8 digit code (skip 10-digit phone numbers)
    for m in re.finditer(r"(?<!\d)(\d{4,8})(?!\d)", text):
        token = m.group(1)
        if len(token) == 4 and 1900 <= int(token) <= 2099:
            continue
        return token
    return None


_KNOWN_SERVICES: Tuple[Tuple[str, str], ...] = (
    ("telegram", "Telegram"),
    ("whatsapp", "WhatsApp"),
    ("google", "Google"),
    ("amazon", "Amazon"),
    ("flipkart", "Flipkart"),
    ("paytm", "Paytm"),
    ("phonepe", "PhonePe"),
    ("swiggy", "Swiggy"),
    ("zomato", "Zomato"),
    ("instagram", "Instagram"),
    ("facebook", "Facebook"),
    ("uber", "Uber"),
    ("ola", "Ola"),
    ("hdfc", "HDFC"),
    ("sbi", "SBI"),
    ("icici", "ICICI"),
    ("axis", "Axis"),
    ("airtel", "Airtel"),
    ("jio", "Jio"),
    ("bsnl", "BSNL"),
)


def _fallback_extract_service_name(text: str, sender: str = "") -> str:
    """Infer service name from SMS body or sender header."""
    combined = f"{sender or ''} {text or ''}".lower()
    for needle, label in _KNOWN_SERVICES:
        if needle in combined:
            return label
    clean_sender = re.sub(r"^[A-Z]{2}-", "", str(sender or "").strip(), flags=re.IGNORECASE)
    if clean_sender and not clean_sender.isdigit() and clean_sender.lower() != "unknown":
        return clean_sender[:24]
    return "Unknown"


def _fallback_extract_best_numbers(_devices: Dict[str, Any], msgs: List[Dict[str, Any]]) -> List[Tuple[str, Dict[str, Any]]]:
    found: List[Tuple[str, Dict[str, Any]]] = []
    for msg in msgs:
        if not isinstance(msg, dict):
            continue
        body = msg.get("message") or msg.get("body") or ""
        n = extract_number_from_body(body)
        if n:
            found.append((n, msg))
    return found


try:
    from firebase_utils import (  # type: ignore[import-not-found]
        _clean_mobile,
        extract_best_numbers as _extract_best_numbers,
        extract_otp,
        extract_service_name,
    )
    HAS_FB_UTILS = True
except ImportError:
    HAS_FB_UTILS = False
    _clean_mobile = _fallback_clean_mobile
    _extract_best_numbers = _fallback_extract_best_numbers
    extract_otp = _fallback_extract_otp
    extract_service_name = _fallback_extract_service_name


def clean_number(raw: Any) -> Optional[str]:
    return _clean_mobile(raw) if _clean_mobile else None


def extract_number_from_sender(sender: str) -> Optional[str]:
    if not sender:
        return None
    return clean_number(sender)


def extract_number_from_body(body: str) -> Optional[str]:
    if not body:
        return None
    m = re.search(r"(?:\+91|91)?([6-9]\d{9})\b", body)
    return clean_number(m.group(1)) if m else None


def extract_best_number(msg_obj: Dict[str, Any]) -> str:
    if not isinstance(msg_obj, dict):
        return "Unknown"
    sender = msg_obj.get("sender") or msg_obj.get("from") or ""
    body = msg_obj.get("message") or msg_obj.get("body") or ""

    n = extract_number_from_sender(sender)
    if n:
        return n

    results = _extract_best_numbers({}, [msg_obj]) if HAS_FB_UTILS else []
    if results:
        return results[0][0]

    n = extract_number_from_body(body)
    return n if n else "Unknown"


def extract_all_numbers(text: str) -> List[str]:
    if not text:
        return []
    found = set()
    for m in re.finditer(r"(?:\+91|91)?([6-9]\d{9})\b", text):
        n = clean_number(m.group(1))
        if n:
            found.add(n)
    return sorted(found)


def detect_carrier(text: str) -> str:
    t = (text or "").lower()
    if "jio" in t:
        return "Jio"
    if "airtel" in t:
        return "Airtel"
    if "bsnl" in t:
        return "BSNL"
    if "vodafone" in t or "idea" in t or re.search(r"\bvi\b", t):
        return "Vi"
    return "Unknown"
