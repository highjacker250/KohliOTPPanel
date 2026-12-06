(() => {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  const SESSION_KEY = "kohli_otp_session_token";

  const state = {
    token: sessionStorage.getItem(SESSION_KEY) || "",
    user: null,
    botUsername: "KohliOTPBot",
    currentScreen: "login",
    historyStack: [],
    selectedDeviceKey: "",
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
      sort: "status",
      order: "desc",
    },
    refreshTimer: null,
  };

  const SCREEN_TITLES = {
    login: "Authentication",
    dashboard: "Dashboard",
    stats: "Statistics",
    devices: "Device Management",
    "device-detail": "Device Details",
    profile: "User Profile",
    notifications: "Notifications",
    activity: "Activity History",
    settings: "Settings",
    logout: "Logout",
  };

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.add("hidden"), 3000);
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
      if (resp.status === 401 && path !== "/api/auth/telegram") {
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
    if (pushHistory && state.currentScreen && state.currentScreen !== screen && state.currentScreen !== "login") {
      state.historyStack.push(state.currentScreen);
    }
    state.currentScreen = screen;
    document.querySelectorAll(".screen").forEach((sec) => {
      sec.classList.toggle("hidden", sec.id !== `screen-${screen}`);
    });
    const isAuth = Boolean(state.token && state.user && screen !== "login");
    setChromeVisible(isAuth);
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
        .map(
          (ch) =>
            `<a class="btn btn-accent btn-sm" style="display:block;text-decoration:none;margin-bottom:6px" href="${escapeHtml(ch.url || "#")}" target="_blank" rel="noopener">Join ${escapeHtml(ch.label || ch.id)}</a>`
        )
        .join("");
    } else {
      box.classList.add("hidden");
      box.innerHTML = "";
    }
  }

  async function authenticateTelegram() {
    const initData = tg && tg.initData ? tg.initData : "";
    if (!initData) {
      setAuthStatus(
        "Open this Mini App from the Telegram bot's OPEN PANEL button to sign in with Telegram.",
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
      state.token = res.token;
      state.user = res.user;
      state.botUsername = res.bot_username || "KohliOTPBot";
      sessionStorage.setItem(SESSION_KEY, state.token);
      await syncSettingsPreferences();
      state.historyStack = [];
      navigate("dashboard", false);
      showToast("Signed in via Telegram");
    } catch (err) {
      const channels = err.payload && err.payload.channels ? err.payload.channels : [];
      setAuthStatus(err.message || "Authentication failed.", false, channels);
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
    const ms = Math.max(10, Math.min(Number(seconds) || 30, 300)) * 1000;
    state.refreshTimer = setInterval(() => {
      if (!state.token || document.hidden) return;
      if (state.currentScreen === "dashboard") loadDashboard();
      if (state.currentScreen === "devices") loadDevices();
    }, ms);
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
      case "dashboard":
        loadDashboard();
        break;
      case "stats":
        loadStats();
        break;
      case "devices":
        loadDevices();
        break;
      case "device-detail":
        loadDeviceDetail();
        break;
      case "profile":
        loadProfile();
        break;
      case "notifications":
        loadNotifications();
        break;
      case "activity":
        loadActivity();
        break;
      case "settings":
        loadSettings();
        break;
      case "logout":
        $("btn-close-webapp").classList.toggle("hidden", !(tg && tg.close));
        break;
      default:
        break;
    }
  }

  async function loadDashboard() {
    try {
      const data = await api("/api/dashboard");
      state.user = data.user;
      $("dash-role-pill").textContent = data.user.is_admin ? "ADMIN" : "MEMBER";
      $("dash-greeting").textContent = `Hi, ${data.user.first_name || "User"}`;
      $("dash-access-line").textContent = `Access: ${data.user.remaining_label} • Referrals: ${data.user.referral_count}`;
      $("dash-consented-total").textContent = data.stats.consented_total;
      $("dash-consented-online").textContent = data.stats.consented_online;
      $("dash-pool-online").textContent = data.stats.pool_online;
      $("dash-pool-offline").textContent = data.stats.pool_offline;
      $("dash-panels-count").textContent = data.stats.panels_count;
      $("dash-updated-at").textContent = data.stats.cache_updated_at || "Never";
      updateUnreadBadge(data.unread_notifications || 0);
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
        container.innerHTML = `<div class="muted small">No panel sync snapshots recorded yet.</div>`;
        return;
      }
      container.innerHTML = entries
        .map(([tag, c]) => {
          const on = Number(c.online || 0);
          const off = Number(c.offline || 0);
          const total = Math.max(1, on + off);
          const pct = Math.round((on / total) * 100);
          return `
            <div class="list-item" style="flex-direction:column;align-items:stretch;">
              <div class="device-top">
                <strong>${escapeHtml(tag)}</strong>
                <span class="small muted">🟢 ${on} &nbsp;|&nbsp; 🔴 ${off}</span>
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
      const data = await api(`/api/devices?${params.toString()}`);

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
      if (!devices.length) {
        listEl.innerHTML = `<div class="glass card muted small">No consent-enrolled devices match your filter. Use <strong>+ Enroll</strong> to register a consent-verified device.</div>`;
        return;
      }

      const compactCls = state.settings.compact_cards ? " compact" : "";
      listEl.innerHTML = devices
        .map(
          (d) => `
          <div class="glass device-card${compactCls}" data-key="${escapeHtml(d.device_key)}">
            <div class="device-top">
              <strong>${escapeHtml(d.name)}</strong>
              <span class="status-dot">
                <span class="dot ${d.online ? "on" : "off"}"></span>
                ${d.online ? "ONLINE" : "OFFLINE"}
              </span>
            </div>
            <div class="device-meta">
              <span class="mono">${escapeHtml(d.panel_tag || "LOCAL")}</span>
              <span>ID: ${escapeHtml(d.device_id)}</span>
              <span>🔋 ${escapeHtml(d.battery)}</span>
              <span>📶 ${escapeHtml(d.network)}</span>
            </div>
          </div>
        `
        )
        .join("");

      listEl.querySelectorAll(".device-card").forEach((card) => {
        card.addEventListener("click", () => {
          state.selectedDeviceKey = card.dataset.key;
          navigate("device-detail");
        });
      });
    } catch (err) {
      showToast(err.message);
    }
  }

  async function openEnrollModal() {
    $("enroll-modal").classList.remove("hidden");
    const isAdmin = Boolean(state.user && state.user.is_admin);
    const sharedOpt = $("enroll-scope").querySelector('option[value="shared_pool"]');
    if (sharedOpt) {
      sharedOpt.hidden = !isAdmin;
      sharedOpt.disabled = !isAdmin;
    }
    if (!isAdmin) {
      $("enroll-scope").value = "owner_only";
    }
    const candWrap = $("candidate-picker-wrap");
    if (isAdmin) {
      try {
        const res = await api("/api/devices/candidates");
        const cands = res.candidates || [];
        if (cands.length) {
          candWrap.classList.remove("hidden");
          const sel = $("candidate-select");
          sel.innerHTML = `<option value="">-- Select cached device --</option>` +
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
    };
    try {
      await api("/api/devices/enroll", { method: "POST", body: JSON.stringify(payload) });
      $("enroll-modal").classList.add("hidden");
      $("enroll-form").reset();
      delete sel.dataset.selectedKey;
      showToast("Device enrolled with consent");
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
      $("device-detail-card").innerHTML = `
        <div class="card-head">
          <div>
            <h2 style="margin:0">${escapeHtml(d.name)}</h2>
            <span class="muted small mono">${escapeHtml(d.device_key)}</span>
          </div>
          <span class="status-dot">
            <span class="dot ${d.online ? "on" : "off"}"></span>
            ${d.online ? "ONLINE" : "OFFLINE"}
          </span>
        </div>
        <div class="kv-list">
          <div><span class="muted">Panel Tag</span><strong>${escapeHtml(d.panel_tag)}</strong></div>
          <div><span class="muted">Phone</span><strong class="mono">${escapeHtml(d.phone || "Not set")}</strong></div>
          <div><span class="muted">Network</span><strong>${escapeHtml(d.network)}</strong></div>
          <div><span class="muted">Android</span><strong>${escapeHtml(d.android_version)}</strong></div>
          <div><span class="muted">Battery</span><strong>${escapeHtml(d.battery)}</strong></div>
          <div><span class="muted">Consent Status</span><strong class="text-green">${d.consent_granted ? "Granted" : "Revoked"} (${escapeHtml(d.consent_scope)})</strong></div>
          <div><span class="muted">Consent Note</span><strong>${escapeHtml(d.consent_note || "—")}</strong></div>
          <div><span class="muted">Last Seen</span><strong class="mono small">${escapeHtml(d.last_seen_at)}</strong></div>
        </div>
        <div style="margin-top:14px">
          <button id="btn-revoke-consent" class="btn btn-danger btn-sm" type="button">Revoke Device Consent</button>
        </div>
      `;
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
      renderActivityList($("device-events-list"), data.events || []);
    } catch (err) {
      showToast(err.message);
      navigate("devices", false);
    }
  }

  async function loadProfile() {
    try {
      const data = await api("/api/profile");
      const p = data.profile;
      const initials = (p.first_name || "U").slice(0, 1).toUpperCase();
      $("profile-avatar").textContent = initials;
      $("profile-name").textContent = `${p.first_name || "User"} ${p.last_name || ""}`.trim();
      $("profile-username").textContent = p.username ? `@${p.username}` : `ID ${p.user_id}`;
      $("profile-role").textContent = p.is_admin ? "ADMIN" : "MEMBER";
      $("profile-id").textContent = String(p.user_id);
      $("profile-access").textContent = p.remaining_label;
      $("profile-referrals").textContent = String(p.referral_count || 0);
      $("profile-ref-link").value = data.referral_link || "";

      const chList = $("profile-channels-list");
      const channels = data.required_channels || [];
      chList.innerHTML = channels.length
        ? channels
            .map(
              (c) => `
              <div class="list-item">
                <div><strong>${escapeHtml(c.label || c.id)}</strong><div class="small muted">${escapeHtml(c.id)}</div></div>
                ${c.url ? `<a class="btn btn-ghost btn-sm" href="${escapeHtml(c.url)}" target="_blank" rel="noopener" style="text-decoration:none">Open</a>` : ""}
              </div>
            `
            )
            .join("")
        : `<div class="muted small">No required channels configured.</div>`;
    } catch (err) {
      showToast(err.message);
    }
  }

  async function loadNotifications() {
    try {
      const data = await api("/api/notifications");
      updateUnreadBadge(data.unread_count || 0);
      const list = $("notifications-list");
      const items = data.notifications || [];
      if (!items.length) {
        list.innerHTML = `<div class="glass card muted small">No notifications yet.</div>`;
        return;
      }
      list.innerHTML = items
        .map(
          (n) => `
          <div class="list-item ${n.is_read ? "" : "unread"}">
            <div>
              <strong>${escapeHtml(n.title)}</strong>
              <div class="small">${escapeHtml(n.message)}</div>
              <div class="small muted mono">${escapeHtml(n.created_at)}</div>
            </div>
            ${
              n.is_read
                ? `<span class="small muted">Read</span>`
                : `<button class="btn btn-ghost btn-sm mark-one-btn" data-id="${n.id}" type="button">Read</button>`
            }
          </div>
        `
        )
        .join("");

      list.querySelectorAll(".mark-one-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api("/api/notifications/read", {
              method: "POST",
              body: JSON.stringify({ id: Number(btn.dataset.id) }),
            });
            loadNotifications();
          } catch (err) {
            showToast(err.message);
          }
        });
      });
    } catch (err) {
      showToast(err.message);
    }
  }

  function renderActivityList(container, items) {
    if (!items.length) {
      container.innerHTML = `<div class="muted small">No activity recorded yet.</div>`;
      return;
    }
    container.innerHTML = items
      .map(
        (a) => `
        <div class="list-item">
          <div>
            <strong>${escapeHtml(a.action)}</strong>
            <div class="small muted">${escapeHtml(a.target || "—")} • <span class="mono">${escapeHtml(a.source)}</span></div>
          </div>
          <span class="small muted mono">${escapeHtml(a.created_at)}</span>
        </div>
      `
      )
      .join("");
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
    } catch (err) {
      showToast(err.message);
    }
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

      const isAdmin = Boolean(data.is_admin);
      $("admin-settings-card").classList.toggle("hidden", !isAdmin);
      $("admin-gift-card").classList.toggle("hidden", !isAdmin);
      if (isAdmin && data.admin_controls) {
        $("set-maintenance").checked = Boolean(data.admin_controls.maintenance_mode);
        $("set-captcha").checked = Boolean(data.admin_controls.captcha_enabled);
      }
    } catch (err) {
      showToast(err.message);
    }
  }

  async function saveSettings(evt) {
    evt.preventDefault();
    const payload = {
      settings: {
        notifications_enabled: $("set-notif").checked,
        compact_cards: $("set-compact").checked,
        auto_refresh_sec: Number($("set-refresh").value) || 30,
        default_device_filter: $("set-filter").value,
        default_sort: $("set-sort").value,
      },
    };
    if (state.user && state.user.is_admin) {
      payload.admin_controls = {
        maintenance_mode: $("set-maintenance").checked,
        captcha_enabled: $("set-captcha").checked,
      };
    }
    try {
      const res = await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
      state.settings = res.settings;
      setupAutoRefresh(res.settings.auto_refresh_sec);
      showToast("Settings saved");
    } catch (err) {
      showToast(err.message);
    }
  }

  async function refreshDevicesBackend() {
    try {
      const res = await api("/api/devices/refresh", { method: "POST" });
      showToast(`Refreshed (${res.pool_online} online in pool)`);
      if (state.currentScreen === "dashboard") loadDashboard();
      if (state.currentScreen === "devices") loadDevices();
      if (state.currentScreen === "stats") loadStats();
    } catch (err) {
      showToast(err.message);
    }
  }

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

    $("btn-auth-telegram").onclick = authenticateTelegram;
    $("btn-auth-health").onclick = async () => {
      try {
        const res = await api("/api/health");
        setAuthStatus(
          `Backend online • Token: ${res.bot_token_configured ? "Set" : "Missing"} • HTTPS WebApp: ${res.webapp_https_configured ? "Ready" : "Not set"} • Users: ${res.users_count}`,
          false
        );
      } catch (err) {
        setAuthStatus(`Health check failed: ${err.message}`, false);
      }
    };

    $("btn-dash-refresh").onclick = refreshDevicesBackend;
    $("btn-stats-refresh").onclick = loadStats;
    $("btn-devices-refresh").onclick = refreshDevicesBackend;
    $("btn-detail-back").onclick = () => navigate("devices", false);
    $("btn-detail-refresh").onclick = loadDeviceDetail;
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

    $("btn-open-enroll").onclick = openEnrollModal;
    $("btn-close-enroll").onclick = () => $("enroll-modal").classList.add("hidden");
    $("enroll-form").onsubmit = submitEnrollForm;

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
      } catch (err) {
        showToast(err.message);
      }
    };

    $("activity-source").onchange = loadActivity;
    $("activity-scope").onchange = loadActivity;
    $("settings-form").onsubmit = saveSettings;

    $("gift-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/admin/gift", {
          method: "POST",
          body: JSON.stringify({
            target: $("gift-target").value.trim(),
            hours: Number($("gift-hours").value),
          }),
        });
        showToast(`Gifted +${res.hours}h to ${res.gifted_count} user(s)`);
        $("gift-form").reset();
      } catch (err) {
        showToast(err.message);
      }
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
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    checkExistingSession();
  });
})();
