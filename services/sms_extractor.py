"""
SMS Number Extractor — Airtel/Jio/BSNL/Vi ke messages se Indian mobile numbers nikaalta hai.
No AI, no external API. Pure regex + validation.
"""

import re
from typing import Optional, Dict, Any, List

# Indian mobile: 10 digit, 6/7/8/9 se start
_RE_INDIAN_MOBILE = re.compile(r'(?:\+91|91)?([6-9]\d{9})\b')

_RE_CARRIER = [
    re.compile(r'(?:jio|airtel|bsnl|vi|vodafone|idea)[^\d]{0,20}(\d{10})', re.I),
    re.compile(r'(\d{10})[^\d]{0,20}(?:jio|airtel|bsnl|vi|vodafone|idea)', re.I),
    re.compile(r'(?:number|no|mobile|mob|sim)[\s:is]+(\d{10})', re.I),
]

# Sender names that are clearly not numbers
_IGNORE_SENDER = re.compile(
    r'^(?:NOTICE|CLAIM|AD|ADMIN|TEAM|UPDATE|INFO|ALERT|OFFICIAL|PROMO|BANK|OTP|MSG)', re.I
)


def clean_number(raw: Any) -> Optional[str]:
    """Return valid 10-digit Indian mobile or None."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s.lower() in {'unknown', 'none', 'null', 'na', 'n/a', ''}:
        return None
    digits = re.sub(r'\D', '', s)
    if len(digits) == 12 and digits.startswith('91'):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith('0'):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in '6789':
        return digits
    return None


def extract_number_from_sender(sender: str) -> Optional[str]:
    if not sender or _IGNORE_SENDER.match(str(sender).strip()):
        return None
    return clean_number(sender)


def extract_number_from_body(body: str) -> Optional[str]:
    if not body:
        return None
    # Carrier specific first
    for pat in _RE_CARRIER:
        m = pat.search(body)
        if m:
            n = clean_number(m.group(1))
            if n:
                return n
    # Generic Indian mobile
    for m in _RE_INDIAN_MOBILE.finditer(body):
        n = clean_number(m.group(1))
        if n:
            return n
    return None


def extract_best_number(msg_obj: Dict[str, Any]) -> str:
    """Best number for a message dict."""
    if not isinstance(msg_obj, dict):
        return "Unknown"
    sender = msg_obj.get('sender') or msg_obj.get('from') or ''
    body = msg_obj.get('message') or msg_obj.get('body') or ''
    n = extract_number_from_sender(sender)
    if n:
        return n
    n = extract_number_from_body(body)
    if n:
        return n
    return "Unknown"


def extract_all_numbers(text: str) -> List[str]:
    if not text:
        return []
    found = set()
    for m in _RE_INDIAN_MOBILE.finditer(text):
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
