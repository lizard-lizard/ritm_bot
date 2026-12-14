(() => {
  "use strict";

  const THEME_STORAGE_KEY = "ritm_analytics_theme";

  const SVG_ICONS = {
    ritmMark: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12h3.5l2.2-5.8 3.1 11.6 2.6-8.4 2.1 2.6H22"/></svg>`,
    sun: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>`,
    moon: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`,
    refresh: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><polyline points="21 3 21 9 15 9"/></svg>`,
    eye: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>`,
    eyeOff: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-6.5 0-10-8-10-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c6.5 0 10 8 10 8a18.5 18.5 0 0 1-2.16 3.19"/><line x1="1" y1="1" x2="23" y2="23"/></svg>`,
    search: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>`,
    close: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>`,
  };

  const NICHE_NAMES = {
    beauty: "Ногти и красота",
    tutor: "Репетиторы",
    other: "Другие специалисты",
  };

  const APPT_STATUS = {
    pending: { label: "Ожидает", cls: "pending" },
    confirmed: { label: "Подтверждена", cls: "confirmed" },
    completed: { label: "Завершена", cls: "completed" },
    cancelled_client: { label: "Отмена клиента", cls: "cancelled" },
    cancelled_master: { label: "Отмена мастера", cls: "cancelled" },
    no_show: { label: "Неявка", cls: "cancelled" },
  };

  const CHART_METRIC_META = {
    gmv: { title: "Оборот мастеров (GMV)", format: (v) => fmtRub(v) },
    bookings_created: { title: "Созданные записи", format: (v) => `${fmtNum(v)} зап.` },
    new_masters: { title: "Новые мастера", format: (v) => `${fmtNum(v)} маст.` },
    pro_stars: { title: "Доход Telegram Stars", format: (v) => `${fmtNum(v)} ★` },
  };

  const state = {
    theme: "light",
    days: 30,
    chartMetric: "gmv",
    hoveredDayIndex: null,
    data: null,
    loading: false,
    grantMaster: null,
    grantDays: 30,
    banMaster: null,
    search: "",
    filterPlan: "all",
    filterNiche: "all",
  };

  // Helpers
  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtNum(val) {
    return Number(val || 0).toLocaleString("ru-RU");
  }

  function fmtRub(val) {
    return `${Number(val || 0).toLocaleString("ru-RU")} ₽`;
  }

  function fmtShortDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "2-digit" });
  }

  function fmtDateTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString("ru-RU", {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function showToast(message) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = message;
    el.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.add("hidden"), 3200);
  }

  async function apiJson(url, options = {}) {
    const res = await fetch(url, {
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
      ...options,
    });
    const text = await res.text();
    let payload = {};
    try {
      payload = text ? JSON.parse(text) : {};
    } catch {
      payload = { error: text || "Ошибка сервера" };
    }
    if (!res.ok) {
      const err = new Error(payload.error || `HTTP ${res.status}`);
      err.status = res.status;
      throw err;
    }
    return payload;
  }

  // Theme management
  function initTheme() {
    let saved = "light";
    try {
      saved = localStorage.getItem(THEME_STORAGE_KEY) || "light";
    } catch {}
    if (saved !== "dark" && saved !== "light") {
      saved = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    }
    applyTheme(saved);
  }

  function applyTheme(theme) {
    state.theme = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", state.theme);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, state.theme);
    } catch {}
    document.querySelectorAll('[data-action="toggle-theme"]').forEach((btn) => {
      btn.innerHTML = state.theme === "dark" ? SVG_ICONS.sun : SVG_ICONS.moon;
    });
  }

  function initStaticIcons() {
    document.querySelectorAll(".ritm-logo-mark").forEach((el) => {
      el.innerHTML = SVG_ICONS.ritmMark;
    });
    const eyeBtn = document.getElementById("toggle-password-btn");
    if (eyeBtn) eyeBtn.innerHTML = SVG_ICONS.eye;
    const refreshBtn = document.getElementById("refresh-btn");
    if (refreshBtn) refreshBtn.innerHTML = `${SVG_ICONS.refresh}<span>Обновить</span>`;
    const searchSlot = document.getElementById("search-icon-slot");
    if (searchSlot) searchSlot.innerHTML = SVG_ICONS.search;
    const closeBtn = document.getElementById("grant-modal-close");
    if (closeBtn) closeBtn.innerHTML = SVG_ICONS.close;
    const banCloseBtn = document.getElementById("ban-modal-close");
    if (banCloseBtn) banCloseBtn.innerHTML = SVG_ICONS.close;
  }

  function setActiveView(viewName) {
    const views = {
      boot: document.getElementById("view-boot"),
      login: document.getElementById("view-login"),
      dashboard: document.getElementById("view-dashboard"),
    };
    Object.entries(views).forEach(([key, el]) => {
      if (el) el.classList.toggle("hidden", key !== viewName);
    });
  }

  // Auth
  async function checkSessionAndBoot() {
    try {
      const me = await apiJson("/api/auth/me");
      if (me.authenticated) {
        setActiveView("dashboard");
        await loadAnalytics();
      } else {
        setActiveView("login");
        const input = document.getElementById("login-password");
        if (input) setTimeout(() => input.focus(), 50);
      }
    } catch {
      setActiveView("login");
    }
  }

  async function handleLoginSubmit(ev) {
    ev.preventDefault();
    const input = document.getElementById("login-password");
    const errEl = document.getElementById("login-error");
    const submitBtn = document.getElementById("login-submit");
    const password = (input?.value || "").trim();
    if (!password) {
      errEl.textContent = "Введите пароль";
      errEl.classList.remove("hidden");
      return;
    }
    errEl.classList.add("hidden");
    submitBtn.disabled = true;
    submitBtn.textContent = "Проверка…";
    try {
      await apiJson("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      if (input) input.value = "";
      setActiveView("dashboard");
      await loadAnalytics();
    } catch (err) {
      errEl.textContent = err.message || "Ошибка авторизации";
      errEl.classList.remove("hidden");
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "Войти в панель";
    }
  }

  async function handleLogout() {
    try {
      await apiJson("/api/auth/logout", { method: "POST", body: "{}" });
    } catch {}
    state.data = null;
    setActiveView("login");
  }

  // Load Analytics
  async function loadAnalytics() {
    if (state.loading) return;
    state.loading = true;
    const refreshBtn = document.getElementById("refresh-btn");
    const errBanner = document.getElementById("error-banner");
    const errText = document.getElementById("error-banner-text");
    if (refreshBtn) refreshBtn.classList.add("spinning");

    try {
      const payload = await apiJson(`/api/analytics?days=${state.days}`);
      state.data = payload;
      state.hoveredDayIndex = null;
      if (errBanner) errBanner.classList.add("hidden");
      renderDashboard();
    } catch (err) {
      if (err.status === 401) {
        setActiveView("login");
        return;
      }
      if (errBanner && errText) {
        errText.textContent = err.message || "Не удалось загрузить аналитику";
        errBanner.classList.remove("hidden");
      }
    } finally {
      state.loading = false;
      if (refreshBtn) refreshBtn.classList.remove("spinning");
    }
  }

  // Rendering
  function deltaPillHtml(pct, suffix = "к пред. пер.") {
    if (pct === null || pct === undefined) return "";
    const num = Number(pct);
    const cls = num > 0 ? "up" : num < 0 ? "down" : "";
    const sign = num > 0 ? "+" : "";
    return `<span class="delta-pill ${cls}" title="${esc(suffix)}">${sign}${num}%</span>`;
  }

  function renderDashboard() {
    const data = state.data;
    if (!data) return;

    const updatedEl = document.getElementById("last-updated");
    if (updatedEl) {
      updatedEl.textContent = `Обновлено ${fmtDateTime(data.generated_at)} · период ${data.days} дн.`;
    }
    const chartSub = document.getElementById("chart-subtitle");
    if (chartSub) {
      chartSub.textContent = `Ежедневная сводка за ${data.days} дн.`;
    }

    renderKpis(data.kpis || {}, data.days);
    renderChart(data.daily_series || []);
    renderFunnel(data.funnel || []);
    renderNiches(data.niche_breakdown || []);
    renderMastersTable();
    renderModeration(data.moderation || {});
    renderRecentAppointments(data.recent_appointments || []);
    renderRecentPayments(data.recent_payments || []);
  }

  function renderKpis(k, days) {
    const grid = document.getElementById("kpi-grid");
    if (!grid) return;
    const cards = [
      {
        label: "Активные мастера",
        value: fmtNum(k.active_masters),
        delta: deltaPillHtml(k.new_masters_delta_pct, `Новых за ${days} дн.`),
        sub: `Всего: ${fmtNum(k.total_masters)} · За 30 дн.: ${fmtNum(k.active_30d_masters)} · За 7 дн.: ${fmtNum(k.active_7d_masters)}`,
      },
      {
        label: "Клиентская база",
        value: fmtNum(k.total_client_records),
        delta: "",
        sub: `Уникальных Telegram-пользователей: ${fmtNum(k.unique_tg_clients)}`,
      },
      {
        label: `Записи за ${days} дн.`,
        value: fmtNum(k.bookings_period),
        delta: deltaPillHtml(k.bookings_delta_pct),
        sub: `Всего записей: ${fmtNum(k.total_bookings)} · Завершено: ${fmtNum(k.completed_bookings)} · Отмен: ${k.cancellation_rate_pct ?? 0}%`,
      },
      {
        label: `Оборот мастеров (${days} дн.)`,
        value: fmtRub(k.gmv_period),
        delta: deltaPillHtml(k.gmv_delta_pct),
        sub: `Всего GMV: ${fmtRub(k.gmv_total)} · Средний чек: ${fmtRub(k.avg_ticket)}`,
      },
      {
        label: "Активные Pro",
        value: fmtNum(k.pro_active),
        delta: `<span class="delta-pill">${k.pro_conversion_pct ?? 0}% конв.</span>`,
        sub: `Активировали триал: ${fmtNum(k.trial_used_count)} · Оплат Stars: ${fmtNum(k.paid_pro_masters)}`,
      },
      {
        label: "Выручка Telegram Stars",
        value: `${fmtNum(k.stars_total)} ★`,
        delta: k.total_reviews > 0 ? `<span class="delta-pill">★ ${k.avg_rating}</span>` : "",
        sub: `За ${days} дн.: ${fmtNum(k.stars_period)} ★ · Отзывов: ${fmtNum(k.total_reviews)}`,
      },
    ];

    grid.innerHTML = cards
      .map(
        (c) => `
        <article class="kpi-card">
          <div class="kpi-top">
            <span class="kpi-label">${esc(c.label)}</span>
            ${c.delta}
          </div>
          <div class="kpi-value">${esc(c.value)}</div>
          <div class="kpi-sub">${esc(c.sub)}</div>
        </article>`
      )
      .join("");
  }

  function renderChart(series) {
    const container = document.getElementById("chart-container");
    if (!container) return;
    if (!series.length) {
      container.innerHTML = `<div class="empty-state">Нет данных за выбранный период.</div>`;
      return;
    }

    const metricKey = state.chartMetric;
    const metricMeta = CHART_METRIC_META[metricKey] || CHART_METRIC_META.gmv;
    const values = series.map((item) => Number(item[metricKey] || 0));
    const maxVal = Math.max(1, ...values);
    const activeIdx =
      state.hoveredDayIndex !== null && series[state.hoveredDayIndex]
        ? state.hoveredDayIndex
        : series.length - 1;
    const activeDay = series[activeIdx];

    const W = 720;
    const H = 200;
    const padL = 44;
    const padR = 12;
    const padT = 14;
    const padB = 26;
    const innerW = W - padL - padR;
    const innerH = H - padT - padB;
    const slotW = innerW / series.length;
    const barW = Math.max(4, Math.min(24, slotW * 0.64));

    const yTicks = [0, 0.5, 1];
    const gridLines = yTicks
      .map((ratio) => {
        const y = padT + innerH * (1 - ratio);
        const tickVal = Math.round(maxVal * ratio);
        const label = tickVal >= 1000 && metricKey === "gmv" ? `${Math.round(tickVal / 1000)}k` : fmtNum(tickVal);
        return `
          <line class="chart-grid-line" x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" />
          <text class="chart-axis-text" x="${padL - 8}" y="${(y + 3.5).toFixed(1)}" text-anchor="end">${esc(label)}</text>
        `;
      })
      .join("");

    const labelStep = series.length <= 14 ? 2 : series.length <= 31 ? 5 : 14;
    const barsHtml = series
      .map((item, idx) => {
        const val = Number(item[metricKey] || 0);
        const barH = val > 0 ? Math.max(4, (val / maxVal) * innerH) : 2;
        const x = padL + idx * slotW + (slotW - barW) / 2;
        const y = padT + innerH - barH;
        const isZero = val === 0 ? "is-zero" : "";
        const isActive = idx === activeIdx ? "is-active" : "";
        const showX = idx === 0 || idx === series.length - 1 || idx % labelStep === 0;
        const xLabel = showX
          ? `<text class="chart-axis-text" x="${(x + barW / 2).toFixed(1)}" y="${H - 6}" text-anchor="middle">${esc(item.label)}</text>`
          : "";
        return `
          <rect
            class="chart-bar ${isZero} ${isActive}"
            data-day-index="${idx}"
            x="${x.toFixed(1)}"
            y="${y.toFixed(1)}"
            width="${barW.toFixed(1)}"
            height="${barH.toFixed(1)}"
            rx="${Math.min(4, barW / 2).toFixed(1)}"
          />
          ${xLabel}
        `;
      })
      .join("");

    container.innerHTML = `
      <div class="chart-summary-bar">
        <span class="chart-tooltip-date">${esc(activeDay.date)} · ${esc(metricMeta.title)}</span>
        <div class="chart-tooltip-metrics">
          <span>Оборот: <strong>${esc(fmtRub(activeDay.gmv))}</strong></span>
          <span>Записи: <strong>${esc(fmtNum(activeDay.bookings_created))}</strong></span>
          <span>Новые мастера: <strong>${esc(fmtNum(activeDay.new_masters))}</strong></span>
          <span>Stars: <strong>${esc(fmtNum(activeDay.pro_stars))} ★</strong></span>
        </div>
      </div>
      <svg class="chart-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(metricMeta.title)}">
        ${gridLines}
        ${barsHtml}
      </svg>
    `;

    container.querySelectorAll(".chart-bar").forEach((bar) => {
      const idx = Number(bar.getAttribute("data-day-index"));
      bar.addEventListener("mouseenter", () => {
        if (state.hoveredDayIndex !== idx) {
          state.hoveredDayIndex = idx;
          renderChart(series);
        }
      });
      bar.addEventListener("click", () => {
        state.hoveredDayIndex = idx;
        renderChart(series);
      });
    });
  }

  function renderFunnel(funnel) {
    const el = document.getElementById("funnel-container");
    if (!el) return;
    if (!funnel.length) {
      el.innerHTML = `<div class="empty-state">Нет данных.</div>`;
      return;
    }
    const maxCount = Math.max(1, Number(funnel[0].count || 0));
    el.innerHTML = funnel
      .map((step) => {
        const count = Number(step.count || 0);
        const pct = Math.round((count / maxCount) * 100);
        return `
          <div class="bar-row">
            <div class="bar-meta">
              <span class="bar-name">${esc(step.label)}</span>
              <span class="bar-val">${esc(fmtNum(count))} · ${pct}%</span>
            </div>
            <div class="bar-track">
              <div class="bar-fill" style="width:${Math.max(count > 0 ? 4 : 0, pct)}%"></div>
            </div>
          </div>`;
      })
      .join("");
  }

  function renderNiches(niches) {
    const el = document.getElementById("niches-container");
    if (!el) return;
    if (!niches.length) {
      el.innerHTML = `<div class="empty-state">Нет ниш.</div>`;
      return;
    }
    el.innerHTML = niches
      .map((nb) => {
        const title = NICHE_NAMES[nb.key] || nb.label || nb.key;
        const pct = Number(nb.share_pct || 0);
        return `
          <div class="bar-row">
            <div class="bar-meta">
              <span class="bar-name">${esc(title)}</span>
              <span class="bar-val">${esc(fmtNum(nb.masters_count))} маст. (${pct}%)</span>
            </div>
            <div class="bar-track">
              <div class="bar-fill muted" style="width:${Math.max(nb.masters_count > 0 ? 4 : 0, pct)}%"></div>
            </div>
            <div class="niche-sub">Записей: ${esc(fmtNum(nb.bookings_total))} · Pro: ${esc(fmtNum(nb.pro_count))} · Оборот: ${esc(fmtRub(nb.gmv_total))}</div>
          </div>`;
      })
      .join("");
  }

  function renderMastersTable() {
    const tbody = document.getElementById("masters-tbody");
    const emptyEl = document.getElementById("masters-empty");
    const summaryEl = document.getElementById("masters-summary");
    if (!tbody || !state.data) return;

    const q = state.search.trim().toLowerCase();
    const allMasters = state.data.masters || [];
    const filtered = allMasters.filter((m) => {
      if (state.filterPlan === "pro" && (!m.is_pro || m.is_archived || m.is_banned)) return false;
      if (state.filterPlan === "free" && (m.is_pro || m.is_archived || m.is_banned)) return false;
      if (state.filterPlan === "archived" && !m.is_archived) return false;
      if (state.filterPlan === "banned" && !m.is_banned) return false;
      if (state.filterNiche !== "all" && m.niche !== state.filterNiche) return false;
      if (q) {
        const haystack = `${m.display_name} ${m.business_title} ${m.slug} ${m.tg_user_id}`.toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });

    if (summaryEl) {
      summaryEl.textContent = `Показано ${fmtNum(filtered.length)} из ${fmtNum(allMasters.length)} кабинетов`;
    }

    if (!filtered.length) {
      tbody.innerHTML = "";
      if (emptyEl) emptyEl.classList.remove("hidden");
      return;
    }
    if (emptyEl) emptyEl.classList.add("hidden");

    tbody.innerHTML = filtered
      .map((m) => {
        const nicheName = NICHE_NAMES[m.niche] || "Другие";
        let planHtml = "";
        if (m.is_banned) {
          planHtml = `<span class="badge badge-archived" title="${esc(m.ban_reason || "")}">Заблокирован</span>`;
        } else if (m.is_archived) {
          planHtml = `<span class="badge badge-archived">В архиве</span>`;
        } else if (m.is_pro) {
          planHtml = `<span class="badge badge-pro">Pro</span><span class="plan-until">до ${esc(fmtShortDate(m.pro_until))}</span>`;
        } else {
          planHtml = `<span class="badge badge-free">Free</span>`;
        }

        const ratingHtml =
          m.reviews_count > 0 && m.rating_avg !== null
            ? `<span class="rating-chip">★ ${esc(m.rating_avg)}</span> <span class="master-sub">(${esc(m.reviews_count)})</span>`
            : `<span class="master-sub">—</span>`;

        return `
          <tr>
            <td>
              <div class="master-cell">
                <div class="master-name-row">
                  <span>${esc(m.display_name)}</span>
                </div>
                <span class="master-sub">${esc(m.business_title)} · /${esc(m.slug)}</span>
              </div>
            </td>
            <td>${esc(nicheName)}</td>
            <td>${planHtml}</td>
            <td class="num">${esc(fmtNum(m.clients_count))} / ${esc(fmtNum(m.services_count))}</td>
            <td class="num">
              <strong>${esc(fmtNum(m.bookings_period))}</strong>
              <span class="master-sub"> / ${esc(fmtNum(m.bookings_total))}</span>
            </td>
            <td class="num">
              <strong>${esc(fmtRub(m.gmv_total))}</strong>
              <span class="master-sub">${m.gmv_period > 0 ? ` (${esc(fmtRub(m.gmv_period))})` : ""}</span>
            </td>
            <td class="num">${ratingHtml}</td>
            <td class="right">
              <div class="row-actions">
                <button
                  type="button"
                  class="btn btn-sm"
                  data-grant-master-id="${esc(m.id)}"
                >
                  + Pro
                </button>
                <button
                  type="button"
                  class="btn btn-sm ${m.is_banned ? "" : "btn-danger-outline"}"
                  data-ban-master-id="${esc(m.id)}"
                >
                  ${m.is_banned ? "Разбан" : "Бан"}
                </button>
              </div>
            </td>
          </tr>`;
      })
      .join("");

    tbody.querySelectorAll("[data-grant-master-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const masterId = Number(btn.getAttribute("data-grant-master-id"));
        const master = allMasters.find((item) => item.id === masterId);
        if (master) openGrantModal(master);
      });
    });

    tbody.querySelectorAll("[data-ban-master-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const masterId = Number(btn.getAttribute("data-ban-master-id"));
        const master = allMasters.find((item) => item.id === masterId);
        if (!master) return;
        if (master.is_banned) {
          try {
            await apiJson(`/api/masters/${master.id}/ban`, {
              method: "POST",
              body: JSON.stringify({ banned: false, reason: "" }),
            });
            showToast(`Блокировка снята с ${master.display_name}`);
            await loadAnalytics();
          } catch (err) {
            showToast(err.message || "Не удалось разблокировать мастера");
          }
        } else {
          openBanModal(master);
        }
      });
    });
  }

  function renderModeration(mod) {
    const reportsEl = document.getElementById("open-reports-list");
    const reportsPill = document.getElementById("open-reports-pill");
    const eventsEl = document.getElementById("mod-events-list");
    const eventsPill = document.getElementById("mod-events-pill");

    const openReports = mod.open_reports || [];
    const recentEvents = mod.recent_events || [];

    if (reportsPill) {
      reportsPill.textContent = fmtNum(openReports.length);
      reportsPill.className = `badge ${openReports.length > 0 ? "badge-archived" : "badge-free"}`;
    }
    if (eventsPill) {
      eventsPill.textContent = fmtNum(mod.blocked_events_period ?? recentEvents.length);
      eventsPill.className = "badge badge-free";
    }

    const reasonNames = {
      profanity: "Мат / оскорбления",
      spam: "Спам / реклама",
      fraud: "Мошенничество",
      adult: "Контент 18+",
      other: "Другое",
    };

    if (reportsEl) {
      if (!openReports.length) {
        reportsEl.innerHTML = `<div class="empty-state">Открытых жалоб нет.</div>`;
      } else {
        reportsEl.innerHTML = openReports
          .map((rp) => {
            const targetTxt =
              rp.target_type === "review"
                ? `Отзыв #${rp.target_id} (${rp.master_name})`
                : `Профиль ${rp.master_name} (/${rp.master_slug})`;
            const snippet = rp.target_type === "review" ? rp.review_comment : rp.details;
            return `
              <div class="mod-item">
                <div class="mod-top">
                  <strong style="font-size:13px;">${esc(targetTxt)}</strong>
                  <span class="badge badge-archived">${esc(reasonNames[rp.reason] || rp.reason)}</span>
                </div>
                <div class="feed-sub">От ID ${esc(rp.reporter_tg_user_id)} · ${esc(fmtDateTime(rp.created_at))}</div>
                ${snippet ? `<div class="mod-snippet">${esc(snippet)}</div>` : ""}
                <div class="mod-actions">
                  <button type="button" class="btn btn-sm" data-rp-dismiss="${esc(rp.id)}">Отклонить</button>
                  ${
                    rp.target_type === "review"
                      ? `<button type="button" class="btn btn-sm btn-danger-outline" data-rp-del-review="${esc(rp.id)}">Удалить отзыв</button>`
                      : ""
                  }
                  ${
                    rp.master_id
                      ? `<button type="button" class="btn btn-sm btn-danger-outline" data-rp-ban-master="${esc(rp.id)}" data-rp-reason="${esc(reasonNames[rp.reason] || rp.reason)}">Заблокировать мастера</button>`
                      : ""
                  }
                </div>
              </div>`;
          })
          .join("");

        reportsEl.querySelectorAll("[data-rp-dismiss]").forEach((btn) => {
          btn.addEventListener("click", () =>
            resolveReportAction(Number(btn.getAttribute("data-rp-dismiss")), { status: "dismissed" })
          );
        });
        reportsEl.querySelectorAll("[data-rp-del-review]").forEach((btn) => {
          btn.addEventListener("click", () =>
            resolveReportAction(Number(btn.getAttribute("data-rp-del-review")), {
              status: "resolved",
              delete_review: true,
            })
          );
        });
        reportsEl.querySelectorAll("[data-rp-ban-master]").forEach((btn) => {
          btn.addEventListener("click", () =>
            resolveReportAction(Number(btn.getAttribute("data-rp-ban-master")), {
              status: "resolved",
              ban_master: true,
              ban_reason: `По жалобе: ${btn.getAttribute("data-rp-reason") || "нарушение правил"}`,
            })
          );
        });
      }
    }

    const catLabels = {
      profanity: "Мат / оскорбления",
      adult_illegal: "18+ / нелегально",
      spam_links: "Спам / ссылки",
      spam_flood: "Флуд / КАПС",
      reserved_slug: "Запрещённый адрес",
      admin_ban: "Бан администратора",
      admin_unban: "Разбан",
      review_deleted: "Удалён отзыв",
      report_resolved: "Жалоба закрыта",
      report_dismissed: "Жалоба отклонена",
    };

    if (eventsEl) {
      if (!recentEvents.length) {
        eventsEl.innerHTML = `<div class="empty-state">Событий модерации пока нет.</div>`;
      } else {
        eventsEl.innerHTML = recentEvents
          .map((ev) => {
            const catLabel = catLabels[ev.category] || ev.category;
            const actor = ev.master_name ? `${ev.master_name} (ID ${ev.tg_user_id})` : `ID ${ev.tg_user_id}`;
            return `
              <div class="mod-item">
                <div class="mod-top">
                  <strong style="font-size:12.5px;">${esc(actor)}</strong>
                  <span class="badge ${ev.action === "blocked" || ev.action === "banned" ? "badge-archived" : "badge-free"}">${esc(catLabel)}</span>
                </div>
                <div class="feed-sub">${esc(ev.source)}${ev.field_name ? ` · ${esc(ev.field_name)}` : ""} · ${esc(fmtDateTime(ev.created_at))}</div>
                ${ev.snippet ? `<div class="mod-snippet">${esc(ev.snippet)}</div>` : ""}
              </div>`;
          })
          .join("");
      }
    }
  }

  async function resolveReportAction(reportId, payload) {
    try {
      await apiJson(`/api/reports/${reportId}/resolve`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      showToast(payload.status === "dismissed" ? "Жалоба отклонена" : "Меры по жалобе применены");
      await loadAnalytics();
    } catch (err) {
      showToast(err.message || "Не удалось обработать жалобу");
    }
  }

  // Ban Modal
  function openBanModal(master) {
    state.banMaster = master;
    const modal = document.getElementById("ban-modal");
    const sub = document.getElementById("ban-modal-subtitle");
    const input = document.getElementById("ban-reason-input");
    if (sub) sub.textContent = `${master.display_name} (/${master.slug})`;
    if (input) input.value = "";
    if (modal) modal.classList.remove("hidden");
  }

  function closeBanModal() {
    state.banMaster = null;
    const modal = document.getElementById("ban-modal");
    if (modal) modal.classList.add("hidden");
  }

  async function confirmBanMaster() {
    if (!state.banMaster) return;
    const btn = document.getElementById("ban-confirm-btn");
    const input = document.getElementById("ban-reason-input");
    const target = state.banMaster;
    const reason = (input?.value || "").trim() || "Нарушение правил платформы";
    btn.disabled = true;
    btn.textContent = "Блокируем…";
    try {
      await apiJson(`/api/masters/${target.id}/ban`, {
        method: "POST",
        body: JSON.stringify({ banned: true, reason }),
      });
      closeBanModal();
      showToast(`Мастер ${target.display_name} заблокирован`);
      await loadAnalytics();
    } catch (err) {
      showToast(err.message || "Не удалось заблокировать мастера");
    } finally {
      btn.disabled = false;
      btn.textContent = "Заблокировать";
    }
  }

  function renderRecentAppointments(items) {
    const el = document.getElementById("recent-appointments-list");
    if (!el) return;
    if (!items.length) {
      el.innerHTML = `<div class="empty-state">Записей пока нет.</div>`;
      return;
    }
    el.innerHTML = items
      .map((a) => {
        const st = APPT_STATUS[a.status] || { label: a.status, cls: "pending" };
        const amount = a.paid_amount !== null && a.paid_amount !== undefined ? a.paid_amount : a.price;
        return `
          <div class="feed-item">
            <div class="feed-main">
              <span class="feed-title">${esc(a.client_name)} → ${esc(a.master_name)}</span>
              <span class="feed-sub">${esc(a.service_name)} · ${esc(fmtDateTime(a.start_utc))}</span>
            </div>
            <div class="feed-right">
              <span class="feed-amount">${esc(fmtRub(amount))}</span>
              <span class="status-dot ${esc(st.cls)}">${esc(st.label)}</span>
            </div>
          </div>`;
      })
      .join("");
  }

  function renderRecentPayments(items) {
    const el = document.getElementById("recent-payments-list");
    if (!el) return;
    if (!items.length) {
      el.innerHTML = `<div class="empty-state">Событий подписки пока нет.</div>`;
      return;
    }
    const providerLabels = {
      telegram_stars: "Оплата Telegram Stars",
      demo_stars: "Демо-оплата Stars",
      trial: "Бесплатный триал",
      promo: "Промокод",
      admin: "Выдача администратором",
      admin_dashboard: "Выдача из панели аналитики",
    };
    el.innerHTML = items
      .map((p) => {
        const label = providerLabels[p.provider] || p.provider;
        const amountText =
          p.currency === "XTR" && p.amount > 0
            ? `${fmtNum(p.amount)} ★`
            : `+${fmtNum(p.days_granted)} дн.`;
        return `
          <div class="feed-item">
            <div class="feed-main">
              <span class="feed-title">${esc(p.master_name)}</span>
              <span class="feed-sub">${esc(label)} · ${esc(fmtDateTime(p.created_at))}</span>
            </div>
            <div class="feed-right">
              <span class="feed-amount">${esc(amountText)}</span>
              <span class="feed-sub">${esc(fmtNum(p.days_granted))} дн.</span>
            </div>
          </div>`;
      })
      .join("");
  }

  // Grant Pro Modal
  function openGrantModal(master) {
    state.grantMaster = master;
    state.grantDays = 30;
    const modal = document.getElementById("grant-modal");
    const sub = document.getElementById("grant-modal-subtitle");
    if (sub) {
      sub.textContent = `${master.display_name} (${master.business_title})`;
    }
    document.querySelectorAll("[data-grant-days]").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.getAttribute("data-grant-days")) === 30);
    });
    if (modal) modal.classList.remove("hidden");
  }

  function closeGrantModal() {
    state.grantMaster = null;
    const modal = document.getElementById("grant-modal");
    if (modal) modal.classList.add("hidden");
  }

  async function confirmGrantPro() {
    if (!state.grantMaster) return;
    const confirmBtn = document.getElementById("grant-confirm-btn");
    const target = state.grantMaster;
    confirmBtn.disabled = true;
    confirmBtn.textContent = "Применяем…";
    try {
      const res = await apiJson(`/api/masters/${target.id}/grant-pro`, {
        method: "POST",
        body: JSON.stringify({ days: state.grantDays }),
      });
      closeGrantModal();
      showToast(`Тариф Pro выдан мастеру ${target.display_name} до ${res.pro_until || "указанной даты"}`);
      await loadAnalytics();
    } catch (err) {
      showToast(err.message || "Не удалось выдать Pro");
    } finally {
      confirmBtn.disabled = false;
      confirmBtn.textContent = "Активировать Pro";
    }
  }

  // Wire up events
  function bindEvents() {
    document.querySelectorAll('[data-action="toggle-theme"]').forEach((btn) => {
      btn.addEventListener("click", () => {
        applyTheme(state.theme === "dark" ? "light" : "dark");
      });
    });

    const eyeBtn = document.getElementById("toggle-password-btn");
    const passInput = document.getElementById("login-password");
    if (eyeBtn && passInput) {
      eyeBtn.addEventListener("click", () => {
        const show = passInput.type === "password";
        passInput.type = show ? "text" : "password";
        eyeBtn.innerHTML = show ? SVG_ICONS.eyeOff : SVG_ICONS.eye;
      });
    }

    const loginForm = document.getElementById("login-form");
    if (loginForm) loginForm.addEventListener("submit", handleLoginSubmit);

    const logoutBtn = document.getElementById("logout-btn");
    if (logoutBtn) logoutBtn.addEventListener("click", handleLogout);

    const refreshBtn = document.getElementById("refresh-btn");
    if (refreshBtn) refreshBtn.addEventListener("click", loadAnalytics);

    const retryBtn = document.getElementById("retry-btn");
    if (retryBtn) retryBtn.addEventListener("click", loadAnalytics);

    document.querySelectorAll("[data-days]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextDays = Number(btn.getAttribute("data-days") || 30);
        if (nextDays === state.days) return;
        state.days = nextDays;
        document.querySelectorAll("[data-days]").forEach((b) => {
          b.classList.toggle("active", Number(b.getAttribute("data-days")) === nextDays);
        });
        loadAnalytics();
      });
    });

    document.querySelectorAll("#chart-metric-tabs [data-metric]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextMetric = btn.getAttribute("data-metric") || "gmv";
        state.chartMetric = nextMetric;
        document.querySelectorAll("#chart-metric-tabs [data-metric]").forEach((b) => {
          b.classList.toggle("active", b.getAttribute("data-metric") === nextMetric);
        });
        if (state.data) renderChart(state.data.daily_series || []);
      });
    });

    const searchInput = document.getElementById("masters-search");
    if (searchInput) {
      searchInput.addEventListener("input", (ev) => {
        state.search = ev.target.value || "";
        renderMastersTable();
      });
    }

    const planSelect = document.getElementById("filter-plan");
    if (planSelect) {
      planSelect.addEventListener("change", (ev) => {
        state.filterPlan = ev.target.value || "all";
        renderMastersTable();
      });
    }

    const nicheSelect = document.getElementById("filter-niche");
    if (nicheSelect) {
      nicheSelect.addEventListener("change", (ev) => {
        state.filterNiche = ev.target.value || "all";
        renderMastersTable();
      });
    }

    document.querySelectorAll("[data-grant-days]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.grantDays = Number(btn.getAttribute("data-grant-days") || 30);
        document.querySelectorAll("[data-grant-days]").forEach((b) => {
          b.classList.toggle("active", Number(b.getAttribute("data-grant-days")) === state.grantDays);
        });
      });
    });

    const modalClose = document.getElementById("grant-modal-close");
    if (modalClose) modalClose.addEventListener("click", closeGrantModal);
    const modalCancel = document.getElementById("grant-cancel-btn");
    if (modalCancel) modalCancel.addEventListener("click", closeGrantModal);
    const modalConfirm = document.getElementById("grant-confirm-btn");
    if (modalConfirm) modalConfirm.addEventListener("click", confirmGrantPro);
    const modalBackdrop = document.getElementById("grant-modal");
    if (modalBackdrop) {
      modalBackdrop.addEventListener("click", (ev) => {
        if (ev.target === modalBackdrop) closeGrantModal();
      });
    }

    const banClose = document.getElementById("ban-modal-close");
    if (banClose) banClose.addEventListener("click", closeBanModal);
    const banCancel = document.getElementById("ban-cancel-btn");
    if (banCancel) banCancel.addEventListener("click", closeBanModal);
    const banConfirm = document.getElementById("ban-confirm-btn");
    if (banConfirm) banConfirm.addEventListener("click", confirmBanMaster);
    const banBackdrop = document.getElementById("ban-modal");
    if (banBackdrop) {
      banBackdrop.addEventListener("click", (ev) => {
        if (ev.target === banBackdrop) closeBanModal();
      });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    initTheme();
    initStaticIcons();
    bindEvents();
    checkSessionAndBoot();
  });
})();
