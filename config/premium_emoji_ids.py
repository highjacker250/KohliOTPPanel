"""Centralized Telegram premium custom emoji registry and safe fallback helpers.

Note: Telegram custom emoji IDs render via `<tg-emoji emoji-id="...">` in Bot API HTML
messages and `icon_custom_emoji_id` on inline buttons. They are NOT CSS icons for the
Mini App (the Mini App uses inline Lucide-style SVGs instead).
"""

from __future__ import annotations

import os
import re
from html import escape as html_escape
from typing import Dict, Optional, Tuple

_EMOJI_ID_RE = re.compile(r"^\d{15,22}$")
_TG_EMOJI_TAG_RE = re.compile(r'<tg-emoji\s+emoji-id="[^"]+">(.*?)</tg-emoji>', re.DOTALL)

# All 50 owner-supplied Telegram custom emoji IDs mapped to semantic roles
PREMIUM_EMOJI_IDS: Dict[str, Tuple[str, str]] = {
    "BRAND_CROWN": ("6111778259374971023", "👑"),
    "SPARK_BOLT": ("6111858858731248049", "⚡"),
    "PANEL_APP": ("6113661069958323609", "🚀"),
    "SHIELD_CHECK": ("6111789872966540026", "🛡️"),
    "KEY_LOGIN": ("6113841230951487983", "🔑"),
    "CHANNEL_LINK": ("6114061055967632114", "🔗"),
    "ADMIN_GEAR": ("6113756310858111612", "🛠️"),
    "USERS_GROUP": ("6111504695728020416", "👥"),
    "DEVICE_PHONE": ("6113780899545880882", "📱"),
    "STATUS_ONLINE": ("6113842351937952268", "🟢"),
    "STATUS_OFFLINE": ("6111860843006139089", "🔴"),
    "REFRESH_SYNC": ("6113708572296616372", "🔄"),
    "CHART_STATS": ("6111622442256439526", "📊"),
    "GIFT_ACCESS": ("6111656466987358867", "🎁"),
    "BELL_ALERT": ("6113796077960304750", "🔔"),
    "LOCK_ACCESS": ("6113958681127163897", "🔒"),
    "VERIFY_OK": ("6113897533677771141", "✅"),
    "ERROR_CROSS": ("6114123268568914133", "❌"),
    "INFO_BADGE": ("6113694755386824673", "ℹ️"),
    "HELP_SUPPORT": ("6114195969480334798", "❓"),
    "BACK_ARROW": ("6114094221705091516", "🔙"),
    "FIRE_PANEL": ("6111895091075356640", "🔥"),
    "NETWORK_SIGNAL": ("6111431921802155977", "📶"),
    "TERMINAL_CODE": ("6113778932450858875", "💻"),
    "MAINTENANCE_TOOL": ("6113736253360838502", "⚙️"),
    "USER_PROFILE": ("6111702792504612925", "👤"),
    "TIMER_CLOCK": ("6114121434617878726", "⏳"),
    "STAR_DEFAULT": ("6111562879649979310", "⭐"),
    "ADD_PLUS": ("6114023066981898357", "➕"),
    "DELETE_TRASH": ("6113846101444402148", "🗑"),
    "BROADCAST_MEGA": ("6111586901402064691", "📢"),
    "CAPTCHA_LOCK": ("6111905716824447860", "🔐"),
    "UNLOCK_OPEN": ("6111526050305417244", "🔓"),
    "BATTERY_POWER": ("6114042089392053532", "🔋"),
    "ANDROID_OS": ("6113645410507560592", "🤖"),
    "CLOUD_SYNC": ("6114173163203991825", "🌐"),
    "WARNING_SIGN": ("6113663268981577878", "⚠️"),
    "PIN_NOTICE": ("6113972652655779053", "📌"),
    "LIST_VIEW": ("6114088170096171679", "📋"),
    "SEARCH_SCAN": ("6113932687985089702", "🔎"),
    "PAGE_DOC": ("6111520084595841240", "📄"),
    "PREV_ARROW": ("6111805583956908895", "◀️"),
    "NEXT_ARROW": ("6114088376254602136", "▶️"),
    "INFINITY_ADMIN": ("6111660547206298910", "♾️"),
    "WAVE_GREET": ("6113794969858742749", "👋"),
    "SPARKLE_ACCENT": ("6113925438080293478", "✴️"),
    "CELEBRATE_REF": ("6111591338103282201", "🎉"),
    "PRIVATE_SHIELD": ("6113971321215916801", "🕶️"),
    "AUDIT_LOG": ("6113952315985631461", "📜"),
    "HEALTH_PULSE": ("6111769725274953248", "💓"),
}

OWNER_CUSTOM_EMOJI_POOL = tuple(eid for eid, _ in PREMIUM_EMOJI_IDS.values())


def is_valid_emoji_id(emoji_id: Optional[str]) -> bool:
    """Validate that a Telegram custom emoji ID is a 15-22 digit numeric string."""
    return bool(emoji_id and _EMOJI_ID_RE.fullmatch(str(emoji_id).strip()))


def custom_emojis_enabled() -> bool:
    """Allow disabling Telegram custom emoji tags via env if needed."""
    return os.getenv("DISABLE_CUSTOM_EMOJIS", "").strip().lower() not in {"1", "true", "yes"}


def get_emoji_id(name: str) -> Optional[str]:
    """Return validated custom emoji ID for semantic name, or None."""
    entry = PREMIUM_EMOJI_IDS.get(name)
    if not entry:
        return None
    emoji_id = entry[0]
    return emoji_id if is_valid_emoji_id(emoji_id) else None


def get_fallback(name: str, default: str = "•") -> str:
    """Return normal Unicode/text fallback for semantic emoji name."""
    entry = PREMIUM_EMOJI_IDS.get(name)
    return entry[1] if entry else default


def tg_emoji(name: str, fallback: Optional[str] = None) -> str:
    """Render a Telegram HTML `<tg-emoji>` entity with automatic text fallback."""
    fb = fallback if fallback is not None else get_fallback(name)
    safe_fb = html_escape(fb, quote=False)
    if not custom_emojis_enabled():
        return safe_fb
    eid = get_emoji_id(name)
    if not eid:
        return safe_fb
    return f'<tg-emoji emoji-id="{eid}">{safe_fb}</tg-emoji>'


def strip_tg_emoji_tags(html_text: str) -> str:
    """Strip `<tg-emoji>` wrappers down to plain fallback text for safe retry."""
    return _TG_EMOJI_TAG_RE.sub(r"\1", html_text or "")
