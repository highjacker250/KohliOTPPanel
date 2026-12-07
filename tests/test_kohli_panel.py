"""Automated test suite for Kohli OTP Bot + Mini App integration."""

from __future__ import annotations

import ast
import hashlib
import hmac
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from aiohttp.test_utils import AioHTTPTestCase
from backend.auth import InitDataError, validate_telegram_init_data
from backend.server import create_app
from config.settings import Settings
from database.db import KohliDatabase, atomic_write_json

TEST_BOT_TOKEN = "123456789:TEST_TOKEN_FOR_UNIT_TESTS_ONLY"


def build_signed_init_data(user_obj: dict, bot_token: str = TEST_BOT_TOKEN, auth_date: int | None = None) -> str:
    ts = int(auth_date if auth_date is not None else time.time())
    fields = {
        "auth_date": str(ts),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user_obj, separators=(",", ":")),
    }
    data_check_string = "\n".join(f"{k}={fields[k]}" for k in sorted(fields.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    fields["hash"] = sig
    return urlencode(fields)


class TestInitDataValidation(unittest.TestCase):
    def test_valid_init_data(self):
        raw = build_signed_init_data({"id": 1001, "first_name": "Kohli", "username": "kohli"})
        parsed = validate_telegram_init_data(raw, TEST_BOT_TOKEN)
        self.assertEqual(parsed["user"]["id"], 1001)
        self.assertEqual(parsed["user"]["username"], "kohli")

    def test_tampered_hash_rejected(self):
        raw = build_signed_init_data({"id": 1001, "first_name": "Kohli"}) + "tamper"
        with self.assertRaises(InitDataError):
            validate_telegram_init_data(raw, TEST_BOT_TOKEN)

    def test_expired_auth_date_rejected(self):
        old_ts = int(time.time()) - 3600
        raw = build_signed_init_data({"id": 1001, "first_name": "Kohli"}, auth_date=old_ts)
        with self.assertRaises(InitDataError):
            validate_telegram_init_data(raw, TEST_BOT_TOKEN, max_age_seconds=300)


class TestBotModuleIntegration(unittest.TestCase):
    def test_bot_source_parses_and_uses_env_token(self):
        bot_path = PROJECT_ROOT / "hellootp(1).py"
        src = bot_path.read_text(encoding="utf-8")
        ast.parse(src)
        self.assertIn("open_panel_button", src)
        self.assertIn("WebAppInfo", src)
        self.assertIn("SETTINGS.bot_token", src)
        self.assertNotIn("9266271785:AAHgSb9F7AV-WtRQdTs-01FutY0Kc0O9Rmk", src)
        self.assertNotIn("generate_number_callback", src)
        self.assertNotIn("_sms_monitor_loop", src)

    def test_bot_import_open_panel_button_and_db_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_env = {
                "DATA_DIR": os.environ.get("DATA_DIR"),
                "DB_PATH": os.environ.get("DB_PATH"),
                "BOT_TOKEN": os.environ.get("BOT_TOKEN"),
                "WEBAPP_URL": os.environ.get("WEBAPP_URL"),
            }
            try:
                os.environ["DATA_DIR"] = tmp
                os.environ["DB_PATH"] = str(Path(tmp) / "bot_test.db")
                os.environ["BOT_TOKEN"] = TEST_BOT_TOKEN
                os.environ["WEBAPP_URL"] = "https://kohli-panel.trycloudflare.com"

                spec = importlib.util.spec_from_file_location(
                    "kohli_bot_module",
                    str(PROJECT_ROOT / "hellootp(1).py"),
                )
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)

                self.assertFalse(hasattr(mod, "generate_number_callback"))
                self.assertFalse(hasattr(mod, "_sms_monitor_loop"))
                self.assertTrue(hasattr(mod, "login_key_cmd"))
                self.assertTrue(hasattr(mod, "profile_cmd"))
                self.assertTrue(hasattr(mod, "status_cmd"))
                self.assertTrue(hasattr(mod, "help_cmd"))

                btn = mod.open_panel_button()
                self.assertIsNotNone(btn.web_app)
                self.assertEqual(btn.web_app.url, "https://kohli-panel.trycloudflare.com")

                kb = mod.connect_inline_kb()
                self.assertEqual(len(kb.inline_keyboard), 3)
                self.assertIsNotNone(kb.inline_keyboard[0][0].web_app)
                kb_cbs = [b.callback_data for row in kb.inline_keyboard for b in row if b.callback_data]
                self.assertNotIn("get_login_key", kb_cbs)

                admin_connect_kb = mod.connect_inline_kb(8912420883)
                self.assertEqual(len(admin_connect_kb.inline_keyboard), 4)
                adm_cbs = [b.callback_data for row in admin_connect_kb.inline_keyboard for b in row if b.callback_data]
                self.assertIn("get_login_key", adm_cbs)

                admin_kb = mod.admin_panel_kb()
                self.assertIsNotNone(admin_kb.inline_keyboard[0][0].web_app)
                adm_panel_cbs = [b.callback_data for row in admin_kb.inline_keyboard for b in row if b.callback_data]
                self.assertIn("admin_issue_key", adm_panel_cbs)

                mod.grant_access(5555, 3600)
                synced_user = mod.shared_db.get_user(5555)
                self.assertIsNotNone(synced_user)
                self.assertTrue(synced_user["has_access"])

                # Verify Bot -> DB login key generation
                key_rec = mod.shared_db.create_login_key(5555, ttl_seconds=120)
                self.assertTrue(key_rec["key"].startswith("KOT-"))

                # Verify Mini App -> Bot bidirectional sync (flags + channels)
                mod.shared_db.set_bot_state("maintenance_mode", {"enabled": True})
                mod.shared_db.grant_user_access(7777, 1800)
                mod.shared_db.upsert_channel(
                    chat_id="@kohli_test_pub",
                    title="Kohli Public",
                    is_private=False,
                    is_default=True,
                    bot_verified=True,
                )
                mod._sync_runtime_flags_from_db()
                self.assertTrue(mod.maintenance_mode)
                self.assertGreater(mod.get_remaining_seconds(7777), 0)
                active_chs = mod._load_required_channels()
                self.assertTrue(any(c["id"] == "@kohli_test_pub" for c in active_chs))

                # Verify Bot API 10.1-10.3 Rich HTML builders & multi-slide welcome banners
                slides = mod._get_welcome_slide_urls()
                self.assertGreaterEqual(len(slides), 3)
                welcome_rich = mod.build_welcome_rich_html("Kohli", 5555)
                self.assertIn("<h2>", welcome_rich)
                self.assertIn("<tg-slideshow>", welcome_rich)
                self.assertIn("welcome-banner.jpg", welcome_rich)
                self.assertIn("devices-banner.jpg", welcome_rich)
                self.assertIn("<blockquote expandable>", welcome_rich)

                gift_kb = mod.admin_gift_kb()
                gift_cbs = [btn.callback_data for row in gift_kb.inline_keyboard for btn in row]
                self.assertIn("admin_revoke_single", gift_cbs)
                self.assertIn("admin_revoke_all", gift_cbs)
                self.assertIn("admin_gift_unlimited", gift_cbs)
                mod.grant_access(5555, unlimited=True)
                self.assertEqual(mod.format_remaining_time(5555), "Unlimited")
                mod.revoke_access(5555)
                self.assertEqual(mod.get_remaining_seconds(5555), 0)
                self.assertEqual(mod.shared_db.revoke_all_user_access(exclude_admins=True), 1)

                # Verify dynamic referral hours sync from shared_db -> bot
                mod.shared_db.set_bot_state("referral_hours", {"hours": 8})
                mod._sync_runtime_flags_from_db()
                self.assertEqual(mod.REFERRAL_HOURS, 8.0)

                dev_kb = mod.device_list_kb(
                    [{"device_key": "FB1|d1", "device_uid": "DEV-1", "name": "WithNum", "phone": "9876543210", "online": True}],
                    has_phone_only=True,
                )
                dev_cbs = [btn.callback_data for row in dev_kb.inline_keyboard for btn in row]
                self.assertIn("toggle_phone_filter", dev_cbs)

                mod.shared_db.upsert_channel(
                    chat_id="-100888777666",
                    title="VIP Private",
                    is_private=True,
                    invite_link="https://t.me/+SecretRichPrivate",
                    is_default=False,
                )
                profile_rich = mod.build_profile_rich_html(5555, "Kohli")
                self.assertIn("VIP Private", profile_rich)
                self.assertNotIn("SecretRichPrivate", profile_rich)

                key_rich = mod.build_login_key_rich_html(key_rec["key"])
                self.assertIn(key_rec["key"], key_rich)
                self.assertIn("<blockquote expandable>", key_rich)
                self.assertIn("<h3>", mod.build_status_rich_html())
                self.assertIn("<h3>", mod.build_help_rich_html(False))

                # Verify _send_rich_html retries without <tg-emoji> and falls back cleanly
                import asyncio as _asyncio
                from unittest.mock import AsyncMock, patch as _patch

                class DummyBot:
                    token = TEST_BOT_TOKEN

                with _patch.object(mod, "_call_bot_api_json", new=AsyncMock(side_effect=[RuntimeError("no emoji"), {"ok": True}])) as mock_api:
                    res = _asyncio.run(mod._send_rich_html(DummyBot(), 5555, welcome_rich, reply_markup=kb))
                    self.assertEqual(mock_api.await_count, 2)
                    self.assertEqual(res, {"ok": True})

                with _patch.object(mod, "_call_bot_api_json", new=AsyncMock(side_effect=RuntimeError("rich unsupported"))), _patch.object(
                    mod, "_safe_send_html", new=AsyncMock(return_value="fallback_ok")
                ) as mock_fb:
                    res_fb = _asyncio.run(mod._send_rich_html(DummyBot(), 5555, welcome_rich, fallback_html="<b>Plain</b>"))
                    self.assertEqual(res_fb, "fallback_ok")
                    mock_fb.assert_awaited_once()

                mod.shared_db.close()
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


class TestProductionReadiness(unittest.TestCase):
    def test_backup_exists_and_frontend_has_no_secrets_or_emojis(self):
        self.assertTrue((PROJECT_ROOT / "hellootp(1).py.bak").is_file())
        frontend_dir = PROJECT_ROOT / "frontend"
        forbidden_emojis = ("📱", "🔥", "👑", "⚠", "✅", "❌", "🔐", "📊", "🤖", "🎉", "💬")
        for fpath in frontend_dir.iterdir():
            if not fpath.is_file():
                continue
            content = fpath.read_text(encoding="utf-8")
            self.assertNotIn("BOT_TOKEN", content)
            self.assertNotIn("9266271785", content)
            self.assertNotIn("AAHgSb9", content)
            self.assertNotIn("trycloudflare.com", content)
            cleaned = content.replace("https://xxx-default-rtdb.firebaseio.com", "")
            self.assertNotIn("firebaseio.com", cleaned)
            for em in forbidden_emojis:
                self.assertNotIn(em, content, f"Emoji {em!r} leaked into {fpath.name}")

        index_html = (frontend_dir / "index.html").read_text(encoding="utf-8")
        app_js = (frontend_dir / "app.js").read_text(encoding="utf-8")
        styles_css = (frontend_dir / "styles.css").read_text(encoding="utf-8")
        self.assertIn("bot-key-form", index_html)
        self.assertIn("screen-admin", index_html)
        self.assertIn("btn-filter-has-phone", index_html)
        self.assertIn("dash-poll-interval", index_html)
        self.assertIn("adm-referral-hours", index_html)
        self.assertIn("gift-unlimited", index_html)
        self.assertIn("dash-avg-battery", index_html)
        self.assertIn("btn-paste-key", index_html)
        self.assertIn("detail-tab-btns", index_html)
        self.assertIn("dash-devices-preview", index_html)
        self.assertIn("id=\"fx-stage\"", index_html)
        self.assertIn("id=\"theme-gallery\"", index_html)
        for theme_name in ("obsidian-violet", "anime-sakura", "cyber-emerald", "crimson-mecha", "solar-gold", "arctic-cyan"):
            self.assertIn(theme_name, index_html)
            self.assertIn(theme_name, app_js)
        self.assertIn("[data-theme=\"anime-sakura\"]", styles_css)
        self.assertIn("tilt-3d", styles_css)
        self.assertIn("<svg", app_js)
        self.assertIn("prefers-reduced-motion", styles_css)
        self.assertIn("overflow-x: clip", styles_css)
        self.assertIn(":focus-visible", styles_css)
        self.assertIn("body::before", styles_css)
        self.assertIn("bracket-frame", styles_css)
        self.assertIn("perspective(", styles_css)
        self.assertIn("@media (max-width: 600px)", styles_css)
        self.assertIn("@media (min-width: 720px)", styles_css)
        self.assertNotIn("transition: all", styles_css)

    def test_database_persistence_across_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_file = root / "persist.db"
            db1 = KohliDatabase(db_file, data_dir=root, admin_ids=[1])
            db1.upsert_user(42, username="tester", first_name="Tester")
            db1.grant_user_access(42, 3600)
            db1.enroll_device(
                device_key="FB1|dev42",
                panel_tag="FB1",
                device_id="dev42",
                name="Persisted Phone",
                consent_granted=True,
                owner_user_id=42,
            )
            db1.update_user_settings(42, {"auto_refresh_sec": 60, "compact_cards": True})
            db1.create_notification(user_id=42, title="Saved", message="Persists")
            db1.log_activity(user_id=42, action="persist_check", target="db")
            sess = db1.create_session(42, ttl_seconds=3600)
            db1.close()

            # Reopen fresh DB instance simulating process restart
            db2 = KohliDatabase(db_file, data_dir=root, admin_ids=[1])
            self.assertTrue(db2.get_user(42)["has_access"])
            self.assertIsNotNone(db2.validate_session(sess["token"]))
            self.assertEqual(
                db2.get_consented_device("FB1|dev42", viewer_user_id=42, is_admin=False)["name"],
                "Persisted Phone",
            )
            self.assertEqual(db2.get_user_settings(42)["auto_refresh_sec"], 60)
            self.assertEqual(len(db2.list_notifications(42)), 1)
            self.assertEqual(len(db2.list_activity(user_id=42)), 1)
            db2.close()

    def test_env_loading_and_placeholder_guard(self):
        from config.settings import get_settings

        old_token = os.environ.get("BOT_TOKEN")
        old_web = os.environ.get("WEBAPP_URL")
        try:
            os.environ["BOT_TOKEN"] = "replace_with_your_telegram_bot_token"
            os.environ["WEBAPP_URL"] = "http://not-https.local"
            cfg = get_settings()
            self.assertEqual(cfg.bot_token, "")
            self.assertFalse(cfg.is_https_webapp)

            os.environ["WEBAPP_URL"] = "https://kohli.trycloudflare.com/"
            cfg2 = get_settings()
            self.assertTrue(cfg2.is_https_webapp)
            self.assertEqual(cfg2.webapp_url, "https://kohli.trycloudflare.com")
        finally:
            if old_token is None:
                os.environ.pop("BOT_TOKEN", None)
            else:
                os.environ["BOT_TOKEN"] = old_token
            if old_web is None:
                os.environ.pop("WEBAPP_URL", None)
            else:
                os.environ["WEBAPP_URL"] = old_web

    def test_render_config_and_port_env(self):
        from config.settings import get_settings

        render_yaml = (PROJECT_ROOT / "render.yaml").read_text(encoding="utf-8")
        self.assertIn("kohli-otp-db", render_yaml)
        self.assertIn("type: web", render_yaml)
        self.assertNotIn("type: worker", render_yaml)
        self.assertIn("startCommand: python -m backend.runner", render_yaml)
        self.assertIn("healthCheckPath: /api/health", render_yaml)
        self.assertIn("DATABASE_URL", render_yaml)
        self.assertIn("REQUIRE_POSTGRES", render_yaml)
        self.assertIn("BOT_TOKEN", render_yaml)
        self.assertIn("ADMIN_IDS", render_yaml)
        self.assertIn("WEBAPP_URL", render_yaml)

        gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        for sensitive in (".env", "config/.env", "*.db", "*.bak", "bot_users.json", "referrals.json"):
            self.assertIn(sensitive, gitignore)

        # Production guard + polling lease single-instance exclusion
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                KohliDatabase(Path(tmp) / "ephemeral.db", database_url="", require_postgres=True)

            local_db = KohliDatabase(Path(tmp) / "migrated.db", database_url="", require_postgres=False)
            row = local_db._fetchone_dict("SELECT version FROM schema_migrations WHERE version = 1")
            self.assertIsNotNone(row)
            self.assertEqual(row["version"], 1)

            self.assertTrue(local_db.try_acquire_polling_lease("instance-a", ttl_seconds=30))
            self.assertFalse(local_db.try_acquire_polling_lease("instance-b", ttl_seconds=30))
            local_db.release_polling_lease("instance-a")
            self.assertTrue(local_db.try_acquire_polling_lease("instance-b", ttl_seconds=30))
            local_db.close()

        old_port = os.environ.get("PORT")
        old_web = os.environ.get("WEBAPP_URL")
        old_render_url = os.environ.get("RENDER_EXTERNAL_URL")
        old_req_pg = os.environ.get("REQUIRE_POSTGRES")
        try:
            os.environ["PORT"] = "10000"
            os.environ["WEBAPP_URL"] = "kohli-otp-panel.onrender.com"
            os.environ["REQUIRE_POSTGRES"] = "true"
            cfg = get_settings()
            self.assertEqual(cfg.miniapp_host, "0.0.0.0")
            self.assertEqual(cfg.miniapp_port, 10000)
            self.assertEqual(cfg.webapp_url, "https://kohli-otp-panel.onrender.com")
            self.assertTrue(cfg.is_https_webapp)
            self.assertTrue(cfg.require_postgres)

            os.environ.pop("WEBAPP_URL", None)
            os.environ["RENDER_EXTERNAL_URL"] = "https://kohli-otp-panel.onrender.com"
            cfg2 = get_settings()
            self.assertEqual(cfg2.webapp_url, "https://kohli-otp-panel.onrender.com")
        finally:
            if old_port is None:
                os.environ.pop("PORT", None)
            else:
                os.environ["PORT"] = old_port
            if old_web is None:
                os.environ.pop("WEBAPP_URL", None)
            else:
                os.environ["WEBAPP_URL"] = old_web
            if old_render_url is None:
                os.environ.pop("RENDER_EXTERNAL_URL", None)
            else:
                os.environ["RENDER_EXTERNAL_URL"] = old_render_url
            if old_req_pg is None:
                os.environ.pop("REQUIRE_POSTGRES", None)
            else:
                os.environ["REQUIRE_POSTGRES"] = old_req_pg


class TestMiniAppAPI(AioHTTPTestCase):
    async def get_application(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        root = Path(self.tmpdir.name)
        atomic_write_json(root / "bot_users.json", [8912420883, 2002])
        atomic_write_json(
            root / "referrals.json",
            {
                "2002": {
                    "access_expires_at": time.time() + 7200,
                    "referrals": [3003],
                    "referred_by": None,
                    "referral_count": 1,
                }
            },
        )
        atomic_write_json(root / "force_join_channels.json", [])
        atomic_write_json(root / "maintenance_mode.json", {"enabled": False})
        atomic_write_json(root / "captcha_state.json", {"enabled": True})
        atomic_write_json(root / "global_firebases.json", [{"url": "https://demo.firebaseio.com", "tag": "FB1"}])
        atomic_write_json(
            root / "global_devices_cache.json",
            {
                "devices": {
                    "FB1|raw_unconsented": {
                        "name": "HiddenUnconsented",
                        "phone": "9876543210",
                        "online": True,
                        "fb_tag": "FB1",
                        "real_cid": "raw_unconsented",
                        "raw": {"battery": 88, "network": "Jio"},
                    }
                },
                "online_count": 1,
                "raw_online_count": 1,
                "offline_count": 0,
                "per_fb": {"FB1": {"online": 1, "offline": 0}},
                "updated_at": "2026-12-06 10:00:00",
            },
        )

        self.settings = Settings(
            bot_token=TEST_BOT_TOKEN,
            admin_ids=[8912420883],
            webapp_url="https://example.trycloudflare.com",
            database_url="",
            miniapp_host="127.0.0.1",
            miniapp_port=8080,
            session_ttl_seconds=3600,
            init_data_max_age_seconds=600,
            db_path=root / "kohli_test.db",
            data_dir=root,
            referral_hours=3,
            allowed_origins=[],
            welcome_image_url="",
        )
        self.db = KohliDatabase(self.settings.db_path, data_dir=root, admin_ids=self.settings.admin_ids)
        return create_app(settings=self.settings, db=self.db, frontend_dir=PROJECT_ROOT / "frontend")

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.db.close()
        self.tmpdir.cleanup()

    async def _login(self, user_id: int, first_name: str = "User") -> str:
        init_data = build_signed_init_data({"id": user_id, "first_name": first_name, "username": f"u{user_id}"})
        resp = await self.client.post("/api/auth/telegram", json={"initData": init_data})
        self.assertEqual(resp.status, 200)
        body = await resp.json()
        self.assertTrue(body["ok"])
        return body["token"]

    async def test_full_end_to_end_flows(self):
        # 1. Health & static frontend
        health = await self.client.get("/api/health")
        self.assertEqual(health.status, 200)
        index = await self.client.get("/")
        self.assertEqual(index.status, 200)

        # 2. Regular user login, dashboard & statistics
        user_token = await self._login(2002, "Regular")
        auth_hdr = {"Authorization": f"Bearer {user_token}"}
        dash = await self.client.get("/api/dashboard", headers=auth_hdr)
        self.assertEqual(dash.status, 200)
        dash_data = await dash.json()
        self.assertEqual(dash_data["user"]["referral_count"], 1)
        self.assertEqual(dash_data["stats"]["consented_total"], 0)  # Unconsented Firebase device hidden

        stats = await self.client.get("/api/stats", headers=auth_hdr)
        self.assertEqual(stats.status, 200)
        stats_data = await stats.json()
        self.assertIn("FB1", stats_data["device_stats"]["per_fb"])

        # 3. Consent-required device enrollment
        bad_enroll = await self.client.post(
            "/api/devices/enroll",
            headers=auth_hdr,
            json={"device_id": "d1", "name": "TestPhone", "consent_granted": False},
        )
        self.assertEqual(bad_enroll.status, 422)

        for dev_id, name, battery, online in [
            ("d1", "Pixel Test", "92%", True),
            ("d2", "Alpha Device", "45%", False),
        ]:
            ok_enroll = await self.client.post(
                "/api/devices/enroll",
                headers=auth_hdr,
                json={
                    "device_id": dev_id,
                    "panel_tag": "FB1",
                    "name": name,
                    "battery": battery,
                    "online": online,
                    "consent_granted": True,
                    "consent_note": "Owner consented",
                },
            )
            self.assertEqual(ok_enroll.status, 201)

        # 4. Search, filter, sort, details
        devs = await self.client.get("/api/devices?search=Pixel&status=online", headers=auth_hdr)
        self.assertEqual(devs.status, 200)
        devs_data = await devs.json()
        self.assertEqual(devs_data["total"], 1)

        sorted_devs = await self.client.get("/api/devices?sort=name&order=asc", headers=auth_hdr)
        self.assertEqual((await sorted_devs.json())["devices"][0]["name"], "Alpha Device")

        detail = await self.client.get("/api/devices/FB1%7Cd1", headers=auth_hdr)
        self.assertEqual(detail.status, 200)

        # Non-admin blocked from admin endpoints
        self.assertEqual((await self.client.get("/api/devices/candidates", headers=auth_hdr)).status, 403)
        self.assertEqual(
            (await self.client.post("/api/admin/gift", headers=auth_hdr, json={"target": "2002", "hours": 2})).status,
            403,
        )

        # 5. Settings, profile, notifications, activity
        put_set = await self.client.put(
            "/api/settings",
            headers=auth_hdr,
            json={"settings": {"auto_refresh_sec": 45, "compact_cards": True}},
        )
        self.assertEqual(put_set.status, 200)
        self.assertEqual((await put_set.json())["settings"]["auto_refresh_sec"], 45)

        prof = await self.client.get("/api/profile", headers=auth_hdr)
        self.assertEqual(prof.status, 200)

        notifs = await self.client.get("/api/notifications", headers=auth_hdr)
        self.assertEqual(notifs.status, 200)
        self.assertGreaterEqual((await notifs.json())["unread_count"], 1)

        mark_all = await self.client.post("/api/notifications/read", headers=auth_hdr, json={"all": True})
        self.assertEqual((await mark_all.json())["unread_count"], 0)

        act = await self.client.get("/api/activity", headers=auth_hdr)
        self.assertEqual(act.status, 200)

        # 6. Admin candidates, gift, maintenance mode enforcement
        admin_token = await self._login(8912420883, "Admin")
        admin_hdr = {"Authorization": f"Bearer {admin_token}"}
        cands = await self.client.get("/api/devices/candidates", headers=admin_hdr)
        self.assertEqual(cands.status, 200)
        self.assertEqual(len((await cands.json())["candidates"]), 1)

        gift = await self.client.post(
            "/api/admin/gift",
            headers=admin_hdr,
            json={"target": "2002", "hours": 4},
        )
        self.assertEqual(gift.status, 200)

        maint_on = await self.client.put(
            "/api/settings",
            headers=admin_hdr,
            json={"admin_controls": {"maintenance_mode": True}},
        )
        self.assertEqual(maint_on.status, 200)
        self.assertEqual((await self.client.get("/api/dashboard", headers=auth_hdr)).status, 403)
        await self.client.put(
            "/api/settings",
            headers=admin_hdr,
            json={"admin_controls": {"maintenance_mode": False}},
        )

        # 7. Consent revoke & logout revocation
        revoke = await self.client.patch(
            "/api/devices/FB1%7Cd1/consent",
            headers=auth_hdr,
            json={"consent_granted": False},
        )
        self.assertEqual(revoke.status, 200)
        self.assertEqual((await self.client.get("/api/devices/FB1%7Cd1", headers=auth_hdr)).status, 404)

        logout = await self.client.post("/api/auth/logout", headers=auth_hdr)
        self.assertEqual(logout.status, 200)
        self.assertEqual((await self.client.get("/api/dashboard", headers=auth_hdr)).status, 401)


class TestCombinedRunner(unittest.IsolatedAsyncioTestCase):
    async def test_combined_web_and_bot_with_crash_isolation_and_graceful_stop(self):
        import asyncio
        import socket as py_socket
        import aiohttp
        from backend.runner import run_combined_service

        with py_socket.socket(py_socket.AF_INET, py_socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            free_port = s.getsockname()[1]

        with tempfile.TemporaryDirectory() as tmp:
            old_env = {k: os.environ.get(k) for k in ("DATA_DIR", "DB_PATH", "BOT_TOKEN", "WEBAPP_URL")}
            try:
                os.environ["DATA_DIR"] = tmp
                os.environ["DB_PATH"] = str(Path(tmp) / "combined.db")
                os.environ["BOT_TOKEN"] = TEST_BOT_TOKEN
                os.environ["WEBAPP_URL"] = "https://kohli-otp-panel.onrender.com"

                cfg = Settings(
                    bot_token=TEST_BOT_TOKEN,
                    admin_ids=[8912420883],
                    webapp_url="https://kohli-otp-panel.onrender.com",
                    database_url="",
                    miniapp_host="127.0.0.1",
                    miniapp_port=free_port,
                    session_ttl_seconds=3600,
                    init_data_max_age_seconds=600,
                    db_path=Path(tmp) / "combined.db",
                    data_dir=Path(tmp),
                    referral_hours=3,
                    allowed_origins=[],
                    welcome_image_url="",
                    require_postgres=False,
                )

                stop_event = asyncio.Event()
                lifecycle_events: list[str] = []
                attempts = 0

                class DummyUpdater:
                    running = True

                class DummyApp:
                    updater = DummyUpdater()

                async def fake_start(app, *, error_callback=None):
                    nonlocal attempts
                    attempts += 1
                    lifecycle_events.append(f"start_{attempts}")
                    if attempts == 1:
                        raise RuntimeError("Simulated transient Telegram failure")

                async def fake_stop(app, *, close_db=False):
                    lifecycle_events.append("stop")

                def fake_build(*, token=None, close_db_on_shutdown=False):
                    lifecycle_events.append("build")
                    return DummyApp()

                runner_task = asyncio.create_task(
                    run_combined_service(
                        settings=cfg,
                        enable_signal_handlers=False,
                        external_stop_event=stop_event,
                        port_override=free_port,
                        start_bot_fn=fake_start,
                        stop_bot_fn=fake_stop,
                        build_bot_fn=fake_build,
                    )
                )

                try:
                    # Wait briefly for HTTP server to come up immediately even if bot fails once
                    async with aiohttp.ClientSession() as client:
                        health_data = None
                        for _ in range(30):
                            try:
                                async with client.get(f"http://127.0.0.1:{free_port}/api/health") as resp:
                                    if resp.status == 200:
                                        health_data = await resp.json()
                                        break
                            except aiohttp.ClientError:
                                await asyncio.sleep(0.1)
                        self.assertIsNotNone(health_data)
                        self.assertTrue(health_data["ok"])
                        self.assertEqual(health_data["mode"], "combined")

                        # Wait for supervisor backoff retry to reach second attempt (bot_running=True)
                        for _ in range(70):
                            async with client.get(f"http://127.0.0.1:{free_port}/api/health") as resp:
                                health_data = await resp.json()
                                if health_data.get("bot_running"):
                                    break
                            await asyncio.sleep(0.1)
                        self.assertTrue(health_data["bot_running"])
                        self.assertEqual(health_data["bot_status"], "polling")
                finally:
                    stop_event.set()
                    await asyncio.wait_for(runner_task, timeout=10.0)

                self.assertIn("start_1", lifecycle_events)
                self.assertIn("start_2", lifecycle_events)
                self.assertIn("stop", lifecycle_events)
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


class TestPremiumEmojiIds(unittest.TestCase):
    def test_owner_pool_and_helpers(self):
        from config.premium_emoji_ids import (
            OWNER_CUSTOM_EMOJI_POOL,
            PREMIUM_EMOJI_IDS,
            is_valid_emoji_id,
            strip_tg_emoji_tags,
            tg_emoji,
        )

        self.assertEqual(len(OWNER_CUSTOM_EMOJI_POOL), 50)
        self.assertEqual(len(set(OWNER_CUSTOM_EMOJI_POOL)), 50)
        self.assertEqual(len(PREMIUM_EMOJI_IDS), 50)
        for eid in OWNER_CUSTOM_EMOJI_POOL:
            self.assertTrue(is_valid_emoji_id(eid))
        self.assertFalse(is_valid_emoji_id("abc"))
        self.assertFalse(is_valid_emoji_id("123"))

        rendered = tg_emoji("KEY_LOGIN", fallback="*")
        self.assertIn("<tg-emoji emoji-id=", rendered)
        self.assertEqual(strip_tg_emoji_tags(rendered), "*")


class TestFirebaseSyncAndDevices(unittest.IsolatedAsyncioTestCase):
    async def test_sync_retries_dedup_and_preserves_phoneless_devices(self):
        from unittest.mock import patch
        import aiohttp
        from backend.firebase_sync import normalize_firebase_url, refresh_firebase_metadata

        self.assertEqual(
            normalize_firebase_url("https://demo-app.firebaseio.com/.json"),
            "https://demo-app.firebaseio.com",
        )

        calls = {"count": 0}

        class FakeResp:
            status = 200

            def __init__(self, payload: dict):
                self._payload = payload

            async def json(self, content_type=None):
                return self._payload

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        def fake_get(self_session, url, *args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise aiohttp.ClientError("transient network hiccup")
            return FakeResp(
                {
                    "dev_no_phone": {
                        "deviceName": "Xiaomi Poco",
                        "online": True,
                        "battery": 84,
                        "network": "WiFi",
                        "messages": [{"body": "OTP 999999 should NEVER be stored"}],
                    },
                    "dev_with_phone": {
                        "model": "Pixel 8",
                        "mob": "+919876543210",
                        "status": "online",
                        "otp": "123456",
                    },
                }
            )

        with patch("backend.firebase_sync.FB_RETRY_BACKOFF", 0.01), patch.object(
            aiohttp.ClientSession, "get", new=fake_get
        ):
            result = await refresh_firebase_metadata(
                [
                    {"url": "https://demo-app.firebaseio.com", "tag": "FB1"},
                    {"url": "https://demo-app.firebaseio.com/", "tag": "FB1_DUP"},
                ]
            )

        self.assertEqual(calls["count"], 2)  # 1 failed + 1 retry succeeded; duplicate URL skipped
        self.assertEqual(result["online_count"], 2)
        self.assertIn("FB1|dev_no_phone", result["devices"])
        self.assertIn("FB1|dev_with_phone", result["devices"])
        dev1 = result["devices"]["FB1|dev_no_phone"]
        self.assertTrue(dev1["online"])
        self.assertEqual(dev1["phone"], "")
        self.assertNotIn("messages", dev1["raw"])
        self.assertNotIn("otp", result["devices"]["FB1|dev_with_phone"]["raw"])


class TestUpgradedFeaturesAPI(AioHTTPTestCase):
    async def get_application(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        root = Path(self.tmpdir.name)
        atomic_write_json(root / "bot_users.json", [8912420883, 2002])
        atomic_write_json(
            root / "referrals.json",
            {
                "2002": {
                    "access_expires_at": time.time() + 7200,
                    "referrals": [],
                    "referred_by": None,
                    "referral_count": 0,
                }
            },
        )
        atomic_write_json(root / "force_join_channels.json", [])
        atomic_write_json(root / "maintenance_mode.json", {"enabled": False})
        atomic_write_json(root / "captcha_state.json", {"enabled": True})
        atomic_write_json(root / "global_firebases.json", [{"url": "https://demo.firebaseio.com", "tag": "FB1"}])
        atomic_write_json(
            root / "global_devices_cache.json",
            {
                "devices": {
                    "FB1|phoneless_live": {
                        "name": "OnePlus Nord",
                        "phone": "",
                        "online": True,
                        "fb_tag": "FB1",
                        "real_cid": "phoneless_live",
                        "raw": {"battery": "91%", "network": "WiFi", "online": True},
                    }
                },
                "online_count": 1,
                "raw_online_count": 1,
                "offline_count": 0,
                "per_fb": {"FB1": {"online": 1, "offline": 0}},
                "updated_at": "2026-12-06 10:00:00",
            },
        )
        self.settings = Settings(
            bot_token=TEST_BOT_TOKEN,
            admin_ids=[8912420883],
            webapp_url="https://example.trycloudflare.com",
            database_url="",
            miniapp_host="127.0.0.1",
            miniapp_port=8080,
            session_ttl_seconds=3600,
            init_data_max_age_seconds=600,
            db_path=root / "upgrade_test.db",
            data_dir=root,
            referral_hours=3,
            allowed_origins=[],
            welcome_image_url="",
        )
        self.db = KohliDatabase(self.settings.db_path, data_dir=root, admin_ids=self.settings.admin_ids)
        return create_app(settings=self.settings, db=self.db, frontend_dir=PROJECT_ROOT / "frontend")

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.db.close()
        self.tmpdir.cleanup()

    async def test_bot_login_key_heartbeat_and_admin_controls(self):
        # 1. Bot-issued single-use login key
        key_rec = self.db.create_login_key(2002, ttl_seconds=300)
        key_login = await self.client.post("/api/auth/bot-key", json={"key": key_rec["key"]})
        self.assertEqual(key_login.status, 200)
        user_token = (await key_login.json())["token"]
        user_hdr = {"Authorization": f"Bearer {user_token}"}

        # Reusing single-use key must fail
        reuse = await self.client.post("/api/auth/bot-key", json={"key": key_rec["key"]})
        self.assertEqual(reuse.status, 401)

        # 2. Device enrollment issues unique device_uid & one-time heartbeat_token
        enroll = await self.client.post(
            "/api/devices/enroll",
            headers=user_hdr,
            json={
                "device_id": "hb-dev-1",
                "panel_tag": "FB1",
                "name": "Galaxy A55",
                "battery": "70%",
                "online": False,
                "consent_granted": True,
            },
        )
        self.assertEqual(enroll.status, 201)
        enroll_data = await enroll.json()
        dev_uid = enroll_data["device"]["device_uid"]
        hb_token = enroll_data["device"]["heartbeat_token"]
        self.assertTrue(dev_uid.startswith("DEV-"))
        self.assertTrue(hb_token.startswith("HB-"))

        # Invalid heartbeat token rejected
        bad_hb = await self.client.post(
            "/api/devices/heartbeat",
            json={"device_uid": dev_uid, "heartbeat_token": "HB-WRONG"},
        )
        self.assertEqual(bad_hb.status, 401)

        # Valid heartbeat switches device ONLINE and updates battery
        good_hb = await self.client.post(
            "/api/devices/heartbeat",
            json={"device_uid": dev_uid, "heartbeat_token": hb_token, "battery": "95%"},
        )
        self.assertEqual(good_hb.status, 200)
        good_hb_data = await good_hb.json()
        self.assertTrue(good_hb_data["device"]["online"])
        self.assertEqual(good_hb_data["device"]["battery"], "95%")

        # Simulate stale heartbeat past threshold -> automatic OFFLINE
        with self.db._lock:
            self.db._exec(
                "UPDATE enrolled_devices SET last_heartbeat_epoch = ?, online_threshold_sec = 60 WHERE device_uid = ?",
                (time.time() - 120, dev_uid),
            )
        devs_after_timeout = await (await self.client.get("/api/devices", headers=user_hdr)).json()
        matched = [d for d in devs_after_timeout["devices"] if d["device_uid"] == dev_uid]
        self.assertEqual(len(matched), 1)
        self.assertFalse(matched[0]["online"])

        # 3. Non-admin blocked from admin endpoints
        for path in ("/api/admin/overview", "/api/admin/users", "/api/admin/channels", "/api/admin/audit-logs"):
            self.assertEqual((await self.client.get(path, headers=user_hdr)).status, 403)

        # 4. Admin session & full Admin Panel API flows
        admin_key = self.db.create_login_key(8912420883, ttl_seconds=300)
        adm_login = await self.client.post("/api/auth/bot-key", json={"key": admin_key["key"]})
        self.assertEqual(adm_login.status, 200)
        adm_hdr = {"Authorization": f"Bearer {(await adm_login.json())['token']}"}

        # Admin approves Firebase devices consent -> phoneless device becomes visible & online
        approve_fb = await self.client.post(
            "/api/admin/devices/approve-firebase",
            headers=adm_hdr,
            json={"device_keys": ["FB1|phoneless_live"], "consent_confirmed": True, "consent_scope": "shared_pool"},
        )
        self.assertEqual(approve_fb.status, 200)
        self.assertEqual((await approve_fb.json())["enrolled_count"], 1)
        dev_list = await (await self.client.get("/api/admin/devices", headers=adm_hdr)).json()
        self.assertTrue(any(d["device_key"] == "FB1|phoneless_live" and d["online"] for d in dev_list["devices"]))

        # Public & Private Channels + Default override + private invite link masking
        ch_pub = await self.client.post(
            "/api/admin/channels",
            headers=adm_hdr,
            json={"chat_id": "@kohli_public_ch", "title": "Public Ch", "is_default": True},
        )
        self.assertEqual(ch_pub.status, 201)

        ch_priv = await self.client.post(
            "/api/admin/channels",
            headers=adm_hdr,
            json={
                "chat_id": "-100999888777",
                "title": "Private VIP",
                "invite_link": "https://t.me/+SecretPrivateInviteXYZ",
                "is_default": True,
            },
        )
        self.assertEqual(ch_priv.status, 201)
        priv_ch_id = (await ch_priv.json())["channel"]["id"]

        # Admin sees full invite link; regular user /api/profile has private link masked
        adm_channels = await (await self.client.get("/api/admin/channels", headers=adm_hdr)).json()
        self.assertEqual(len(adm_channels["channels"]), 2)
        priv_row = [c for c in adm_channels["channels"] if c["id"] == priv_ch_id][0]
        self.assertTrue(priv_row["is_default"])
        self.assertEqual(priv_row["invite_link"], "https://t.me/+SecretPrivateInviteXYZ")

        prof = await (await self.client.get("/api/profile", headers=user_hdr)).json()
        priv_prof = [c for c in prof["required_channels"] if c["id"] == priv_ch_id][0]
        self.assertTrue(priv_prof["invite_link_masked"])
        self.assertNotIn("SecretPrivateInviteXYZ", priv_prof.get("invite_link", ""))

        # Promote & demote user role
        promote = await self.client.patch(
            "/api/admin/users/2002/role",
            headers=adm_hdr,
            json={"role": "admin"},
        )
        self.assertEqual(promote.status, 200)
        self.assertEqual((await self.client.get("/api/admin/overview", headers=user_hdr)).status, 200)
        await self.client.patch("/api/admin/users/2002/role", headers=adm_hdr, json={"role": "user"})
        self.assertEqual((await self.client.get("/api/admin/overview", headers=user_hdr)).status, 403)

        # Audit logs, health, config, firebases, and device deletion
        audits = await (await self.client.get("/api/admin/audit-logs", headers=adm_hdr)).json()
        self.assertGreaterEqual(len(audits["audit_logs"]), 3)

        adm_health = await self.client.get("/api/admin/health", headers=adm_hdr)
        self.assertEqual(adm_health.status, 200)
        self.assertTrue((await adm_health.json())["ok"])

        cfg_put = await self.client.put(
            "/api/admin/config",
            headers=adm_hdr,
            json={"online_threshold_sec": 240, "captcha_enabled": False},
        )
        self.assertEqual(cfg_put.status, 200)

        fbs = await (await self.client.get("/api/admin/firebases", headers=adm_hdr)).json()
        self.assertEqual(len(fbs["firebases"]), 1)

        del_dev = await self.client.delete("/api/admin/devices/FB1%7Cphoneless_live", headers=adm_hdr)
        self.assertEqual(del_dev.status, 200)

        del_ch = await self.client.delete(f"/api/admin/channels/{priv_ch_id}", headers=adm_hdr)
        self.assertEqual(del_ch.status, 200)

        # Static luxury banner artwork assets served cleanly
        for asset in ("welcome-banner.jpg", "devices-banner.jpg", "login-hero.png", "admin-banner.png"):
            ares = await self.client.get(f"/assets/{asset}")
            self.assertEqual(ares.status, 200, f"Asset /assets/{asset} failed to load")

        # Firebase URLs remain strictly hidden from regular users
        user_dash_txt = await (await self.client.get("/api/dashboard", headers=user_hdr)).text()
        user_devs_txt = await (await self.client.get("/api/devices", headers=user_hdr)).text()
        self.assertNotIn("firebaseio.com", user_dash_txt)
        self.assertNotIn("firebaseio.com", user_devs_txt)

        # Only Admin can issue login keys via /api/auth/issue-key
        self.assertEqual((await self.client.post("/api/auth/issue-key", headers=user_hdr)).status, 403)
        issued_desktop = await self.client.post("/api/auth/issue-key", headers=adm_hdr, json={"user_id": 2002})
        self.assertEqual(issued_desktop.status, 200)
        desktop_key = (await issued_desktop.json())["login_key"]["key"]
        self.assertTrue(desktop_key.startswith("KOT-"))
        self.assertEqual((await self.client.post("/api/auth/bot-key", json={"key": desktop_key})).status, 403)

        # Remove remaining public channel -> user 2002 signs in with admin-issued key
        adm_chs_left = await (await self.client.get("/api/admin/channels", headers=adm_hdr)).json()
        for ch_left in adm_chs_left["channels"]:
            await self.client.delete(f"/api/admin/channels/{ch_left['id']}", headers=adm_hdr)
        issued_desktop2 = await self.client.post("/api/auth/issue-key", headers=adm_hdr, json={"user_id": 2002})
        desktop_key2 = (await issued_desktop2.json())["login_key"]["key"]
        self.assertEqual((await self.client.post("/api/auth/bot-key", json={"key": desktop_key2})).status, 200)

        # Admin broadcast announcement visible in user notifications
        bc_bad = await self.client.post("/api/admin/broadcast", headers=user_hdr, json={"message": "Blocked"})
        self.assertEqual(bc_bad.status, 403)
        bc_ok = await self.client.post(
            "/api/admin/broadcast",
            headers=adm_hdr,
            json={"title": "Upgrade Live", "message": "New panel features online", "category": "success"},
        )
        self.assertEqual(bc_ok.status, 201)
        notifs_after_bc = await (await self.client.get("/api/notifications", headers=user_hdr)).json()
        self.assertTrue(any(n["title"] == "Upgrade Live" for n in notifs_after_bc["notifications"]))

        # Admin revoke gifted/active access (single user & all non-admins)
        self.assertEqual((await self.client.post("/api/admin/revoke-access", headers=user_hdr, json={"target": "2002"})).status, 403)
        rev_one = await self.client.post("/api/admin/revoke-access", headers=adm_hdr, json={"target": "2002"})
        self.assertEqual(rev_one.status, 200)
        self.assertEqual(self.db.get_user(2002)["access_expires_at"], 0.0)

        await self.client.post("/api/admin/gift", headers=adm_hdr, json={"target": "2002", "hours": 6})
        self.assertGreater(self.db.get_user(2002)["access_expires_at"], time.time())
        rev_all = await self.client.post("/api/admin/revoke-access", headers=adm_hdr, json={"target": "all"})
        self.assertEqual(rev_all.status, 200)
        self.assertEqual((await rev_all.json())["revoked_count"], 1)
        self.assertEqual(self.db.get_user(2002)["access_expires_at"], 0.0)

        # Admin manual Firebase sync trigger (with mocked async refresh)
        from unittest.mock import AsyncMock as _AsyncMock, patch as _patch
        with _patch("backend.server.refresh_firebase_metadata", new=_AsyncMock(return_value={
            "devices": {}, "online_count": 0, "raw_online_count": 0, "offline_count": 0, "per_fb": {}, "updated_at": "2026-12-06 19:20:00"
        })):
            fb_sync = await self.client.post("/api/admin/firebases/sync", headers=adm_hdr)
            self.assertEqual(fb_sync.status, 200)
            self.assertEqual((await fb_sync.json())["panels_count"], 1)

        # Phone-only device filter (?has_phone=true and admin only_phone_devices toggle)
        await self.client.post(
            "/api/devices/enroll",
            headers=user_hdr,
            json={"device_id": "with-num-1", "panel_tag": "FB1", "name": "SIM Phone", "phone": "9876543210", "consent_granted": True},
        )
        all_devs_res = await (await self.client.get("/api/devices", headers=user_hdr)).json()
        num_devs_res = await (await self.client.get("/api/devices?has_phone=true", headers=user_hdr)).json()
        self.assertEqual(all_devs_res["total"], 2)  # hb-dev-1 + with-num-1
        self.assertEqual(num_devs_res["total"], 1)
        self.assertEqual(num_devs_res["devices"][0]["phone"], "9876543210")

        # Enable global only_phone_devices -> default /api/devices returns only devices with phone
        await self.client.put("/api/admin/config", headers=adm_hdr, json={"only_phone_devices": True})
        def_num_res = await (await self.client.get("/api/devices", headers=user_hdr)).json()
        self.assertEqual(def_num_res["total"], 1)
        await self.client.put("/api/admin/config", headers=adm_hdr, json={"only_phone_devices": False})

        # Configurable per-referral hours & Unlimited access grant + revoke
        cfg_ref = await self.client.put("/api/admin/config", headers=adm_hdr, json={"referral_hours": 12.5})
        self.assertEqual(cfg_ref.status, 200)
        self.assertEqual((await cfg_ref.json())["config"]["referral_hours"], 12.5)
        dash_after_ref = await (await self.client.get("/api/dashboard", headers=user_hdr)).json()
        self.assertEqual(dash_after_ref["referral_hours"], 12.5)
        self.assertIn("sync_ms", dash_after_ref["stats"])
        self.assertIn("avg_battery", dash_after_ref["stats"])
        self.assertIn("events_count", dash_after_ref["stats"])
        self.assertIsInstance(dash_after_ref.get("devices_preview"), list)
        self.assertGreater(dash_after_ref["stats"]["avg_battery"], 0)

        unlim = await self.client.post("/api/admin/gift", headers=adm_hdr, json={"target": "2002", "unlimited": True})
        self.assertEqual(unlim.status, 200)
        self.assertTrue((await unlim.json())["unlimited"])
        self.assertTrue(self.db.get_user(2002)["is_unlimited"])
        await self.client.post("/api/admin/revoke-access", headers=adm_hdr, json={"target": "2002"})
        self.assertFalse(self.db.get_user(2002)["is_unlimited"])


if __name__ == "__main__":
    unittest.main()
