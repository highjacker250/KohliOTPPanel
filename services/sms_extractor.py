"""
SMS Extractor — Wraps tested `firebase_utils` functions.
No duplicate regex. Pure wrapper.
"""

import re
from typing import Optional, Dict, Any, List

try:
    from firebase_utils import (
        _clean_mobile,
        extract_best_numbers as _extract_best_numbers,
        extract_otp,
        extract_service_name,
    )
    HAS_FB_UTILS = True
except ImportError:
    HAS_FB_UTILS = False
    _clean_mobile = lambda raw: None
    _extract_best_numbers = lambda d, m: []
    extract_otp = lambda t: None
    extract_service_name = lambda t, s: "Unknown"


def clean_number(raw: Any) -> Optional[str]:
    return _clean_mobile(raw) if _clean_mobile else None


def extract_number_from_sender(sender: str) -> Optional[str]:
    if not sender:
        return None
    return clean_number(sender)


def extract_number_from_body(body: str) -> Optional[str]:
    if not body:
        return None
    m = re.search(r'(?:\+91|91)?([6-9]\d{9})\b', body)
    return clean_number(m.group(1)) if m else None


def extract_best_number(msg_obj: Dict[str, Any]) -> str:
    if not isinstance(msg_obj, dict):
        return "Unknown"
    sender = msg_obj.get('sender') or msg_obj.get('from') or ''
    body = msg_obj.get('message') or msg_obj.get('body') or ''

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
    for m in re.finditer(r'(?:\+91|91)?([6-9]\d{9})\b', text):
        n = clean_number(m.group(1))
        if n:
            found.add(n)
    return sorted(found)


def detect_carrier(text: str) -> str:
    t = (text or '').lower()
    if 'jio' in t: return 'Jio'
    if 'airtel' in t: return 'Airtel'
    if 'bsnl' in t: return 'BSNL'
    if 'vi' in t or 'vodafone' in t or 'idea' in t: return 'Vi'
    return 'Unknown'
