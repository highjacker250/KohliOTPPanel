(() => {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  const SESSION_KEY = "kohli_otp_session_token";

  const ICONS = {
    arrowLeft: '<path d="M19 12H5"/><path d="m12 19-7-7 7-7"/>',
    menu: '<line x1="4" x2="20" y1="6" y2="6"/><line x1="4" x2="20" y1="12" y2="12"/><line x1="4" x2="20" y1="18" y2="18"/>',
    x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    refresh: '<path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/><path d="M8 16H3v5"/>',
    bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
    home: '<path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
    barChart: '<line x1="12" x2="12" y1="20" y2="10"/><line x1="18" x2="18" y1="20" y2="4"/><line x1="6" x2="6" y1="20" y2="16"/>',
    smartphone: '<rect width="14" height="20" x="5" y="2" rx="2" ry="2"/><path d="M12 18h.01"/>',
    shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10"/>',
    activity: '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>',
    user: '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
    logOut: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" x2="9" y1="12" y2="12"/>',
    wifi: '<path d="M5 13a10 10 0 0 1 14 0"/><path d="M8.5 16.5a5 5 0 0 1 7 0"/><path d="M2 8.82a15 15 0 0 1 20 0"/><line x1="12" x2="12.01" y1="20" y2="20"/>',
    wifiOff: '<line x1="2" x2="22" y1="2" y2="22"/><path d="M8.5 16.5a5 5 0 0 1 7 0"/><path d="M2 8.82a15 15 0 0 1 4.17-2.65"/><path d="M10.66 5c4.01-.36 8.14.9 11.34 3.76"/><path d="M16.85 11.25a10 10 0 0 1 2.22 1.68"/><path d="M5 13a10 10 0 0 1 5.24-2.76"/><line x1="12" x2="12.01" y1="20" y2="20"/>',
    server: '<rect width="20" height="8" x="2" y="2" rx="2" ry="2"/><rect width="20" height="8" x="2" y="14" rx="2" ry="2"/><line x1="6" x2="6.01" y1="6" y2="6"/><line x1="6" x2="6.01" y1="18" y2="18"/>',
    battery: '<rect width="16" height="10" x="2" y="7" rx="2" ry="2"/><line x1="22" x2="22" y1="11" y2="13"/>',
    signal: '<path d="M2 20h.01"/><path d="M7 20v-4"/><path d="M12 20v-8"/><path d="M17 20V8"/><path d="M22 4v16"/>',
    zap: '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    lock: '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    inboxIn: '<path d="M12 3v12"/><path d="m8 11 4 4 4-4"/><path d="M8 5H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-4"/>',
    inboxOut: '<path d="M12 15V3"/><path d="m16 7-4-4-4 4"/><path d="M8 5H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-4"/>',
    clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
  };

  function svgIcon(name, size = 16) {
    const paths = ICONS[name] || ICONS.shield;
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
  }

  function hydrateIcons() {
    $("btn-back").innerHTML = svgIcon("arrowLeft", 18);
    $("btn-menu").innerHTML = svgIcon("menu", 18);
    $("btn-close-drawer").innerHTML = svgIcon("x", 18);
    $("btn-close-enroll").innerHTML = svgIcon("x", 18);
    $("btn-top-refresh").innerHTML = svgIcon("refresh", 18);
    $("brand-mark-icon").innerHTML = svgIcon("shield", 18);
    $("drawer-mark-icon").innerHTML = svgIcon("shield", 18);
    $("login-logo-icon").innerHTML = svgIcon("lock", 26);
    document.querySelector(".notif-icon-slot").innerHTML = svgIcon("bell", 18);
    document.querySelectorAll(".nav-item[data-icon]").forEach((el) => {
      el.innerHTML = `${svgIcon(el.dataset.icon, 17)}<span>${el.textContent}</span>`;
    });
    document.querySelectorAll(".bnav-item[data-icon]").forEach((el) => {
      el.querySelector(".bnav-icon").innerHTML = svgIcon(el.dataset.icon, 18);
    });
    document.querySelectorAll("[data-svg]").forEach((el) => {
      el.innerHTML = svgIcon(el.dataset.svg, 16);
    });
  }

  const state = {
    token: sessionStorage.getItem(SESSION_KEY) || "",
    user: null,
    botUsername: "KohliOTPBot",
    currentScreen: "login",
    currentAdminTab: "overview",
    historyStack: [],
    selectedDeviceKey: "",
    selectedDevice: null,
    selectedDeviceSms: [],
    selectedDeviceSmsFilter: "all",
    detailTab: "specs",
    remainingSeconds: null,
    countdownTimer: null,
    lastDevices: [],
    settings: {
      notifications_enabled: true,
      auto_refresh_sec: 30,
      default_device_filter: "all",
      default_sort: "status",
      compact_cards: false,
    },
    deviceFilter: {
      search: "",
      status: "all",
      panel: "all",
      hasPhone: null,
      sort: "status",
      order: "desc",
    },
    refreshTimer: null,
  };

  const SCREEN_TITLES = {
    login: "Authentication",
    dashboard: "Overview",
    stats: "Statistics",
    devices: "Devices",
    "device-detail": "Device Details",
    sms: "SMS Inbox",
    profile: "Profile",
    notifications: "Notifications",
    activity: "Activity History",
    settings: "Settings",
    admin: "Admin Panel",
    logout: "Logout",
  };

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.add("hidden"), 3200);
  }

  function escapeHtml(val) {
    return String(val ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  async function api(path, options = {}) {
    const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
    if (state.token) {
      headers.Authorization = `Bearer ${state.token}`;
    }
    const resp = await fetch(path, { ...options, headers });
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = {};
    }
    if (!resp.ok) {
      if (resp.status === 401 && !path.startsWith("/api/auth/") && path !== "/api/devices/heartbeat") {
        clearSession();
        navigate("login", false);
      }
      const err = new Error(data.error || `Request failed (${resp.status})`);
      err.status = resp.status;
      err.code = data.code || "HTTP_ERROR";
      err.payload = data;
      throw err;
    }
    return data;
  }

  function clearSession() {
    state.token = "";
    state.user = null;
    sessionStorage.removeItem(SESSION_KEY);
    if (state.refreshTimer) {
      clearInterval(state.refreshTimer);
      state.refreshTimer = null;
    }
    updateRoleVisibility();
  }

  function updateRoleVisibility() {
    const isAdmin = Boolean(state.user && state.user.is_admin);
    $("drawer-admin-btn").classList.toggle("hidden", !isAdmin);
    $("bnav-admin-btn").classList.toggle("hidden", !isAdmin);
    $("dash-admin-shortcut").classList.toggle("hidden", !isAdmin);
    document.querySelectorAll(".admin-only-block").forEach((el) => {
      el.classList.toggle("hidden", !isAdmin);
    });
  }

  const THEMES = new Set([
    "obsidian-violet",
    "anime-sakura",
    "cyber-emerald",
    "crimson-mecha",
    "solar-gold",
    "arctic-cyan",
  ]);
  const THEME_STORAGE_KEY = "kohli_otp_theme";

  function applyTheme(themeId) {
    const chosen = THEMES.has(themeId) ? themeId : "obsidian-violet";
    state.currentTheme = chosen;
    document.documentElement.setAttribute("data-theme", chosen);
    try { localStorage.setItem(THEME_STORAGE_KEY, chosen); } catch (_) {}
    if ($("theme-switcher-top")) $("theme-switcher-top").value = chosen;
    if ($("theme-switcher-login")) $("theme-switcher-login").value = chosen;
    if ($("active-theme-pill")) $("active-theme-pill").textContent = chosen.replace("-", " ").toUpperCase();
    document.querySelectorAll("#theme-gallery .theme-card").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.settheme === chosen);
    });
  }

  function startFxCanvas() {
    const canvas = $("fx-stage");
    if (!canvas) return;
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let w = 0;
    let h = 0;
    const particles = Array.from({ length: 38 }, (_, idx) => ({
      x: Math.random(),
      y: Math.random(),
      z: 0.25 + Math.random() * 0.9,
      vx: (Math.random() - 0.5) * 0.0007,
      vy: 0.0005 + Math.random() * 0.0014,
      rot: Math.random() * Math.PI * 2,
      vrot: (Math.random() - 0.5) * 0.03,
      seed: idx,
    }));
    const columns = Array.from({ length: 24 }, (_, i) => ({
      x: (i + 0.5) / 24,
      y: Math.random(),
      speed: 0.002 + Math.random() * 0.003,
    }));

    function resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = window.innerWidth;
      h = window.innerHeight;
      canvas.width = Math.max(1, Math.floor(w * dpr));
      canvas.height = Math.max(1, Math.floor(h * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    resize();
    window.addEventListener("resize", resize);

    let tick = 0;
    function frame() {
      requestAnimationFrame(frame);
      if (document.hidden || w <= 0 || h <= 0) return;
      tick += 0.016;
      ctx.clearRect(0, 0, w, h);
      const theme = state.currentTheme || "obsidian-violet";

      if (theme === "anime-sakura") {
        for (const p of particles) {
          p.x = (p.x + p.vx + Math.sin(tick * 1.3 + p.seed) * 0.0004 + 1) % 1;
          p.y = (p.y + p.vy) % 1;
          p.rot += p.vrot;
          const px = p.x * w;
          const py = p.y * h;
          ctx.save();
          ctx.translate(px, py);
          ctx.rotate(p.rot);
          ctx.fillStyle = p.seed % 3 === 0 ? "rgba(196, 181, 253, 0.34)" : "rgba(244, 114, 182, 0.44)";
          ctx.beginPath();
          ctx.ellipse(0, 0, 5.2 * p.z, 2.7 * p.z, 0, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }
        return;
      }

      if (theme === "cyber-emerald") {
        ctx.font = "11px JetBrains Mono, monospace";
        for (const c of columns) {
          c.y = (c.y + c.speed) % 1.1;
          const cx = c.x * w;
          const cy = c.y * h;
          ctx.fillStyle = "rgba(52, 211, 153, 0.22)";
          ctx.fillText((Math.floor(tick * 8 + c.x * 100) % 16).toString(16).toUpperCase(), cx, cy);
          ctx.fillStyle = "rgba(16, 185, 129, 0.09)";
          ctx.fillRect(cx + 3, cy - 36, 1, 28);
        }
        return;
      }

      if (theme === "crimson-mecha") {
        const rx = w * 0.5;
        const ry = h * 0.45;
        ctx.strokeStyle = "rgba(244, 63, 94, 0.16)";
        ctx.lineWidth = 1;
        for (let i = 1; i <= 3; i += 1) {
          ctx.beginPath();
          ctx.arc(rx, ry, i * Math.min(w, h) * 0.16, tick * (i % 2 ? 0.5 : -0.35), tick * (i % 2 ? 0.5 : -0.35) + Math.PI * 1.25);
          ctx.stroke();
        }
        return;
      }

      const strokeRgb =
        theme === "arctic-cyan" ? "56, 189, 248" :
        theme === "solar-gold" ? "245, 158, 11" :
        "167, 139, 250";
      const horizonY = h * 0.62;
      ctx.strokeStyle = `rgba(${strokeRgb}, 0.11)`;
      ctx.lineWidth = 1;
      for (let i = -5; i <= 5; i += 1) {
        ctx.beginPath();
        ctx.moveTo(w * 0.5 + i * 28, horizonY);
        ctx.lineTo(w * 0.5 + i * 190, h + 10);
        ctx.stroke();
      }
      for (let r = 0; r < 5; r += 1) {
        const prog = ((r / 5 + (tick * 0.08)) % 1);
        const yPos = horizonY + Math.pow(prog, 2.2) * (h - horizonY);
        ctx.beginPath();
        ctx.moveTo(0, yPos);
        ctx.lineTo(w, yPos);
        ctx.stroke();
      }
      for (let i = 0; i < particles.length; i += 1) {
        const p = particles[i];
        p.x = (p.x + p.vx + 1) % 1;
        p.y = (p.y + p.vy * 0.45) % 1;
        const px = p.x * w;
        const py = p.y * h;
        ctx.fillStyle = `rgba(${strokeRgb}, ${0.18 + p.z * 0.22})`;
        ctx.beginPath();
        ctx.arc(px, py, 1.5 * p.z, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    requestAnimationFrame(frame);
  }

  function init3DTilt() {
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    document.addEventListener("pointermove", (e) => {
      const card = e.target.closest(".hero-card, .login-card, .stat-card, .device-card");
      if (!card) return;
      card.classList.add("tilt-3d");
      const rect = card.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const nx = (e.clientX - rect.left) / rect.width - 0.5;
      const ny = (e.clientY - rect.top) / rect.height - 0.5;
      card.style.setProperty("--rx", `${(-ny * 5).toFixed(2)}deg`);
      card.style.setProperty("--ry", `${(nx * 5).toFixed(2)}deg`);
    });
    document.addEventListener("pointerout", (e) => {
      const card = e.target.closest(".tilt-3d");
      if (card && !card.contains(e.relatedTarget)) {
        card.style.setProperty("--rx", "0deg");
        card.style.setProperty("--ry", "0deg");
      }
    });
  }

  function setChromeVisible(visible) {
    $("top-bar").classList.toggle("hidden", !visible);
    $("bottom-nav").classList.toggle("hidden", !visible);
  }

  function updateNavActive(screen) {
    document.querySelectorAll(".bnav-item, .nav-item").forEach((el) => {
      el.classList.toggle("active", el.dataset.screen === screen);
    });
  }

  function navigate(screen, pushHistory = true) {
    if (screen === "admin" && !(state.user && state.user.is_admin)) {
      showToast("Administrator permissions required");
      return;
    }
    if (pushHistory && state.currentScreen && state.currentScreen !== screen && state.currentScreen !== "login") {
      state.historyStack.push(state.currentScreen);
    }
    state.currentScreen = screen;
    document.querySelectorAll(".screen").forEach((sec) => {
      sec.classList.toggle("hidden", sec.id !== `screen-${screen}`);
    });
    const isAuth = Boolean(state.token && state.user && screen !== "login");
    setChromeVisible(isAuth);
    updateRoleVisibility();
    $("top-subtitle").textContent = SCREEN_TITLES[screen] || "Panel";
    $("btn-back").classList.toggle("hidden", state.historyStack.length === 0 || screen === "dashboard");
    updateNavActive(screen);
    closeDrawer();

    if (tg && tg.BackButton) {
      if (state.historyStack.length > 0 && screen !== "login" && screen !== "dashboard") {
        tg.BackButton.show();
      } else {
        tg.BackButton.hide();
      }
    }
    loadScreenData(screen);
  }

  function goBack() {
    const prev = state.historyStack.pop();
    navigate(prev || "dashboard", false);
  }

  function openDrawer() {
    $("drawer-backdrop").classList.remove("hidden");
    $("nav-drawer").classList.remove("hidden");
  }

  function closeDrawer() {
    $("drawer-backdrop").classList.add("hidden");
    $("nav-drawer").classList.add("hidden");
  }

  function setAuthStatus(text, loading = false, channels = []) {
    $("auth-status-text").textContent = text;
    const spinner = $("auth-status-box").querySelector(".spinner");
    spinner.classList.toggle("hidden", !loading);
    const box = $("auth-channels-box");
    if (channels && channels.length) {
      box.classList.remove("hidden");
      box.innerHTML = channels
        .map((ch) => {
          if (ch.is_private || !ch.url) {
            return `<div class="list-item small">Private channel: <strong>${escapeHtml(ch.label || ch.id)}</strong> (join via bot /start)</div>`;
          }
          return `<a class="btn btn-ghost btn-sm" style="display:flex;text-decoration:none;margin-bottom:6px" href="${escapeHtml(ch.url)}" target="_blank" rel="noopener">Join ${escapeHtml(ch.label || ch.id)}</a>`;
        })
        .join("");
    } else {
      box.classList.add("hidden");
      box.innerHTML = "";
    }
  }

  async function completeAuth(res) {
    state.token = res.token;
    state.user = res.user;
    state.botUsername = res.bot_username || "KohliOTPBot";
    sessionStorage.setItem(SESSION_KEY, state.token);
    updateRoleVisibility();
    await syncSettingsPreferences();
    state.historyStack = [];
    navigate("dashboard", false);
    showToast("Authenticated");
  }

  async function authenticateTelegram() {
    const initData = tg && tg.initData ? tg.initData : "";
    if (!initData) {
      setAuthStatus(
        "Open via Telegram OPEN PANEL or enter a login key generated by /loginkey in the bot.",
        false
      );
      return;
    }
    setAuthStatus("Validating Telegram signature...", true);
    try {
      const res = await api("/api/auth/telegram", {
        method: "POST",
        body: JSON.stringify({ initData }),
      });
      await completeAuth(res);
    } catch (err) {
      const channels = err.payload && err.payload.channels ? err.payload.channels : [];
      setAuthStatus(err.message || "Authentication failed.", false, channels);
    }
  }

  async function authenticateBotKey(evt) {
    evt.preventDefault();
    const key = $("bot-key-input").value.trim();
    if (!key) return;
    setAuthStatus("Verifying bot login key...", true);
    try {
      const res = await api("/api/auth/bot-key", {
        method: "POST",
        body: JSON.stringify({ key }),
      });
      $("bot-key-input").value = "";
      await completeAuth(res);
    } catch (err) {
      const channels = err.payload && err.payload.channels ? err.payload.channels : [];
      setAuthStatus(err.message || "Invalid bot login key.", false, channels);
    }
  }

  async function syncSettingsPreferences() {
    try {
      const res = await api("/api/settings");
      if (res.settings) {
        state.settings = res.settings;
        state.deviceFilter.status = res.settings.default_device_filter || "all";
        const dsort = res.settings.default_sort || "status";
        state.deviceFilter.sort = dsort;
        state.deviceFilter.order = dsort === "name" ? "asc" : "desc";
        $("device-sort").value = `${dsort}:${state.deviceFilter.order}`;
        setupAutoRefresh(res.settings.auto_refresh_sec || 30);
      }
    } catch (_) {}
  }

  function setupAutoRefresh(seconds) {
    if (state.refreshTimer) clearInterval(state.refreshTimer);
    state.refreshTimer = null;
    const rawSec = Number(seconds);
    const pollSel = $("dash-poll-interval");
    const liveDot = $("dash-live-dot");
    const liveLabel = $("dash-live-label");
    if (rawSec <= 0) {
      if (pollSel) pollSel.value = "0";
      if (liveDot) liveDot.className = "dot off";
      if (liveLabel) liveLabel.textContent = "Live Telemetry Paused";
      return;
    }
    const clamped = Math.max(5, Math.min(rawSec || 30, 300));
    if (pollSel) {
      const optExists = Array.from(pollSel.options).some((o) => Number(o.value) === clamped);
      if (optExists) pollSel.value = String(clamped);
    }
    if (liveDot) liveDot.className = "dot on pulse";
    if (liveLabel) liveLabel.textContent = `Live Telemetry Active (${clamped}s)`;
    state.refreshTimer = setInterval(() => {
      if (!state.token || document.hidden) return;
      if (state.currentScreen === "dashboard") loadDashboard();
      if (state.currentScreen === "devices") loadDevices();
    }, clamped * 1000);
  }

  async function checkExistingSession() {
    if (!state.token) {
      await authenticateTelegram();
      return;
    }
    setAuthStatus("Resuming active session...", true);
    try {
      const res = await api("/api/auth/session");
      state.user = res.user;
      state.botUsername = res.bot_username || "KohliOTPBot";
      updateRoleVisibility();
      await syncSettingsPreferences();
      state.historyStack = [];
      navigate("dashboard", false);
    } catch (_) {
      clearSession();
      await authenticateTelegram();
    }
  }

  function loadScreenData(screen) {
    if (!state.token && screen !== "login") return;
    switch (screen) {
      case "dashboard": loadDashboard(); break;
      case "stats": loadStats(); break;
      case "devices": loadDevices(); break;
      case "device-detail": loadDeviceDetail(); break;
      case "sms": loadSmsScreen(); break;
      case "profile": loadProfile(); break;
      case "notifications": loadNotifications(); break;
      case "activity": loadActivity(); break;
      case "settings": loadSettings(); break;
      case "admin": loadAdminPanel(); break;
      case "logout":
        $("btn-close-webapp").classList.toggle("hidden", !(tg && tg.close));
        break;
      default: break;
    }
  }

  function formatCountdown(secs) {
    if (secs === null || secs === undefined) return "UNLIMITED";
    const s = Math.max(0, Math.floor(Number(secs) || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(h)}:${pad(m)}:${pad(rem)}`;
  }

  function startAccessCountdown(remainingSeconds, remainingLabel) {
    if (state.countdownTimer) {
      clearInterval(state.countdownTimer);
      state.countdownTimer = null;
    }
    const pill = $("dash-countdown-pill");
    if (!pill) return;
    if (remainingSeconds === null || remainingSeconds === undefined) {
      state.remainingSeconds = null;
      pill.textContent = String(remainingLabel || "UNLIMITED").toUpperCase();
      return;
    }
    state.remainingSeconds = Math.max(0, Math.floor(Number(remainingSeconds) || 0));
    pill.textContent = formatCountdown(state.remainingSeconds);
    state.countdownTimer = setInterval(() => {
      if (state.remainingSeconds === null) return;
      if (state.remainingSeconds > 0) state.remainingSeconds -= 1;
      const el = $("dash-countdown-pill");
      if (el) el.textContent = formatCountdown(state.remainingSeconds);
    }, 1000);
  }

  function switchDetailTab(tabName) {
    state.detailTab = tabName || "specs";
    document.querySelectorAll("#detail-tab-btns .detail-tab-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.detailtab === state.detailTab);
    });
    if ($("device-detail-card")) $("device-detail-card").classList.toggle("hidden", state.detailTab !== "specs");
    if ($("device-sms-card")) $("device-sms-card").classList.toggle("hidden", state.detailTab !== "sms");
    if ($("device-heartbeat-card")) $("device-heartbeat-card").classList.toggle("hidden", state.detailTab !== "heartbeat");
    if ($("device-events-card")) $("device-events-card").classList.toggle("hidden", state.detailTab !== "audit");
    if (state.detailTab === "sms") {
      loadDeviceSms();
    }
  }

  function renderDeviceCardsHtml(devices) {
    const compactCls = state.settings.compact_cards ? " compact" : "";
    return devices
      .map(
        (d) => `
        <div class="surface device-card${compactCls}" data-key="${escapeHtml(d.device_key)}">
          <div class="device-top">
            <div>
              <strong>${escapeHtml(d.name)}</strong>
              <div class="muted small mono">${escapeHtml(d.device_uid)} • ${escapeHtml(d.panel_tag || "LOCAL")}</div>
            </div>
            <span class="status-dot">
              <span class="dot ${d.online ? "on pulse" : "off"}"></span>
              ${d.online ? "ONLINE" : "OFFLINE"}
            </span>
          </div>
          <div class="device-specs-grid">
            <div class="micro-box">
              <span class="micro-label">BATTERY</span>
              <span class="micro-val text-amber">${escapeHtml(d.battery || "N/A")}</span>
            </div>
            <div class="micro-box">
              <span class="micro-label">STATUS</span>
              <span class="micro-val ${d.online ? "text-green" : "text-red"}">${d.online ? "ACTIVE" : "OFFLINE"}</span>
            </div>
            <div class="micro-box">
              <span class="micro-label">ANDROID</span>
              <span class="micro-val text-violet">${escapeHtml(d.android_version || "N/A")}</span>
            </div>
            <div class="micro-box">
              <span class="micro-label">${d.phone ? "SIM / PHONE" : "NETWORK"}</span>
              <span class="micro-val text-cyan mono">${escapeHtml(d.phone || d.network || "N/A")}</span>
            </div>
          </div>
          <div class="device-foot-link">
            <span>View Specs &amp; Audit</span>
            <span>&rarr;</span>
          </div>
        </div>
      `
      )
      .join("");
  }

  function attachDeviceCardHandlers(container) {
    if (!container) return;
    container.querySelectorAll(".device-card").forEach((card) => {
      card.addEventListener("click", () => {
        state.selectedDeviceKey = card.dataset.key;
        state.detailTab = "specs";
        navigate("device-detail");
      });
    });
  }

  async function loadDashboard() {
    try {
      const data = await api("/api/dashboard");
      state.user = data.user;
      updateRoleVisibility();
      $("dash-role-pill").textContent = data.user.is_admin ? "ADMIN" : "MEMBER";
      startAccessCountdown(data.user.remaining_seconds, data.user.remaining_label);
      $("dash-greeting").textContent = `Welcome, ${data.user.first_name || "User"}`;
      $("dash-access-line").textContent = `Access: ${data.user.remaining_label} | Referrals: ${data.user.referral_count}`;
      const totalConsented = Number(data.stats.consented_total || 0);
      const onlineConsented = Number(data.stats.consented_online || 0);
      $("dash-consented-total").textContent = totalConsented;
      $("dash-consented-online").textContent = onlineConsented;
      if ($("dash-consented-offline")) {
        $("dash-consented-offline").textContent = Math.max(0, totalConsented - onlineConsented);
      }
      if ($("dash-avg-battery")) {
        $("dash-avg-battery").textContent = `${data.stats.avg_battery ?? 0}%`;
      }
      if ($("dash-events-count")) {
        $("dash-events-count").textContent = data.stats.events_count ?? 0;
      }
      $("dash-pool-online").textContent = data.stats.pool_online;
      $("dash-pool-offline").textContent = data.stats.pool_offline;
      $("dash-panels-count").textContent = data.stats.panels_count;
      if ($("dash-sync-ms")) $("dash-sync-ms").textContent = `${data.stats.sync_ms || 0}ms`;
      if ($("dash-ref-rate")) $("dash-ref-rate").textContent = `${data.referral_hours ?? 3}h`;
      $("dash-updated-at").textContent = data.stats.cache_updated_at || "Never";
      updateUnreadBadge(data.unread_notifications || 0);
      const previewEl = $("dash-devices-preview");
      if (previewEl) {
        const preview = data.devices_preview || [];
        if (preview.length) {
          previewEl.innerHTML = renderDeviceCardsHtml(preview);
          attachDeviceCardHandlers(previewEl);
        } else {
          previewEl.innerHTML = `<div class="muted small">No consent-enrolled devices yet. Use Manage all to enroll or approve devices.</div>`;
        }
      }
      renderActivityList($("dash-activity-list"), data.recent_activity || []);
    } catch (err) {
      showToast(err.message);
    }
  }

  function updateUnreadBadge(count) {
    const badge = $("notif-badge");
    badge.textContent = count > 99 ? "99+" : String(count);
    badge.classList.toggle("hidden", count <= 0);
  }

  async function loadStats() {
    try {
      const data = await api("/api/stats");
      $("stat-referrals").textContent = data.user_stats.referral_count;
      $("stat-remaining").textContent = data.user_stats.remaining_label;
      $("stat-actions").textContent = data.user_stats.recent_actions_count;
      $("stat-channels").textContent = data.system_stats.channels_count;

      const adminCard = $("admin-stats-card");
      if (state.user && state.user.is_admin) {
        adminCard.classList.remove("hidden");
        $("stat-total-users").textContent = data.system_stats.total_users ?? 0;
        $("stat-active-sessions").textContent = data.system_stats.active_sessions ?? 0;
        $("stat-panels").textContent = data.system_stats.panels_count ?? 0;
      } else {
        adminCard.classList.add("hidden");
      }

      const container = $("stats-panel-breakdown");
      const perFb = data.device_stats.per_fb || {};
      const entries = Object.entries(perFb);
      if (!entries.length) {
        container.innerHTML = `<div class="muted small">No Firebase panel sync snapshots recorded yet.</div>`;
        return;
      }
      container.innerHTML = entries
        .map(([tag, c]) => {
          const on = Number(c.online || 0);
          const off = Number(c.offline || 0);
          const pct = Math.round((on / Math.max(1, on + off)) * 100);
          return `
            <div class="list-item" style="flex-direction:column;align-items:stretch;">
              <div class="device-top">
                <strong>${escapeHtml(tag)}</strong>
                <span class="small muted">Online ${on} / Offline ${off}</span>
              </div>
              <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
            </div>
          `;
        })
        .join("");
    } catch (err) {
      showToast(err.message);
    }
  }

  async function loadDevices() {
    try {
      const params = new URLSearchParams({
        search: state.deviceFilter.search,
        status: state.deviceFilter.status,
        panel: state.deviceFilter.panel,
        sort: state.deviceFilter.sort,
        order: state.deviceFilter.order,
      });
      if (state.deviceFilter.hasPhone !== null) {
        params.set("has_phone", state.deviceFilter.hasPhone ? "true" : "false");
      }
      const data = await api(`/api/devices?${params.toString()}`);

      const hpBtn = $("btn-filter-has-phone");
      if (hpBtn) {
        const isOnlyPhone = Boolean(data.has_phone_only);
        if (state.deviceFilter.hasPhone === null) {
          state.deviceFilter.hasPhone = isOnlyPhone;
        }
        hpBtn.classList.toggle("active", Boolean(state.deviceFilter.hasPhone));
      }

      const pendingCount = Number(data.pending_firebase_count || 0);
      const banner = $("pending-firebase-banner");
      if (state.user && state.user.is_admin && pendingCount > 0) {
        banner.classList.remove("hidden");
        $("pending-firebase-text").textContent = `${pendingCount} Firebase device(s) awaiting consent approval`;
      } else {
        banner.classList.add("hidden");
      }

      const panelSel = $("device-panel-filter");
      const prevPanel = state.deviceFilter.panel;
      panelSel.innerHTML = `<option value="all">All Panels</option>` +
        (data.panels || []).map((p) => `<option value="${escapeHtml(p)}">${escapeHtml(p)}</option>`).join("");
      panelSel.value = (data.panels || []).includes(prevPanel) ? prevPanel : "all";

      document.querySelectorAll("#device-status-chips .chip").forEach((ch) => {
        ch.classList.toggle("active", ch.dataset.status === state.deviceFilter.status);
      });

      const listEl = $("device-list");
      const devices = data.devices || [];
      state.lastDevices = devices;
      const onlineTotal = devices.filter((d) => Boolean(d.online)).length;
      if ($("devices-online-pill")) {
        $("devices-online-pill").textContent = `${onlineTotal} / ${devices.length} ONLINE`;
      }
      if (!devices.length) {
        listEl.innerHTML = `<div class="surface card muted small">No consent-enrolled devices match this filter. Enroll a device or approve discovered Firebase devices in Admin Panel.</div>`;
        return;
      }

      listEl.innerHTML = renderDeviceCardsHtml(devices);
      attachDeviceCardHandlers(listEl);
    } catch (err) {
      showToast(err.message);
    }
  }

  async function openEnrollModal() {
    $("enroll-modal").classList.remove("hidden");
    $("enroll-token-result").classList.add("hidden");
    const isAdmin = Boolean(state.user && state.user.is_admin);
    const sharedOpt = $("enroll-scope").querySelector('option[value="shared_pool"]');
    if (sharedOpt) {
      sharedOpt.hidden = !isAdmin;
      sharedOpt.disabled = !isAdmin;
    }
    if (!isAdmin) $("enroll-scope").value = "owner_only";

    const candWrap = $("candidate-picker-wrap");
    if (isAdmin) {
      try {
        const res = await api("/api/devices/candidates");
        const cands = res.candidates || [];
        if (cands.length) {
          candWrap.classList.remove("hidden");
          const sel = $("candidate-select");
          sel.innerHTML = `<option value="">-- Select cached Firebase device --</option>` +
            cands.map((c, idx) => `<option value="${idx}">${escapeHtml(c.panel_tag)} | ${escapeHtml(c.name)} (${escapeHtml(c.device_id)})</option>`).join("");
          sel.onchange = () => {
            const item = cands[Number(sel.value)];
            if (!item) return;
            $("enroll-device-id").value = item.device_id;
            $("enroll-panel-tag").value = item.panel_tag || "FB1";
            $("enroll-name").value = item.name || item.device_id;
            $("enroll-phone").value = item.phone || "";
            sel.dataset.selectedKey = item.device_key;
            sel.dataset.network = item.network || "—";
            sel.dataset.android = item.android_version || "—";
            sel.dataset.battery = item.battery || "—";
            sel.dataset.online = item.online ? "1" : "0";
          };
          return;
        }
      } catch (_) {}
    }
    candWrap.classList.add("hidden");
  }

  async function submitEnrollForm(evt) {
    evt.preventDefault();
    const sel = $("candidate-select");
    const payload = {
      device_id: $("enroll-device-id").value.trim(),
      panel_tag: $("enroll-panel-tag").value.trim() || "FB1",
      name: $("enroll-name").value.trim(),
      phone: $("enroll-phone").value.trim(),
      consent_scope: $("enroll-scope").value,
      consent_note: $("enroll-note").value.trim(),
      consent_granted: $("enroll-consent-check").checked,
      device_key: sel.dataset.selectedKey || "",
      network: sel.dataset.network || "—",
      android_version: sel.dataset.android || "—",
      battery: sel.dataset.battery || "—",
      online: sel.dataset.online !== "0",
      status_source: sel.dataset.selectedKey ? "firebase" : "heartbeat",
    };
    try {
      const res = await api("/api/devices/enroll", { method: "POST", body: JSON.stringify(payload) });
      $("enroll-form").reset();
      delete sel.dataset.selectedKey;
      $("enroll-issued-uid").value = res.device.device_uid;
      $("enroll-issued-token").value = res.device.heartbeat_token || "";
      $("enroll-token-result").classList.remove("hidden");
      showToast("Device enrolled");
      loadDevices();
    } catch (err) {
      showToast(err.message);
    }
  }

  async function loadDeviceDetail() {
    if (!state.selectedDeviceKey) {
      navigate("devices", false);
      return;
    }
    try {
      const encoded = encodeURIComponent(state.selectedDeviceKey);
      const data = await api(`/api/devices/${encoded}`);
      const d = data.device;
      state.selectedDevice = d;
      state.selectedDeviceSms = [];
      state.selectedDeviceSmsFilter = "all";
      document.querySelectorAll("#device-sms-filter-chips .chip").forEach((c) => {
        c.classList.toggle("active", c.dataset.devsms === "all");
      });
      if ($("device-sms-title")) {
        $("device-sms-title").textContent = `${d.name || d.device_id} — Messages`;
      }
      if ($("device-sms-fb-url")) {
        $("device-sms-fb-url").value = d.fb_url || ($("sms-fb-url") ? $("sms-fb-url").value : "") || "";
      }
      $("device-detail-card").innerHTML = `
        <div class="card-head">
          <div>
            <h2 style="margin:0">${escapeHtml(d.name)}</h2>
            <span class="muted small mono">${escapeHtml(d.device_uid)} • ${escapeHtml(d.device_key)}</span>
          </div>
          <span class="status-dot">
            <span class="dot ${d.online ? "on" : "off"}"></span>
            ${d.online ? "ONLINE" : "OFFLINE"}
          </span>
        </div>
        <div class="kv-list">
          <div><span class="muted">Panel Tag</span><strong>${escapeHtml(d.panel_tag)}</strong></div>
          <div><span class="muted">Status Source</span><strong class="mono">${escapeHtml(d.status_source)}</strong></div>
          <div><span class="muted">Phone</span><strong class="mono">${escapeHtml(d.phone || "Not set")}</strong></div>
          <div><span class="muted">Network</span><strong>${escapeHtml(d.network)}</strong></div>
          <div><span class="muted">Android</span><strong>${escapeHtml(d.android_version)}</strong></div>
          <div><span class="muted">Battery</span><strong>${escapeHtml(d.battery)}</strong></div>
          <div><span class="muted">Consent</span><strong class="text-green">${d.consent_granted ? "Granted" : "Revoked"} (${escapeHtml(d.consent_scope)})</strong></div>
          <div><span class="muted">Last Seen</span><strong class="mono small">${escapeHtml(d.last_seen_at)}</strong></div>
        </div>
        <div style="margin-top:14px;display:flex;gap:8px;flex-wrap:wrap">
          <button id="btn-view-device-sms" class="btn btn-primary btn-sm" type="button">Messages (SMS)</button>
          ${d.phone ? `<button id="btn-manage-tg-devices" class="btn btn-ghost btn-sm" type="button">Manage Telegram Sessions</button>` : ""}
          <button id="btn-revoke-consent" class="btn btn-danger btn-sm" type="button">Revoke Consent</button>
        </div>
      `;
      if ($("btn-view-device-sms")) {
        $("btn-view-device-sms").onclick = () => switchDetailTab("sms");
      }
      $("btn-revoke-consent").onclick = async () => {
        try {
          await api(`/api/devices/${encoded}/consent`, {
            method: "PATCH",
            body: JSON.stringify({ consent_granted: false }),
          });
          showToast("Consent revoked");
          navigate("devices", false);
        } catch (err) {
          showToast(err.message);
        }
      };
      const manageBtn = $("btn-manage-tg-devices");
      if (manageBtn && d.phone) {
        manageBtn.onclick = () => openManageDevices(d.phone);
      }
      $("detail-heartbeat-form").onsubmit = async (evt) => {
        evt.preventDefault();
        try {
          await api("/api/devices/heartbeat", {
            method: "POST",
            body: JSON.stringify({
              device_uid: d.device_uid,
              heartbeat_token: $("hb-token-input").value.trim(),
              battery: $("hb-battery-input").value.trim() || undefined,
            }),
          });
          showToast("Heartbeat recorded");
          loadDeviceDetail();
        } catch (err) {
          showToast(err.message);
        }
      };
      const events = data.events || [];
      $("device-events-list").innerHTML = events.length
        ? events.map((ev) => `
            <div class="list-item">
              <div><strong>${escapeHtml(ev.action)}</strong><div class="small muted">${escapeHtml(ev.note || ev.scope)}</div></div>
              <span class="small muted mono">${escapeHtml(ev.created_at)}</span>
            </div>
          `).join("")
        : `<div class="muted small">No consent events recorded.</div>`;
      switchDetailTab(state.detailTab || "specs");
    } catch (err) {
      showToast(err.message);
      navigate("devices", false);
    }
  }

  async function loadProfile() {
    try {
      const data = await api("/api/profile");
      const p = data.profile;
      $("profile-avatar").textContent = (p.first_name || "U").slice(0, 1).toUpperCase();
      $("profile-name").textContent = `${p.first_name || "User"} ${p.last_name || ""}`.trim();
      $("profile-username").textContent = p.username ? `@${p.username}` : `ID ${p.user_id}`;
      $("profile-role").textContent = p.is_admin ? "ADMIN" : "MEMBER";
      $("profile-id").textContent = String(p.user_id);
      $("profile-access").textContent = p.remaining_label;
      $("profile-referrals").textContent = String(p.referral_count || 0);
      $("profile-ref-link").value = data.referral_link || "";

      const channels = data.required_channels || [];
      $("profile-channels-list").innerHTML = channels.length
        ? channels.map((c) => `
            <div class="list-item">
              <div>
                <strong>${escapeHtml(c.title || c.chat_id)}</strong>
                <div class="small muted">${c.is_private ? "Private channel" : escapeHtml(c.chat_id)} ${c.is_default ? "(Default)" : ""}</div>
              </div>
              ${c.invite_link ? `<a class="btn btn-ghost btn-sm" href="${escapeHtml(c.invite_link)}" target="_blank" rel="noopener" style="text-decoration:none">Open</a>` : `<span class="small muted">Masked</span>`}
            </div>
          `).join("")
        : `<div class="muted small">No required channels configured.</div>`;
    } catch (err) {
      showToast(err.message);
    }
  }

  async function loadNotifications() {
    try {
      const data = await api("/api/notifications");
      updateUnreadBadge(data.unread_count || 0);
      const items = data.notifications || [];
      $("notifications-list").innerHTML = items.length
        ? items.map((n) => `
            <div class="list-item ${n.is_read ? "" : "unread"}">
              <div>
                <strong>${escapeHtml(n.title)}</strong>
                <div class="small">${escapeHtml(n.message)}</div>
                <div class="small muted mono">${escapeHtml(n.created_at)}</div>
              </div>
              ${n.is_read ? `<span class="small muted">Read</span>` : `<button class="btn btn-ghost btn-sm mark-one-btn" data-id="${n.id}" type="button">Mark read</button>`}
            </div>
          `).join("")
        : `<div class="surface card muted small">No notifications yet.</div>`;
      $("notifications-list").querySelectorAll(".mark-one-btn").forEach((btn) => {
        btn.onclick = async () => {
          try {
            await api("/api/notifications/read", { method: "POST", body: JSON.stringify({ id: Number(btn.dataset.id) }) });
            loadNotifications();
          } catch (err) { showToast(err.message); }
        };
      });
    } catch (err) { showToast(err.message); }
  }

  function renderActivityList(container, items) {
    if (!items.length) {
      container.innerHTML = `<div class="muted small">No activity recorded yet.</div>`;
      return;
    }
    container.innerHTML = items.map((a) => `
      <div class="list-item">
        <div>
          <strong>${escapeHtml(a.action)}</strong>
          <div class="small muted">${escapeHtml(a.target || "—")} | <span class="mono">${escapeHtml(a.source)}</span></div>
        </div>
        <span class="small muted mono">${escapeHtml(a.created_at)}</span>
      </div>
    `).join("");
  }

  async function loadActivity() {
    try {
      const isAdmin = Boolean(state.user && state.user.is_admin);
      $("activity-scope").classList.toggle("hidden", !isAdmin);
      const params = new URLSearchParams({
        source: $("activity-source").value,
        scope: isAdmin ? $("activity-scope").value : "mine",
      });
      const data = await api(`/api/activity?${params.toString()}`);
      renderActivityList($("activity-list"), data.activities || []);
    } catch (err) { showToast(err.message); }
  }

  async function loadSettings() {
    try {
      const data = await api("/api/settings");
      const s = data.settings;
      state.settings = s;
      $("set-notif").checked = Boolean(s.notifications_enabled);
      $("set-compact").checked = Boolean(s.compact_cards);
      $("set-refresh").value = s.auto_refresh_sec || 30;
      $("set-filter").value = s.default_device_filter || "all";
      $("set-sort").value = s.default_sort || "status";
    } catch (err) { showToast(err.message); }
  }

  async function saveSettings(evt) {
    evt.preventDefault();
    try {
      const res = await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify({
          settings: {
            notifications_enabled: $("set-notif").checked,
            compact_cards: $("set-compact").checked,
            auto_refresh_sec: Number($("set-refresh").value) || 30,
            default_device_filter: $("set-filter").value,
            default_sort: $("set-sort").value,
          },
        }),
      });
      state.settings = res.settings;
      setupAutoRefresh(res.settings.auto_refresh_sec);
      showToast("Settings saved");
    } catch (err) { showToast(err.message); }
  }

  // ---------------- ADMIN PANEL ----------------
  function switchAdminTab(tab) {
    state.currentAdminTab = tab;
    document.querySelectorAll("#admin-tabs .chip").forEach((c) => {
      c.classList.toggle("active", c.dataset.admintab === tab);
    });
    document.querySelectorAll(".admin-tab-pane").forEach((p) => {
      p.classList.toggle("hidden", p.id !== `admintab-${tab}`);
    });
    loadAdminTab(tab);
  }

  async function loadAdminPanel() {
    if (!(state.user && state.user.is_admin)) return;
    await loadAdminTab(state.currentAdminTab || "overview");
  }

  async function loadAdminTab(tab) {
    try {
      if (tab === "overview") {
        const res = await api("/api/admin/overview");
        const ov = res.overview;
        const sys = res.system;
        $("adm-users-total").textContent = ov.users_total;
        $("adm-devices-online").textContent = ov.consented_online;
        $("adm-pending-fb").textContent = ov.pending_firebase_devices;
        $("adm-channels-total").textContent = ov.channels_count;
        $("adm-maintenance").checked = Boolean(sys.maintenance_mode);
        $("adm-captcha").checked = Boolean(sys.captcha_enabled);
        if ($("adm-only-phone")) $("adm-only-phone").checked = Boolean(sys.only_phone_devices);
        if ($("adm-referral-hours")) $("adm-referral-hours").value = sys.referral_hours ?? 3;
        $("adm-threshold").value = sys.online_threshold_sec || 180;
        $("adm-health-kv").innerHTML = `
          <div><span class="muted">Database</span><strong class="${sys.db_ok ? "text-green" : "text-red"}">${escapeHtml(sys.db_backend)} (${sys.db_ok ? "Healthy" : "Error"})</strong></div>
          <div><span class="muted">Service Mode</span><strong class="mono">${escapeHtml(sys.mode)}</strong></div>
          <div><span class="muted">Bot Polling</span><strong>${sys.bot_running ? "Running" : escapeHtml(sys.bot_status)}</strong></div>
          <div><span class="muted">Firebase Sync Latency</span><strong class="mono">${Number(sys.sync_ms || 0)}ms</strong></div>
          <div><span class="muted">HTTPS Mini App URL</span><strong>${sys.webapp_url_configured ? "Configured" : "Not Set"}</strong></div>
          <div><span class="muted">Active Sessions</span><strong>${ov.active_sessions}</strong></div>
        `;
      } else if (tab === "users") {
        const res = await api("/api/admin/users");
        const users = res.users || [];
        $("adm-users-list").innerHTML = users.map((u) => `
          <div class="list-item" style="flex-wrap:wrap;gap:8px;">
            <div>
              <strong>${escapeHtml(u.first_name)} ${u.username ? `(@${escapeHtml(u.username)})` : ""}</strong>
              <span class="pill" style="margin-left:6px">${u.is_unlimited ? "UNLIMITED" : u.has_access ? "ACTIVE" : "EXPIRED"}</span>
              <div class="small muted mono">ID ${u.user_id} | Role: ${escapeHtml(u.role)} | Access: ${escapeHtml(u.remaining_label)} | Refs: ${u.referral_count || 0}</div>
            </div>
            <div class="btn-row">
              <button class="btn btn-ghost btn-sm quick-key-btn" data-uid="${u.user_id}" type="button">Key</button>
              <button class="btn btn-ghost btn-sm quick-gift-btn" data-uid="${u.user_id}" type="button">+24h</button>
              <button class="btn btn-ghost btn-sm quick-unlim-btn" data-uid="${u.user_id}" type="button">Unlimited</button>
              <button class="btn btn-danger btn-sm quick-revoke-btn" data-uid="${u.user_id}" type="button">Revoke</button>
              ${u.is_root_admin ? `<span class="pill">ROOT</span>` : `<button class="btn btn-ghost btn-sm toggle-role-btn" data-uid="${u.user_id}" data-next="${u.is_admin ? "user" : "admin"}" type="button">${u.is_admin ? "Demote" : "Make Admin"}</button>`}
            </div>
          </div>
        `).join("") || `<div class="muted small">No users yet.</div>`;
        $("adm-users-list").querySelectorAll(".quick-key-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              const kr = await api("/api/auth/issue-key", {
                method: "POST",
                body: JSON.stringify({ user_id: Number(btn.dataset.uid) }),
              });
              if ($("adm-issued-key-box")) {
                $("adm-issued-key-label").textContent = `Key for User ID ${btn.dataset.uid} (10m single-use)`;
                $("adm-issued-key-val").value = kr.login_key.key;
                $("adm-issued-key-box").classList.remove("hidden");
              }
              showToast(`Issued key for ${btn.dataset.uid}`);
            } catch (err) { showToast(err.message); }
          };
        });
        $("adm-users-list").querySelectorAll(".quick-gift-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              await api("/api/admin/gift", {
                method: "POST",
                body: JSON.stringify({ target: btn.dataset.uid, hours: 24 }),
              });
              showToast(`Gifted +24h to ${btn.dataset.uid}`);
              loadAdminTab("users");
            } catch (err) { showToast(err.message); }
          };
        });
        $("adm-users-list").querySelectorAll(".quick-unlim-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              await api("/api/admin/gift", {
                method: "POST",
                body: JSON.stringify({ target: btn.dataset.uid, unlimited: true }),
              });
              showToast(`Granted Unlimited access to ${btn.dataset.uid}`);
              loadAdminTab("users");
            } catch (err) { showToast(err.message); }
          };
        });
        $("adm-users-list").querySelectorAll(".quick-revoke-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              await api("/api/admin/revoke-access", {
                method: "POST",
                body: JSON.stringify({ target: btn.dataset.uid }),
              });
              showToast(`Revoked access for ${btn.dataset.uid}`);
              loadAdminTab("users");
            } catch (err) { showToast(err.message); }
          };
        });
        $("adm-users-list").querySelectorAll(".toggle-role-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              await api(`/api/admin/users/${btn.dataset.uid}/role`, {
                method: "PATCH",
                body: JSON.stringify({ role: btn.dataset.next }),
              });
              showToast("Role updated");
              loadAdminTab("users");
            } catch (err) { showToast(err.message); }
          };
        });
      } else if (tab === "devices") {
        const [fbRes, devRes] = await Promise.all([
          api("/api/admin/firebases"),
          api("/api/admin/devices"),
        ]);
        const fbs = fbRes.firebases || [];
        const perFb = fbRes.per_fb || {};
        $("adm-firebases-list").innerHTML = fbs.length
          ? fbs.map((f, idx) => {
              const counts = perFb[f.tag] || { online: 0, offline: 0 };
              return `
                <div class="list-item">
                  <div>
                    <strong>${escapeHtml(f.tag)} ${f.has_auth ? '<span class="pill pill-cyan">AUTH</span>' : ""}</strong>
                    <div class="small muted">Online ${counts.online || 0} / Offline ${counts.offline || 0}</div>
                  </div>
                  <div class="btn-row">
                    <button class="btn btn-primary btn-sm scan-fb-btn" data-idx="${idx}" type="button">Scan</button>
                    <button class="btn btn-danger btn-sm del-fb-btn" data-idx="${idx}" type="button">Remove</button>
                  </div>
                </div>
              `;
            }).join("")
          : `<div class="muted small">No Firebase URLs connected.</div>`;
        $("adm-firebases-list").querySelectorAll(".scan-fb-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              const autoApprove = $("adm-fb-auto-approve") ? $("adm-fb-auto-approve").checked : true;
              const res = await api("/api/admin/firebases/scan", {
                method: "POST",
                body: JSON.stringify({ idx: Number(btn.dataset.idx), auto_approve: autoApprove }),
              });
              renderFirebaseScanResult(res);
              showToast(`Scanned ${res.total} device(s) from ${res.tag}`);
              loadAdminTab("devices");
            } catch (err) { showToast(err.message); }
          };
        });
        $("adm-firebases-list").querySelectorAll(".del-fb-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              await api(`/api/admin/firebases/${btn.dataset.idx}`, { method: "DELETE" });
              showToast("Firebase removed");
              loadAdminTab("devices");
            } catch (err) { showToast(err.message); }
          };
        });

        const cands = devRes.candidates || [];
        $("adm-candidates-list").innerHTML = cands.length
          ? cands.map((c) => `
              <div class="list-item">
                <div>
                  <strong>${escapeHtml(c.name)}</strong>
                  <div class="small muted mono">${escapeHtml(c.device_key)} | ${c.online ? "ONLINE" : "OFFLINE"}</div>
                </div>
                <button class="btn btn-primary btn-sm approve-one-fb-btn" data-key="${escapeHtml(c.device_key)}" type="button">Approve Consent</button>
              </div>
            `).join("")
          : `<div class="muted small">No pending Firebase devices.</div>`;
        $("adm-candidates-list").querySelectorAll(".approve-one-fb-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              await api("/api/admin/devices/approve-firebase", {
                method: "POST",
                body: JSON.stringify({ consent_confirmed: true, device_keys: [btn.dataset.key] }),
              });
              showToast("Device consent approved");
              loadAdminTab("devices");
            } catch (err) { showToast(err.message); }
          };
        });

        const devs = devRes.devices || [];
        $("adm-devices-list").innerHTML = devs.length
          ? devs.map((d) => `
              <div class="list-item">
                <div>
                  <strong>${escapeHtml(d.name)}</strong>
                  <div class="small muted mono">${escapeHtml(d.device_uid)} | ${d.online ? "ONLINE" : "OFFLINE"} | Consent: ${d.consent_granted ? "Yes" : "No"}</div>
                </div>
                <div class="btn-row">
                  <button class="btn btn-ghost btn-sm toggle-consent-btn" data-key="${escapeHtml(d.device_key)}" data-next="${!d.consent_granted}" type="button">${d.consent_granted ? "Revoke" : "Grant"}</button>
                  ${d.phone ? `<button class="btn btn-primary btn-sm manage-tg-btn" data-phone="${escapeHtml(d.phone)}" type="button">TG Sessions</button>` : ""}
                  <button class="btn btn-danger btn-sm del-dev-btn" data-key="${escapeHtml(d.device_key)}" type="button">Delete</button>
                </div>
              </div>
            `).join("")
          : `<div class="muted small">No enrolled devices yet.</div>`;
        $("adm-devices-list").querySelectorAll(".toggle-consent-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              await api(`/api/devices/${encodeURIComponent(btn.dataset.key)}/consent`, {
                method: "PATCH",
                body: JSON.stringify({ consent_granted: btn.dataset.next === "true" }),
              });
              showToast("Consent updated");
              loadAdminTab("devices");
            } catch (err) { showToast(err.message); }
          };
        });
        $("adm-devices-list").querySelectorAll(".manage-tg-btn").forEach((btn) => {
          btn.onclick = () => openManageDevices(btn.dataset.phone);
        });
        $("adm-devices-list").querySelectorAll(".del-dev-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              await api(`/api/admin/devices/${encodeURIComponent(btn.dataset.key)}`, { method: "DELETE" });
              showToast("Device deleted");
              loadAdminTab("devices");
            } catch (err) { showToast(err.message); }
          };
        });
      } else if (tab === "channels") {
        const res = await api("/api/admin/channels");
        const chs = res.channels || [];
        $("adm-channels-list").innerHTML = chs.length
          ? chs.map((c) => `
              <div class="list-item">
                <div>
                  <strong>${escapeHtml(c.title)} ${c.is_default ? "(Default)" : ""}</strong>
                  <div class="small muted mono">${escapeHtml(c.chat_id)} | ${c.is_private ? "Private" : "Public"} | Bot: ${c.bot_verified ? "Verified" : "Unverified"}</div>
                </div>
                <div class="btn-row">
                  <button class="btn btn-ghost btn-sm verify-ch-btn" data-id="${c.id}" type="button">Verify</button>
                  ${c.is_default ? "" : `<button class="btn btn-ghost btn-sm def-ch-btn" data-id="${c.id}" type="button">Set Default</button>`}
                  <button class="btn btn-danger btn-sm del-ch-btn" data-id="${c.id}" type="button">Remove</button>
                </div>
              </div>
            `).join("")
          : `<div class="muted small">No force-subscription channels configured.</div>`;
        $("adm-channels-list").querySelectorAll(".verify-ch-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              const r = await api(`/api/admin/channels/${btn.dataset.id}/verify`, { method: "POST" });
              showToast(r.check.verified ? "Bot permissions verified" : (r.check.error || "Bot lacks admin check permissions"));
              loadAdminTab("channels");
            } catch (err) { showToast(err.message); }
          };
        });
        $("adm-channels-list").querySelectorAll(".def-ch-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              await api(`/api/admin/channels/${btn.dataset.id}`, {
                method: "PATCH",
                body: JSON.stringify({ is_default: true }),
              });
              showToast("Default channel updated");
              loadAdminTab("channels");
            } catch (err) { showToast(err.message); }
          };
        });
        $("adm-channels-list").querySelectorAll(".del-ch-btn").forEach((btn) => {
          btn.onclick = async () => {
            try {
              await api(`/api/admin/channels/${btn.dataset.id}`, { method: "DELETE" });
              showToast("Channel removed");
              loadAdminTab("channels");
            } catch (err) { showToast(err.message); }
          };
        });
      } else if (tab === "audit") {
        const res = await api("/api/admin/audit-logs");
        const logs = res.audit_logs || [];
        $("adm-audit-list").innerHTML = logs.length
          ? logs.map((l) => `
              <div class="list-item">
                <div>
                  <strong>${escapeHtml(l.action)}</strong>
                  <div class="small muted mono">Actor ${escapeHtml(l.actor_user_id ?? "system")} | Target: ${escapeHtml(l.target || "—")}</div>
                </div>
                <span class="small muted mono">${escapeHtml(l.created_at)}</span>
              </div>
            `).join("")
          : `<div class="muted small">No audit entries yet.</div>`;
      }
    } catch (err) {
      showToast(err.message);
    }
  }

  async function refreshDevicesBackend() {
    try {
      const res = await api("/api/devices/refresh", { method: "POST" });
      showToast(`Synced (${res.pool_online} online in pool)`);
      loadScreenData(state.currentScreen);
    } catch (err) {
      showToast(err.message);
    }
  }

  function renderFirebaseScanResult(res) {
    const wrap = $("adm-fb-scan-result");
    const listEl = $("adm-fb-scan-list");
    const titleEl = $("adm-fb-scan-title");
    const summaryEl = $("adm-fb-scan-summary");
    if (!wrap || !listEl) return;
    wrap.classList.remove("hidden");
    const devs = res.devices || [];
    if (titleEl) titleEl.textContent = `Scanned Devices — ${res.tag || "Firebase"}`;
    if (summaryEl) {
      summaryEl.textContent = `Total ${res.total ?? devs.length} | Online ${res.online ?? 0} | Offline ${res.offline ?? 0} | Enrolled ${res.enrolled_count ?? 0}`;
    }
    listEl.innerHTML = devs.length
      ? devs.map((d) => `
          <div class="list-item">
            <div>
              <strong>${escapeHtml(d.name || d.device_id)}</strong>
              <div class="small muted mono">${escapeHtml(d.device_id)} • ${d.online ? "ONLINE" : "OFFLINE"} • ${escapeHtml(d.phone || "No SIM")} • BAT ${escapeHtml(d.battery || "—")}</div>
            </div>
            <div class="btn-row">
              ${d.enrolled
                ? `<button class="btn btn-primary btn-sm scan-open-dev-btn" data-key="${escapeHtml(d.device_key)}" type="button">Info &amp; SMS</button>`
                : `<button class="btn btn-ghost btn-sm scan-approve-dev-btn" data-key="${escapeHtml(d.device_key)}" type="button">Enroll</button>`}
            </div>
          </div>
        `).join("")
      : `<div class="muted small">No devices found in this Firebase database.</div>`;
    listEl.querySelectorAll(".scan-open-dev-btn").forEach((btn) => {
      btn.onclick = () => {
        state.selectedDeviceKey = btn.dataset.key;
        state.detailTab = "specs";
        navigate("device-detail");
      };
    });
    listEl.querySelectorAll(".scan-approve-dev-btn").forEach((btn) => {
      btn.onclick = async () => {
        try {
          await api("/api/admin/devices/approve-firebase", {
            method: "POST",
            body: JSON.stringify({ consent_confirmed: true, device_keys: [btn.dataset.key] }),
          });
          showToast("Device enrolled");
          state.selectedDeviceKey = btn.dataset.key;
          state.detailTab = "specs";
          navigate("device-detail");
        } catch (err) { showToast(err.message); }
      };
    });
  }

  function renderDeviceSmsList() {
    const listEl = $("device-sms-list");
    const countEl = $("device-sms-count");
    if (!listEl) return;
    const allMsgs = state.selectedDeviceSms || [];
    const filtered = state.selectedDeviceSmsFilter === "numbers"
      ? allMsgs.filter((m) => m.type === "incoming" && m.number && m.number !== "Unknown")
      : allMsgs;
    if (countEl) {
      countEl.textContent = `${filtered.length} message${filtered.length === 1 ? "" : "s"}`;
    }
    renderSmsMessages(filtered, listEl);
  }

  async function loadDeviceSms(forceReload = false) {
    const d = state.selectedDevice;
    const listEl = $("device-sms-list");
    const fbInput = $("device-sms-fb-url");
    if (!d || !listEl) return;
    let fbUrl = (fbInput ? fbInput.value.trim() : "") || d.fb_url || "";
    if (!fbUrl) {
      try {
        const res = await api("/api/admin/firebases");
        const match = (res.firebases || []).find(
          (f) => String(f.tag || "").toUpperCase() === String(d.panel_tag || "").toUpperCase()
        ) || (res.firebases || [])[0];
        if (match && match.url) {
          fbUrl = match.url;
          if (fbInput) fbInput.value = fbUrl;
        }
      } catch (_) {}
    }
    if (!fbUrl && !d.device_key) {
      listEl.innerHTML = `<div class="muted small">Enter the Firebase RTDB URL above and click Load to view messages for ${escapeHtml(d.device_id)}.</div>`;
      if ($("device-sms-count")) $("device-sms-count").textContent = "No Firebase URL";
      return;
    }
    if (!forceReload && state.selectedDeviceSms && state.selectedDeviceSms.length) {
      renderDeviceSmsList();
      return;
    }
    listEl.innerHTML = `<div class="muted small">Loading all messages for ${escapeHtml(d.device_id)}...</div>`;
    try {
      const devId = encodeURIComponent(d.device_id);
      const q = fbUrl
        ? `fb_url=${encodeURIComponent(fbUrl)}`
        : `device_key=${encodeURIComponent(d.device_key)}`;
      const res = await api(`/api/sms/device/${devId}?${q}`);
      const msgs = (res.messages || []).filter(
        (m) => !m.device_id || String(m.device_id) === String(d.device_id)
      );
      state.selectedDeviceSms = msgs;
      renderDeviceSmsList();
    } catch (err) {
      listEl.innerHTML = `<div class="muted small">${escapeHtml(err.message)}</div>`;
    }
  }

  // ===== SMS SCREEN (NEW) =====
  async function loadSmsScreen() {
    const fbInput = $("sms-fb-url");
    if (!fbInput || fbInput.value) return;
    try {
      const res = await api("/api/admin/firebases");
      if (res.firebases && res.firebases.length) {
        fbInput.value = res.firebases[0].url || "";
      }
    } catch (_) {}
  }

  async function fetchSmsNumbers() {
    const fbUrl = ($("sms-fb-url") || {}).value || "";
    if (!fbUrl) return showToast("Enter a Firebase RTDB URL");
    const listEl = $("sms-msg-list");
    listEl.innerHTML = `<div class="muted small">Loading numbers...</div>`;
    try {
      const res = await api("/api/sms/numbers", { method: "POST", body: JSON.stringify({ fb_url: fbUrl }) });
      renderSmsMessages(res.messages || [], listEl);
    } catch (err) {
      listEl.innerHTML = `<div class="muted small">${escapeHtml(err.message)}</div>`;
    }
  }

  async function fetchSmsAll() {
    const fbUrl = ($("sms-fb-url") || {}).value || "";
    if (!fbUrl) return showToast("Enter a Firebase RTDB URL");
    const listEl = $("sms-msg-list");
    listEl.innerHTML = `<div class="muted small">Loading all messages...</div>`;
    try {
      const res = await api("/api/sms/fetch", { method: "POST", body: JSON.stringify({ fb_url: fbUrl }) });
      renderSmsMessages(res.messages || [], listEl);
    } catch (err) {
      listEl.innerHTML = `<div class="muted small">${escapeHtml(err.message)}</div>`;
    }
  }

  async function fetchSmsHistory() {
    const fbUrl = ($("sms-fb-url") || {}).value || "";
    if (!fbUrl) return showToast("Enter a Firebase RTDB URL");
    const listEl = $("sms-msg-list");
    listEl.innerHTML = `<div class="muted small">Loading history...</div>`;
    try {
      const res = await api("/api/sms/history", { method: "POST", body: JSON.stringify({ fb_url: fbUrl }) });
      renderSmsMessages(res.history || [], listEl);
    } catch (err) {
      listEl.innerHTML = `<div class="muted small">${escapeHtml(err.message)}</div>`;
    }
  }

  function formatSmsTime(m) {
    if (m.dateTime && String(m.dateTime).trim()) return String(m.dateTime).trim();
    const rawTs = Number(m.timestamp || m.id || 0);
    if (rawTs > 0) {
      const tsMs = rawTs < 1e11 ? rawTs * 1000 : rawTs;
      try {
        return new Date(tsMs).toLocaleString(undefined, {
          year: "numeric",
          month: "short",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        });
      } catch (_) {}
    }
    if (m.date || m.time) return [m.date, m.time].filter(Boolean).join(" ");
    return "Unknown time";
  }

  function renderSmsMessages(msgs, container) {
    if (!msgs.length) { container.innerHTML = `<div class="muted small">No messages found.</div>`; return; }
    container.innerHTML = msgs.map((m) => {
      const isIn = m.type === "incoming";
      const numClass = m.number && m.number !== "Unknown" ? "text-green" : "text-red";
      const dirIcon = svgIcon(isIn ? "inboxIn" : "inboxOut", 15);
      const timeStr = formatSmsTime(m);
      return `
        <div class="surface sms-msg ${isIn ? "incoming" : "outgoing"}">
          <div class="sms-head">
            <span class="sms-sender"><span class="sms-dir-icon ${isIn ? "text-green" : "text-amber"}">${dirIcon}</span><span>${escapeHtml(m.sender || "Unknown")}</span></span>
            <span class="sms-number ${numClass}">${escapeHtml(m.number || "Unknown")}</span>
          </div>
          <div class="sms-body">${escapeHtml(m.body || "")}</div>
          <div class="sms-meta">
            <small class="sms-time">${svgIcon("clock", 12)}<span>${escapeHtml(timeStr)}</span></small>
            ${m.device_id ? `<small>• ${escapeHtml(m.device_id)}</small>` : ""}
            ${m.carrier && m.carrier !== "Unknown" ? `<small>• ${escapeHtml(m.carrier)}</small>` : ""}
          </div>
        </div>
      `;
    }).join("");
  }

  // ===== DEVICE MANAGER (NEW) =====
  async function openManageDevices(phone) {
    if (!phone) return showToast("Phone required");
    try {
      const res = await api("/api/tg/devices", { method: "POST", body: JSON.stringify({ phone }) });
      if (!res.ok) throw new Error(res.error || "Failed");
      const devices = res.devices || [];
      const safePhone = escapeHtml(phone);
      let html = `<h3>Sessions for ${safePhone}</h3>`;
      if (!devices.length) html += `<p class="muted">No sessions found.</p>`;
      else {
        html += `<div class="list-stack">`;
        devices.forEach(d => {
          const safeHash = escapeHtml(String(d.hash));
          html += `<div class="list-item">
            <div><strong>${escapeHtml(d.label)}</strong>
              <div class="small muted mono">${escapeHtml(d.app_name)} · ${escapeHtml(d.device_model)} · ${escapeHtml(d.platform)}</div></div>
            ${d.current
              ? '<span class="pill pill-green">CURRENT</span>'
              : `<button class="btn btn-danger btn-sm js-logout-device" data-phone="${safePhone}" data-hash="${safeHash}" type="button">Logout</button>`}
          </div>`;
        });
        html += `</div>`;
      }
      html += `<div class="btn-row" style="margin-top:12px">
        <button class="btn btn-danger js-logout-all" data-phone="${safePhone}" type="button">Logout ALL Others</button>
        <button class="btn btn-ghost js-close-modal" type="button">Close</button></div>`;
      showModal(html);
      const modalBody = $("custom-modal-body");
      if (modalBody) {
        modalBody.querySelectorAll(".js-logout-device").forEach((btn) => {
          btn.onclick = () => logoutDevice(btn.dataset.phone, btn.dataset.hash);
        });
        const allBtn = modalBody.querySelector(".js-logout-all");
        if (allBtn) allBtn.onclick = () => logoutAllOtherDevices(allBtn.dataset.phone);
        const closeBtn = modalBody.querySelector(".js-close-modal");
        if (closeBtn) closeBtn.onclick = closeModal;
      }
    } catch (e) { showToast(e.message); }
  }

  async function logoutDevice(phone, hash) {
    try {
      const res = await api("/api/tg/devices/logout_one", { method: "POST", body: JSON.stringify({ phone, auth_hash: hash }) });
      if (!res.ok) throw new Error(res.error);
      showToast("Device logged out");
      openManageDevices(phone);
    } catch (e) { showToast(e.message); }
  }

  async function logoutAllOtherDevices(phone) {
    try {
      const res = await api("/api/tg/devices/logout_all", { method: "POST", body: JSON.stringify({ phone }) });
      if (!res.ok) throw new Error(res.error);
      showToast(`Logged out ${res.logged_out_count} devices`);
      openManageDevices(phone);
    } catch (e) { showToast(e.message); }
  }

  function showModal(html) {
    let m = $("custom-modal");
    if (m) {
      $("custom-modal-body").innerHTML = html;
      m.classList.remove("hidden");
      m.onclick = (e) => {
        if (e.target === m) closeModal();
      };
    }
  }

  function closeModal() {
    const m = $("custom-modal");
    if (m) m.classList.add("hidden");
  }

  window.fetchSmsAll = fetchSmsAll;
  window.fetchSmsNumbers = fetchSmsNumbers;
  window.fetchSmsHistory = fetchSmsHistory;
  window.openManageDevices = openManageDevices;
  window.logoutDevice = logoutDevice;
  window.logoutAllOtherDevices = logoutAllOtherDevices;
  window.closeModal = closeModal;

  function bindEvents() {
    if (tg) {
      tg.ready();
      tg.expand();
      if (tg.BackButton) tg.BackButton.onClick(goBack);
    }

    $("btn-menu").onclick = openDrawer;
    $("btn-close-drawer").onclick = closeDrawer;
    $("drawer-backdrop").onclick = closeDrawer;
    $("btn-back").onclick = goBack;
    $("btn-top-notif").onclick = () => navigate("notifications");
    $("btn-top-refresh").onclick = () => {
      if (state.currentScreen === "devices" || state.currentScreen === "dashboard") {
        refreshDevicesBackend();
      } else {
        loadScreenData(state.currentScreen);
      }
    };

    document.querySelectorAll("[data-screen]").forEach((btn) => {
      btn.addEventListener("click", () => navigate(btn.dataset.screen));
    });
    document.querySelectorAll("[data-nav]").forEach((btn) => {
      btn.addEventListener("click", () => navigate(btn.dataset.nav));
    });

    function setAuthMode(mode) {
      document.querySelectorAll("#login-mode-tabs .chip").forEach((c) => {
        c.classList.toggle("active", c.dataset.authmode === mode);
      });
      const isKey = mode === "key";
      $("bot-key-form").classList.toggle("hidden", !isKey);
      $("btn-auth-telegram").classList.toggle("hidden", isKey);
      if (isKey) {
        $("bot-key-input").focus();
      }
    }

    $("bot-key-form").onsubmit = authenticateBotKey;
    $("btn-auth-telegram").onclick = authenticateTelegram;
    document.querySelectorAll("#login-mode-tabs .chip").forEach((chip) => {
      chip.addEventListener("click", () => setAuthMode(chip.dataset.authmode));
    });
    if (tg && tg.initData) {
      setAuthMode("telegram");
    }
    if ($("btn-export-devices")) {
      $("btn-export-devices").onclick = () => {
        const list = state.lastDevices || [];
        if (!list.length) {
          showToast("No consented devices to export");
          return;
        }
        const rows = [["device_uid", "name", "panel_tag", "online", "battery", "network", "status_source", "last_seen"]];
        list.forEach((d) => {
          rows.push([
            d.device_uid || "",
            String(d.name || "").replace(/"/g, '""'),
            d.panel_tag || "",
            d.online ? "ONLINE" : "OFFLINE",
            d.battery || "",
            d.network || "",
            d.status_source || "",
            d.last_seen || "",
          ]);
        });
        const csv = rows.map((r) => r.map((c) => `"${c}"`).join(",")).join("\n");
        const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = "kohli-consented-devices.csv";
        a.click();
        URL.revokeObjectURL(url);
        showToast("Exported consented devices CSV");
      };
    }
    if ($("btn-issue-login-key")) {
      $("btn-issue-login-key").onclick = async () => {
        try {
          const res = await api("/api/auth/issue-key", { method: "POST" });
          $("profile-issued-key").value = res.login_key.key;
          $("profile-key-wrap").classList.remove("hidden");
          showToast("One-time login key generated (10m)");
        } catch (err) { showToast(err.message); }
      };
    }
    if ($("btn-copy-issued-key")) {
      $("btn-copy-issued-key").onclick = async () => {
        const val = $("profile-issued-key").value;
        if (!val) return;
        try {
          await navigator.clipboard.writeText(val);
          showToast("Login key copied");
        } catch (_) {
          $("profile-issued-key").select();
        }
      };
    }
    $("btn-auth-health").onclick = async () => {
      try {
        const res = await api("/api/health");
        setAuthStatus(
          `Backend online | DB: ${res.db_backend} | Bot: ${res.bot_running ? "Polling" : res.bot_status} | Token: ${res.bot_token_configured ? "Set" : "Missing"}`,
          false
        );
      } catch (err) {
        setAuthStatus(`Health check failed: ${err.message}`, false);
      }
    };

    if ($("btn-paste-key")) {
      $("btn-paste-key").onclick = async () => {
        try {
          const text = await navigator.clipboard.readText();
          if (text) {
            $("bot-key-input").value = text.trim();
            showToast("Key pasted");
          } else {
            showToast("Clipboard is empty");
          }
        } catch (_) {
          $("bot-key-input").focus();
          showToast("Paste key manually");
        }
      };
    }

    if ($("btn-dash-search-go")) {
      const triggerDashSearch = () => {
        const q = $("dash-search") ? $("dash-search").value.trim() : "";
        state.deviceFilter.search = q;
        if ($("device-search")) $("device-search").value = q;
        navigate("devices");
      };
      $("btn-dash-search-go").onclick = triggerDashSearch;
      if ($("dash-search")) {
        $("dash-search").addEventListener("keydown", (e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            triggerDashSearch();
          }
        });
      }
    }

    document.querySelectorAll("#detail-tab-btns .detail-tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchDetailTab(btn.dataset.detailtab);
      });
    });
    if ($("btn-device-sms-load")) {
      $("btn-device-sms-load").onclick = () => loadDeviceSms(true);
    }
    document.querySelectorAll("#device-sms-filter-chips .chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.selectedDeviceSmsFilter = chip.dataset.devsms || "all";
        document.querySelectorAll("#device-sms-filter-chips .chip").forEach((c) => {
          c.classList.toggle("active", c === chip);
        });
        renderDeviceSmsList();
      });
    });

    $("btn-dash-refresh").onclick = refreshDevicesBackend;
    if ($("dash-poll-interval")) {
      $("dash-poll-interval").onchange = (e) => {
        setupAutoRefresh(Number(e.target.value));
      };
    }
    $("btn-stats-refresh").onclick = loadStats;
    $("btn-devices-refresh").onclick = refreshDevicesBackend;
    $("btn-goto-admin-devices").onclick = () => {
      navigate("admin");
      switchAdminTab("devices");
    };
    if ($("btn-devices-scan-fb")) {
      $("btn-devices-scan-fb").onclick = () => {
        navigate("admin");
        switchAdminTab("devices");
      };
    }
    if ($("btn-adm-open-devices")) {
      $("btn-adm-open-devices").onclick = () => navigate("devices");
    }
    $("btn-detail-back").onclick = () => navigate("devices", false);
    $("btn-detail-refresh").onclick = () => {
      if (state.detailTab === "sms") {
        loadDeviceSms(true);
      } else {
        loadDeviceDetail();
      }
    };
    $("btn-activity-refresh").onclick = loadActivity;

    $("device-search").addEventListener("input", (e) => {
      state.deviceFilter.search = e.target.value;
      loadDevices();
    });
    $("device-panel-filter").addEventListener("change", (e) => {
      state.deviceFilter.panel = e.target.value;
      loadDevices();
    });
    $("device-sort").addEventListener("change", (e) => {
      const [sort, order] = e.target.value.split(":");
      state.deviceFilter.sort = sort;
      state.deviceFilter.order = order || "desc";
      loadDevices();
    });
    document.querySelectorAll("#device-status-chips .chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.deviceFilter.status = chip.dataset.status;
        loadDevices();
      });
    });
    if ($("btn-filter-has-phone")) {
      $("btn-filter-has-phone").addEventListener("click", () => {
        state.deviceFilter.hasPhone = !Boolean(state.deviceFilter.hasPhone);
        loadDevices();
      });
    }

    $("btn-open-enroll").onclick = openEnrollModal;
    $("btn-close-enroll").onclick = () => $("enroll-modal").classList.add("hidden");
    $("enroll-form").onsubmit = submitEnrollForm;
    $("btn-copy-hb-token").onclick = async () => {
      const val = $("enroll-issued-token").value;
      if (!val) return;
      try {
        await navigator.clipboard.writeText(val);
        showToast("Heartbeat token copied");
      } catch (_) {
        $("enroll-issued-token").select();
        document.execCommand("copy");
        showToast("Heartbeat token copied");
      }
    };

    $("btn-copy-ref").onclick = async () => {
      const val = $("profile-ref-link").value;
      if (!val) return;
      try {
        await navigator.clipboard.writeText(val);
        showToast("Referral link copied");
      } catch (_) {
        $("profile-ref-link").select();
        document.execCommand("copy");
        showToast("Referral link copied");
      }
    };

    $("btn-mark-all-read").onclick = async () => {
      try {
        await api("/api/notifications/read", { method: "POST", body: JSON.stringify({ all: true }) });
        loadNotifications();
        showToast("All notifications marked read");
      } catch (err) { showToast(err.message); }
    };

    $("activity-source").onchange = loadActivity;
    $("activity-scope").onchange = loadActivity;
    $("settings-form").onsubmit = saveSettings;

    // Admin events
    $("btn-admin-refresh").onclick = loadAdminPanel;
    document.querySelectorAll("#admin-tabs .chip").forEach((chip) => {
      chip.addEventListener("click", () => switchAdminTab(chip.dataset.admintab));
    });
    $("admin-config-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        await api("/api/admin/config", {
          method: "PUT",
          body: JSON.stringify({
            maintenance_mode: $("adm-maintenance").checked,
            captcha_enabled: $("adm-captcha").checked,
            only_phone_devices: $("adm-only-phone") ? $("adm-only-phone").checked : false,
            referral_hours: $("adm-referral-hours") ? (Number($("adm-referral-hours").value) || 3) : 3,
            online_threshold_sec: Number($("adm-threshold").value) || 180,
          }),
        });
        showToast("System configuration saved");
      } catch (err) { showToast(err.message); }
    };
    if ($("gift-unlimited")) {
      $("gift-unlimited").onchange = (e) => {
        const isUnlim = Boolean(e.target.checked);
        $("gift-hours").disabled = isUnlim;
        $("gift-hours").required = !isUnlim;
        if (isUnlim) $("gift-hours").value = "";
      };
    }
    $("gift-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const isUnlim = Boolean($("gift-unlimited") && $("gift-unlimited").checked);
        const res = await api("/api/admin/gift", {
          method: "POST",
          body: JSON.stringify({
            target: $("gift-target").value.trim(),
            hours: isUnlim ? 0 : Number($("gift-hours").value),
            unlimited: isUnlim,
          }),
        });
        showToast(res.unlimited ? `Granted Unlimited access to ${res.gifted_count} user(s)` : `Gifted +${res.hours}h to ${res.gifted_count} user(s)`);
        $("gift-form").reset();
        $("gift-hours").disabled = false;
        $("gift-hours").required = true;
        loadAdminTab("users");
      } catch (err) { showToast(err.message); }
    };
    if ($("revoke-form")) {
      $("revoke-form").onsubmit = async (e) => {
        e.preventDefault();
        try {
          const res = await api("/api/admin/revoke-access", {
            method: "POST",
            body: JSON.stringify({ target: $("revoke-target").value.trim() }),
          });
          showToast(`Revoked access for ${res.revoked_count} user(s)`);
          $("revoke-form").reset();
          loadAdminTab("users");
        } catch (err) { showToast(err.message); }
      };
    }
    if ($("adm-broadcast-form")) {
      $("adm-broadcast-form").onsubmit = async (e) => {
        e.preventDefault();
        try {
          await api("/api/admin/broadcast", {
            method: "POST",
            body: JSON.stringify({
              title: $("adm-bc-title").value.trim(),
              category: $("adm-bc-category").value,
              message: $("adm-bc-message").value.trim(),
            }),
          });
          $("adm-broadcast-form").reset();
          showToast("Announcement published");
        } catch (err) { showToast(err.message); }
      };
    }
    if ($("btn-adm-sync-fb")) {
      $("btn-adm-sync-fb").onclick = async () => {
        try {
          const res = await api("/api/admin/firebases/sync", { method: "POST" });
          showToast(`Synced ${res.panels_count} panel(s) in ${res.sync_ms || 0}ms: ${res.pool_online} online`);
          loadAdminTab("devices");
        } catch (err) { showToast(err.message); }
      };
    }
    $("adm-firebase-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/admin/firebases/scan", {
          method: "POST",
          body: JSON.stringify({
            url: $("adm-fb-url").value.trim(),
            auth: ($("adm-fb-auth") ? $("adm-fb-auth").value.trim() : "") || undefined,
            save: true,
            auto_approve: $("adm-fb-auto-approve") ? $("adm-fb-auto-approve").checked : true,
          }),
        });
        $("adm-fb-url").value = "";
        if ($("adm-fb-auth")) $("adm-fb-auth").value = "";
        renderFirebaseScanResult(res);
        showToast(`Added ${res.tag}: scanned ${res.total} device(s), enrolled ${res.enrolled_count}`);
        loadAdminTab("devices");
      } catch (err) { showToast(err.message); }
    };
    $("btn-adm-approve-all-fb").onclick = async () => {
      try {
        const res = await api("/api/admin/devices/approve-firebase", {
          method: "POST",
          body: JSON.stringify({ consent_confirmed: true }),
        });
        showToast(`Approved ${res.enrolled_count} Firebase device(s)`);
        loadAdminTab("devices");
      } catch (err) { showToast(err.message); }
    };
    $("adm-channel-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        await api("/api/admin/channels", {
          method: "POST",
          body: JSON.stringify({
            chat_id: $("adm-ch-id").value.trim(),
            title: $("adm-ch-title").value.trim(),
            invite_link: $("adm-ch-invite").value.trim(),
            is_default: $("adm-ch-default").checked,
          }),
        });
        $("adm-channel-form").reset();
        showToast("Channel added");
        loadAdminTab("channels");
      } catch (err) { showToast(err.message); }
    };

    $("btn-confirm-logout").onclick = async () => {
      try {
        await api("/api/auth/logout", { method: "POST" });
      } catch (_) {}
      clearSession();
      setChromeVisible(false);
      navigate("login", false);
      setAuthStatus("Logged out safely.", false);
      showToast("Session revoked");
    };
    $("btn-cancel-logout").onclick = () => navigate("dashboard", false);
    $("btn-close-webapp").onclick = () => {
      if (tg && tg.close) tg.close();
    };

    if ($("theme-switcher-top")) {
      $("theme-switcher-top").onchange = (e) => applyTheme(e.target.value);
    }
    if ($("theme-switcher-login")) {
      $("theme-switcher-login").onchange = (e) => applyTheme(e.target.value);
    }
    document.querySelectorAll("#theme-gallery .theme-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        applyTheme(btn.dataset.settheme);
        showToast(`Theme: ${btn.dataset.settheme.replace("-", " ")}`);
      });
    });
    if ($("btn-adm-create-key-self")) {
      $("btn-adm-create-key-self").onclick = async () => {
        try {
          const kr = await api("/api/auth/issue-key", { method: "POST", body: JSON.stringify({}) });
          $("adm-issued-key-label").textContent = "Admin Self Key (10m single-use)";
          $("adm-issued-key-val").value = kr.login_key.key;
          $("adm-issued-key-box").classList.remove("hidden");
          showToast("Admin login key generated");
        } catch (err) { showToast(err.message); }
      };
    }
    if ($("btn-copy-adm-key")) {
      $("btn-copy-adm-key").onclick = async () => {
        const val = $("adm-issued-key-val").value;
        if (!val) return;
        try {
          await navigator.clipboard.writeText(val);
          showToast("Issued key copied");
        } catch (_) {
          $("adm-issued-key-val").select();
        }
      };
    }
  }

  async function probeLoginHealth() {
    const badge = $("login-health-pill");
    if (!badge) return;
    try {
      const res = await api("/api/health");
      badge.textContent = `${String(res.db_backend || "DB").toUpperCase()} Ready`;
    } catch (_) {
      badge.textContent = "Offline";
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    let savedTheme = "obsidian-violet";
    try { savedTheme = localStorage.getItem(THEME_STORAGE_KEY) || "obsidian-violet"; } catch (_) {}
    applyTheme(savedTheme);
    hydrateIcons();
    bindEvents();
    startFxCanvas();
    init3DTilt();
    probeLoginHealth();
    checkExistingSession();
  });
})();
