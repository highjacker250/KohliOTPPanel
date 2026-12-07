"""Shared PostgreSQL / SQLite WAL repository layer for Kohli OTP Bot and Mini App."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import ssl
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlparse


DEFAULT_ONLINE_THRESHOLD_SEC = 180
UNLIMITED_ACCESS_EPOCH = 4102444800.0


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


def _generate_device_uid() -> str:
    return f"DEV-{uuid.uuid4().hex[:12].upper()}"


class KohliDatabase:
    """Authoritative repository shared by the Telegram bot and Mini App backend.

    Uses PostgreSQL when ``database_url`` is configured (required on Render)
    and falls back to SQLite WAL locally when ``require_postgres`` is False.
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
        self.admin_ids = {int(x) for x in (admin_ids or [])}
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
        return sql.replace("?", "%s") if self.is_postgres else sql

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

    def _sqlite_columns(self, table: str) -> set:
        rows = self._fetchall_dicts(f"PRAGMA table_info({table})")
        return {str(r["name"]) for r in rows}

    def _add_column_if_missing(self, table: str, column: str, ddl_def: str) -> None:
        if self.is_postgres:
            self._exec(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {ddl_def}")
            return
        if column not in self._sqlite_columns(table):
            self._exec(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_def}")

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
            CREATE TABLE IF NOT EXISTS login_keys (
                key_hash TEXT PRIMARY KEY,
                user_id {bigint_type} NOT NULL,
                created_at {float_type} NOT NULL,
                expires_at {float_type} NOT NULL,
                used INTEGER DEFAULT 0,
                used_at {float_type} DEFAULT 0.0
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_login_keys_user ON login_keys(user_id)",
            f"""
            CREATE TABLE IF NOT EXISTS enrolled_devices (
                device_key TEXT PRIMARY KEY,
                device_uid TEXT DEFAULT '',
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
                heartbeat_token_hash TEXT DEFAULT '',
                last_heartbeat_epoch {float_type} DEFAULT 0.0,
                online_threshold_sec INTEGER DEFAULT {DEFAULT_ONLINE_THRESHOLD_SEC},
                status_source TEXT DEFAULT 'heartbeat',
                enrolled_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS consent_records (
                id {id_type},
                device_uid TEXT NOT NULL,
                device_key TEXT NOT NULL,
                user_id {bigint_type},
                action TEXT NOT NULL,
                scope TEXT DEFAULT 'owner_only',
                note TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS channels (
                id {id_type},
                chat_id TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                is_private INTEGER DEFAULT 0,
                invite_link TEXT DEFAULT '',
                is_default INTEGER DEFAULT 0,
                bot_verified INTEGER DEFAULT 0,
                last_checked_at TEXT DEFAULT '',
                created_at TEXT NOT NULL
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
            CREATE TABLE IF NOT EXISTS audit_logs (
                id {id_type},
                actor_user_id {bigint_type},
                action TEXT NOT NULL,
                target TEXT DEFAULT '',
                details_json TEXT DEFAULT '{{}}',
                source TEXT DEFAULT 'miniapp',
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_logs(id DESC)",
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

            # Migration v2: add device_uid/heartbeat columns to any pre-existing v1 enrolled_devices
            self._add_column_if_missing("enrolled_devices", "device_uid", "TEXT DEFAULT ''")
            self._add_column_if_missing("enrolled_devices", "heartbeat_token_hash", "TEXT DEFAULT ''")
            self._add_column_if_missing("enrolled_devices", "last_heartbeat_epoch", f"{float_type} DEFAULT 0.0")
            self._add_column_if_missing(
                "enrolled_devices", "online_threshold_sec", f"INTEGER DEFAULT {DEFAULT_ONLINE_THRESHOLD_SEC}"
            )
            self._add_column_if_missing("enrolled_devices", "status_source", "TEXT DEFAULT 'heartbeat'")

            # Backfill device_uid for any legacy v1 rows
            missing_uid_rows = self._fetchall_dicts(
                "SELECT device_key FROM enrolled_devices WHERE device_uid IS NULL OR device_uid = ''"
            )
            for row in missing_uid_rows:
                self._exec(
                    "UPDATE enrolled_devices SET device_uid = ? WHERE device_key = ?",
                    (_generate_device_uid(), row["device_key"]),
                )

            for ver in (1, 2):
                self._exec(
                    """
                    INSERT INTO schema_migrations (version, applied_at)
                    VALUES (?, ?)
                    ON CONFLICT(version) DO NOTHING
                    """,
                    (ver, utc_now_iso()),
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
                existing = self._fetchone_dict("SELECT user_id FROM users WHERE user_id = ?", (uid,))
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
                # 🆕 SMS history / last-seen (mirror files only — stored in bot_state)
                "sms_history": (self.data_dir / "sms_history.json", {}),
                "sms_last_seen": (self.data_dir / "sms_last_seen.json", {}),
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

            # Seed channels table from bot_state["required_channels"] if channels table is empty
            ch_count_row = self._fetchone_dict("SELECT COUNT(*) AS cnt FROM channels")
            if ch_count_row and int(ch_count_row["cnt"]) == 0:
                saved_channels = self.get_bot_state("required_channels", []) or []
                for idx, ch in enumerate(saved_channels):
                    if isinstance(ch, dict) and ch.get("id"):
                        cid = str(ch["id"]).strip()
                        url = str(ch.get("url") or "").strip()
                        is_priv = bool(ch.get("is_private")) or (
                            not cid.startswith("@") or "+" in url or "joinchat" in url
                        )
                        self._exec(
                            """
                            INSERT INTO channels (
                                chat_id, title, is_private, invite_link, is_default, bot_verified, created_at
                            ) VALUES (?, ?, ?, ?, ?, 0, ?)
                            ON CONFLICT(chat_id) DO NOTHING
                            """,
                            (
                                cid,
                                str(ch.get("label") or cid)[:80],
                                1 if is_priv else 0,
                                url,
                                1 if (ch.get("is_default") or idx == 0) else 0,
                                now,
                            ),
                        )

    # ------------------------------------------------------------------
    # Users, Roles & Access
    # ------------------------------------------------------------------
    def is_admin(self, user_id: int) -> bool:
        if int(user_id) in self.admin_ids:
            return True
        user = self.get_user(int(user_id))
        return bool(user and user.get("role") == "admin")

    def list_admin_ids(self) -> List[int]:
        with self._lock:
            rows = self._fetchall_dicts("SELECT user_id FROM users WHERE role = 'admin'")
            db_admins = {int(r["user_id"]) for r in rows}
            return sorted(self.admin_ids | db_admins)

    def set_user_role(self, actor_user_id: int, target_user_id: int, role: str) -> Dict[str, Any]:
        target_uid = int(target_user_id)
        clean_role = "admin" if role == "admin" else "user"
        if target_uid in self.admin_ids and clean_role != "admin":
            raise ValueError("Cannot demote root ADMIN_IDS user configured in environment.")
        with self._lock:
            user = self.get_user(target_uid)
            if not user:
                user = self.upsert_user(target_uid)
            self._exec(
                "UPDATE users SET role = ?, updated_at = ? WHERE user_id = ?",
                (clean_role, utc_now_iso(), target_uid),
            )
            self.log_audit(
                actor_user_id=actor_user_id,
                action="user_role_updated",
                target=str(target_uid),
                details={"role": clean_role},
                source="miniapp",
            )
            return self.get_user(target_uid)  # type: ignore[return-value]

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
        uid = int(user_id)
        with self._lock:
            existing = self._fetchone_dict("SELECT * FROM users WHERE user_id = ?", (uid,))
            if existing is None:
                role = "admin" if uid in self.admin_ids else "user"
                self._exec(
                    """
                    INSERT INTO users (
                        user_id, username, first_name, last_name, photo_url, role,
                        access_expires_at, referred_by, referral_count, referrals_json,
                        captcha_verified, force_join_verified, last_seen_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uid,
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
                role = "admin" if (uid in self.admin_ids or existing["role"] == "admin") else "user"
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
                vals = tuple(updates.values()) + (uid,)
                self._exec(f"UPDATE users SET {cols} WHERE user_id = ?", vals)

            return self.get_user(uid)  # type: ignore[return-value]

    def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetchone_dict("SELECT * FROM users WHERE user_id = ?", (int(user_id),))
            if row is None:
                return None
            return self._row_to_user(row)

    def _row_to_user(self, row: Dict[str, Any]) -> Dict[str, Any]:
        uid = int(row["user_id"])
        is_admin = uid in self.admin_ids or row["role"] == "admin"
        expires_at = float(row["access_expires_at"] or 0.0)
        is_unlimited = is_admin or expires_at >= UNLIMITED_ACCESS_EPOCH
        remaining_sec = 0.0 if is_unlimited else max(0.0, expires_at - time.time())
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
            "is_root_admin": uid in self.admin_ids,
            "is_unlimited": is_unlimited,
            "access_expires_at": expires_at,
            "remaining_seconds": None if is_unlimited else int(remaining_sec),
            "has_access": True if is_unlimited else remaining_sec > 0,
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

    def grant_user_access(self, user_id: int, seconds: int = 0, *, unlimited: bool = False) -> Dict[str, Any]:
        now_epoch = time.time()
        with self._lock:
            user = self.get_user(user_id)
            if not user:
                user = self.upsert_user(user_id)
            current = float(user["access_expires_at"] or 0.0)
            if unlimited or current >= UNLIMITED_ACCESS_EPOCH:
                new_expiry = UNLIMITED_ACCESS_EPOCH
            else:
                new_expiry = (now_epoch + seconds) if current < now_epoch else (current + seconds)
            self._exec(
                "UPDATE users SET access_expires_at = ?, expired_notified = 0, updated_at = ? WHERE user_id = ?",
                (new_expiry, utc_now_iso(), user_id),
            )
            self.export_public_state()
            return self.get_user(user_id)  # type: ignore[return-value]

    def revoke_user_access(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Clear any gifted or referral panel access time for a single user."""
        with self._lock:
            user = self.get_user(user_id)
            if not user:
                return None
            self._exec(
                "UPDATE users SET access_expires_at = 0.0, expired_notified = 1, updated_at = ? WHERE user_id = ?",
                (utc_now_iso(), user_id),
            )
            self.export_public_state()
            return self.get_user(user_id)

    def revoke_all_user_access(self, *, exclude_admins: bool = True) -> int:
        """Clear active panel access across users (excluding admins by default)."""
        with self._lock:
            users = self.list_users()
            revoked = 0
            now_iso = utc_now_iso()
            for u in users:
                if exclude_admins and u.get("is_admin"):
                    continue
                if float(u.get("access_expires_at") or 0.0) > 0.0:
                    self._exec(
                        "UPDATE users SET access_expires_at = 0.0, expired_notified = 1, updated_at = ? WHERE user_id = ?",
                        (now_iso, int(u["user_id"])),
                    )
                    revoked += 1
            if revoked:
                self.export_public_state()
            return revoked

    def export_public_state(self) -> None:
        """Keep referrals.json and bot_users.json synchronized in local SQLite mode."""
        if not self.mirror_json:
            return
        with self._lock:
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
    # Bot-Issued One-Time Login Keys
    # ------------------------------------------------------------------
    def create_login_key(self, user_id: int, *, ttl_seconds: int = 600) -> Dict[str, Any]:
        """Generate a single-use short-lived Mini App login key bound to user_id."""
        part1 = secrets.token_hex(2).upper()
        part2 = secrets.token_hex(2).upper()
        part3 = secrets.token_hex(2).upper()
        raw_key = f"KOT-{part1}-{part2}-{part3}"
        key_hash = _hash_token(raw_key)
        now = time.time()
        expires_at = now + max(60, int(ttl_seconds))
        with self._lock:
            # Expire any previous unused keys for cleanliness
            self._exec("UPDATE login_keys SET used = 1 WHERE user_id = ? AND used = 0", (int(user_id),))
            self._exec(
                """
                INSERT INTO login_keys (key_hash, user_id, created_at, expires_at, used, used_at)
                VALUES (?, ?, ?, ?, 0, 0.0)
                """,
                (key_hash, int(user_id), now, expires_at),
            )
            self.log_audit(
                actor_user_id=int(user_id),
                action="bot_login_key_issued",
                target=str(user_id),
                details={"ttl_seconds": ttl_seconds},
                source="bot",
            )
        return {"key": raw_key, "expires_at": expires_at, "ttl_seconds": int(ttl_seconds)}

    def consume_login_key(self, raw_key: str) -> Optional[Dict[str, Any]]:
        """Validate and atomically consume a bot-issued login key."""
        clean = (raw_key or "").strip().upper()
        if not clean:
            return None
        key_hash = _hash_token(clean)
        now = time.time()
        with self._lock:
            row = self._fetchone_dict("SELECT * FROM login_keys WHERE key_hash = ?", (key_hash,))
            if not row or int(row["used"]) == 1:
                return None
            if float(row["expires_at"]) <= now:
                return None
            cur = self._exec(
                "UPDATE login_keys SET used = 1, used_at = ? WHERE key_hash = ? AND used = 0",
                (now, key_hash),
            )
            if cur.rowcount == 0:
                return None
            return self.get_user(int(row["user_id"]))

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
                (token_hash, int(user_id), now, expires_at, user_agent[:200]),
            )
        return {
            "token": raw_token,
            "user_id": int(user_id),
            "created_at": now,
            "expires_at": expires_at,
        }

    def validate_session(self, raw_token: str) -> Optional[Dict[str, Any]]:
        if not raw_token:
            return None
        token_hash = _hash_token(raw_token)
        now = time.time()
        with self._lock:
            row = self._fetchone_dict("SELECT * FROM sessions WHERE token_hash = ?", (token_hash,))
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
    # Consented & Enrolled Devices + Authenticated Heartbeat
    # ------------------------------------------------------------------
    def _compute_online(self, row: Dict[str, Any]) -> bool:
        if not bool(row.get("consent_granted")):
            return False
        now = time.time()
        last_hb = float(row.get("last_heartbeat_epoch") or 0.0)
        threshold = max(30, int(row.get("online_threshold_sec") or DEFAULT_ONLINE_THRESHOLD_SEC))
        source = (row.get("status_source") or "heartbeat").lower()
        if source == "firebase":
            if not bool(row.get("online")):
                return False
            if last_hb > 0 and (now - last_hb) > max(threshold, 600):
                return False
            return True
        if last_hb > 0:
            return (now - last_hb) <= threshold
        return False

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
        status_source: str = "heartbeat",
        online_threshold_sec: int = DEFAULT_ONLINE_THRESHOLD_SEC,
        issue_heartbeat_token: bool = True,
    ) -> Dict[str, Any]:
        now_iso = utc_now_iso()
        now_epoch = time.time() if online else 0.0
        with self._lock:
            existing = self._fetchone_dict(
                "SELECT * FROM enrolled_devices WHERE device_key = ?", (device_key,)
            )
            device_uid = (existing or {}).get("device_uid") or _generate_device_uid()
            raw_hb_token = ""
            hb_hash = (existing or {}).get("heartbeat_token_hash") or ""
            if issue_heartbeat_token or not hb_hash:
                raw_hb_token = f"HB-{secrets.token_urlsafe(24)}"
                hb_hash = _hash_token(raw_hb_token)

            self._exec(
                """
                INSERT INTO enrolled_devices (
                    device_key, device_uid, panel_tag, device_id, name, phone, network,
                    android_version, battery, online, owner_user_id,
                    consent_granted, consent_scope, consent_note, enrolled_by,
                    heartbeat_token_hash, last_heartbeat_epoch, online_threshold_sec,
                    status_source, enrolled_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    heartbeat_token_hash=excluded.heartbeat_token_hash,
                    last_heartbeat_epoch=CASE
                        WHEN excluded.last_heartbeat_epoch > 0 THEN excluded.last_heartbeat_epoch
                        ELSE enrolled_devices.last_heartbeat_epoch
                    END,
                    online_threshold_sec=excluded.online_threshold_sec,
                    status_source=excluded.status_source,
                    last_seen_at=excluded.last_seen_at
                """,
                (
                    device_key,
                    device_uid,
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
                    hb_hash,
                    now_epoch,
                    max(30, int(online_threshold_sec)),
                    status_source,
                    now_iso,
                    now_iso,
                ),
            )
            self._exec(
                """
                INSERT INTO consent_records (device_uid, device_key, user_id, action, scope, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    device_uid,
                    device_key,
                    enrolled_by or owner_user_id,
                    "granted" if consent_granted else "revoked",
                    consent_scope or "shared_pool",
                    consent_note or "",
                    now_iso,
                ),
            )
            device = self.get_enrolled_device_raw(device_key)  # type: ignore[assignment]
            if raw_hb_token:
                device["heartbeat_token"] = raw_hb_token
            return device

    def record_device_heartbeat(
        self,
        *,
        device_uid_or_key: str,
        heartbeat_token: str,
        battery: Optional[str] = None,
        network: Optional[str] = None,
        android_version: Optional[str] = None,
        name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Authenticate device heartbeat token and mark device online with fresh timestamp."""
        if not device_uid_or_key or not heartbeat_token:
            return None
        with self._lock:
            row = self._fetchone_dict(
                "SELECT * FROM enrolled_devices WHERE device_uid = ? OR device_key = ?",
                (device_uid_or_key, device_uid_or_key),
            )
            if not row or not bool(row["consent_granted"]):
                return None
            stored_hash = str(row.get("heartbeat_token_hash") or "")
            if not stored_hash or not hmac.compare_digest(stored_hash, _hash_token(heartbeat_token)):
                return None

            now_epoch = time.time()
            now_iso = utc_now_iso()
            self._exec(
                """
                UPDATE enrolled_devices
                SET online = 1,
                    last_heartbeat_epoch = ?,
                    last_seen_at = ?,
                    status_source = 'heartbeat',
                    battery = COALESCE(?, battery),
                    network = COALESCE(?, network),
                    android_version = COALESCE(?, android_version),
                    name = COALESCE(?, name)
                WHERE device_key = ?
                """,
                (
                    now_epoch,
                    now_iso,
                    str(battery)[:16] if battery is not None else None,
                    str(network)[:40] if network is not None else None,
                    str(android_version)[:30] if android_version is not None else None,
                    str(name)[:80] if name is not None else None,
                    row["device_key"],
                ),
            )
            return self.get_enrolled_device_raw(row["device_key"])

    def set_device_consent(
        self,
        device_key_or_uid: str,
        *,
        consent_granted: bool,
        actor_user_id: Optional[int] = None,
        consent_scope: Optional[str] = None,
        consent_note: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        now_iso = utc_now_iso()
        with self._lock:
            existing = self._fetchone_dict(
                "SELECT * FROM enrolled_devices WHERE device_key = ? OR device_uid = ?",
                (device_key_or_uid, device_key_or_uid),
            )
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
                (
                    1 if consent_granted else 0,
                    consent_scope,
                    consent_note,
                    now_iso,
                    existing["device_key"],
                ),
            )
            self._exec(
                """
                INSERT INTO consent_records (device_uid, device_key, user_id, action, scope, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    existing["device_uid"] or "",
                    existing["device_key"],
                    actor_user_id,
                    "granted" if consent_granted else "revoked",
                    consent_scope or existing["consent_scope"] or "owner_only",
                    consent_note or existing["consent_note"] or "",
                    now_iso,
                ),
            )
            return self.get_enrolled_device_raw(existing["device_key"])

    def delete_device(self, device_key_or_uid: str) -> bool:
        with self._lock:
            row = self._fetchone_dict(
                "SELECT device_key FROM enrolled_devices WHERE device_key = ? OR device_uid = ?",
                (device_key_or_uid, device_key_or_uid),
            )
            if not row:
                return False
            self._exec("DELETE FROM enrolled_devices WHERE device_key = ?", (row["device_key"],))
            return True

    def sync_telemetry_for_enrolled(self, cached_devices: Dict[str, dict]) -> int:
        """Update online/battery/network status ONLY for enrolled or explicit-consent Firebase devices."""
        if not isinstance(cached_devices, dict) or not cached_devices:
            return 0
        now_iso = utc_now_iso()
        now_epoch = time.time()
        updated = 0
        with self._lock:
            enrolled_rows = self._fetchall_dicts("SELECT device_key, status_source FROM enrolled_devices")
            enrolled_map = {r["device_key"]: r.get("status_source") or "heartbeat" for r in enrolled_rows}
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
                is_online = bool(info.get("online"))
                if key in enrolled_map:
                    # Do not clobber active heartbeat-driven online state if Firebase lacks live heartbeat
                    self._exec(
                        """
                        UPDATE enrolled_devices
                        SET name = ?, phone = ?, network = ?, android_version = ?,
                            battery = ?, online = ?,
                            last_heartbeat_epoch = CASE WHEN ? = 1 THEN ? ELSE last_heartbeat_epoch END,
                            last_seen_at = ?
                        WHERE device_key = ?
                        """,
                        (
                            str(info.get("name") or info.get("real_cid") or key),
                            str(info.get("phone") or ""),
                            network,
                            android_v,
                            str(battery),
                            1 if is_online else 0,
                            1 if is_online else 0,
                            now_epoch,
                            now_iso,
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
                        online=is_online,
                        consent_granted=True,
                        consent_scope="shared_pool",
                        consent_note="Synced with explicit Firebase consent flag",
                        status_source="firebase",
                        issue_heartbeat_token=True,
                    )
                    updated += 1
        return updated

    def get_enrolled_device_raw(self, device_key_or_uid: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetchone_dict(
                "SELECT * FROM enrolled_devices WHERE device_key = ? OR device_uid = ?",
                (device_key_or_uid, device_key_or_uid),
            )
            return self._row_to_device(row) if row else None

    def get_consented_device(
        self, device_key_or_uid: str, *, viewer_user_id: int, is_admin: bool
    ) -> Optional[Dict[str, Any]]:
        dev = self.get_enrolled_device_raw(device_key_or_uid)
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
        has_phone_only: bool = False,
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
            if has_phone_only and not str(dev.get("phone") or "").strip():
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
                        dev["device_uid"],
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

    def list_consent_records(self, device_key_or_uid: str, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            return self._fetchall_dicts(
                """
                SELECT * FROM consent_records
                WHERE device_key = ? OR device_uid = ?
                ORDER BY id DESC LIMIT ?
                """,
                (device_key_or_uid, device_key_or_uid, max(1, min(limit, 100))),
            )

    def _row_to_device(self, row: Dict[str, Any]) -> Dict[str, Any]:
        is_online = self._compute_online(row)
        return {
            "device_uid": row.get("device_uid") or row["device_key"],
            "device_key": row["device_key"],
            "panel_tag": row["panel_tag"] or "",
            "device_id": row["device_id"],
            "name": row["name"] or row["device_id"],
            "phone": row["phone"] or "",
            "network": row["network"] or "—",
            "android_version": row["android_version"] or "—",
            "battery": row["battery"] or "—",
            "online": is_online,
            "owner_user_id": row["owner_user_id"],
            "consent_granted": bool(row["consent_granted"]),
            "consent_scope": row["consent_scope"] or "shared_pool",
            "consent_note": row["consent_note"] or "",
            "enrolled_by": row["enrolled_by"],
            "status_source": row.get("status_source") or "heartbeat",
            "last_heartbeat_epoch": float(row.get("last_heartbeat_epoch") or 0.0),
            "online_threshold_sec": int(row.get("online_threshold_sec") or DEFAULT_ONLINE_THRESHOLD_SEC),
            "enrolled_at": row["enrolled_at"],
            "last_seen_at": row["last_seen_at"],
        }

    # ------------------------------------------------------------------
    # Channels (Public & Private + Default Force-Subscription)
    # ------------------------------------------------------------------
    def _sync_channels_to_bot_state_locked(self) -> None:
        rows = self._fetchall_dicts("SELECT * FROM channels ORDER BY is_default DESC, id ASC")
        payload = [
            {
                "id": r["chat_id"],
                "label": r["title"],
                "url": r["invite_link"],
                "is_private": bool(r["is_private"]),
                "is_default": bool(r["is_default"]),
                "bot_verified": bool(r["bot_verified"]),
            }
            for r in rows
        ]
        self.set_bot_state("required_channels", payload, mirror_filename="force_join_channels.json")

    def list_channels(self, *, include_private_links: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._fetchall_dicts("SELECT * FROM channels ORDER BY is_default DESC, id ASC")
            out = []
            for r in rows:
                is_priv = bool(r["is_private"])
                url = r["invite_link"] or ""
                if is_priv and not include_private_links:
                    url = ""
                out.append(
                    {
                        "id": int(r["id"]),
                        "chat_id": r["chat_id"],
                        "title": r["title"],
                        "label": r["title"],
                        "is_private": is_priv,
                        "invite_link": url,
                        "invite_link_masked": bool(is_priv and not include_private_links and r["invite_link"]),
                        "is_default": bool(r["is_default"]),
                        "bot_verified": bool(r["bot_verified"]),
                        "last_checked_at": r["last_checked_at"] or "",
                        "created_at": r["created_at"],
                    }
                )
            return out

    def upsert_channel(
        self,
        *,
        chat_id: str,
        title: str,
        is_private: bool = False,
        invite_link: str = "",
        is_default: bool = False,
        bot_verified: bool = False,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        clean_id = str(chat_id).strip()
        clean_title = (str(title).strip() or clean_id)[:80]
        clean_link = str(invite_link or "").strip()
        if not clean_link and not is_private and clean_id.startswith("@"):
            clean_link = f"https://t.me/{clean_id.lstrip('@')}"
        with self._lock:
            if is_default:
                self._exec("UPDATE channels SET is_default = 0")
            self._exec(
                """
                INSERT INTO channels (
                    chat_id, title, is_private, invite_link, is_default,
                    bot_verified, last_checked_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    title=excluded.title,
                    is_private=excluded.is_private,
                    invite_link=CASE WHEN excluded.invite_link != '' THEN excluded.invite_link ELSE channels.invite_link END,
                    is_default=excluded.is_default,
                    bot_verified=excluded.bot_verified,
                    last_checked_at=excluded.last_checked_at
                """,
                (
                    clean_id,
                    clean_title,
                    1 if is_private else 0,
                    clean_link,
                    1 if is_default else 0,
                    1 if bot_verified else 0,
                    now if bot_verified else "",
                    now,
                ),
            )
            self._sync_channels_to_bot_state_locked()
            row = self._fetchone_dict("SELECT * FROM channels WHERE chat_id = ?", (clean_id,))
            return {
                "id": int(row["id"]),
                "chat_id": row["chat_id"],
                "title": row["title"],
                "is_private": bool(row["is_private"]),
                "invite_link": row["invite_link"],
                "is_default": bool(row["is_default"]),
                "bot_verified": bool(row["bot_verified"]),
                "last_checked_at": row["last_checked_at"],
                "created_at": row["created_at"],
            }

    def set_default_channel(self, channel_id_or_chat_id: Any) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._find_channel_row(channel_id_or_chat_id)
            if not row:
                return None
            self._exec("UPDATE channels SET is_default = 0")
            self._exec("UPDATE channels SET is_default = 1 WHERE id = ?", (int(row["id"]),))
            self._sync_channels_to_bot_state_locked()
            return self.get_channel(int(row["id"]), include_private_links=True)

    def mark_channel_verified(self, channel_id_or_chat_id: Any, verified: bool) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._find_channel_row(channel_id_or_chat_id)
            if not row:
                return None
            self._exec(
                "UPDATE channels SET bot_verified = ?, last_checked_at = ? WHERE id = ?",
                (1 if verified else 0, utc_now_iso(), int(row["id"])),
            )
            self._sync_channels_to_bot_state_locked()
            return self.get_channel(int(row["id"]), include_private_links=True)

    def delete_channel(self, channel_id_or_chat_id: Any) -> bool:
        with self._lock:
            row = self._find_channel_row(channel_id_or_chat_id)
            if not row:
                return False
            self._exec("DELETE FROM channels WHERE id = ?", (int(row["id"]),))
            self._sync_channels_to_bot_state_locked()
            return True

    def _find_channel_row(self, channel_id_or_chat_id: Any) -> Optional[Dict[str, Any]]:
        s = str(channel_id_or_chat_id).strip()
        if s.isdigit():
            row = self._fetchone_dict("SELECT * FROM channels WHERE id = ?", (int(s),))
            if row:
                return row
        return self._fetchone_dict("SELECT * FROM channels WHERE chat_id = ?", (s,))

    def get_channel(self, channel_id_or_chat_id: Any, *, include_private_links: bool = False) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._find_channel_row(channel_id_or_chat_id)
            if not row:
                return None
            is_priv = bool(row["is_private"])
            return {
                "id": int(row["id"]),
                "chat_id": row["chat_id"],
                "title": row["title"],
                "is_private": is_priv,
                "invite_link": row["invite_link"] if (not is_priv or include_private_links) else "",
                "is_default": bool(row["is_default"]),
                "bot_verified": bool(row["bot_verified"]),
                "last_checked_at": row["last_checked_at"],
                "created_at": row["created_at"],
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
    # Activity Logs & Audit Logs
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
            return [
                {
                    "id": int(r["id"]),
                    "user_id": r["user_id"],
                    "action": r["action"],
                    "target": r["target"],
                    "details": self._safe_json_obj(r["details_json"]),
                    "source": r["source"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def log_audit(
        self,
        *,
        actor_user_id: Optional[int],
        action: str,
        target: str = "",
        details: Optional[Dict[str, Any]] = None,
        source: str = "miniapp",
    ) -> int:
        now = utc_now_iso()
        with self._lock:
            if self.is_postgres:
                row = self._fetchone_dict(
                    """
                    INSERT INTO audit_logs (actor_user_id, action, target, details_json, source, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    RETURNING id
                    """,
                    (
                        actor_user_id,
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
                INSERT INTO audit_logs (actor_user_id, action, target, details_json, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    actor_user_id,
                    action[:80],
                    target[:160],
                    json.dumps(details or {}, ensure_ascii=False),
                    source[:24],
                    now,
                ),
            )
            return int(cur.lastrowid)

    def list_audit_logs(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._fetchall_dicts(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 200)),),
            )
            return [
                {
                    "id": int(r["id"]),
                    "actor_user_id": r["actor_user_id"],
                    "action": r["action"],
                    "target": r["target"],
                    "details": self._safe_json_obj(r["details_json"]),
                    "source": r["source"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    @staticmethod
    def _safe_json_obj(raw: Any) -> Dict[str, Any]:
        try:
            val = json.loads(raw or "{}")
            return val if isinstance(val, dict) else {}
        except json.JSONDecodeError:
            return {}

    # ------------------------------------------------------------------
    # User Settings
    # ------------------------------------------------------------------
    def get_user_settings(self, user_id: int) -> Dict[str, Any]:
        with self._lock:
            row = self._fetchone_dict("SELECT * FROM user_settings WHERE user_id = ?", (user_id,))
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
    # Bot State & Distributed Single-Instance Polling Lease
    # ------------------------------------------------------------------
    def get_bot_state(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._fetchone_dict("SELECT value_json FROM bot_state WHERE key = ?", (key,))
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

    def try_acquire_polling_lease(
        self,
        owner_id: str,
        *,
        lock_name: str = "telegram_polling",
        ttl_seconds: int = 35,
    ) -> bool:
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

    def release_polling_lease(self, owner_id: str, *, lock_name: str = "telegram_polling") -> None:
        with self._lock:
            self._exec(
                "DELETE FROM polling_locks WHERE lock_name = ? AND owner_id = ?",
                (lock_name, owner_id),
            )
