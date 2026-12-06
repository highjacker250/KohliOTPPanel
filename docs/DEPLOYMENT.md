# KOHLI OTP BOT + TELEGRAM MINI APP — Deployment Guide

## 1. Project Architecture & Persistence

All project files live inside `/storage/emulated/0/KohliOTPPanel/`:

- `hellootp(1).py` — Existing Telegram bot (`open_panel_button` `WebAppInfo`, `/panel`, `/start`, `/admin`, env-based secrets, shared DB sync).
- `hellootp(1).py.bak` — Backup of the original bot source file (ignored by git).
- `backend/` — `aiohttp` Mini App backend (`python -m backend.server`), binds `0.0.0.0` and uses `PORT` (Render) or `MINIAPP_PORT` (local).
- `database/` — Dual-backend persistence (`KohliDatabase`):
  - **Production (Render):** Uses PostgreSQL (`DATABASE_URL`) via `pg8000` so both the `web` service and `worker` bot share the exact same persistent database across deploys.
  - **Local / Termux:** Falls back to SQLite WAL (`DB_PATH`) when `DATABASE_URL` is unset.
- `frontend/` — Mobile-first **KOHLI OTP PANEL** Mini App UI (`index.html`, `styles.css`, `app.js`).
- `render.yaml` — Render Blueprint defining the managed PostgreSQL database, Python Web Service, and Telegram Bot Background Worker.

---

## 2. Production Deployment on Render (`https://github.com/highjacker250/KohliOTPPanel`)

### Why PostgreSQL Instead of SQLite on Render
Render `web` and `worker` services run in separate containers with ephemeral local disks, and a Render Persistent Disk can only attach to a single service. Using Render Managed PostgreSQL (`kohli-otp-db`) via `DATABASE_URL` ensures zero ephemeral data loss and real-time synchronization between the bot and Mini App.

### Step-by-Step Render Blueprint Setup
1. Push your code to `https://github.com/highjacker250/KohliOTPPanel` (`.gitignore` excludes `.env`, `config/.env`, `*.db`, `*.bak`, and runtime JSON files).
2. In the [Render Dashboard](https://dashboard.render.com/), click **New + → Blueprint**.
3. Connect repository `highjacker250/KohliOTPPanel` and select `render.yaml`.
4. Render will create:
   - **`kohli-otp-db`** — Managed PostgreSQL database (`plan: free`).
   - **`kohli-otp-panel`** — Python Web Service (`python -m backend.server`, health check `/api/health`).
   - **`kohli-otp-bot`** — Python Background Worker (`python "hellootp(1).py"`).
   > **Note on Render Plans:** Render requires a paid plan (e.g. `starter`) for `type: worker` services.
5. When prompted for `sync: false` environment variables on **both** `kohli-otp-panel` and `kohli-otp-bot`, set:
   - `BOT_TOKEN`: Your Telegram Bot Token from `@BotFather` (rotate any previously exposed token first).
   - `ADMIN_IDS`: Your Telegram numeric user ID(s), e.g. `8912420883`.
   - `WEBAPP_URL` (on `kohli-otp-panel`): Set to your public HTTPS URL (e.g. `https://kohli-otp-panel.onrender.com`). Because `kohli-otp-bot` mirrors `WEBAPP_URL` from `kohli-otp-panel` via `fromService.envVarKey`, setting `WEBAPP_URL` on `kohli-otp-panel` updates both services. On `kohli-otp-panel`, `config/settings.py` also falls back to Render's `RENDER_EXTERNAL_URL` automatically if `WEBAPP_URL` is blank.
   - `REQUIRE_POSTGRES=true` is enabled in `render.yaml` on both services so neither service can ever fall back to ephemeral SQLite in production.
6. Verify deployment health:
   - Open `https://<your-service>.onrender.com/api/health` and confirm:
     `"ok": true`, `"db_backend": "postgresql"`, `"bot_token_configured": true`, `"webapp_https_configured": true`.
7. Configure `@BotFather`:
   - `/mybots` → select your bot → **Bot Settings → Menu Button** → set URL to `https://<your-service>.onrender.com`.
   - Test `/start` and `/panel` in Telegram and tap **`🚀 OPEN PANEL`**.

---

## 3. Local Termux Installation & Run Commands (Android)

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

### Run Commands
1. **Terminal 1 — Mini App Backend + Frontend:**
   ```bash
   cd /storage/emulated/0/KohliOTPPanel
   python -m backend.server
   ```
   Verify health locally:
   ```bash
   python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/api/health').read().decode())"
   ```
2. **Terminal 2 — Public HTTPS Tunnel (for local testing with Telegram):**
   ```bash
   pkg install -y cloudflared
   cloudflared tunnel --url http://127.0.0.1:8080
   ```
   Copy the `https://xxxx.trycloudflare.com` URL into `WEBAPP_URL` in `config/.env`.
3. **Terminal 3 — Telegram Bot:**
   ```bash
   cd /storage/emulated/0/KohliOTPPanel
   python "hellootp(1).py"
   ```

---

## 4. Automated Test Suite

```bash
cd /storage/emulated/0/KohliOTPPanel
python -m unittest discover -s tests -v
```
