"""Shared PostgreSQL / SQLite WAL database and legacy JSON sync bridge for Kohli OTP."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import ssl
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlparse


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically write JSON to disk using a temporary file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _read_json(path: Path, default: Any) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class KohliDatabase:
    """Unified storage shared by the Telegram bot and Mini App backend.

    Uses PostgreSQL when ``database_url`` is configured (recommended for Render
    multi-service production) and falls back to SQLite WAL locally.
    """

    def __init__(
        self,
        db_path: Path,
        data_dir: Optional[Path] = None,
        admin_ids: Optional[List[int]] = None,
        database_url: str = "",
        mirror_json: Optional[bool] = None,
        require_postgres: Optional[bool] = None,
    ):
        self.db_path = Path(db_path)
        self.data_dir = Path(data_dir) if data_dir else self.db_path.parent.parent
        self.admin_ids = set(admin_ids or [])
        self.database_url = (database_url or "").strip()
        self.is_postgres = self.database_url.startswith(("postgres://", "postgresql://"))
        if require_postgres is None:
            require_postgres = (
                os.getenv("REQUIRE_POSTGRES", "").strip().lower() in {"1", "true", "yes"}
                or os.getenv("RENDER", "").strip().lower() == "true"
                or bool(os.getenv("RENDER_SERVICE_ID", "").strip())
            )
        if require_postgres and not self.is_postgres:
            raise RuntimeError(
                "PostgreSQL DATABASE_URL is required in production; SQLite fallback is disabled."
            )
        self.backend_name = "postgresql" if self.is_postgres else "sqlite"
        # Disable local JSON mirroring when using remote PostgreSQL across separate containers
        self.mirror_json = (not self.is_postgres) if mirror_json is None else bool(mirror_json)
        self._lock = threading.RLock()
        self._conn = self._connect()
        self._init_schema()

    def _connect(self) -> Any:
        if self.is_postgres:
            return self._connect_postgres()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        return conn

    def _connect_postgres(self) -> Any:
        import pg8000.dbapi

        normalized = self.database_url.replace("postgres://", "postgresql://", 1)
        parsed = urlparse(normalized)
        qs = parse_qs(parsed.query)
        sslmode = (qs.get("sslmode") or [""])[0].lower()
        host = parsed.hostname or "localhost"
        port = int(parsed.port or 5432)
        user = unquote(parsed.username or "")
        password = unquote(parsed.password or "")
        database = (parsed.path or "/").lstrip("/")

        ssl_ctx = None
        if sslmode in {"require", "verify-ca", "verify-full"} or ".render.com" in host:
            ssl_ctx = ssl.create_default_context()

        try:
            conn = pg8000.dbapi.connect(
                user=user,
                password=password,
                host=host,
                port=port,
                database=database,
                ssl_context=ssl_ctx,
                tcp_keepalive=True,
                timeout=15,
            )
        except Exception:
            if ssl_ctx is None and sslmode != "disable" and host not in {"localhost", "127.0.0.1"}:
                conn = pg8000.dbapi.connect(
                    user=user,
                    password=password,
                    host=host,
                    port=port,
                    database=database,
                    ssl_context=ssl.create_default_context(),
                    tcp_keepalive=True,
                    timeout=15,
                )
            else:
                raise
        conn.autocommit = True
        return conn

    def _reconnect_postgres(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass
        self._conn = self._connect_postgres()

    def _adapt_sql(self, sql: str) -> str:
        if not self.is_postgres:
            return sql
        return sql.replace("?", "%s")

    def _exec(self, sql: str, params: tuple = ()) -> Any:
        adapted = self._adapt_sql(sql)
        try:
            cur = self._conn.cursor()
            cur.execute(adapted, params)
            return cur
        except Exception:
            if self.is_postgres:
                self._reconnect_postgres()
                cur = self._conn.cursor()
                cur.execute(adapted, params)
                return cur
            raise

    def _fetchone_dict(self, sql: str, params: tuple = ()) -> Optional[Dict[str, Any]]:
        cur = self._exec(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        if not self.is_postgres:
            return dict(row)
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))

    def _fetchall_dicts(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        cur = self._exec(sql, params)
        rows = cur.fetchall()
        if not rows:
            return []
        if not self.is_postgres:
            return [dict(r) for r in rows]
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in rows]

    def ping(self) -> bool:
        try:
            with self._lock:
                row = self._fetchone_dict("SELECT 1 AS ok")
                return bool(row and row.get("ok") == 1)
        except Exception:
            return False

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def _init_schema(self) -> None:
        id_type = "SERIAL PRIMARY KEY" if self.is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
        bigint_type = "BIGINT" if self.is_postgres else "INTEGER"
        float_type = "DOUBLE PRECISION" if self.is_postgres else "REAL"

        ddl_statements = [
            f"""
            CREATE TABLE IF NOT EXISTS users (
                user_id {bigint_type} PRIMARY KEY,
                username TEXT DEFAULT '',
                first_name TEXT DEFAULT 'User',
                last_name TEXT DEFAULT '',
                photo_url TEXT DEFAULT '',
                role TEXT DEFAULT 'user',
                access_expires_at {float_type} DEFAULT 0.0,
                referred_by {bigint_type},
                referral_count INTEGER DEFAULT 0,
                referrals_json TEXT DEFAULT '[]',
                expired_notified INTEGER DEFAULT 0,
                cooldown_until {float_type} DEFAULT 0.0,
                captcha_verified INTEGER DEFAULT 0,
                force_join_verified INTEGER DEFAULT 0,
                last_seen_at TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id {bigint_type} NOT NULL,
                created_at {float_type} NOT NULL,
                expires_at {float_type} NOT NULL,
                revoked INTEGER DEFAULT 0,
                user_agent TEXT DEFAULT ''
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)",
            f"""
            CREATE TABLE IF NOT EXISTS enrolled_devices (
                device_key TEXT PRIMARY KEY,
                panel_tag TEXT DEFAULT '',
                device_id TEXT NOT NULL,
                name TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                network TEXT DEFAULT '—',
                android_version TEXT DEFAULT '—',
                battery TEXT DEFAULT '—',
                online INTEGER DEFAULT 0,
                owner_user_id {bigint_type},
                consent_granted INTEGER DEFAULT 0,
                consent_scope TEXT DEFAULT 'shared_pool',
                consent_note TEXT DEFAULT '',
                enrolled_by {bigint_type},
                enrolled_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS notifications (
                id {id_type},
                user_id {bigint_type},
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                category TEXT DEFAULT 'info',
                created_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS notification_reads (
                notification_id INTEGER NOT NULL,
                user_id {bigint_type} NOT NULL,
                read_at TEXT NOT NULL,
                PRIMARY KEY (notification_id, user_id)
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS activity_logs (
                id {id_type},
                user_id {bigint_type},
                action TEXT NOT NULL,
                target TEXT DEFAULT '',
                details_json TEXT DEFAULT '{{}}',
                source TEXT DEFAULT 'bot',
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_activity_user_time ON activity_logs(user_id, id DESC)",
            f"""
            CREATE TABLE IF NOT EXISTS user_settings (
                user_id {bigint_type} PRIMARY KEY,
                notifications_enabled INTEGER DEFAULT 1,
                auto_refresh_sec INTEGER DEFAULT 30,
                default_device_filter TEXT DEFAULT 'all',
                default_sort TEXT DEFAULT 'status',
                compact_cards INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS bot_state (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS polling_locks (
                lock_name TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                expires_at {float_type} NOT NULL
            )
            """,
        ]

        with self._lock:
            if not self.is_postgres:
                self._exec("PRAGMA journal_mode=WAL;")
                self._exec("PRAGMA synchronous=NORMAL;")
                self._exec("PRAGMA busy_timeout=5000;")
            for stmt in ddl_statements:
                self._exec(stmt)
            self._exec(
                """
                INSERT INTO schema_migrations (version, applied_at)
                VALUES (?, ?)
                ON CONFLICT(version) DO NOTHING
                """,
                (1, utc_now_iso()),
            )

    # ------------------------------------------------------------------
    # Legacy JSON sync
    # ------------------------------------------------------------------
    def sync_from_legacy_json(self) -> None:
        """Import existing local JSON files into database without overwriting newer DB state."""
        now = utc_now_iso()
        known_ids = _read_json(self.data_dir / "bot_users.json", [])
        referrals = _read_json(self.data_dir / "referrals.json", {})

        with self._lock:
            all_ids = set()
            if isinstance(known_ids, list):
                for uid in known_ids:
                    try:
                        all_ids.add(int(uid))
                    except (TypeError, ValueError):
                        pass
            if isinstance(referrals, dict):
                for uid_str in referrals.keys():
                    try:
                        all_ids.add(int(uid_str))
                    except (TypeError, ValueError):
                        pass

            for uid in all_ids:
                rec = referrals.get(str(uid), {}) if isinstance(referrals, dict) else {}
                if not isinstance(rec, dict):
                    rec = {}
                role = "admin" if uid in self.admin_ids else "user"
                refs = rec.get("referrals") if isinstance(rec.get("referrals"), list) else []
                existing = self._fetchone_dict(
                    "SELECT user_id FROM users WHERE user_id = ?", (uid,)
                )
                raw_ref_by = rec.get("referred_by")
                ref_by_int = int(raw_ref_by) if raw_ref_by not in (None, "") else None
                if existing is None:
                    self._exec(
                        """
                        INSERT INTO users (
                            user_id, role, access_expires_at, referred_by,
                            referral_count, referrals_json, expired_notified,
                            cooldown_until, captcha_verified, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            uid,
                            role,
                            float(rec.get("access_expires_at", 0.0) or 0.0),
                            ref_by_int,
                            int(rec.get("referral_count", len(refs)) or 0),
                            json.dumps(refs),
                            1 if rec.get("expired_notified") else 0,
                            float(rec.get("cooldown_until", 0.0) or 0.0),
                            1 if rec.get("captcha_verified") else 0,
                            now,
                            now,
                        ),
                    )

            state_files = {
                "maintenance_mode": (self.data_dir / "maintenance_mode.json", {"enabled": False}),
                "captcha_enabled": (self.data_dir / "captcha_state.json", {"enabled": True}),
                "required_channels": (self.data_dir / "force_join_channels.json", []),
                "global_firebases": (self.data_dir / "global_firebases.json", []),
                "global_device_cache": (
                    self.data_dir / "global_devices_cache.json",
                    {"devices": {}, "online_count": 0, "offline_count": 0, "per_fb": {}, "updated_at": ""},
                ),
            }
            for key, (fpath, default_val) in state_files.items():
                if fpath.is_file():
                    val = _read_json(fpath, default_val)
                    self._exec(
                        """
                        INSERT INTO bot_state (key, value_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO NOTHING
                        """,
                        (key, json.dumps(val, ensure_ascii=False), now),
                    )

    # ------------------------------------------------------------------
    # Users & Access
    # ------------------------------------------------------------------
    def upsert_user(
        self,
        user_id: int,
        *,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        photo_url: Optional[str] = None,
        access_expires_at: Optional[float] = None,
        referred_by: Optional[int] = None,
        referral_count: Optional[int] = None,
        referrals: Optional[List[int]] = None,
        captcha_verified: Optional[bool] = None,
        force_join_verified: Optional[bool] = None,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        role = "admin" if user_id in self.admin_ids else "user"
        with self._lock:
            existing = self._fetchone_dict(
                "SELECT * FROM users WHERE user_id = ?", (user_id,)
            )
            if existing is None:
                self._exec(
                    """
                    INSERT INTO users (
                        user_id, username, first_name, last_name, photo_url, role,
                        access_expires_at, referred_by, referral_count, referrals_json,
                        captcha_verified, force_join_verified, last_seen_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        username or "",
                        first_name or "User",
                        last_name or "",
                        photo_url or "",
                        role,
                        float(access_expires_at or 0.0),
                        referred_by,
                        int(referral_count or 0),
                        json.dumps(referrals or []),
                        1 if captcha_verified else 0,
                        1 if force_join_verified else 0,
                        now,
                        now,
                        now,
                    ),
                )
            else:
                updates: Dict[str, Any] = {
                    "role": role,
                    "last_seen_at": now,
                    "updated_at": now,
                }
                if username is not None:
                    updates["username"] = username
                if first_name is not None:
                    updates["first_name"] = first_name
                if last_name is not None:
                    updates["last_name"] = last_name
                if photo_url is not None:
                    updates["photo_url"] = photo_url
                if access_expires_at is not None:
                    updates["access_expires_at"] = float(access_expires_at)
                if referred_by is not None:
                    updates["referred_by"] = referred_by
                if referral_count is not None:
                    updates["referral_count"] = int(referral_count)
                if referrals is not None:
                    updates["referrals_json"] = json.dumps(referrals)
                if captcha_verified is not None:
                    updates["captcha_verified"] = 1 if captcha_verified else 0
                if force_join_verified is not None:
                    updates["force_join_verified"] = 1 if force_join_verified else 0

                cols = ", ".join(f"{k} = ?" for k in updates.keys())
                vals = tuple(updates.values()) + (user_id,)
                self._exec(f"UPDATE users SET {cols} WHERE user_id = ?", vals)

            return self.get_user(user_id)  # type: ignore[return-value]

    def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetchone_dict(
                "SELECT * FROM users WHERE user_id = ?", (user_id,)
            )
            if row is None:
                return None
            return self._row_to_user(row)

    def _row_to_user(self, row: Dict[str, Any]) -> Dict[str, Any]:
        uid = int(row["user_id"])
        is_admin = uid in self.admin_ids or row["role"] == "admin"
        expires_at = float(row["access_expires_at"] or 0.0)
        remaining_sec = 0.0 if is_admin else max(0.0, expires_at - time.time())
        try:
            referrals = json.loads(row["referrals_json"] or "[]")
        except json.JSONDecodeError:
            referrals = []
        return {
            "user_id": uid,
            "username": row["username"] or "",
            "first_name": row["first_name"] or "User",
            "last_name": row["last_name"] or "",
            "photo_url": row["photo_url"] or "",
            "role": "admin" if is_admin else "user",
            "is_admin": is_admin,
            "access_expires_at": expires_at,
            "remaining_seconds": None if is_admin else int(remaining_sec),
            "has_access": True if is_admin else remaining_sec > 0,
            "referred_by": row["referred_by"],
            "referral_count": int(row["referral_count"] or 0),
            "referrals": referrals,
            "captcha_verified": bool(row["captcha_verified"]),
            "force_join_verified": bool(row["force_join_verified"]),
            "last_seen_at": row["last_seen_at"] or "",
            "created_at": row["created_at"] or "",
            "updated_at": row["updated_at"] or "",
        }

    def list_users(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._fetchall_dicts("SELECT * FROM users ORDER BY updated_at DESC")
            return [self._row_to_user(r) for r in rows]

    def count_users(self) -> int:
        with self._lock:
            row = self._fetchone_dict("SELECT COUNT(*) AS cnt FROM users")
            return int(row["cnt"]) if row else 0

    def grant_user_access(self, user_id: int, seconds: int) -> Dict[str, Any]:
        now_epoch = time.time()
        with self._lock:
            user = self.get_user(user_id)
            if not user:
                user = self.upsert_user(user_id)
            current = float(user["access_expires_at"] or 0.0)
            new_expiry = (now_epoch + seconds) if current < now_epoch else (current + seconds)
            self._exec(
                "UPDATE users SET access_expires_at = ?, expired_notified = 0, updated_at = ? WHERE user_id = ?",
                (new_expiry, utc_now_iso(), user_id),
            )
            self._export_referrals_json_locked()
            return self.get_user(user_id)  # type: ignore[return-value]

    def _export_referrals_json_locked(self) -> None:
        """Keep referrals.json and bot_users.json synchronized in local SQLite mode."""
        if not self.mirror_json:
            return
        rows = self._fetchall_dicts("SELECT * FROM users")
        ref_db: Dict[str, dict] = {}
        user_ids: List[int] = []
        for r in rows:
            uid = int(r["user_id"])
            user_ids.append(uid)
            try:
                refs = json.loads(r["referrals_json"] or "[]")
            except json.JSONDecodeError:
                refs = []
            ref_db[str(uid)] = {
                "access_expires_at": float(r["access_expires_at"] or 0.0),
                "referrals": refs,
                "referred_by": r["referred_by"],
                "referral_count": int(r["referral_count"] or 0),
                "expired_notified": bool(r["expired_notified"]),
                "cooldown_until": float(r["cooldown_until"] or 0.0),
                "captcha_verified": bool(r["captcha_verified"]),
            }
        atomic_write_json(self.data_dir / "referrals.json", ref_db)
        atomic_write_json(self.data_dir / "bot_users.json", sorted(user_ids))

    # ------------------------------------------------------------------
    # Sessions
    # ------------------------------------------------------------------
    def create_session(self, user_id: int, ttl_seconds: int, user_agent: str = "") -> Dict[str, Any]:
        raw_token = secrets.token_urlsafe(32)
        token_hash = _hash_token(raw_token)
        now = time.time()
        expires_at = now + ttl_seconds
        with self._lock:
            self._exec(
                """
                INSERT INTO sessions (token_hash, user_id, created_at, expires_at, revoked, user_agent)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (token_hash, user_id, now, expires_at, user_agent[:200]),
            )
        return {
            "token": raw_token,
            "user_id": user_id,
            "created_at": now,
            "expires_at": expires_at,
        }

    def validate_session(self, raw_token: str) -> Optional[Dict[str, Any]]:
        if not raw_token:
            return None
        token_hash = _hash_token(raw_token)
        now = time.time()
        with self._lock:
            row = self._fetchone_dict(
                "SELECT * FROM sessions WHERE token_hash = ?", (token_hash,)
            )
            if row is None or int(row["revoked"]) == 1:
                return None
            if float(row["expires_at"]) <= now:
                return None
            user = self.get_user(int(row["user_id"]))
            if not user:
                return None
            return {
                "user": user,
                "created_at": float(row["created_at"]),
                "expires_at": float(row["expires_at"]),
            }

    def revoke_session(self, raw_token: str) -> bool:
        if not raw_token:
            return False
        token_hash = _hash_token(raw_token)
        with self._lock:
            cur = self._exec(
                "UPDATE sessions SET revoked = 1 WHERE token_hash = ? AND revoked = 0",
                (token_hash,),
            )
            return cur.rowcount > 0

    def count_active_sessions(self) -> int:
        now = time.time()
        with self._lock:
            row = self._fetchone_dict(
                "SELECT COUNT(*) AS cnt FROM sessions WHERE revoked = 0 AND expires_at > ?",
                (now,),
            )
            return int(row["cnt"]) if row else 0

    # ------------------------------------------------------------------
    # Consented & Enrolled Devices
    # ------------------------------------------------------------------
    def enroll_device(
        self,
        *,
        device_key: str,
        panel_tag: str,
        device_id: str,
        name: str,
        phone: str = "",
        network: str = "—",
        android_version: str = "—",
        battery: str = "—",
        online: bool = False,
        owner_user_id: Optional[int] = None,
        consent_granted: bool = True,
        consent_scope: str = "shared_pool",
        consent_note: str = "",
        enrolled_by: Optional[int] = None,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            self._exec(
                """
                INSERT INTO enrolled_devices (
                    device_key, panel_tag, device_id, name, phone, network,
                    android_version, battery, online, owner_user_id,
                    consent_granted, consent_scope, consent_note, enrolled_by,
                    enrolled_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_key) DO UPDATE SET
                    panel_tag=excluded.panel_tag,
                    device_id=excluded.device_id,
                    name=excluded.name,
                    phone=excluded.phone,
                    network=excluded.network,
                    android_version=excluded.android_version,
                    battery=excluded.battery,
                    online=excluded.online,
                    consent_granted=excluded.consent_granted,
                    consent_scope=excluded.consent_scope,
                    consent_note=excluded.consent_note,
                    last_seen_at=excluded.last_seen_at
                """,
                (
                    device_key,
                    panel_tag,
                    device_id,
                    name or device_id,
                    phone or "",
                    network or "—",
                    android_version or "—",
                    str(battery or "—"),
                    1 if online else 0,
                    owner_user_id,
                    1 if consent_granted else 0,
                    consent_scope or "shared_pool",
                    consent_note or "",
                    enrolled_by,
                    now,
                    now,
                ),
            )
            return self.get_enrolled_device_raw(device_key)  # type: ignore[return-value]

    def set_device_consent(
        self,
        device_key: str,
        *,
        consent_granted: bool,
        consent_scope: Optional[str] = None,
        consent_note: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        now = utc_now_iso()
        with self._lock:
            existing = self.get_enrolled_device_raw(device_key)
            if not existing:
                return None
            self._exec(
                """
                UPDATE enrolled_devices
                SET consent_granted = ?,
                    consent_scope = COALESCE(?, consent_scope),
                    consent_note = COALESCE(?, consent_note),
                    last_seen_at = ?
                WHERE device_key = ?
                """,
                (1 if consent_granted else 0, consent_scope, consent_note, now, device_key),
            )
            return self.get_enrolled_device_raw(device_key)

    def sync_telemetry_for_enrolled(self, cached_devices: Dict[str, dict]) -> int:
        """Update online/battery/network status ONLY for already enrolled devices."""
        if not isinstance(cached_devices, dict) or not cached_devices:
            return 0
        now = utc_now_iso()
        updated = 0
        with self._lock:
            enrolled_rows = self._fetchall_dicts("SELECT device_key FROM enrolled_devices")
            enrolled_keys = {r["device_key"] for r in enrolled_rows}
            for key, info in cached_devices.items():
                if not isinstance(info, dict):
                    continue
                raw = info.get("raw") or {}
                explicit_fb_consent = bool(raw.get("consent") is True or raw.get("enrolled") is True)
                battery = raw.get("battery") or raw.get("batteryLevel") or "—"
                if isinstance(battery, (int, float)):
                    battery = f"{int(battery)}%"
                network = str(raw.get("network") or raw.get("operator") or "—")
                android_v = str(raw.get("android") or raw.get("androidVersion") or raw.get("os") or "—")
                if key in enrolled_keys:
                    self._exec(
                        """
                        UPDATE enrolled_devices
                        SET name = ?, phone = ?, network = ?, android_version = ?,
                            battery = ?, online = ?, last_seen_at = ?
                        WHERE device_key = ?
                        """,
                        (
                            str(info.get("name") or info.get("real_cid") or key),
                            str(info.get("phone") or ""),
                            network,
                            android_v,
                            str(battery),
                            1 if info.get("online") else 0,
                            now,
                            key,
                        ),
                    )
                    updated += 1
                elif explicit_fb_consent:
                    self.enroll_device(
                        device_key=key,
                        panel_tag=str(info.get("fb_tag") or ""),
                        device_id=str(info.get("real_cid") or key),
                        name=str(info.get("name") or info.get("real_cid") or key),
                        phone=str(info.get("phone") or ""),
                        network=network,
                        android_version=android_v,
                        battery=str(battery),
                        online=bool(info.get("online")),
                        consent_granted=True,
                        consent_scope="shared_pool",
                        consent_note="Synced with explicit Firebase consent flag",
                    )
                    updated += 1
        return updated

    def get_enrolled_device_raw(self, device_key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetchone_dict(
                "SELECT * FROM enrolled_devices WHERE device_key = ?", (device_key,)
            )
            return self._row_to_device(row) if row else None

    def get_consented_device(self, device_key: str, *, viewer_user_id: int, is_admin: bool) -> Optional[Dict[str, Any]]:
        dev = self.get_enrolled_device_raw(device_key)
        if not dev or not dev["consent_granted"]:
            return None
        if not is_admin and dev["consent_scope"] != "shared_pool" and dev["owner_user_id"] != viewer_user_id:
            return None
        return dev

    def list_consented_devices(
        self,
        *,
        viewer_user_id: int,
        is_admin: bool,
        include_revoked_for_admin: bool = False,
        search: str = "",
        status: str = "all",
        panel: str = "all",
        sort_by: str = "status",
        order: str = "desc",
    ) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._fetchall_dicts("SELECT * FROM enrolled_devices")
        items = [self._row_to_device(r) for r in rows]

        filtered: List[Dict[str, Any]] = []
        q = search.strip().lower()
        for dev in items:
            if not dev["consent_granted"] and not (is_admin and include_revoked_for_admin):
                continue
            if not is_admin and dev["consent_scope"] != "shared_pool" and dev["owner_user_id"] != viewer_user_id:
                continue
            if status == "online" and not dev["online"]:
                continue
            if status == "offline" and dev["online"]:
                continue
            if panel != "all" and dev["panel_tag"].lower() != panel.lower():
                continue
            if q:
                haystack = " ".join(
                    [
                        dev["device_key"],
                        dev["device_id"],
                        dev["name"],
                        dev["phone"],
                        dev["panel_tag"],
                        dev["network"],
                    ]
                ).lower()
                if q not in haystack:
                    continue
            filtered.append(dev)

        reverse = order.lower() == "desc"

        def _battery_num(val: str) -> int:
            digits = "".join(ch for ch in str(val) if ch.isdigit())
            return int(digits) if digits else -1

        if sort_by == "name":
            filtered.sort(key=lambda d: d["name"].lower(), reverse=reverse)
        elif sort_by == "battery":
            filtered.sort(key=lambda d: _battery_num(d["battery"]), reverse=reverse)
        elif sort_by == "last_seen":
            filtered.sort(key=lambda d: d["last_seen_at"], reverse=reverse)
        else:
            filtered.sort(key=lambda d: (1 if d["online"] else 0, d["last_seen_at"]), reverse=reverse)

        return filtered

    def _row_to_device(self, row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "device_key": row["device_key"],
            "panel_tag": row["panel_tag"] or "",
            "device_id": row["device_id"],
            "name": row["name"] or row["device_id"],
            "phone": row["phone"] or "",
            "network": row["network"] or "—",
            "android_version": row["android_version"] or "—",
            "battery": row["battery"] or "—",
            "online": bool(row["online"]),
            "owner_user_id": row["owner_user_id"],
            "consent_granted": bool(row["consent_granted"]),
            "consent_scope": row["consent_scope"] or "shared_pool",
            "consent_note": row["consent_note"] or "",
            "enrolled_by": row["enrolled_by"],
            "enrolled_at": row["enrolled_at"],
            "last_seen_at": row["last_seen_at"],
        }

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------
    def create_notification(
        self,
        *,
        title: str,
        message: str,
        user_id: Optional[int] = None,
        category: str = "info",
    ) -> int:
        now = utc_now_iso()
        with self._lock:
            if self.is_postgres:
                row = self._fetchone_dict(
                    """
                    INSERT INTO notifications (user_id, title, message, category, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    RETURNING id
                    """,
                    (user_id, title[:120], message[:1000], category[:24], now),
                )
                return int(row["id"]) if row else 0
            cur = self._exec(
                """
                INSERT INTO notifications (user_id, title, message, category, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, title[:120], message[:1000], category[:24], now),
            )
            return int(cur.lastrowid)

    def list_notifications(self, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._fetchall_dicts(
                """
                SELECT n.*, CASE WHEN nr.user_id IS NOT NULL THEN 1 ELSE 0 END AS is_read
                FROM notifications n
                LEFT JOIN notification_reads nr
                    ON nr.notification_id = n.id AND nr.user_id = ?
                WHERE n.user_id IS NULL OR n.user_id = ?
                ORDER BY n.id DESC
                LIMIT ?
                """,
                (user_id, user_id, max(1, min(limit, 100))),
            )
            return [
                {
                    "id": int(r["id"]),
                    "user_id": r["user_id"],
                    "title": r["title"],
                    "message": r["message"],
                    "category": r["category"],
                    "is_read": bool(r["is_read"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def count_unread_notifications(self, user_id: int) -> int:
        with self._lock:
            row = self._fetchone_dict(
                """
                SELECT COUNT(*) AS cnt
                FROM notifications n
                LEFT JOIN notification_reads nr
                    ON nr.notification_id = n.id AND nr.user_id = ?
                WHERE (n.user_id IS NULL OR n.user_id = ?)
                  AND nr.user_id IS NULL
                """,
                (user_id, user_id),
            )
            return int(row["cnt"]) if row else 0

    def mark_notifications_read(self, user_id: int, notification_id: Optional[int] = None) -> int:
        now = utc_now_iso()
        with self._lock:
            if notification_id is not None:
                row = self._fetchone_dict(
                    "SELECT id FROM notifications WHERE id = ? AND (user_id IS NULL OR user_id = ?)",
                    (notification_id, user_id),
                )
                if not row:
                    return 0
                self._exec(
                    """
                    INSERT INTO notification_reads (notification_id, user_id, read_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT (notification_id, user_id) DO NOTHING
                    """,
                    (notification_id, user_id, now),
                )
                return 1
            rows = self._fetchall_dicts(
                "SELECT id FROM notifications WHERE user_id IS NULL OR user_id = ?",
                (user_id,),
            )
            for r in rows:
                self._exec(
                    """
                    INSERT INTO notification_reads (notification_id, user_id, read_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT (notification_id, user_id) DO NOTHING
                    """,
                    (int(r["id"]), user_id, now),
                )
            return len(rows)

    # ------------------------------------------------------------------
    # Activity Logs
    # ------------------------------------------------------------------
    def log_activity(
        self,
        *,
        user_id: Optional[int],
        action: str,
        target: str = "",
        details: Optional[Dict[str, Any]] = None,
        source: str = "bot",
    ) -> int:
        now = utc_now_iso()
        with self._lock:
            if self.is_postgres:
                row = self._fetchone_dict(
                    """
                    INSERT INTO activity_logs (user_id, action, target, details_json, source, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    RETURNING id
                    """,
                    (
                        user_id,
                        action[:80],
                        target[:160],
                        json.dumps(details or {}, ensure_ascii=False),
                        source[:24],
                        now,
                    ),
                )
                return int(row["id"]) if row else 0
            cur = self._exec(
                """
                INSERT INTO activity_logs (user_id, action, target, details_json, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    action[:80],
                    target[:160],
                    json.dumps(details or {}, ensure_ascii=False),
                    source[:24],
                    now,
                ),
            )
            return int(cur.lastrowid)

    def list_activity(
        self,
        *,
        user_id: Optional[int] = None,
        source: str = "all",
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(user_id)
        if source != "all":
            clauses.append("source = ?")
            params.append(source)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(max(1, min(limit, 200)))
        with self._lock:
            rows = self._fetchall_dicts(
                f"SELECT * FROM activity_logs {where} ORDER BY id DESC LIMIT ?",
                tuple(params),
            )
            out = []
            for r in rows:
                try:
                    details = json.loads(r["details_json"] or "{}")
                except json.JSONDecodeError:
                    details = {}
                out.append(
                    {
                        "id": int(r["id"]),
                        "user_id": r["user_id"],
                        "action": r["action"],
                        "target": r["target"],
                        "details": details,
                        "source": r["source"],
                        "created_at": r["created_at"],
                    }
                )
            return out

    # ------------------------------------------------------------------
    # User Settings
    # ------------------------------------------------------------------
    def get_user_settings(self, user_id: int) -> Dict[str, Any]:
        with self._lock:
            row = self._fetchone_dict(
                "SELECT * FROM user_settings WHERE user_id = ?", (user_id,)
            )
            if row is None:
                return {
                    "notifications_enabled": True,
                    "auto_refresh_sec": 30,
                    "default_device_filter": "all",
                    "default_sort": "status",
                    "compact_cards": False,
                    "updated_at": "",
                }
            return {
                "notifications_enabled": bool(row["notifications_enabled"]),
                "auto_refresh_sec": int(row["auto_refresh_sec"]),
                "default_device_filter": row["default_device_filter"],
                "default_sort": row["default_sort"],
                "compact_cards": bool(row["compact_cards"]),
                "updated_at": row["updated_at"],
            }

    def update_user_settings(self, user_id: int, updates: Dict[str, Any]) -> Dict[str, Any]:
        current = self.get_user_settings(user_id)
        notif = bool(updates.get("notifications_enabled", current["notifications_enabled"]))
        refresh = int(updates.get("auto_refresh_sec", current["auto_refresh_sec"]))
        refresh = max(10, min(refresh, 300))
        dfilter = str(updates.get("default_device_filter", current["default_device_filter"]))
        if dfilter not in ("all", "online", "offline"):
            dfilter = "all"
        dsort = str(updates.get("default_sort", current["default_sort"]))
        if dsort not in ("status", "name", "battery", "last_seen"):
            dsort = "status"
        compact = bool(updates.get("compact_cards", current["compact_cards"]))
        now = utc_now_iso()

        with self._lock:
            self._exec(
                """
                INSERT INTO user_settings (
                    user_id, notifications_enabled, auto_refresh_sec,
                    default_device_filter, default_sort, compact_cards, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    notifications_enabled=excluded.notifications_enabled,
                    auto_refresh_sec=excluded.auto_refresh_sec,
                    default_device_filter=excluded.default_device_filter,
                    default_sort=excluded.default_sort,
                    compact_cards=excluded.compact_cards,
                    updated_at=excluded.updated_at
                """,
                (user_id, 1 if notif else 0, refresh, dfilter, dsort, 1 if compact else 0, now),
            )
            return self.get_user_settings(user_id)

    # ------------------------------------------------------------------
    # Bot State
    # ------------------------------------------------------------------
    def get_bot_state(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._fetchone_dict(
                "SELECT value_json FROM bot_state WHERE key = ?", (key,)
            )
            if row is None:
                return default
            try:
                return json.loads(row["value_json"])
            except json.JSONDecodeError:
                return default

    def set_bot_state(self, key: str, value: Any, mirror_filename: Optional[str] = None) -> None:
        now = utc_now_iso()
        with self._lock:
            self._exec(
                """
                INSERT INTO bot_state (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), now),
            )
        if mirror_filename and self.mirror_json:
            atomic_write_json(self.data_dir / mirror_filename, value)

    # ------------------------------------------------------------------
    # Distributed Single-Instance Polling Lease
    # ------------------------------------------------------------------
    def try_acquire_polling_lease(
        self,
        owner_id: str,
        *,
        lock_name: str = "telegram_polling",
        ttl_seconds: int = 35,
    ) -> bool:
        """Atomically acquire or renew a polling lease to prevent duplicate bot pollers."""
        now = time.time()
        expires_at = now + max(10, int(ttl_seconds))
        with self._lock:
            self._exec(
                """
                INSERT INTO polling_locks (lock_name, owner_id, expires_at)
                VALUES (?, ?, ?)
                ON CONFLICT(lock_name) DO NOTHING
                """,
                (lock_name, owner_id, expires_at),
            )
            self._exec(
                """
                UPDATE polling_locks
                SET owner_id = ?, expires_at = ?
                WHERE lock_name = ? AND (owner_id = ? OR expires_at <= ?)
                """,
                (owner_id, expires_at, lock_name, owner_id, now),
            )
            row = self._fetchone_dict(
                "SELECT owner_id FROM polling_locks WHERE lock_name = ?",
                (lock_name,),
            )
            return bool(row and row["owner_id"] == owner_id)

    def release_polling_lease(
        self,
        owner_id: str,
        *,
        lock_name: str = "telegram_polling",
    ) -> None:
        """Release the polling lease if currently held by owner_id."""
        with self._lock:
            self._exec(
                "DELETE FROM polling_locks WHERE lock_name = ? AND owner_id = ?",
                (lock_name, owner_id),
            )
