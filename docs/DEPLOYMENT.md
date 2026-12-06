# KOHLI OTP BOT + TELEGRAM MINI APP — Deployment Guide

## 1. Single-Service Architecture

All project files live inside `/storage/emulated/0/KohliOTPPanel/`:

- `backend/runner.py` — Unified `asyncio` entrypoint (`python -m backend.runner`) that runs **both** the `aiohttp` Mini App backend (`0.0.0.0:$PORT`) and the supervised Telegram bot from `hellootp(1).py` in **one Render Web Service**.
- `hellootp(1).py` — Existing Telegram bot (`build_application`, `start_bot_async`, `stop_bot_async`, `/start`, `/panel`, `/loginkey`, `/profile`, `/status`, `/help`, `/admin`, `OPEN PANEL` `WebAppInfo` button).
- `config/premium_emoji_ids.py` — Owner-configured Telegram custom emoji IDs (`<tg-emoji>` with safe fallback).
- `hellootp(1).py.bak` — Backup of the original bot source file (ignored by git).
- `backend/` — `aiohttp` REST API, Telegram `initData` HMAC + Bot Login Key authentication (`POST /api/auth/bot-key`), authenticated device heartbeat (`POST /api/devices/heartbeat`), Firebase metadata sync, full `/api/admin/*` endpoints, and `/api/health`.
- `database/` — `KohliDatabase`:
  - **Production (Render):** Uses PostgreSQL (`DATABASE_URL`) via `pg8000` with `REQUIRE_POSTGRES=true` (no SQLite fallback) and a `polling_locks` lease table to prevent duplicate bot polling during rolling deploys.
  - **Local / Termux:** Falls back to SQLite WAL (`DB_PATH`) when `DATABASE_URL` is unset.
- `frontend/` — Mobile-first **KOHLI OTP PANEL** Mini App UI (`index.html`, `styles.css`, `app.js`).
- `render.yaml` — Render Blueprint defining **one** Web Service (`kohli-otp-panel`) and one PostgreSQL database (`kohli-otp-db`).

---

## 2. Production Deployment on Render (Single Web Service)

1. Push your code to `https://github.com/highjacker250/KohliOTPPanel` (`.gitignore` excludes `.env`, `config/.env`, `*.db`, `*.bak`, and runtime JSON files).
2. In the [Render Dashboard](https://dashboard.render.com/), click **New + → Blueprint**.
3. Connect repository `highjacker250/KohliOTPPanel` and apply `render.yaml`.
4. Render creates:
   - **`kohli-otp-db`** — Managed PostgreSQL database (`plan: free`).
   - **`kohli-otp-panel`** — Single Python Web Service (`python -m backend.runner`, health check `/api/health`).
5. Set the `sync: false` environment variables on **`kohli-otp-panel`**:
   - `BOT_TOKEN`: Your Telegram Bot Token from `@BotFather` (rotate any previously exposed token first).
   - `ADMIN_IDS`: Your Telegram numeric user ID(s), e.g. `8912420883`.
   - `WEBAPP_URL`: Your public Render HTTPS URL (e.g. `https://kohli-otp-panel.onrender.com`). Note `config/settings.py` also falls back to Render's `RENDER_EXTERNAL_URL` automatically if `WEBAPP_URL` is blank.
   - `REQUIRE_POSTGRES=true` is already set in `render.yaml` so the service never falls back to ephemeral SQLite.
6. Verify deployment health at `https://<your-service>.onrender.com/api/health`:
   - Confirm `"ok": true`, `"mode": "combined"`, `"db_backend": "postgresql"`, `"bot_token_configured": true`, `"webapp_https_configured": true`, and `"bot_running": true`.
7. Configure `@BotFather`:
   - `/mybots` → select your bot → **Bot Settings → Menu Button** → set URL to `https://<your-service>.onrender.com`.
   - Test `/start`, `/panel`, and `/loginkey` in Telegram, tap **OPEN PANEL** (or sign in using the one-time Bot Login Key), and verify Admin Panel controls (Users, Devices & Firebase consent approval, Public/Private Channels, Audit Logs).

> **Render Free Tier Note:** Render Free Web Services spin down after ~15 minutes without inbound HTTP requests (which pauses bot polling until the next HTTP request wakes the service). For 24/7 uninterrupted bot polling on Render, upgrade `kohli-otp-panel` to a paid Web Service plan (e.g. `starter`).

---

## 3. Local Termux Run Commands (Android)

### Prerequisites & Dependencies
```bash
pkg update && pkg upgrade -y
pkg install -y python git openssl
cd /storage/emulated/0/KohliOTPPanel
pip install -r requirements.txt
```

### Environment Setup
```bash
cd /storage/emulated/0/KohliOTPPanel
cp config/.env.example config/.env
```
Edit `config/.env` and set `BOT_TOKEN`, `ADMIN_IDS`, and `WEBAPP_URL` (leave `DATABASE_URL` empty to use local SQLite at `database/kohli_otp.db`).

### Run Combined Service (Recommended — Single Process)
```bash
cd /storage/emulated/0/KohliOTPPanel
python -m backend.runner
```
Verify health locally:
```bash
python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/api/health').read().decode())"
```

### Optional HTTPS Tunnel for Local Telegram Testing
```bash
pkg install -y cloudflared
cloudflared tunnel --url http://127.0.0.1:8080
```
Set the printed `https://xxxx.trycloudflare.com` URL as `WEBAPP_URL` in `config/.env`, then restart `python -m backend.runner`.

---

## 4. Automated Test Suite

```bash
cd /storage/emulated/0/KohliOTPPanel
python -m unittest discover -s tests -v
```
