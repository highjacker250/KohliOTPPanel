# KOHLI OTP BOT + TELEGRAM MINI APP — Termux & HTTPS Deployment Guide

## 1. Project Layout

All project files live inside `/storage/emulated/0/KohliOTPPanel/`:

- `hellootp(1).py` — Existing Telegram bot (updated with `OPEN PANEL` `WebAppInfo` button, env-based secrets, and shared SQLite synchronization).
- `hellootp(1).py.bak` — Automatic backup of the original bot source file.
- `config/` — `.env.example` and `settings.py` environment loader.
- `database/` — Shared SQLite WAL database (`kohli_otp.db`) + legacy JSON sync bridge.
- `backend/` — `aiohttp` REST API, Telegram `initData` HMAC-SHA256 validation, session manager, and Firebase metadata sync.
- `frontend/` — Mobile-first **KOHLI OTP PANEL** Mini App UI (`index.html`, `styles.css`, `app.js`).
- `tests/` — Automated unit and API integration tests (`test_kohli_panel.py`).

---

## 2. Security Prerequisites

1. **Rotate the previously hardcoded bot token** in `@BotFather` (`/revoke` or `/token`) if that token was ever shared or committed.
2. Create your runtime environment file:
   ```bash
   cd /storage/emulated/0/KohliOTPPanel
   cp config/.env.example config/.env
   ```
3. Edit `config/.env` and set:
   - `BOT_TOKEN=<your_telegram_bot_token>`
   - `ADMIN_IDS=<comma_separated_telegram_user_ids>`
   - `WEBAPP_URL=https://<your-public-https-domain>`
   - `MINIAPP_HOST=0.0.0.0`
   - `MINIAPP_PORT=8080`

Never put `BOT_TOKEN` in any file under `frontend/`.

---

## 3. Termux Installation (Android)

```bash
pkg update && pkg upgrade -y
pkg install -y python git openssl
cd /storage/emulated/0/KohliOTPPanel
pip install -r requirements.txt
```

> **Termux storage note:** If Termux cannot access `/storage/emulated/0/`, run `termux-setup-storage` once and grant storage permission.

---

## 4. Running the System

You need two processes (or two Termux sessions / `tmux` panes):

### Terminal 1 — Start the Mini App Backend + Frontend Server
```bash
cd /storage/emulated/0/KohliOTPPanel
python -m backend.server
```
This starts the API and serves `frontend/` on `http://0.0.0.0:8080`.
Verify locally:
```bash
python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/api/health').read().decode())"
```

### Terminal 2 — Expose Public HTTPS URL (Required by Telegram Mini Apps)
Telegram requires an **HTTPS** URL for `WebAppInfo` buttons.

#### Option A: Cloudflare Quick Tunnel (Recommended, No Account Needed)
```bash
pkg install -y cloudflared
cloudflared tunnel --url http://127.0.0.1:8080
```
Copy the printed `https://xxxx.trycloudflare.com` URL into `config/.env` as:
```env
WEBAPP_URL=https://xxxx.trycloudflare.com
```

#### Option B: Named Cloudflare Tunnel / Reverse Proxy / VPS
Point your HTTPS domain (e.g. `https://panel.yourdomain.com`) to port `8080` via Nginx/Caddy/Cloudflare Tunnel with valid TLS.

### Terminal 3 — Start the Existing Telegram Bot
After updating `WEBAPP_URL` in `config/.env`:
```bash
cd /storage/emulated/0/KohliOTPPanel
python "hellootp(1).py"
```

---

## 5. Telegram Bot & Mini App Configuration (`@BotFather`)

1. Open `@BotFather` in Telegram → `/mybots` → select your bot.
2. **Bot Settings → Menu Button → Configure Menu Button**:
   - Set URL to your `WEBAPP_URL` (e.g. `https://xxxx.trycloudflare.com`)
   - Set button text to `Open Panel`
3. Users can also tap **`🚀 OPEN PANEL`** directly inside `/start`, `/panel`, or `/admin`.

---

## 6. Running Automated Tests

```bash
cd /storage/emulated/0/KohliOTPPanel
python -m unittest discover -s tests -v
```
