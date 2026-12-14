import { apiFetch, copyText, getThemePreference, haptic, openExternalUrl, openTelegramInvoice, setThemePreference, state } from "../api.js";
import {
  buildShareTemplatesClient,
  downloadBlob,
  downloadSvgText,
  openTelegramShare,
  renderQrCardCanvasPng,
  renderQrMatrixSvg,
} from "../qr.js";
import {
  STATUS_META,
  WEEKDAYS_FULL,
  WEEKDAYS_SHORT,
  cleanNicheLabel,
  closeSheet,
  esc,
  formatDateFullRu,
  formatIsoLocal,
  formatMonthTitleRu,
  formatRub,
  formatShortDate,
  getMonthCells,
  getWeekCells,
  icon,
  initials,
  openSheet,
  pluralBookings,
  renderRevenueSvg,
  shiftMonth,
  toast,
  withSubmitLock,
} from "../ui.js";

const PAYMENT_LABELS = {
  cash: "Наличные",
  card: "Банковская карта",
  transfer: "Перевод",
  free: "Бесплатно",
};

export async function renderMasterTab(
  tab,
  container,
  {
    openProSheet,
    refreshBootstrap,
    onPreviewAsClient,
    onMasterArchived,
    initialProfileSub,
    onConsumeProfileSub,
    initialQrServiceId,
    onConsumeQrServiceId,
    onOpenQrStudio,
  }
) {
  if (tab === "bookings") return renderBookingsTab(container, { openProSheet });
  if (tab === "clients") return renderClientsTab(container, { openProSheet });
  if (tab === "catalog") return renderCatalogTab(container, { onOpenQrStudio });
  if (tab === "money") return renderMoneyTab(container, { openProSheet });
  if (tab === "profile") {
    return renderProfileTab(container, {
      openProSheet,
      refreshBootstrap,
      onPreviewAsClient,
      onMasterArchived,
      initialProfileSub,
      onConsumeProfileSub,
      initialQrServiceId,
      onConsumeQrServiceId,
    });
  }
}

// =====================================================================
// TAB 1: КАЛЕНДАРЬ И ЗАПИСИ (Apple Calendar + Day Agenda)
// =====================================================================

async function renderBookingsTab(container, { openProSheet }) {
  let viewMode = "calendar"; // 'calendar' | 'pending' | 'history'
  let calScale = "month"; // 'month' | 'week'
  let activeMonth = formatIsoLocal(new Date()).slice(0, 7);
  let selectedDate = null; // initialized from server's local today
  let cal = null;
  let loadedMonth = null;

  async function draw(forceReload = false) {
    if (!cal || activeMonth !== loadedMonth || forceReload) {
      cal = await apiFetch(`/api/master/calendar?month=${activeMonth}`, forceReload ? { fresh: true } : {});
      loadedMonth = activeMonth;
    }
    if (!selectedDate) {
      selectedDate = cal.today;
    }

    const pendingAll = cal.pending_appointments || [];
    const subTabs = [
      ["calendar", "Календарь"],
      ["pending", pendingAll.length ? `Ждут ${pendingAll.length}` : "Ожидают"],
      ["history", "История"],
    ];

    let bodyHtml = "";

    if (viewMode === "calendar") {
      const cells = calScale === "month" ? getMonthCells(cal.month) : getWeekCells(selectedDate);
      const dayAppts = (cal.appointments || []).filter((a) => a.local_date === selectedDate);
      const activeDayAppts = dayAppts.filter((a) => !a.status.startsWith("cancelled"));
      const daySum = activeDayAppts
        .filter((a) => a.status !== "no_show")
        .reduce((acc, a) => acc + (a.paid_amount ?? a.price), 0);

      bodyHtml = `
        ${
          pendingAll.length
            ? `<button id="cal-pending-banner" class="pending-banner">
                 <span>Ожидают подтверждения: ${pendingAll.length}</span>
                 <span class="chevron" style="color:var(--amber); opacity:1;">${icon("chevron", 15)}</span>
               </button>`
            : ""
        }

        <div class="cal-card">
          <div class="cal-head">
            <div class="cal-month-label">${esc(formatMonthTitleRu(cal.month))}</div>
            <div class="cal-controls">
              <div class="seg-control">
                <button class="seg-btn ${calScale === "month" ? "active" : ""}" data-scale="month" style="padding:3px 8px; font-size:12px;">Месяц</button>
                <button class="seg-btn ${calScale === "week" ? "active" : ""}" data-scale="week" style="padding:3px 8px; font-size:12px;">Неделя</button>
              </div>
              ${
                selectedDate !== cal.today || cal.month !== cal.today.slice(0, 7)
                  ? `<button id="cal-today" class="cal-today-btn">Сегодня</button>`
                  : ""
              }
              <button id="cal-prev" class="cal-nav-btn" aria-label="Предыдущий">${icon("chevronLeft", 15)}</button>
              <button id="cal-next" class="cal-nav-btn" aria-label="Следующий">${icon("chevronRight", 15)}</button>
            </div>
          </div>

          <div class="cal-weekdays">
            ${WEEKDAYS_SHORT.map((w) => `<div class="cal-wd">${w}</div>`).join("")}
          </div>

          <div class="cal-grid">
            ${cells
              .map((c) => {
                const info = cal.days?.[c.iso] || null;
                const isToday = c.iso === cal.today;
                const isSel = c.iso === selectedDate;
                const isOff = info ? !info.is_working || info.is_blocked : false;
                const dots = [];
                if (info?.confirmed) dots.push('<span class="cal-dot confirmed"></span>');
                if (info?.pending) dots.push('<span class="cal-dot pending"></span>');
                if (info?.completed) dots.push('<span class="cal-dot completed"></span>');

                return `
                  <button class="cal-cell ${c.inMonth ? "" : "is-out"} ${isOff ? "is-off" : ""} ${isToday ? "is-today" : ""} ${isSel ? "is-selected" : ""}" data-day="${c.iso}">
                    <span class="cal-day-num tnum">${c.day}</span>
                    <span class="cal-dots">${dots.join("")}</span>
                  </button>
                `;
              })
              .join("")}
          </div>
        </div>

        <div class="day-agenda-head">
          <div class="day-agenda-title">${esc(formatDateFullRu(selectedDate))}</div>
          <div class="day-agenda-meta tnum">
            ${activeDayAppts.length ? `${pluralBookings(activeDayAppts.length)} · ${formatRub(daySum)}` : "Свободный день"}
          </div>
        </div>

        ${
          dayAppts.length
            ? `<div class="list-group">
                ${dayAppts.map((a) => appointmentRowHtml(a, false)).join("")}
                <button id="btn-add-on-day" class="list-row list-row-action">
                  ${icon("plus", 14)}
                  <span>Добавить запись на ${formatShortDate(selectedDate)}</span>
                </button>
              </div>`
            : `<div class="list-group">
                <div class="list-row list-row-static" style="justify-content:center; padding:20px 14px;">
                  <span class="muted">На этот день записей нет</span>
                </div>
                <button id="btn-add-on-day" class="list-row list-row-action">
                  ${icon("plus", 14)}
                  <span>Записать клиента на ${formatShortDate(selectedDate)}</span>
                </button>
              </div>`
        }
      `;
    } else if (viewMode === "pending") {
      bodyHtml = pendingAll.length
        ? `<div class="list-group">${pendingAll.map((a) => appointmentRowHtml(a, true)).join("")}</div>`
        : `<div class="empty-state">Заявок на подтверждение нет.</div>`;
    } else {
      const hist = await apiFetch("/api/master/appointments?tab=history");
      const items = hist.appointments || [];
      bodyHtml = items.length
        ? `<div class="list-group">${items.map((a) => appointmentRowHtml(a, true)).join("")}</div>`
        : `<div class="empty-state">История записей пока пуста.</div>`;
    }

    container.innerHTML = `
      <div class="agenda-head">
        <div style="min-width:0;">
          <h1 class="page-title">Календарь</h1>
          <div class="page-sub tnum">За месяц: ${pluralBookings(cal.month_bookings)} · ${formatRub(cal.month_revenue)}</div>
        </div>
        <div class="header-actions">
          <button id="btn-free-windows" class="btn btn-secondary btn-sm">
            ${icon("share", 14)}
            <span>Окошки</span>
          </button>
          <button id="btn-manual-book" class="btn btn-primary btn-sm">
            ${icon("plus", 14)}
            <span>Запись</span>
          </button>
        </div>
      </div>

      <div class="seg-tabs">
        ${subTabs
          .map(
            ([id, label]) =>
              `<button class="seg-tab ${id === viewMode ? "active" : ""}" data-view="${id}">${esc(label)}</button>`
          )
          .join("")}
      </div>

      ${bodyHtml}
    `;

    // View mode switching
    container.querySelectorAll("[data-view]").forEach((el) => {
      el.addEventListener("click", () => {
        viewMode = el.dataset.view;
        haptic();
        draw();
      });
    });

    container.querySelector("#cal-pending-banner")?.addEventListener("click", () => {
      viewMode = "pending";
      haptic();
      draw();
    });

    // Calendar scale (month/week)
    container.querySelectorAll("[data-scale]").forEach((el) => {
      el.addEventListener("click", () => {
        calScale = el.dataset.scale;
        haptic();
        draw();
      });
    });

    container.querySelector("#cal-today")?.addEventListener("click", () => {
      selectedDate = cal.today;
      activeMonth = cal.today.slice(0, 7);
      haptic();
      draw();
    });

    container.querySelector("#cal-prev")?.addEventListener("click", () => {
      if (calScale === "week") {
        const dt = new Date(`${selectedDate}T12:00:00`);
        dt.setDate(dt.getDate() - 7);
        selectedDate = formatIsoLocal(dt);
        activeMonth = selectedDate.slice(0, 7);
      } else {
        activeMonth = shiftMonth(cal.month, -1);
        selectedDate = `${activeMonth}-01`;
      }
      haptic();
      draw();
    });

    container.querySelector("#cal-next")?.addEventListener("click", () => {
      if (calScale === "week") {
        const dt = new Date(`${selectedDate}T12:00:00`);
        dt.setDate(dt.getDate() + 7);
        selectedDate = formatIsoLocal(dt);
        activeMonth = selectedDate.slice(0, 7);
      } else {
        activeMonth = shiftMonth(cal.month, 1);
        selectedDate = `${activeMonth}-01`;
      }
      haptic();
      draw();
    });

    container.querySelectorAll("[data-day]").forEach((el) => {
      el.addEventListener("click", () => {
        const iso = el.dataset.day;
        selectedDate = iso;
        if (iso.slice(0, 7) !== activeMonth) {
          activeMonth = iso.slice(0, 7);
        }
        haptic();
        draw();
      });
    });

    container.querySelector("#btn-free-windows").addEventListener("click", () => {
      openFreeWindowsSheet();
    });

    container.querySelector("#btn-manual-book").addEventListener("click", () => {
      openManualBookingSheet(null, () => draw(true), selectedDate);
    });

    container.querySelector("#btn-add-on-day")?.addEventListener("click", () => {
      openManualBookingSheet(null, () => draw(true), selectedDate);
    });

    // Click appointment row
    const allDisplayed = [...(cal.appointments || []), ...pendingAll];
    container.querySelectorAll("[data-appt-id]").forEach((el) => {
      el.addEventListener("click", async () => {
        const id = Number(el.dataset.apptId);
        let appt = allDisplayed.find((x) => x.id === id);
        if (!appt && viewMode === "history") {
          const hist = await apiFetch("/api/master/appointments?tab=history");
          appt = hist.appointments.find((x) => x.id === id);
        }
        if (appt) openAppointmentSheet(appt, () => draw(true));
      });
    });
  }

  await draw();
}

function appointmentRowHtml(a, showDate) {
  const st = STATUS_META[a.status] || { label: a.status, cls: "pending" };
  return `
    <button class="list-row" data-appt-id="${a.id}">
      <div class="appt-time-block tnum">
        <div class="appt-time-val">${esc(a.local_time)}</div>
        <div class="appt-dur-val">${showDate ? formatShortDate(a.local_date) : `${a.duration_min} мин`}</div>
      </div>
      <span class="status-bar ${st.cls}"></span>
      <div class="row-main">
        <div class="row-title">${esc(a.client_name)}</div>
        <div class="row-sub">${esc(a.service_name)}${a.status === "pending" ? " — ожидает" : a.status.startsWith("cancelled") ? " — отменена" : ""}</div>
      </div>
      <div class="row-right">
        <span class="row-price tnum">${formatRub(a.paid_amount ?? a.price)}</span>
        <span class="chevron">${icon("chevron", 15)}</span>
      </div>
    </button>
  `;
}

function openAppointmentSheet(appt, onChange) {
  const st = STATUS_META[appt.status] || { label: appt.status, cls: "pending" };
  const canAct = appt.status === "pending" || appt.status === "confirmed";

  const body = openSheet(`
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
      <h3 style="margin:0; font-size:18px; font-weight:700;">Запись #${appt.id}</h3>
      <span class="status-tag ${st.cls}">${esc(st.label)}</span>
    </div>

    <div class="list-group" style="margin-bottom:14px;">
      <div class="list-row list-row-static">
        <div class="row-main">
          <div class="row-title">${esc(appt.client_name)}</div>
          <div class="row-sub tnum">${esc(appt.local_label)} · ${appt.duration_min} мин</div>
        </div>
        <div class="row-price tnum">${formatRub(appt.price)}</div>
      </div>
      <div class="list-row list-row-static">
        <div class="row-main">
          <div class="row-sub">Услуга</div>
          <div class="row-title">${esc(appt.service_name)}</div>
        </div>
      </div>
      ${
        appt.client_phone
          ? `<div class="list-row list-row-static">
               <div class="row-main">
                 <div class="row-sub">Телефон</div>
                 <a href="tel:${esc(appt.client_phone)}" class="row-title tnum" style="color:var(--tint); text-decoration:none;">${esc(appt.client_phone)}</a>
               </div>
             </div>`
          : ""
      }
      ${
        appt.client_tg_username
          ? `<div class="list-row list-row-static">
               <div class="row-main">
                 <div class="row-sub">Telegram</div>
                 <a href="https://t.me/${esc(appt.client_tg_username)}" target="_blank" class="row-title" style="color:var(--tint); text-decoration:none;">@${esc(appt.client_tg_username)}</a>
               </div>
             </div>`
          : ""
      }
      ${
        appt.client_comment
          ? `<div class="list-row list-row-static">
               <div class="row-main">
                 <div class="row-sub">Комментарий клиента</div>
                 <div style="font-size:14px; margin-top:2px;">${esc(appt.client_comment)}</div>
               </div>
             </div>`
          : ""
      }
    </div>

    ${
      canAct
        ? `
      <div style="display:flex; flex-direction:column; gap:8px; margin-bottom:14px;">
        ${appt.status === "pending" ? `<button id="act-confirm" class="btn btn-primary btn-full">Подтвердить запись</button>` : ""}
        <button id="act-pay-open" class="btn btn-green btn-full">Завершить и принять оплату</button>
        <button id="act-resch-open" class="btn btn-secondary btn-full">Перенести дату или время</button>
        <div class="btn-row">
          <button id="act-noshow" class="btn btn-secondary">Неявка</button>
          <button id="act-cancel" class="btn btn-danger">Отменить</button>
        </div>
      </div>
      <div id="resch-box" class="panel hidden" style="margin-bottom:14px;">
        <div class="btn-row">
          <div class="field">
            <label>Новая дата</label>
            <input id="rs-date" class="input tnum" type="date" value="${esc(appt.local_date)}" />
          </div>
          <div class="field">
            <label>Новое время</label>
            <input id="rs-time" class="input tnum" type="time" value="${esc(appt.local_time)}" />
          </div>
        </div>
        <div id="rs-slots" class="field"></div>
        <button id="rs-go" class="btn btn-primary btn-full">Сохранить перенос</button>
      </div>
      <div id="pay-box" class="panel hidden" style="margin-bottom:14px;">
        <div class="field">
          <label>Полученная сумма (₽)</label>
          <input id="pay-amount" class="input tnum" type="number" min="0" value="${appt.price}" />
        </div>
        <div class="field" style="margin-bottom:0;">
          <label>Способ оплаты</label>
          <div class="btn-row">
            <button class="btn btn-secondary btn-sm" data-pay-method="cash">Наличные</button>
            <button class="btn btn-secondary btn-sm" data-pay-method="card">Карта</button>
            <button class="btn btn-secondary btn-sm" data-pay-method="transfer">Перевод</button>
            <button class="btn btn-secondary btn-sm" data-pay-method="free">Бесплатно</button>
          </div>
        </div>
      </div>
    `
        : ""
    }

    <div class="field">
      <label>Заметка мастера</label>
      <textarea id="appt-note" class="textarea" placeholder="Формула, пожелания, итоги занятия…">${esc(appt.master_note)}</textarea>
    </div>
    <button id="act-save-note" class="btn btn-secondary btn-full">Сохранить заметку</button>
  `);

  withSubmitLock(body.querySelector("#act-confirm"), async () => {
    await apiFetch(`/api/master/appointments/${appt.id}/confirm`, { method: "POST" });
    toast("Запись подтверждена");
    closeSheet();
    onChange();
  });

  async function loadReschSlots() {
    const dt = body.querySelector("#rs-date")?.value;
    const box = body.querySelector("#rs-slots");
    if (!dt || !box || !appt.master_slug) return;
    try {
      const res = await apiFetch(
        `/api/public/master/${encodeURIComponent(appt.master_slug)}/slots?service_id=${appt.service_id}&date=${dt}`
      );
      const slots = res.slots || [];
      if (!slots.length) {
        box.innerHTML = `<div class="muted" style="font-size:12px;">Свободных окон нет — можно указать время вручную.</div>`;
        return;
      }
      box.innerHTML = `
        <label>Свободные окна</label>
        <div class="slot-grid">
          ${slots.slice(0, 12).map((tm) => `<button type="button" class="slot-btn tnum" data-rstm="${tm}">${tm}</button>`).join("")}
        </div>
      `;
      box.querySelectorAll("[data-rstm]").forEach((btn) => {
        btn.addEventListener("click", () => {
          body.querySelector("#rs-time").value = btn.dataset.rstm;
          box.querySelectorAll("[data-rstm]").forEach((b) => b.classList.toggle("active", b === btn));
        });
      });
    } catch {
      box.innerHTML = "";
    }
  }

  body.querySelector("#act-resch-open")?.addEventListener("click", async () => {
    const box = body.querySelector("#resch-box");
    box.classList.toggle("hidden");
    if (!box.classList.contains("hidden")) {
      await loadReschSlots();
    }
  });
  body.querySelector("#rs-date")?.addEventListener("change", loadReschSlots);

  withSubmitLock(body.querySelector("#rs-go"), async () => {
    try {
      await apiFetch(`/api/master/appointments/${appt.id}/reschedule`, {
        method: "POST",
        body: {
          date: body.querySelector("#rs-date").value,
          time: body.querySelector("#rs-time").value,
        },
      });
      haptic("medium");
      toast("Запись перенесена");
      closeSheet();
      onChange();
    } catch (err) {
      toast(err.message, true);
    }
  });

  body.querySelector("#act-pay-open")?.addEventListener("click", () => {
    body.querySelector("#pay-box").classList.toggle("hidden");
  });

  body.querySelectorAll("[data-pay-method]").forEach((btn) => {
    withSubmitLock(btn, async () => {
      const method = btn.dataset.payMethod;
      const amount = Number(body.querySelector("#pay-amount").value || 0);
      await apiFetch(`/api/master/appointments/${appt.id}/complete`, {
        method: "POST",
        body: { payment_method: method, paid_amount: amount },
      });
      haptic("medium");
      toast("Визит завершён и оплата учтена");
      closeSheet();
      onChange();
    });
  });

  withSubmitLock(body.querySelector("#act-noshow"), async () => {
    await apiFetch(`/api/master/appointments/${appt.id}/noshow`, { method: "POST" });
    toast("Отмечена неявка");
    closeSheet();
    onChange();
  });

  withSubmitLock(body.querySelector("#act-cancel"), async () => {
    await apiFetch(`/api/master/appointments/${appt.id}/cancel`, { method: "POST" });
    toast("Запись отменена");
    closeSheet();
    onChange();
  });

  withSubmitLock(body.querySelector("#act-save-note"), async () => {
    const note = body.querySelector("#appt-note").value;
    await apiFetch(`/api/master/appointments/${appt.id}/note`, {
      method: "PATCH",
      body: { master_note: note },
    });
    toast("Заметка сохранена");
    closeSheet();
    onChange();
  });
}

async function openFreeWindowsSheet() {
  const svcData = await apiFetch("/api/master/services");
  const services = (svcData.services || []).filter((s) => s.is_active);
  if (!services.length) {
    toast("Сначала добавьте активную услугу", true);
    return;
  }

  const body = openSheet(`
    <h3 style="margin:0 0 12px; font-size:18px; font-weight:700;">Свободные окошки для сторис</h3>
    <div class="btn-row" style="margin-bottom:10px;">
      <div class="field" style="margin-bottom:0;">
        <label>Услуга</label>
        <select id="fw-svc" class="select">
          ${services.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("")}
        </select>
      </div>
      <div class="field" style="margin-bottom:0;">
        <label>Период</label>
        <select id="fw-days" class="select">
          <option value="3">3 дня</option>
          <option value="7" selected>7 дней</option>
          <option value="14">14 дней</option>
        </select>
      </div>
    </div>
    <div class="field">
      <label>Готовый текст для соцсетей и канала</label>
      <textarea id="fw-text" class="textarea free-win-preview">Загружаем окошки…</textarea>
    </div>
    <div class="qr-inline-sheet-card" id="fw-qr-card">
      <button id="fw-qr-thumb" type="button" class="qr-thumb-btn" title="Открыть QR крупно" aria-label="Открыть QR-код во весь экран">
        <div class="spinner" style="width:20px;height:20px;"></div>
      </button>
      <div class="qr-inline-sheet-meta">
        <div class="qr-inline-sheet-title">QR-код для записи</div>
        <div id="fw-qr-url" class="qr-inline-sheet-url tnum">Формируем ссылку…</div>
        <div class="qr-inline-sheet-actions">
          <button id="fw-share" type="button" class="btn btn-secondary btn-sm">${icon("share", 13)}<span>Поделиться</span></button>
          <button id="fw-send-qr" type="button" class="btn btn-secondary btn-sm">${icon("send", 13)}<span>QR в чат</span></button>
        </div>
      </div>
    </div>
    <button id="fw-copy" class="btn btn-primary btn-full">${icon("copy", 14)}<span>Копировать текст</span></button>
  `);

  let latestRes = null;
  let reqSeq = 0;

  async function refreshText() {
    const seq = ++reqSeq;
    const svcId = body.querySelector("#fw-svc").value;
    const days = body.querySelector("#fw-days").value;
    const res = await apiFetch(`/api/master/free-windows?service_id=${svcId}&days=${days}`);
    if (seq !== reqSeq) return;
    latestRes = res;
    body.querySelector("#fw-text").value = res.text;
    const urlEl = body.querySelector("#fw-qr-url");
    if (urlEl) urlEl.textContent = res.booking_link || "";
    const thumbEl = body.querySelector("#fw-qr-thumb");
    if (thumbEl && res.qr_matrix) {
      thumbEl.innerHTML = renderQrMatrixSvg(res.qr_matrix, {
        size: 72,
        style: "rounded",
        includeBrand: true,
      });
    }
  }

  body.querySelector("#fw-svc").addEventListener("change", refreshText);
  body.querySelector("#fw-days").addEventListener("change", refreshText);
  await refreshText();

  body.querySelector("#fw-qr-thumb")?.addEventListener("click", () => {
    if (!latestRes?.qr_matrix) return;
    const master = state.bootstrap?.master || { display_name: "Специалист", business_title: "" };
    haptic();
    openFullscreenQrSheet({
      matrix: latestRes.qr_matrix,
      style: "rounded",
      includeBrand: true,
      master,
      service: { name: latestRes.service_name, price: latestRes.service_price ?? 0, id: latestRes.service_id },
      url: latestRes.booking_link,
      target: latestRes.links?.bot ? "bot" : "webapp",
      showBranding: !master.is_pro,
    });
  });

  body.querySelector("#fw-share")?.addEventListener("click", async () => {
    if (!latestRes?.booking_link) return;
    haptic();
    await openTelegramShare(latestRes.booking_link, latestRes.text, () => toast("Ссылка скопирована"));
  });

  withSubmitLock(body.querySelector("#fw-send-qr"), async () => {
    if (!latestRes?.qr_matrix) return;
    const master = state.bootstrap?.master || { display_name: "Специалист", business_title: "", is_pro: false };
    try {
      const res = await sendStudioQrToBot({
        matrix: latestRes.qr_matrix,
        style: "rounded",
        includeBrand: true,
        master,
        service: { name: latestRes.service_name, price: latestRes.service_price ?? 0, id: latestRes.service_id },
        url: latestRes.booking_link,
        target: latestRes.links?.bot ? "bot" : "webapp",
        showBranding: !master.is_pro,
      });
      haptic();
      toast(res.message || "QR-визитка отправлена в чат бота");
    } catch (err) {
      toast(err.message, true);
    }
  });

  body.querySelector("#fw-copy").addEventListener("click", async () => {
    await copyText(body.querySelector("#fw-text").value);
    haptic();
    toast("Текст со свободными окнами скопирован");
  });
}

async function openManualBookingSheet(preselectedClientId, onDone, preselectedDate = null) {
  const [clientsData, svcData] = await Promise.all([
    apiFetch("/api/master/clients"),
    apiFetch("/api/master/services"),
  ]);
  const clients = clientsData.clients;
  const services = svcData.services.filter((s) => s.is_active);
  if (!services.length) {
    toast("Сначала добавьте активную услугу", true);
    return;
  }

  const masterSlug = state.bootstrap?.master?.slug || "";
  const defaultDate = preselectedDate || formatIsoLocal(new Date());
  let creatingNewClient = clients.length === 0;

  const body = openSheet(`
    <h3 style="margin:0 0 14px; font-size:18px; font-weight:700;">Новая запись</h3>

    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
      <label style="font-size:12px; font-weight:600; color:var(--muted);">Клиент</label>
      ${
        clients.length
          ? `<button type="button" id="mb-toggle-cli" style="border:none; background:transparent; color:var(--tint); font-family:inherit; font-size:12px; font-weight:600; cursor:pointer; padding:0;">
               ${creatingNewClient ? "Выбрать из базы" : "+ Новый клиент"}
             </button>`
          : ""
      }
    </div>

    <div id="mb-existing-wrap" class="field ${creatingNewClient ? "hidden" : ""}">
      <select id="mb-client" class="select">
        ${clients
          .map(
            (c) =>
              `<option value="${c.id}" ${c.id === preselectedClientId ? "selected" : ""}>${esc(c.name)}${
                c.phone ? ` (${esc(c.phone)})` : ""
              }</option>`
          )
          .join("")}
      </select>
    </div>

    <div id="mb-new-wrap" class="${creatingNewClient ? "" : "hidden"}">
      <div class="btn-row" style="margin-bottom:12px;">
        <input id="mb-new-name" class="input" placeholder="Имя клиента" />
        <input id="mb-new-phone" class="input tnum" placeholder="Телефон" />
      </div>
    </div>

    <div class="field">
      <label>Услуга</label>
      <select id="mb-service" class="select">
        ${services.map((s) => `<option value="${s.id}">${esc(s.name)} — ${formatRub(s.price)} (${s.duration_min} мин)</option>`).join("")}
      </select>
    </div>
    <div class="btn-row">
      <div class="field">
        <label>Дата</label>
        <input id="mb-date" class="input tnum" type="date" value="${esc(defaultDate)}" />
      </div>
      <div class="field">
        <label>Время</label>
        <input id="mb-time" class="input tnum" type="time" value="12:00" />
      </div>
    </div>
    <div id="mb-slots-wrap" class="field"></div>
    <div class="field">
      <label>Заметка</label>
      <input id="mb-note" class="input" placeholder="Например: снятие предыдущего покрытия" />
    </div>
    <button id="mb-submit" class="btn btn-primary btn-full">Создать запись</button>
  `);

  const toggleBtn = body.querySelector("#mb-toggle-cli");
  toggleBtn?.addEventListener("click", () => {
    creatingNewClient = !creatingNewClient;
    body.querySelector("#mb-existing-wrap").classList.toggle("hidden", creatingNewClient);
    body.querySelector("#mb-new-wrap").classList.toggle("hidden", !creatingNewClient);
    toggleBtn.textContent = creatingNewClient ? "Выбрать из базы" : "+ Новый клиент";
  });

  async function refreshFreeSlots() {
    const slotsWrap = body.querySelector("#mb-slots-wrap");
    if (!masterSlug) return;
    const svcId = body.querySelector("#mb-service").value;
    const dt = body.querySelector("#mb-date").value;
    if (!svcId || !dt) return;
    try {
      const res = await apiFetch(`/api/public/master/${encodeURIComponent(masterSlug)}/slots?service_id=${svcId}&date=${dt}`);
      const slots = res.slots || [];
      if (!slots.length) {
        slotsWrap.innerHTML = `<div class="muted" style="font-size:12px;">Свободных окон по графику нет — можно указать любое время вручную.</div>`;
        return;
      }
      const timeInp = body.querySelector("#mb-time");
      if (!slots.includes(timeInp.value)) {
        timeInp.value = slots[0];
      }
      slotsWrap.innerHTML = `
        <label>Свободные окна</label>
        <div class="slot-grid">
          ${slots
            .slice(0, 12)
            .map((tm) => `<button type="button" class="slot-btn tnum ${timeInp.value === tm ? "active" : ""}" data-pick-tm="${tm}">${tm}</button>`)
            .join("")}
        </div>
      `;
      slotsWrap.querySelectorAll("[data-pick-tm]").forEach((btn) => {
        btn.addEventListener("click", () => {
          timeInp.value = btn.dataset.pickTm;
          slotsWrap.querySelectorAll("[data-pick-tm]").forEach((b) => b.classList.toggle("active", b === btn));
        });
      });
    } catch {
      slotsWrap.innerHTML = "";
    }
  }

  body.querySelector("#mb-service").addEventListener("change", refreshFreeSlots);
  body.querySelector("#mb-date").addEventListener("change", refreshFreeSlots);
  await refreshFreeSlots();

  body.querySelector("#mb-submit").addEventListener("click", async () => {
    try {
      let clientId;
      if (creatingNewClient) {
        const newName = body.querySelector("#mb-new-name").value.trim();
        const newPhone = body.querySelector("#mb-new-phone").value.trim();
        const created = await apiFetch("/api/master/clients", {
          method: "POST",
          body: { name: newName, phone: newPhone },
        });
        clientId = created.client.id;
      } else {
        clientId = Number(body.querySelector("#mb-client").value);
      }

      await apiFetch("/api/master/appointments", {
        method: "POST",
        body: {
          client_id: clientId,
          service_id: Number(body.querySelector("#mb-service").value),
          date: body.querySelector("#mb-date").value,
          time: body.querySelector("#mb-time").value,
          master_note: body.querySelector("#mb-note").value,
        },
      });
      haptic("medium");
      toast("Запись создана");
      closeSheet();
      onDone();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

// =====================================================================
// TAB 2: КЛИЕНТЫ
// =====================================================================

async function renderClientsTab(container, { openProSheet }) {
  let filterMode = "all";
  let query = "";
  const isPro = state.bootstrap?.master?.is_pro;

  // Mount shell once so search input keeps focus across keystrokes
  container.innerHTML = `
    <div class="agenda-head">
      <div>
        <h1 class="page-title">Клиенты</h1>
        <div id="cli-count" class="page-sub tnum">Загружаем…</div>
      </div>
      <button id="btn-add-client" class="btn btn-primary btn-sm">
        ${icon("plus", 14)}
        <span>Клиент</span>
      </button>
    </div>

    <div class="search-wrap">
      <span class="search-icon">${icon("search", 15)}</span>
      <input id="cli-search" class="input" type="search" placeholder="Поиск по имени или телефону" value="" />
    </div>

    <div class="seg-tabs">
      <button class="seg-tab active" data-filter="all">Все</button>
      <button class="seg-tab" data-filter="vip">VIP ${isPro ? "" : icon("lock", 12)}</button>
      <button class="seg-tab" data-filter="sleeping">Спящие ${isPro ? "" : icon("lock", 12)}</button>
    </div>

    <div id="cli-results"></div>
  `;

  async function refreshClients() {
    let data;
    try {
      data = await apiFetch(
        `/api/master/clients?filter=${filterMode}&q=${encodeURIComponent(query)}`
      );
    } catch (err) {
      if (err.status === 402) {
        filterMode = "all";
        container.querySelectorAll("[data-filter]").forEach((b) => b.classList.toggle("active", b.dataset.filter === "all"));
        return refreshClients();
      }
      throw err;
    }

    const clients = data.clients;
    container.querySelector("#cli-count").textContent = `Всего в базе: ${clients.length}`;
    const box = container.querySelector("#cli-results");

    box.innerHTML = clients.length
      ? `<div class="list-group">
          ${clients
            .map(
              (c) => `
            <button class="list-row" data-cli-id="${c.id}">
              <div class="avatar-circle">${esc(initials(c.name))}</div>
              <div class="row-main">
                <div class="row-title">
                  ${esc(c.name)}${c.tags ? `<span class="tag-pill">${esc(c.tags)}</span>` : ""}
                </div>
                <div class="row-sub tnum">${c.phone ? esc(c.phone) : "Без телефона"}</div>
              </div>
              <div class="row-right">
                <div style="text-align:right;">
                  <div class="row-price tnum">${formatRub(c.ltv)}</div>
                  <div class="row-sub tnum">${c.visits_count} виз.</div>
                </div>
                <span class="chevron">${icon("chevron", 15)}</span>
              </div>
            </button>
          `
            )
            .join("")}
        </div>`
      : `<div class="empty-state">Клиенты не найдены</div>`;

    box.querySelectorAll("[data-cli-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        openClientDetailSheet(Number(btn.dataset.cliId), () => refreshClients(), openProSheet);
      });
    });
  }

  const searchInput = container.querySelector("#cli-search");
  let timer = null;
  searchInput.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      query = searchInput.value;
      refreshClients();
    }, 180);
  });

  container.querySelectorAll("[data-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.filter;
      if ((next === "vip" || next === "sleeping") && !isPro) {
        openProSheet("Фильтры VIP и «Спящие клиенты» доступны на тарифе Pro");
        return;
      }
      filterMode = next;
      container.querySelectorAll("[data-filter]").forEach((b) => b.classList.toggle("active", b === btn));
      refreshClients();
    });
  });

  container.querySelector("#btn-add-client").addEventListener("click", () => {
    openAddClientSheet(() => refreshClients());
  });

  await refreshClients();
}

function openAddClientSheet(onCreated) {
  const body = openSheet(`
    <h3 style="margin:0 0 14px; font-size:18px; font-weight:700;">Новый клиент</h3>
    <div class="field">
      <label>Имя</label>
      <input id="nc-name" class="input" placeholder="Например: Ольга Смирнова" />
    </div>
    <div class="field">
      <label>Телефон</label>
      <input id="nc-phone" class="input tnum" placeholder="+7 999 000-00-00" />
    </div>
    <div class="field">
      <label>Заметка</label>
      <textarea id="nc-notes" class="textarea" placeholder="Предпочтения, детали…"></textarea>
    </div>
    <button id="nc-save" class="btn btn-primary btn-full">Добавить клиента</button>
  `);

  body.querySelector("#nc-save").addEventListener("click", async () => {
    try {
      await apiFetch("/api/master/clients", {
        method: "POST",
        body: {
          name: body.querySelector("#nc-name").value,
          phone: body.querySelector("#nc-phone").value,
          notes: body.querySelector("#nc-notes").value,
        },
      });
      toast("Клиент добавлен");
      closeSheet();
      onCreated();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function openClientDetailSheet(clientId, onChanged, openProSheet) {
  const data = await apiFetch(`/api/master/clients/${clientId}`);
  const c = data.client;
  const isPro = state.bootstrap?.master?.is_pro;

  const body = openSheet(`
    <div style="display:flex; align-items:center; gap:12px; margin-bottom:14px;">
      <div class="avatar-circle avatar-circle-lg">${esc(initials(c.name))}</div>
      <div style="min-width:0; flex:1;">
        <h3 style="margin:0; font-size:18px; font-weight:700;">${esc(c.name)}</h3>
        <div class="muted tnum" style="font-size:13px; margin-top:2px;">
          ${c.phone ? `<a href="tel:${esc(c.phone)}" style="color:var(--tint); text-decoration:none;">${esc(c.phone)}</a>` : "Телефон не указан"}${c.tg_username ? ` · <a href="https://t.me/${esc(c.tg_username)}" target="_blank" style="color:var(--tint); text-decoration:none;">@${esc(c.tg_username)}</a>` : ""}
        </div>
      </div>
    </div>

    <div class="metrics-grid" style="margin-bottom:14px;">
      <div class="metric-cell">
        <div class="metric-val tnum">${c.visits_count}</div>
        <div class="metric-lbl">Визитов</div>
      </div>
      <div class="metric-cell">
        <div class="metric-val tnum">${formatRub(c.ltv)}</div>
        <div class="metric-lbl">Выручка (LTV)</div>
      </div>
    </div>

    <div class="field">
      <label>Имя</label>
      <input id="cd-name" class="input" value="${esc(c.name)}" />
    </div>
    <div class="field">
      <label>Телефон</label>
      <input id="cd-phone" class="input tnum" value="${esc(c.phone)}" />
    </div>
    <div class="field">
      <label>Теги ${isPro ? "(через запятую)" : "(доступно в Pro)"}</label>
      <input id="cd-tags" class="input" value="${esc(c.tags)}" ${isPro ? "" : "readonly"} placeholder="VIP, Постоянный" />
    </div>
    <div class="field">
      <label>Заметка мастера</label>
      <textarea id="cd-notes" class="textarea">${esc(c.notes)}</textarea>
    </div>
    <div class="btn-row" style="margin-bottom:${c.visits_count === 0 && c.upcoming_count === 0 ? "8px" : "16px"};">
      <button id="cd-save" class="btn btn-primary">Сохранить</button>
      <button id="cd-book" class="btn btn-secondary">Записать</button>
    </div>
    ${
      c.visits_count === 0 && c.upcoming_count === 0
        ? `<button id="cd-del" class="btn btn-danger btn-full" style="margin-bottom:16px;">Удалить клиента</button>`
        : ""
    }

    <div class="group-label" style="margin-top:4px;">История визитов</div>
    ${
      data.history.length
        ? `<div class="list-group">
            ${data.history
              .map((h) => {
                const st = STATUS_META[h.status] || { label: h.status, cls: "pending" };
                return `
                  <div class="list-row list-row-static">
                    <span class="status-bar ${st.cls}"></span>
                    <div class="row-main">
                      <div class="row-title">${esc(h.service_name)}</div>
                      <div class="row-sub tnum">${esc(h.local_label)} · ${esc(st.label)}</div>
                    </div>
                    <div class="row-price tnum">${formatRub(h.paid_amount ?? h.price)}</div>
                  </div>
                `;
              })
              .join("")}
          </div>`
        : `<div class="muted" style="font-size:13px;">Визитов пока не было</div>`
    }
  `);

  if (!isPro) {
    body.querySelector("#cd-tags").addEventListener("click", () => {
      openProSheet("Теги клиентов доступны только на тарифе Pro");
    });
  }

  withSubmitLock(body.querySelector("#cd-save"), async () => {
    try {
      const payload = {
        name: body.querySelector("#cd-name").value,
        phone: body.querySelector("#cd-phone").value,
        notes: body.querySelector("#cd-notes").value,
      };
      if (isPro) payload.tags = body.querySelector("#cd-tags").value;
      await apiFetch(`/api/master/clients/${c.id}`, { method: "PATCH", body: payload });
      toast("Карточка клиента обновлена");
      closeSheet();
      onChanged();
    } catch (err) {
      toast(err.message, true);
    }
  });

  withSubmitLock(body.querySelector("#cd-del"), async () => {
    try {
      await apiFetch(`/api/master/clients/${c.id}`, { method: "DELETE" });
      toast("Клиент удалён");
      closeSheet();
      onChanged();
    } catch (err) {
      toast(err.message, true);
    }
  });

  body.querySelector("#cd-book").addEventListener("click", () => {
    openManualBookingSheet(c.id, onChanged);
  });
}

// =====================================================================
// TAB 3: УСЛУГИ И ГРАФИК
// =====================================================================

async function renderCatalogTab(container, { onOpenQrStudio } = {}) {
  let sub = "services";

  async function draw() {
    container.innerHTML = `
      <div class="agenda-head">
        <h1 class="page-title">${sub === "services" ? "Услуги" : "График работы"}</h1>
        ${
          sub === "services"
            ? `<button id="btn-add-svc" class="btn btn-primary btn-sm">${icon("plus", 14)}<span>Услуга</span></button>`
            : `<button id="btn-add-blk" class="btn btn-secondary btn-sm">${icon("plus", 14)}<span>Блокировка</span></button>`
        }
      </div>

      <div class="seg-control seg-control-full">
        <button class="seg-btn ${sub === "services" ? "active" : ""}" data-sub="services">Услуги и цены</button>
        <button class="seg-btn ${sub === "schedule" ? "active" : ""}" data-sub="schedule">График и окна</button>
      </div>

      <div id="catalog-body"></div>
    `;

    container.querySelectorAll("[data-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        sub = btn.dataset.sub;
        draw();
      });
    });

    const slot = container.querySelector("#catalog-body");
    if (sub === "services") {
      const data = await apiFetch("/api/master/services");
      const services = data.services;
      slot.innerHTML = services.length
        ? `<div class="list-group">
            ${services
              .map(
                (s) => `
              <button class="list-row" data-edit-svc="${s.id}" style="opacity:${s.is_active ? 1 : 0.55};">
                <div class="row-main">
                  <div class="row-title">${esc(s.name)}${s.is_active ? "" : `<span class="tag-pill">Скрыта</span>`}</div>
                  ${s.description ? `<div class="row-sub">${esc(s.description)}</div>` : ""}
                </div>
                <div class="row-right">
                  <div style="text-align:right;">
                    <div class="row-price tnum">${formatRub(s.price)}</div>
                    <div class="row-sub tnum">${s.duration_min} мин</div>
                  </div>
                  <span class="chevron">${icon("chevron", 15)}</span>
                </div>
              </button>
            `
              )
              .join("")}
          </div>`
        : `<div class="empty-state">Услуг пока нет</div>`;

      container.querySelector("#btn-add-svc").addEventListener("click", () => openServiceSheet(null, () => draw(), { onOpenQrStudio }));
      slot.querySelectorAll("[data-edit-svc]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const svc = services.find((x) => x.id === Number(btn.dataset.editSvc));
          if (svc) openServiceSheet(svc, () => draw(), { onOpenQrStudio });
        });
      });
    } else {
      const sch = await apiFetch("/api/master/schedule");
      slot.innerHTML = `
        <div class="list-group">
          ${sch.working_hours
            .map(
              (w) => `
            <button class="list-row" data-wd="${w.weekday}">
              <div class="row-main">
                <div class="row-title">${WEEKDAYS_FULL[w.weekday]}</div>
                ${
                  w.is_working && w.break_start
                    ? `<div class="row-sub tnum">Перерыв ${w.break_start}–${w.break_end}</div>`
                    : ""
                }
              </div>
              <div class="row-right">
                <span class="tnum" style="font-size:14px; color:${w.is_working ? "var(--ink)" : "var(--muted)"}; font-weight:${w.is_working ? 600 : 400};">
                  ${w.is_working ? `${w.start_time}–${w.end_time}` : "Выходной"}
                </span>
                <span class="chevron">${icon("chevron", 15)}</span>
              </div>
            </button>
          `
            )
            .join("")}
        </div>

        <div class="group-label">Блокировки дат и отпуск</div>
        ${
          sch.blocked_slots.length
            ? `<div class="list-group">
                ${sch.blocked_slots
                  .map(
                    (b) => `
                  <div class="list-row list-row-static">
                    <div class="row-main">
                      <div class="row-title tnum">${esc(b.block_date)} · ${b.start_time ? `${esc(b.start_time)}–${esc(b.end_time)}` : "весь день"}</div>
                      ${b.reason ? `<div class="row-sub">${esc(b.reason)}</div>` : ""}
                    </div>
                    <button class="btn btn-danger btn-sm" data-del-blk="${b.id}" title="Удалить">
                      ${icon("trash", 14)}
                    </button>
                  </div>
                `
                  )
                  .join("")}
              </div>`
            : `<div class="empty-state">Заблокированных дат нет</div>`
        }

        <div class="group-label">Внешние календари</div>
        <div class="list-group">
          <button id="sch-open-calsync" type="button" class="list-row">
            <span class="muted" style="display:inline-flex;">${icon("calendar", 17)}</span>
            <div class="row-main">
              <div class="row-title">Apple и Google Календарь</div>
              <div class="row-sub">Подписка и защита от накладок с личными делами</div>
            </div>
            <span class="chevron">${icon("chevron", 15)}</span>
          </button>
        </div>
      `;

      slot.querySelector("#sch-open-calsync")?.addEventListener("click", () => {
        haptic();
        openCalendarSyncSheet();
      });

      slot.querySelectorAll("[data-wd]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const day = sch.working_hours.find((x) => x.weekday === Number(btn.dataset.wd));
          if (day) openDayScheduleSheet(day, () => draw());
        });
      });

      container.querySelector("#btn-add-blk").addEventListener("click", () => openBlockSheet(() => draw()));
      slot.querySelectorAll("[data-del-blk]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await apiFetch(`/api/master/blocks/${btn.dataset.delBlk}`, { method: "DELETE" });
          toast("Блокировка удалена");
          draw();
        });
      });
    }
  }

  await draw();
}

function openServiceSheet(svc, onSaved, { onOpenQrStudio } = {}) {
  const isNew = !svc;
  const body = openSheet(`
    <h3 style="margin:0 0 14px; font-size:18px; font-weight:700;">${isNew ? "Новая услуга" : "Редактировать услугу"}</h3>
    <div class="field">
      <label>Название</label>
      <input id="sv-name" class="input" value="${esc(svc?.name || "")}" placeholder="Например: Маникюр + гель-лак" />
    </div>
    <div class="btn-row">
      <div class="field">
        <label>Цена (₽)</label>
        <input id="sv-price" class="input tnum" type="number" min="0" value="${svc?.price ?? 1500}" />
      </div>
      <div class="field">
        <label>Длительность (мин)</label>
        <input id="sv-dur" class="input tnum" type="number" min="10" max="600" value="${svc?.duration_min ?? 60}" />
      </div>
    </div>
    <div class="field">
      <label>Описание</label>
      <textarea id="sv-desc" class="textarea" placeholder="Что входит в услугу…">${esc(svc?.description || "")}</textarea>
    </div>
    ${
      !isNew
        ? `<div class="switch-row">
             <span style="font-weight:600;">Активна в онлайн-записи</span>
             <input id="sv-active" type="checkbox" ${svc.is_active ? "checked" : ""} style="width:20px; height:20px;" />
           </div>`
        : ""
    }
    ${!isNew && svc.is_active ? `<div id="sv-qr-slot"></div>` : ""}
    <button id="sv-save" class="btn btn-primary btn-full" style="margin-top:8px;">Сохранить</button>
    ${!isNew ? `<button id="sv-del" class="btn btn-danger btn-full" style="margin-top:8px;">Удалить услугу</button>` : ""}
  `);

  if (!isNew && svc.is_active) {
    const slot = body.querySelector("#sv-qr-slot");
    apiFetch("/api/master/links")
      .then((ld) => {
        if (!slot || !slot.isConnected) return;
        const entry = (ld.services || []).find((x) => x.id === svc.id);
        if (!entry) return;
        const target = ld.links?.bot ? "bot" : "webapp";
        const url = entry.links[target] || entry.links.primary || entry.links.webapp;
        const matrix = entry.qr_matrices[target] || entry.qr_matrices.bot || entry.qr_matrices.webapp;
        slot.innerHTML = `
          <div class="qr-inline-sheet-card" style="margin-top:10px;">
            <button id="sv-qr-thumb" type="button" class="qr-thumb-btn" title="Увеличить QR-код" aria-label="Открыть QR-код услуги во весь экран">
              ${renderQrMatrixSvg(matrix, { size: 72, style: "rounded", includeBrand: true })}
            </button>
            <div class="qr-inline-sheet-meta">
              <div class="qr-inline-sheet-title">Прямая ссылка и QR услуги</div>
              <div class="qr-inline-sheet-url tnum">${esc(url)}</div>
              <div class="qr-inline-sheet-actions">
                <button id="sv-qr-copy" type="button" class="btn btn-secondary btn-sm">${icon("copy", 13)}<span>Копировать</span></button>
                <button id="sv-qr-studio" type="button" class="btn btn-secondary btn-sm">${icon("qr", 13)}<span>QR-студия</span></button>
              </div>
            </div>
          </div>
        `;
        slot.querySelector("#sv-qr-thumb")?.addEventListener("click", () => {
          haptic();
          openFullscreenQrSheet({
            matrix,
            style: "rounded",
            includeBrand: true,
            master: ld.master,
            service: svc,
            url,
            target,
            showBranding: ld.show_branding,
          });
        });
        slot.querySelector("#sv-qr-copy")?.addEventListener("click", async () => {
          await copyText(url);
          haptic();
          toast("Ссылка на услугу скопирована");
        });
        slot.querySelector("#sv-qr-studio")?.addEventListener("click", () => {
          haptic();
          closeSheet();
          onOpenQrStudio?.(svc.id);
        });
      })
      .catch(() => {});
  }

  body.querySelector("#sv-save").addEventListener("click", async () => {
    try {
      const payload = {
        name: body.querySelector("#sv-name").value,
        price: Number(body.querySelector("#sv-price").value),
        duration_min: Number(body.querySelector("#sv-dur").value),
        description: body.querySelector("#sv-desc").value,
      };
      if (isNew) {
        await apiFetch("/api/master/services", { method: "POST", body: payload });
        toast("Услуга добавлена");
      } else {
        payload.is_active = body.querySelector("#sv-active").checked;
        await apiFetch(`/api/master/services/${svc.id}`, { method: "PATCH", body: payload });
        toast("Услуга обновлена");
      }
      closeSheet();
      onSaved();
    } catch (err) {
      toast(err.message, true);
    }
  });

  body.querySelector("#sv-del")?.addEventListener("click", async () => {
    await apiFetch(`/api/master/services/${svc.id}`, { method: "DELETE" });
    toast("Услуга удалена или скрыта");
    closeSheet();
    onSaved();
  });
}

function openDayScheduleSheet(day, onSaved) {
  const body = openSheet(`
    <h3 style="margin:0 0 14px; font-size:18px; font-weight:700;">${WEEKDAYS_FULL[day.weekday]}</h3>
    <div class="switch-row" style="margin-bottom:10px;">
      <span style="font-weight:600;">Рабочий день</span>
      <input id="ds-work" type="checkbox" ${day.is_working ? "checked" : ""} style="width:20px; height:20px;" />
    </div>
    <div class="btn-row">
      <div class="field">
        <label>Начало работы</label>
        <input id="ds-start" class="input tnum" type="time" value="${esc(day.start_time)}" />
      </div>
      <div class="field">
        <label>Конец работы</label>
        <input id="ds-end" class="input tnum" type="time" value="${esc(day.end_time)}" />
      </div>
    </div>
    <div class="btn-row">
      <div class="field">
        <label>Перерыв с (необяз.)</label>
        <input id="ds-bstart" class="input tnum" type="time" value="${esc(day.break_start || "")}" />
      </div>
      <div class="field">
        <label>Перерыв до</label>
        <input id="ds-bend" class="input tnum" type="time" value="${esc(day.break_end || "")}" />
      </div>
    </div>
    <button id="ds-save" class="btn btn-primary btn-full">Сохранить день</button>
  `);

  body.querySelector("#ds-save").addEventListener("click", async () => {
    try {
      await apiFetch(`/api/master/schedule/${day.weekday}`, {
        method: "PUT",
        body: {
          is_working: body.querySelector("#ds-work").checked,
          start_time: body.querySelector("#ds-start").value,
          end_time: body.querySelector("#ds-end").value,
          break_start: body.querySelector("#ds-bstart").value || null,
          break_end: body.querySelector("#ds-bend").value || null,
        },
      });
      toast("График обновлён");
      closeSheet();
      onSaved();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openBlockSheet(onSaved) {
  const today = formatIsoLocal(new Date());
  const body = openSheet(`
    <h3 style="margin:0 0 14px; font-size:18px; font-weight:700;">Заблокировать дату или окно</h3>
    <div class="field">
      <label>Дата</label>
      <input id="bl-date" class="input tnum" type="date" value="${today}" />
    </div>
    <div class="btn-row">
      <div class="field">
        <label>С (пусто = весь день)</label>
        <input id="bl-start" class="input tnum" type="time" />
      </div>
      <div class="field">
        <label>До</label>
        <input id="bl-end" class="input tnum" type="time" />
      </div>
    </div>
    <div class="field">
      <label>Причина</label>
      <input id="bl-reason" class="input" placeholder="Например: отпуск или личные дела" />
    </div>
    <button id="bl-save" class="btn btn-primary btn-full">Добавить блокировку</button>
  `);

  body.querySelector("#bl-save").addEventListener("click", async () => {
    try {
      await apiFetch("/api/master/blocks", {
        method: "POST",
        body: {
          block_date: body.querySelector("#bl-date").value,
          start_time: body.querySelector("#bl-start").value || null,
          end_time: body.querySelector("#bl-end").value || null,
          reason: body.querySelector("#bl-reason").value,
        },
      });
      toast("Блокировка добавлена");
      closeSheet();
      onSaved();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

// =====================================================================
// TAB 4: ДЕНЬГИ И АНАЛИТИКА
// =====================================================================

async function renderMoneyTab(container, { openProSheet }) {
  let days = 30;

  async function draw() {
    const data = await apiFetch(`/api/master/analytics?days=${days}`);
    if (!data.is_pro) {
      container.innerHTML = `
        <h1 class="page-title" style="margin-bottom:14px;">Деньги и аналитика</h1>
        <div class="panel">
          <div class="muted" style="font-size:13px;">Выручка за текущий месяц</div>
          <div style="display:flex; justify-content:space-between; align-items:baseline; margin:4px 0 6px;">
            <div style="font-size:30px; font-weight:700;" class="tnum">${formatRub(data.basic.revenue)}</div>
            <div class="muted tnum" style="font-size:13px;">Ожидается: <strong style="color:var(--ink);">${formatRub(data.basic.expected_revenue || 0)}</strong></div>
          </div>
          <div class="muted tnum" style="font-size:13px;">
            Записей: ${data.basic.total_bookings} · Завершено: ${data.basic.completed_count}
          </div>
        </div>

        <div class="panel" style="margin-top:12px;">
          <div style="font-weight:700; font-size:15px;">Полная аналитика в Pro</div>
          <p class="muted" style="font-size:13px; margin:6px 0 14px;">
            Динамика выручки по дням, средний чек, возвращаемость клиентов, доля неявок, рейтинг услуг и экспорт в CSV.
          </p>
          <button id="an-go-pro" class="btn btn-primary btn-full">Открыть Pro-аналитику</button>
        </div>
      `;
      container.querySelector("#an-go-pro").addEventListener("click", () => {
        openProSheet("Откройте полную аналитику и экспорт CSV с тарифом Pro");
      });
      return;
    }

    const p = data.pro;
    const maxSvcRev = Math.max(1, ...(p.top_services || []).map((x) => x.revenue));

    container.innerHTML = `
      <h1 class="page-title" style="margin-bottom:12px;">Деньги и аналитика</h1>
      <div class="seg-tabs">
        ${[
          [7, "7 дней"],
          [30, "30 дней"],
          [90, "90 дней"],
          [0, "Всё время"],
        ]
          .map(([d, l]) => `<button class="seg-tab ${days === d ? "active" : ""}" data-days="${d}">${l}</button>`)
          .join("")}
      </div>

      <div class="panel">
        <div style="display:flex; justify-content:space-between; align-items:baseline;">
          <div>
            <div class="muted" style="font-size:12px;">Выручка (${esc(p.period_label)})</div>
            <div style="font-size:28px; font-weight:700; margin-top:2px;" class="tnum">${formatRub(p.revenue)}</div>
          </div>
          <div style="text-align:right;">
            <div class="muted" style="font-size:12px;">Средний чек</div>
            <div style="font-size:17px; font-weight:700;" class="tnum">${formatRub(p.avg_check)}</div>
          </div>
        </div>
        ${renderRevenueSvg(data.daily_series)}
      </div>

      <div class="metrics-grid">
        <div class="metric-cell">
          <div class="metric-val tnum">${p.repeat_rate_pct}%</div>
          <div class="metric-lbl">Повторные (${p.repeat_clients} из ${p.unique_clients})</div>
        </div>
        <div class="metric-cell">
          <div class="metric-val tnum">${p.no_show_rate_pct}%</div>
          <div class="metric-lbl">Неявки (${p.no_show_count} · отмен ${p.cancelled_count})</div>
        </div>
      </div>

      ${
        p.top_services.length
          ? `
        <div class="group-label">Топ услуг по выручке</div>
        <div class="panel">
          ${p.top_services
            .map(
              (s) => `
            <div style="margin-bottom:10px;">
              <div style="display:flex; justify-content:space-between; font-size:13px;">
                <span>${esc(s.name)} (${s.count})</span>
                <strong class="tnum">${formatRub(s.revenue)}</strong>
              </div>
              <div class="progress-track">
                <div class="progress-fill" style="width:${Math.round((s.revenue / maxSvcRev) * 100)}%;"></div>
              </div>
            </div>
          `
            )
            .join("")}
        </div>
      `
          : ""
      }

      ${
        Object.keys(p.payment_breakdown).length
          ? `
        <div class="group-label">Способы оплаты</div>
        <div class="list-group">
          ${Object.entries(p.payment_breakdown)
            .map(
              ([k, v]) =>
                `<div class="list-row list-row-static">
                  <div class="row-main">${PAYMENT_LABELS[k] || esc(k)}</div>
                  <div class="row-price tnum">${formatRub(v)}</div>
                </div>`
            )
            .join("")}
        </div>
      `
          : ""
      }

      <div class="btn-row" style="margin-top:14px;">
        <button id="exp-bk" class="btn btn-secondary btn-sm">${icon("download", 14)}<span>Записи CSV</span></button>
        <button id="exp-cl" class="btn btn-secondary btn-sm">${icon("download", 14)}<span>Клиенты CSV</span></button>
      </div>
    `;

    container.querySelectorAll("[data-days]").forEach((btn) => {
      btn.addEventListener("click", () => {
        days = Number(btn.dataset.days);
        draw();
      });
    });

    container.querySelector("#exp-bk").addEventListener("click", () => downloadCsv("bookings"));
    container.querySelector("#exp-cl").addEventListener("click", () => downloadCsv("clients"));
  }

  await draw();
}

async function downloadCsv(kind) {
  const tg = window.Telegram?.WebApp;
  const headers = {};
  if (tg?.initData) headers["X-Telegram-Init-Data"] = tg.initData;
  else headers["X-Demo-Role"] = state.demoRole;

  const res = await fetch(`/api/master/export/${kind}`, { headers });
  if (!res.ok) {
    toast("Не удалось выгрузить CSV", true);
    return;
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${kind}.csv`;
  a.click();
  URL.revokeObjectURL(url);
  toast("Файл CSV загружен");
}

// =====================================================================
// TAB 5: МОЙ ПРОФИЛЬ, СМЕНА СФЕРЫ И НАСТРОЙКИ
// =====================================================================

async function renderProfileTab(
  container,
  {
    openProSheet,
    refreshBootstrap,
    onPreviewAsClient,
    onMasterArchived,
    initialProfileSub,
    onConsumeProfileSub,
    initialQrServiceId,
    onConsumeQrServiceId,
  }
) {
  let sub = initialProfileSub || "card"; // 'card' | 'links' | 'settings'
  if (initialProfileSub) {
    onConsumeProfileSub?.();
  }
  let dash = null;
  let linksData = null;
  let qrServiceId = initialQrServiceId || null;
  if (initialQrServiceId) {
    onConsumeQrServiceId?.();
  }
  let qrTarget = "bot"; // 'bot' | 'webapp'
  let qrStyle = "rounded"; // 'rounded' | 'classic' | 'dots'
  let qrBrand = true;

  function usageRow(title, u) {
    if (!u.limit) {
      return `
        <div style="display:flex; justify-content:space-between; font-size:13px; padding:4px 0;">
          <span>${title}</span>
          <strong class="tnum">${u.current} · Безлимит</strong>
        </div>
      `;
    }
    const pct = Math.min(100, Math.round((u.current / u.limit) * 100));
    return `
      <div style="margin-bottom:10px;">
        <div style="display:flex; justify-content:space-between; font-size:13px;">
          <span>${title}</span>
          <strong class="tnum">${u.current} / ${u.limit}</strong>
        </div>
        <div class="progress-track">
          <div class="progress-fill" style="width:${pct}%;"></div>
        </div>
      </div>
    `;
  }

  function resolveStudioSelection(ld) {
    const services = ld.services || [];
    const selectedSvc = qrServiceId ? services.find((s) => s.id === qrServiceId) || null : null;
    if (qrServiceId && !selectedSvc) qrServiceId = null;
    const activeLinks = selectedSvc ? selectedSvc.links : ld.links;
    const activeMatrices = selectedSvc ? selectedSvc.qr_matrices : ld.qr_matrices;
    const hasBot = Boolean(ld.links?.bot);
    const effectiveTarget = qrTarget === "bot" && hasBot ? "bot" : "webapp";
    const activeUrl = activeLinks[effectiveTarget] || activeLinks.primary || activeLinks.webapp;
    const activeMatrix = activeMatrices[effectiveTarget] || activeMatrices.bot || activeMatrices.webapp;
    return { services, selectedSvc, hasBot, effectiveTarget, activeUrl, activeMatrix };
  }

  function templatesHtml(templates) {
    return templates
      .map(
        (t) => `
      <div class="template-card">
        <div class="template-head">
          <div>
            <div style="font-size:14px; font-weight:600;">${esc(t.title)}</div>
            <div class="muted" style="font-size:12px; margin-top:1px;">${esc(t.hint)}</div>
          </div>
        </div>
        <div class="template-body">${esc(t.text)}</div>
        <div class="template-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-tmpl-copy="${esc(t.id)}">
            ${icon("copy", 13)}<span>Копировать</span>
          </button>
          <button type="button" class="btn btn-secondary btn-sm" data-tmpl-share="${esc(t.id)}">
            ${icon("share", 13)}<span>Отправить</span>
          </button>
        </div>
      </div>
    `
      )
      .join("");
  }

  async function draw(forceReload = false) {
    if (!dash || forceReload) {
      dash = await apiFetch("/api/master/dashboard", forceReload ? { fresh: true } : {});
    }
    if (sub === "links" && (!linksData || forceReload)) {
      linksData = await apiFetch("/api/master/links", forceReload ? { fresh: true } : {});
    }

    const m = dash.master;
    const shareUrl = dash.links.primary || dash.links.bot || dash.links.webapp || `${window.location.origin}/?slug=${m.slug}`;
    const timezones = state.bootstrap?.timezones || [];
    const niches = state.bootstrap?.niches || [];
    const nicheMeta = niches.find((n) => n.key === m.niche);
    const nicheLabel = nicheMeta ? cleanNicheLabel(nicheMeta.label) : m.niche;
    const currentTheme = getThemePreference();
    const upcomingCount = Number(dash.upcoming_count || 0);

    let tabBodyHtml = "";
    let studioState = null;

    if (sub === "card") {
      tabBodyHtml = `
        <div class="list-group">
          <div class="list-row list-row-static">
            <div class="row-main">
              <div class="row-title">Приём новых записей</div>
              <div class="row-sub">Видимость в поиске и запись по ссылке</div>
            </div>
            <input id="pr-accepting" type="checkbox" class="ios-switch" ${m.is_accepting_bookings ? "checked" : ""} aria-label="Приём новых записей" />
          </div>
          <button id="pr-change-niche" class="list-row">
            <div class="row-main">
              <div class="row-title">Сменить сферу деятельности</div>
              <div class="row-sub">${esc(nicheLabel)}</div>
            </div>
            <span class="chevron">${icon("chevron", 15)}</span>
          </button>
        </div>

        <div class="group-label">Ссылка и QR для клиентов</div>
        <div class="panel qr-quick-card">
          <button id="pr-qr-zoom" type="button" class="qr-thumb-btn" title="Увеличить QR-код" aria-label="Открыть QR-код во весь экран">
            ${renderQrMatrixSvg(dash.qr_matrix, { size: 74, style: qrStyle, includeBrand: true })}
          </button>
          <div class="qr-quick-main">
            <div style="font-size:13px; font-weight:600; color:var(--ink);">Мгновенный QR-код</div>
            <div class="qr-quick-url tnum">${esc(shareUrl)}</div>
            <div class="qr-quick-actions">
              <button id="pr-copy" type="button" class="btn btn-primary btn-sm">${icon("copy", 13)}<span>Копировать</span></button>
              <button id="pr-share" type="button" class="btn btn-secondary btn-sm">${icon("share", 13)}<span>Поделиться</span></button>
              <button id="pr-open-links" type="button" class="btn btn-secondary btn-sm">${icon("qr", 13)}<span>QR-студия</span></button>
            </div>
          </div>
        </div>

        <div class="list-group">
          <button id="pr-preview" class="list-row">
            <span class="muted" style="display:inline-flex;">${icon("eye", 17)}</span>
            <div class="row-main">
              <div class="row-title">Посмотреть как видят клиенты</div>
              <div class="row-sub">Предпросмотр вашей публичной страницы</div>
            </div>
            <span class="chevron">${icon("chevron", 15)}</span>
          </button>
        </div>

        <div class="group-label">Данные визитки</div>
        <div class="panel">
          <div class="field">
            <label>Имя мастера</label>
            <input id="pf-name" class="input" value="${esc(m.display_name)}" />
          </div>
          <div class="field">
            <label>Специализация</label>
            <input id="pf-title" class="input" value="${esc(m.business_title)}" />
          </div>
          <div class="field">
            <label>Описание и адрес приёма</label>
            <textarea id="pf-bio" class="textarea">${esc(m.bio)}</textarea>
          </div>
          <button id="pf-save-card" class="btn btn-primary btn-full">Сохранить визитку</button>
        </div>

        <div class="group-label">Управление кабинетом</div>
        <div class="list-group">
          <button id="pr-archive" class="list-row list-row-danger">
            <div class="row-main">
              <div class="row-title">Закрыть кабинет специалиста</div>
              <div class="row-sub">Если вы уходите из сферы — данные сохранятся в архиве</div>
            </div>
            <span class="chevron">${icon("chevron", 15)}</span>
          </button>
        </div>
      `;
    } else if (sub === "links") {
      studioState = resolveStudioSelection(linksData);
      const { services, selectedSvc, hasBot, effectiveTarget, activeUrl, activeMatrix } = studioState;
      const templates = buildShareTemplatesClient(linksData.master, { url: activeUrl, service: selectedSvc });

      tabBodyHtml = `
        <div class="qr-studio-card">
          <div class="qr-studio-head">
            <div style="min-width:0; flex:1;">
              <div class="qr-studio-name">${esc(linksData.master.display_name)}</div>
              <div class="qr-studio-title">${esc(linksData.master.business_title)}</div>
            </div>
            <button id="qr-fullscreen" type="button" class="qr-zoom-pill" aria-label="Открыть QR на весь экран">
              ${icon("maximize", 13)}
              <span>Крупно</span>
            </button>
          </div>

          <div id="qr-service-badge-wrap">
            ${
              selectedSvc
                ? `<div class="qr-service-badge tnum">${esc(selectedSvc.name)} · ${formatRub(selectedSvc.price)}</div>`
                : ""
            }
          </div>

          <div class="qr-canvas-stage" id="qr-stage-box">
            ${renderQrMatrixSvg(activeMatrix, { size: 208, style: qrStyle, includeBrand: qrBrand })}
          </div>

          <div id="qr-active-url" class="qr-studio-url tnum">${esc(activeUrl)}</div>
          <div class="qr-studio-hint">Наведите камеру телефона для онлайн-записи</div>
        </div>

        <div class="qr-actions-grid">
          <button id="qr-copy-url" type="button" class="btn btn-primary">
            ${icon("copy", 15)}<span>Копировать</span>
          </button>
          <button id="qr-share-url" type="button" class="btn btn-secondary">
            ${icon("share", 15)}<span>Поделиться</span>
          </button>
          <button id="qr-send-bot" type="button" class="btn btn-secondary">
            ${icon("send", 15)}<span>В чат бота</span>
          </button>
          <button id="qr-download-png" type="button" class="btn btn-secondary">
            ${icon("download", 15)}<span>Визитка PNG</span>
          </button>
        </div>

        <div class="group-label">Настройка QR и ссылки</div>
        <div class="panel">
          <div class="field">
            <label>Куда ведёт QR-код и ссылка</label>
            <div class="qr-chip-row" id="qr-service-chips">
              <button type="button" class="qr-chip ${selectedSvc === null ? "active" : ""}" data-qr-svc="">
                Вся визитка
              </button>
              ${services
                .map(
                  (s) => `
                <button type="button" class="qr-chip tnum ${selectedSvc?.id === s.id ? "active" : ""}" data-qr-svc="${s.id}">
                  ${esc(s.name)} · ${formatRub(s.price)}
                </button>`
                )
                .join("")}
            </div>
          </div>

          ${
            hasBot
              ? `
            <div class="field">
              <label>Формат ссылки</label>
              <div class="seg-control seg-control-full">
                <button type="button" class="seg-btn ${effectiveTarget === "bot" ? "active" : ""}" data-qr-target="bot">Telegram-бот</button>
                <button type="button" class="seg-btn ${effectiveTarget === "webapp" ? "active" : ""}" data-qr-target="webapp">Веб-страница</button>
              </div>
            </div>
          `
              : ""
          }

          <div class="field">
            <label>Стиль модулей QR</label>
            <div class="seg-control seg-control-full">
              <button type="button" class="seg-btn ${qrStyle === "rounded" ? "active" : ""}" data-qr-style="rounded">Скруглённый</button>
              <button type="button" class="seg-btn ${qrStyle === "classic" ? "active" : ""}" data-qr-style="classic">Классика</button>
              <button type="button" class="seg-btn ${qrStyle === "dots" ? "active" : ""}" data-qr-style="dots">Точки</button>
            </div>
          </div>

          <div class="switch-row" style="padding-top:4px; margin-bottom:10px;">
            <span style="font-size:14px; font-weight:600;">Эмблема Ритм в центре</span>
            <input id="qr-brand-toggle" type="checkbox" class="ios-switch" ${qrBrand ? "checked" : ""} aria-label="Эмблема Ритм в центре" />
          </div>

          <button id="qr-download-svg" type="button" class="btn btn-secondary btn-full btn-sm">
            ${icon("download", 14)}<span>Скачать векторный QR (.SVG)</span>
          </button>
        </div>

        <div class="group-label">Короткий адрес страницы</div>
        <div class="panel">
          <div class="slug-input-group">
            <span class="slug-prefix tnum">${hasBot ? "m_" : "slug="}</span>
            <input
              id="qr-slug-input"
              class="slug-input tnum"
              value="${esc(linksData.master.slug)}"
              maxlength="32"
              autocapitalize="none"
              autocorrect="off"
              spellcheck="false"
              placeholder="anna_nails"
            />
            <button id="qr-slug-save" type="button" class="btn btn-primary btn-sm">Сохранить</button>
          </div>
          <p class="muted" style="font-size:12px; margin:8px 0 0; line-height:1.4;">
            Латиница, цифры, <code>_</code> и <code>-</code> (3–32 символа). Если изменить адрес, прежние распечатанные QR-коды перестанут открываться.
          </p>
        </div>

        <div class="group-label">Готовые тексты для клиентов и соцсетей</div>
        <div id="qr-templates-list" class="templates-stack">
          ${templatesHtml(templates)}
        </div>

        <div class="list-group" style="margin-top:12px;">
          <button id="qr-preview-client" type="button" class="list-row">
            <span class="muted" style="display:inline-flex;">${icon("eye", 17)}</span>
            <div class="row-main">
              <div class="row-title">Открыть страницу глазами клиента</div>
              <div class="row-sub" id="qr-preview-sub">${selectedSvc ? `Откроется сразу с услугой «${esc(selectedSvc.name)}»` : "Предпросмотр вашей визитки"}</div>
            </div>
            <span class="chevron">${icon("chevron", 15)}</span>
          </button>
        </div>
      `;
    } else {
      tabBodyHtml = `
        <div class="list-group">
          <div class="list-row list-row-static">
            <div class="row-main">
              <div class="row-title">Тема</div>
              <div class="row-sub">Оформление интерфейса</div>
            </div>
            <div class="seg-control theme-seg" role="radiogroup" aria-label="Тема оформления">
              <button type="button" class="seg-btn ${currentTheme === "light" ? "active" : ""}" data-theme="light">Светлая</button>
              <button type="button" class="seg-btn ${currentTheme === "dark" ? "active" : ""}" data-theme="dark">Тёмная</button>
              <button type="button" class="seg-btn ${currentTheme === "auto" ? "active" : ""}" data-theme="auto">Авто</button>
            </div>
          </div>
          <button id="pr-broadcast" class="list-row">
            <div class="row-main">
              <div class="row-title">Рассылка по клиентам</div>
              <div class="row-sub">Сообщения в Telegram по сегментам</div>
            </div>
            <div class="row-right">
              ${m.is_pro ? "" : `<span class="muted">${icon("lock", 14)}</span>`}
              <span class="chevron">${icon("chevron", 15)}</span>
            </div>
          </button>
          <button id="pr-calsync" type="button" class="list-row">
            <div class="row-main">
              <div class="row-title">Apple и Google Календарь</div>
              <div class="row-sub">Подписка webcal:// и импорт занятых окон</div>
            </div>
            <span class="chevron">${icon("chevron", 15)}</span>
          </button>
        </div>

        <div class="group-label">${m.is_pro ? `Тариф Pro (до ${esc(m.pro_until_label)})` : "Тариф Free и лимиты"}</div>
        <div class="panel">
          ${usageRow("Активные услуги", dash.usage.services)}
          ${usageRow("База клиентов", dash.usage.clients)}
          ${usageRow("Записи в этом месяце", dash.usage.bookings)}
          <button id="pr-manage-pro" class="btn btn-primary btn-full" style="margin-top:4px;">
            ${m.is_pro ? "Продлить Pro" : "Перейти на Pro"}
          </button>
        </div>

        <div class="group-label">Параметры записи</div>
        <div class="panel">
          <div class="field">
            <label>Часовой пояс</label>
            <select id="pf-tz" class="select">
              ${timezones
                .map((tz) => `<option value="${esc(tz.id)}" ${tz.id === m.timezone ? "selected" : ""}>${esc(tz.label)}</option>`)
                .join("")}
            </select>
          </div>
          <div class="btn-row">
            <div class="field">
              <label>Шаг слотов (мин)</label>
              <select id="pf-step" class="select">
                ${[15, 30, 45, 60].map((v) => `<option value="${v}" ${m.slot_step_min === v ? "selected" : ""}>${v} мин</option>`).join("")}
              </select>
            </div>
            <div class="field">
              <label>Перерыв (мин)</label>
              <select id="pf-buf" class="select">
                ${[0, 10, 15, 30].map((v) => `<option value="${v}" ${m.buffer_min === v ? "selected" : ""}>${v} мин</option>`).join("")}
              </select>
            </div>
          </div>
          <div class="btn-row">
            <div class="field">
              <label>Запрет отмены за (ч)</label>
              <select id="pf-cancel-lim" class="select">
                ${[0, 1, 2, 3, 6, 12, 24].map((v) => `<option value="${v}" ${m.cancel_limit_hours === v ? "selected" : ""}>${v === 0 ? "Без запрета" : `${v} ч`}</option>`).join("")}
              </select>
            </div>
            <div class="field">
              <label>Утренняя сводка ${m.is_pro ? "" : "(Pro)"}</label>
              <select id="pf-digest-h" class="select">
                ${[7, 8, 9, 10, 11].map((v) => `<option value="${v}" ${m.morning_digest_hour === v ? "selected" : ""}>${String(v).padStart(2, "0")}:00</option>`).join("")}
              </select>
            </div>
          </div>
          <div class="switch-row" style="margin-bottom:12px;">
            <span style="font-weight:600;">Авто-подтверждение записей</span>
            <input id="pf-auto" type="checkbox" class="ios-switch" ${m.auto_confirm ? "checked" : ""} aria-label="Авто-подтверждение записей" />
          </div>
          <button id="pf-save-settings" class="btn btn-primary btn-full">Сохранить параметры</button>
        </div>
      `;
    }

    container.innerHTML = `
      <div class="agenda-head">
        <h1 class="page-title">Мой профиль</h1>
        <span class="status-pill ${m.is_pro ? "ok" : ""}">${m.is_pro ? "Pro" : "Free"}</span>
      </div>

      <div class="profile-card">
        <div class="profile-card-head">
          <div class="avatar-circle avatar-circle-lg">${esc(initials(m.display_name))}</div>
          <div style="min-width:0; flex:1;">
            <div style="font-size:17px; font-weight:700; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${esc(m.display_name)}</div>
            <div class="muted" style="font-size:13px; margin-top:2px;">${esc(m.business_title)}</div>
          </div>
          ${
            dash.reviews_count > 0
              ? `<span class="rating-inline tnum">${icon("starFilled", 13)}<span>${dash.rating_avg}</span><span class="muted" style="font-weight:500;">(${dash.reviews_count})</span></span>`
              : ""
          }
        </div>
        <div class="profile-pills">
          <span class="status-pill">${esc(nicheLabel)}</span>
          <span id="pr-accept-pill" class="status-pill ${m.is_accepting_bookings ? "ok" : "paused"}">
            ${m.is_accepting_bookings ? "Принимает записи" : "Приём на паузе"}
          </span>
        </div>
      </div>

      ${
        m.is_banned
          ? `<div class="notice-box-danger">
               <strong>Профиль ограничен модерацией</strong>${m.ban_reason ? `: ${esc(m.ban_reason)}` : ""}. Новые записи и редактирование публичных полей временно отключены.
             </div>`
          : ""
      }

      <div class="seg-control seg-control-full">
        <button type="button" class="seg-btn ${sub === "card" ? "active" : ""}" data-psub="card">Профиль</button>
        <button type="button" class="seg-btn ${sub === "links" ? "active" : ""}" data-psub="links">Ссылки и QR</button>
        <button type="button" class="seg-btn ${sub === "settings" ? "active" : ""}" data-psub="settings">Настройки</button>
      </div>

      ${tabBodyHtml}
    `;

    container.querySelectorAll("[data-psub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        sub = btn.dataset.psub;
        haptic();
        draw();
      });
    });

    if (sub === "card") {
      const acceptCheckbox = container.querySelector("#pr-accepting");
      acceptCheckbox?.addEventListener("change", async () => {
        const nextVal = acceptCheckbox.checked;
        try {
          await apiFetch("/api/master/profile", {
            method: "PATCH",
            body: { is_accepting_bookings: nextVal },
          });
          dash.master.is_accepting_bookings = nextVal;
          haptic();
          const pill = container.querySelector("#pr-accept-pill");
          if (pill) {
            pill.className = `status-pill ${nextVal ? "ok" : "paused"}`;
            pill.textContent = nextVal ? "Принимает записи" : "Приём на паузе";
          }
          toast(nextVal ? "Приём записей включён" : "Приём записей приостановлен");
          await refreshBootstrap();
        } catch (err) {
          acceptCheckbox.checked = !nextVal;
          toast(err.message, true);
        }
      });

      container.querySelector("#pr-change-niche")?.addEventListener("click", () => {
        openChangeNicheSheet(m, upcomingCount, niches, async () => {
          await refreshBootstrap();
          await draw(true);
        });
      });

      container.querySelector("#pr-qr-zoom")?.addEventListener("click", () => {
        haptic();
        openFullscreenQrSheet({
          matrix: dash.qr_matrix,
          style: qrStyle,
          includeBrand: true,
          master: m,
          service: null,
          url: shareUrl,
        });
      });

      container.querySelector("#pr-copy")?.addEventListener("click", async () => {
        await copyText(shareUrl);
        haptic();
        toast("Ссылка скопирована");
      });

      container.querySelector("#pr-share")?.addEventListener("click", async () => {
        haptic();
        await openTelegramShare(shareUrl, `Записаться ко мне онлайн (${m.display_name}):`, () =>
          toast("Ссылка скопирована")
        );
      });

      container.querySelector("#pr-open-links")?.addEventListener("click", () => {
        sub = "links";
        haptic();
        draw();
      });

      container.querySelector("#pr-preview")?.addEventListener("click", () => {
        haptic();
        onPreviewAsClient?.(m.slug);
      });

      withSubmitLock(container.querySelector("#pf-save-card"), async () => {
        try {
          await apiFetch("/api/master/profile", {
            method: "PATCH",
            body: {
              display_name: container.querySelector("#pf-name").value,
              business_title: container.querySelector("#pf-title").value,
              bio: container.querySelector("#pf-bio").value,
            },
          });
          toast("Визитка сохранена");
          await refreshBootstrap();
          await draw(true);
        } catch (err) {
          toast(err.message, true);
        }
      });

      container.querySelector("#pr-archive")?.addEventListener("click", () => {
        openArchiveCabinetSheet(m, upcomingCount, async () => {
          await onMasterArchived?.();
        });
      });
    } else if (sub === "links") {
      function bindTemplateButtons(currentUrl, templatesList) {
        container.querySelectorAll("[data-tmpl-copy]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const tmpl = templatesList.find((x) => x.id === btn.dataset.tmplCopy);
            if (!tmpl) return;
            await copyText(tmpl.text);
            haptic();
            toast("Текст скопирован");
          });
        });
        container.querySelectorAll("[data-tmpl-share]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const tmpl = templatesList.find((x) => x.id === btn.dataset.tmplShare);
            if (!tmpl) return;
            haptic();
            await openTelegramShare(currentUrl, tmpl.text, () => toast("Ссылка скопирована"));
          });
        });
      }

      function updateStudioInPlace() {
        const cur = resolveStudioSelection(linksData);
        const curTemplates = buildShareTemplatesClient(linksData.master, {
          url: cur.activeUrl,
          service: cur.selectedSvc,
        });
        const stageEl = container.querySelector("#qr-stage-box");
        if (stageEl) {
          stageEl.innerHTML = renderQrMatrixSvg(cur.activeMatrix, {
            size: 208,
            style: qrStyle,
            includeBrand: qrBrand,
          });
        }
        const badgeWrap = container.querySelector("#qr-service-badge-wrap");
        if (badgeWrap) {
          badgeWrap.innerHTML = cur.selectedSvc
            ? `<div class="qr-service-badge tnum">${esc(cur.selectedSvc.name)} · ${formatRub(cur.selectedSvc.price)}</div>`
            : "";
        }
        const urlEl = container.querySelector("#qr-active-url");
        if (urlEl) urlEl.textContent = cur.activeUrl;

        const tmplEl = container.querySelector("#qr-templates-list");
        if (tmplEl) {
          tmplEl.innerHTML = templatesHtml(curTemplates);
          bindTemplateButtons(cur.activeUrl, curTemplates);
        }
        const previewSub = container.querySelector("#qr-preview-sub");
        if (previewSub) {
          previewSub.textContent = cur.selectedSvc
            ? `Откроется сразу с услугой «${cur.selectedSvc.name}»`
            : "Предпросмотр вашей визитки";
        }
        container.querySelectorAll("[data-qr-svc]").forEach((b) => {
          const val = b.dataset.qrSvc ? Number(b.dataset.qrSvc) : null;
          b.classList.toggle("active", val === (cur.selectedSvc?.id || null));
        });
        container.querySelectorAll("[data-qr-target]").forEach((b) => {
          b.classList.toggle("active", b.dataset.qrTarget === cur.effectiveTarget);
        });
        container.querySelectorAll("[data-qr-style]").forEach((b) => {
          b.classList.toggle("active", b.dataset.qrStyle === qrStyle);
        });
      }

      const initCur = resolveStudioSelection(linksData);
      const initTemplates = buildShareTemplatesClient(linksData.master, {
        url: initCur.activeUrl,
        service: initCur.selectedSvc,
      });
      bindTemplateButtons(initCur.activeUrl, initTemplates);

      container.querySelectorAll("[data-qr-svc]").forEach((btn) => {
        btn.addEventListener("click", () => {
          qrServiceId = btn.dataset.qrSvc ? Number(btn.dataset.qrSvc) : null;
          haptic();
          updateStudioInPlace();
        });
      });

      container.querySelectorAll("[data-qr-target]").forEach((btn) => {
        btn.addEventListener("click", () => {
          qrTarget = btn.dataset.qrTarget || "bot";
          haptic();
          updateStudioInPlace();
        });
      });

      container.querySelectorAll("[data-qr-style]").forEach((btn) => {
        btn.addEventListener("click", () => {
          qrStyle = btn.dataset.qrStyle || "rounded";
          haptic();
          updateStudioInPlace();
        });
      });

      container.querySelector("#qr-brand-toggle")?.addEventListener("change", (ev) => {
        qrBrand = ev.target.checked;
        haptic();
        updateStudioInPlace();
      });

      container.querySelector("#qr-fullscreen")?.addEventListener("click", () => {
        const cur = resolveStudioSelection(linksData);
        haptic();
        openFullscreenQrSheet({
          matrix: cur.activeMatrix,
          style: qrStyle,
          includeBrand: qrBrand,
          master: linksData.master,
          service: cur.selectedSvc,
          url: cur.activeUrl,
        });
      });

      container.querySelector("#qr-copy-url")?.addEventListener("click", async () => {
        const cur = resolveStudioSelection(linksData);
        await copyText(cur.activeUrl);
        haptic();
        toast("Ссылка скопирована");
      });

      container.querySelector("#qr-share-url")?.addEventListener("click", async () => {
        const cur = resolveStudioSelection(linksData);
        const label = cur.selectedSvc
          ? `Запись на «${cur.selectedSvc.name}» (${formatRub(cur.selectedSvc.price)}):`
          : `Записаться ко мне онлайн (${linksData.master.display_name}):`;
        haptic();
        await openTelegramShare(cur.activeUrl, label, () => toast("Ссылка скопирована"));
      });

      withSubmitLock(container.querySelector("#qr-send-bot"), async () => {
        const btn = container.querySelector("#qr-send-bot");
        const origHtml = btn.innerHTML;
        btn.innerHTML = `<span>Готовим…</span>`;
        try {
          const cur = resolveStudioSelection(linksData);
          const card = await renderQrCardCanvasPng({
            matrix: cur.activeMatrix,
            style: qrStyle,
            includeBrand: qrBrand,
            masterName: linksData.master.display_name,
            businessTitle: linksData.master.business_title,
            nicheLabel,
            serviceName: cur.selectedSvc?.name || "",
            servicePrice: cur.selectedSvc?.price ?? null,
            urlLabel: cur.activeUrl,
            showBranding: linksData.show_branding,
          });
          const res = await apiFetch("/api/master/qr/send", {
            method: "POST",
            body: {
              service_id: cur.selectedSvc?.id || null,
              target: cur.effectiveTarget,
              image_base64: card.base64,
            },
          });
          haptic();
          toast(res.message || "QR-визитка отправлена в чат бота");
        } catch (err) {
          toast(err.message, true);
        } finally {
          btn.innerHTML = origHtml;
        }
      });

      withSubmitLock(container.querySelector("#qr-download-png"), async () => {
        try {
          const cur = resolveStudioSelection(linksData);
          const card = await renderQrCardCanvasPng({
            matrix: cur.activeMatrix,
            style: qrStyle,
            includeBrand: qrBrand,
            masterName: linksData.master.display_name,
            businessTitle: linksData.master.business_title,
            nicheLabel,
            serviceName: cur.selectedSvc?.name || "",
            servicePrice: cur.selectedSvc?.price ?? null,
            urlLabel: cur.activeUrl,
            showBranding: linksData.show_branding,
          });
          const suffix = cur.selectedSvc ? `_${cur.selectedSvc.id}` : "";
          downloadBlob(card.blob, `ritm_card_${linksData.master.slug}${suffix}.png`);
          haptic();
          toast("QR-визитка PNG сохранена");
        } catch (err) {
          toast(err.message || "Не удалось сформировать PNG", true);
        }
      });

      container.querySelector("#qr-download-svg")?.addEventListener("click", () => {
        const cur = resolveStudioSelection(linksData);
        const svgMarkup = renderQrMatrixSvg(cur.activeMatrix, {
          size: 512,
          style: qrStyle,
          includeBrand: qrBrand,
        });
        const suffix = cur.selectedSvc ? `_${cur.selectedSvc.id}` : "";
        downloadSvgText(svgMarkup, `ritm_qr_${linksData.master.slug}${suffix}.svg`);
        haptic();
        toast("Векторный QR SVG сохранён");
      });

      withSubmitLock(container.querySelector("#qr-slug-save"), async () => {
        const input = container.querySelector("#qr-slug-input");
        const nextSlug = (input?.value || "").trim().toLowerCase();
        try {
          await apiFetch("/api/master/slug", {
            method: "PATCH",
            body: { slug: nextSlug },
          });
          haptic();
          toast("Короткий адрес обновлён");
          await refreshBootstrap();
          await draw(true);
        } catch (err) {
          toast(err.message, true);
        }
      });

      container.querySelector("#qr-preview-client")?.addEventListener("click", () => {
        const cur = resolveStudioSelection(linksData);
        haptic();
        onPreviewAsClient?.(linksData.master.slug, cur.selectedSvc?.id || null);
      });
    } else {
      container.querySelectorAll("[data-theme]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const mode = btn.dataset.theme;
          setThemePreference(mode);
          haptic();
          container.querySelectorAll("[data-theme]").forEach((b) => {
            b.classList.toggle("active", b === btn);
          });
        });
      });

      container.querySelector("#pr-manage-pro")?.addEventListener("click", () => {
        openProSheet();
      });

      container.querySelector("#pr-broadcast")?.addEventListener("click", () => {
        if (!m.is_pro) {
          openProSheet("Массовые рассылки по клиентам доступны на тарифе Pro");
          return;
        }
        openBroadcastSheet();
      });

      container.querySelector("#pr-calsync")?.addEventListener("click", () => {
        haptic();
        openCalendarSyncSheet();
      });

      withSubmitLock(container.querySelector("#pf-save-settings"), async () => {
        try {
          await apiFetch("/api/master/profile", {
            method: "PATCH",
            body: {
              timezone: container.querySelector("#pf-tz").value,
              slot_step_min: Number(container.querySelector("#pf-step").value),
              buffer_min: Number(container.querySelector("#pf-buf").value),
              cancel_limit_hours: Number(container.querySelector("#pf-cancel-lim").value),
              morning_digest_hour: Number(container.querySelector("#pf-digest-h").value),
              auto_confirm: container.querySelector("#pf-auto").checked,
            },
          });
          toast("Параметры сохранены");
          await refreshBootstrap();
        } catch (err) {
          toast(err.message, true);
        }
      });
    }
  }

  await draw();
}

async function sendStudioQrToBot({
  matrix,
  style = "rounded",
  includeBrand = true,
  master,
  service = null,
  url,
  target = "bot",
  showBranding = true,
}) {
  const niches = state.bootstrap?.niches || [];
  const nicheMeta = niches.find((n) => n.key === master?.niche);
  const nicheLabel = nicheMeta ? cleanNicheLabel(nicheMeta.label) : master?.niche || "";
  const card = await renderQrCardCanvasPng({
    matrix,
    style,
    includeBrand,
    masterName: master?.display_name || "Специалист",
    businessTitle: master?.business_title || "",
    nicheLabel,
    serviceName: service?.name || "",
    servicePrice: service?.price ?? null,
    urlLabel: url,
    showBranding,
  });
  return apiFetch("/api/master/qr/send", {
    method: "POST",
    body: {
      service_id: service?.id || null,
      target,
      image_base64: card.base64,
    },
  });
}

export function openFullscreenQrSheet({
  matrix,
  style = "rounded",
  includeBrand = true,
  master,
  service = null,
  url,
  target = "bot",
  title = null,
  subtitle = null,
  showBranding = true,
}) {
  const heading = title || master?.display_name || "QR-код для записи";
  const subText =
    subtitle ||
    (service ? `${service.name} · ${formatRub(service.price)}` : master?.business_title || "");
  const body = openSheet(`
    <div style="text-align:center;">
      <div style="font-size:18px; font-weight:700;">${esc(heading)}</div>
      ${subText ? `<div class="muted" style="font-size:13px; margin-top:2px;">${esc(subText)}</div>` : ""}
      <div class="qr-fullscreen-frame">
        ${renderQrMatrixSvg(matrix, { size: 236, style, includeBrand })}
      </div>
      <div class="qr-fullscreen-url tnum">${esc(url)}</div>
      <div class="qr-fs-actions">
        <button id="qr-fs-copy" type="button" class="btn btn-secondary">${icon("copy", 14)}<span>Копировать</span></button>
        <button id="qr-fs-share" type="button" class="btn btn-secondary">${icon("share", 14)}<span>Поделиться</span></button>
        <button id="qr-fs-send" type="button" class="btn btn-secondary">${icon("send", 14)}<span>В чат бота</span></button>
        <button id="qr-fs-done" type="button" class="btn btn-primary">Готово</button>
      </div>
    </div>
  `);
  body.querySelector("#qr-fs-copy")?.addEventListener("click", async () => {
    await copyText(url);
    haptic();
    toast("Ссылка скопирована");
  });
  body.querySelector("#qr-fs-share")?.addEventListener("click", async () => {
    const label = service
      ? `Запись на «${service.name}» (${formatRub(service.price)}):`
      : `Записаться ко мне онлайн (${master?.display_name || "Ритм"}):`;
    haptic();
    await openTelegramShare(url, label, () => toast("Ссылка скопирована"));
  });
  withSubmitLock(body.querySelector("#qr-fs-send"), async () => {
    try {
      const res = await sendStudioQrToBot({
        matrix,
        style,
        includeBrand,
        master,
        service,
        url,
        target,
        showBranding,
      });
      haptic();
      toast(res.message || "QR-визитка отправлена в чат бота");
    } catch (err) {
      toast(err.message, true);
    }
  });
  body.querySelector("#qr-fs-done")?.addEventListener("click", closeSheet);
}

export async function openCalendarSyncSheet() {
  const body = openSheet(`
    <h3 style="margin:0 0 4px; font-size:18px; font-weight:700;">Apple и Google Календарь</h3>
    <div class="muted" style="font-size:13px; margin-bottom:14px;">Двусторонний обмен расписанием через .ics / webcal://</div>
    <div id="cs-body" class="loading-state" style="padding:20px 0;"><div class="spinner"></div></div>
  `);

  let syncData = null;
  try {
    syncData = await apiFetch("/api/master/calendar/sync", { fresh: true });
  } catch (err) {
    body.querySelector("#cs-body").innerHTML = `<div class="notice-box-danger">${esc(err.message)}</div>`;
    return;
  }

  function formatSyncMeta(ext) {
    if (!ext?.url) return `<span class="status-pill">Не подключён</span>`;
    if (ext.error) return `<span class="status-pill paused">Ошибка синхронизации</span>`;
    const dt = ext.synced_at ? new Date(ext.synced_at).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
    return `<span class="status-pill ok">Синхронизирован${dt ? ` · ${dt}` : ""} · ${ext.events_count || 0} событ.</span>`;
  }

  function render() {
    const exp = syncData.export || {};
    const ext = syncData.external || {};
    const csBody = body.querySelector("#cs-body");
    csBody.className = "";
    csBody.innerHTML = `
      <div class="cal-sync-box">
        <div class="cal-sync-head">
          <div style="font-size:14px; font-weight:700;">1. Записи Ритм → ваш календарь</div>
        </div>
        <p class="muted" style="font-size:12.5px; margin:4px 0 10px; line-height:1.4;">
          Подписка обновляется автоматически в Apple Календаре (iPhone/Mac). В Google Календаре внешние ленты обновляются с задержкой в несколько часов.
        </p>
        <div class="cal-sync-actions">
          <button id="cs-apple" type="button" class="btn btn-primary btn-sm">${icon("calendar", 14)}<span>Apple Календарь</span></button>
          <button id="cs-google" type="button" class="btn btn-secondary btn-sm">${icon("calendar", 14)}<span>Google Календарь</span></button>
          <button id="cs-copy-ics" type="button" class="btn btn-secondary btn-sm">${icon("copy", 14)}<span>Копировать .ics</span></button>
          <button id="cs-rotate" type="button" class="btn btn-secondary btn-sm">${icon("refresh", 14)}<span>Сбросить ссылку</span></button>
        </div>
      </div>

      <div class="cal-sync-box" style="margin-top:12px;">
        <div class="cal-sync-head" style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
          <div style="font-size:14px; font-weight:700;">2. Личные дела → закрыть окна</div>
          ${formatSyncMeta(ext)}
        </div>
        <p class="muted" style="font-size:12.5px; margin:6px 0 8px; line-height:1.4;">
          Вставьте секретную ссылку <code>.ics</code> из Google («Настройки → Секретный адрес в формате iCal») или <code>webcal://</code> из iCloud (общий доступ «Только для чтения»).
        </p>
        ${ext.error ? `<div class="notice-box" style="margin-bottom:8px;">${esc(ext.error)}</div>` : ""}
        <div class="field" style="margin-bottom:10px;">
          <input
            id="cs-ext-url"
            class="input tnum"
            type="url"
            placeholder="https://calendar.google.com/calendar/ical/.../basic.ics"
            value="${esc(ext.url || "")}"
          />
        </div>
        <button id="cs-save-ext" type="button" class="btn btn-primary btn-full btn-sm">Сохранить и синхронизировать</button>
        ${
          ext.url
            ? `<div class="btn-row" style="margin-top:8px;">
                 <button id="cs-sync-now" type="button" class="btn btn-secondary btn-sm">${icon("refresh", 13)}<span>Обновить сейчас</span></button>
                 <button id="cs-disable-ext" type="button" class="btn btn-danger btn-sm">Отключить</button>
               </div>`
            : ""
        }
      </div>
    `;

    csBody.querySelector("#cs-apple")?.addEventListener("click", () => {
      haptic();
      openExternalUrl(exp.apple_subscribe_url || exp.webcal_url);
    });
    csBody.querySelector("#cs-google")?.addEventListener("click", () => {
      haptic();
      openExternalUrl(exp.google_add_url);
    });
    csBody.querySelector("#cs-copy-ics")?.addEventListener("click", async () => {
      await copyText(exp.https_url || "");
      haptic();
      toast("Ссылка .ics скопирована");
    });
    withSubmitLock(csBody.querySelector("#cs-rotate"), async () => {
      try {
        const res = await apiFetch("/api/master/calendar/token/rotate", { method: "POST" });
        syncData.export = res.export;
        haptic();
        toast("Секретная ссылка обновлена — переподключите календарь");
        render();
      } catch (err) {
        toast(err.message, true);
      }
    });
    withSubmitLock(csBody.querySelector("#cs-save-ext"), async () => {
      const val = csBody.querySelector("#cs-ext-url")?.value?.trim() || "";
      try {
        const res = await apiFetch("/api/master/calendar/external", {
          method: "PUT",
          body: { url: val },
        });
        syncData.external = res.external;
        haptic();
        if (res.ok) {
          toast(val ? `Синхронизировано событий: ${res.external.events_count}` : "Внешний календарь отключён");
        } else {
          toast(res.error || "Ошибка синхронизации", true);
        }
        render();
      } catch (err) {
        toast(err.message, true);
      }
    });
    withSubmitLock(csBody.querySelector("#cs-sync-now"), async () => {
      try {
        const res = await apiFetch("/api/master/calendar/external/sync", { method: "POST" });
        syncData.external = res.external;
        haptic();
        if (res.ok) toast(`Обновлено событий: ${res.external.events_count}`);
        else toast(res.error || "Ошибка обновления", true);
        render();
      } catch (err) {
        toast(err.message, true);
      }
    });
    withSubmitLock(csBody.querySelector("#cs-disable-ext"), async () => {
      try {
        const res = await apiFetch("/api/master/calendar/external", {
          method: "PUT",
          body: { url: "" },
        });
        syncData.external = res.external;
        haptic();
        toast("Внешний календарь отключён");
        render();
      } catch (err) {
        toast(err.message, true);
      }
    });
  }

  render();
}

function openChangeNicheSheet(master, upcomingCount, niches, onChanged) {
  let chosenNiche = master.niche || niches[0]?.key || "other";
  let titleTouched = false;
  let bioTouched = false;

  const getNicheObj = (key) => niches.find((n) => n.key === key) || niches[0];
  const initNiche = getNicheObj(chosenNiche);

  function starterPreviewHtml(nicheKey) {
    const obj = getNicheObj(nicheKey);
    const items = obj?.starter_services || [];
    if (!items.length) return "";
    return `
      <div class="notice-box-neutral" style="margin-bottom:12px;">
        <div style="font-weight:600; color:var(--ink); margin-bottom:4px;">Стартовые услуги для сферы «${esc(cleanNicheLabel(obj.label))}»:</div>
        ${items.map((s) => `<div>• ${esc(s.name)} — ${formatRub(s.price)} (${s.duration_min} мин)</div>`).join("")}
      </div>
    `;
  }

  const body = openSheet(`
    <h3 style="margin:0 0 6px; font-size:18px; font-weight:700;">Сменить сферу деятельности</h3>
    <p class="muted" style="margin:0 0 12px; font-size:13px;">
      Прошлые записи и статистика сохранятся. Старые услуги можно мягко скрыть и заменить на новый шаблон.
    </p>

    ${
      upcomingCount > 0
        ? `<div class="notice-box">У вас есть предстоящие записи (${upcomingCount}). Они не отменятся автоматически, при необходимости отмените или перенесите их вручную.</div>`
        : ""
    }

    <div class="list-group" id="cn-list" style="margin-bottom:12px;">
      ${niches
        .map(
          (n) => `
        <button type="button" class="list-row" data-cn-niche="${esc(n.key)}" style="${
            n.key === chosenNiche ? "background:var(--tint-soft);" : ""
          }">
          <div class="row-main">
            <div class="row-title">${esc(cleanNicheLabel(n.label))}</div>
            <div class="row-sub">${esc(n.default_title)}</div>
          </div>
          <span class="cn-check" style="color:var(--tint); display:${n.key === chosenNiche ? "inline-flex" : "none"};">${icon("check", 16)}</span>
        </button>
      `
        )
        .join("")}
    </div>

    <div class="field">
      <label>Новая специализация</label>
      <input id="cn-title" class="input" value="${esc(master.business_title || initNiche?.default_title || "")}" />
    </div>
    <div class="field">
      <label>Описание для клиентов</label>
      <textarea id="cn-bio" class="textarea">${esc(master.bio || initNiche?.default_bio || "")}</textarea>
    </div>

    <div class="switch-row" style="margin-bottom:10px;">
      <div>
        <div style="font-weight:600; font-size:14px;">Заменить услуги на стартовые</div>
        <div class="muted" style="font-size:12px;">Текущие услуги скроются, но останутся в отчётах</div>
      </div>
      <input id="cn-replace" type="checkbox" class="ios-switch" />
    </div>

    <div id="cn-starter-preview">${starterPreviewHtml(chosenNiche)}</div>

    <button id="cn-save" class="btn btn-primary btn-full">Сохранить новую сферу</button>
  `);

  const titleInp = body.querySelector("#cn-title");
  const bioInp = body.querySelector("#cn-bio");
  const replaceChk = body.querySelector("#cn-replace");
  const previewBox = body.querySelector("#cn-starter-preview");

  titleInp.addEventListener("input", () => {
    titleTouched = true;
  });
  bioInp.addEventListener("input", () => {
    bioTouched = true;
  });

  body.querySelectorAll("[data-cn-niche]").forEach((btn) => {
    btn.addEventListener("click", () => {
      chosenNiche = btn.dataset.cnNiche;
      const obj = getNicheObj(chosenNiche);
      body.querySelectorAll("[data-cn-niche]").forEach((b) => {
        const active = b.dataset.cnNiche === chosenNiche;
        b.style.background = active ? "var(--tint-soft)" : "transparent";
        b.querySelector(".cn-check").style.display = active ? "inline-flex" : "none";
      });
      if (obj) {
        if (!titleTouched || chosenNiche !== master.niche) {
          titleInp.value = chosenNiche === master.niche ? master.business_title : obj.default_title;
        }
        if (!bioTouched || chosenNiche !== master.niche) {
          bioInp.value = chosenNiche === master.niche ? master.bio : obj.default_bio;
        }
      }
      if (chosenNiche !== master.niche) {
        replaceChk.checked = true;
      }
      previewBox.innerHTML = starterPreviewHtml(chosenNiche);
    });
  });

  withSubmitLock(body.querySelector("#cn-save"), async () => {
    try {
      await apiFetch("/api/master/change-niche", {
        method: "POST",
        body: {
          niche: chosenNiche,
          business_title: titleInp.value,
          bio: bioInp.value,
          replace_services: replaceChk.checked,
        },
      });
      haptic("medium");
      toast("Сфера деятельности обновлена");
      closeSheet();
      await onChanged();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openArchiveCabinetSheet(master, upcomingCount, onArchived) {
  const body = openSheet(`
    <h3 style="margin:0 0 6px; font-size:18px; font-weight:700;">Закрыть кабинет специалиста?</h3>
    <p class="muted" style="margin:0 0 12px; font-size:13px;">
      Ваша страница «${esc(master.business_title)}» исчезнет из поиска и перестанет принимать записи. История клиентов и выручки не удалится — кабинет можно восстановить в любой момент или открыть в новой сфере.
    </p>

    ${
      upcomingCount > 0
        ? `
      <div class="notice-box">
        Предстоящих записей: <strong>${upcomingCount}</strong>. Рекомендуем отменить их, чтобы клиенты получили уведомление.
      </div>
      <div class="switch-row" style="margin-bottom:14px;">
        <span style="font-weight:600; font-size:14px;">Отменить предстоящие записи</span>
        <input id="ar-cancel" type="checkbox" class="ios-switch" checked />
      </div>
    `
        : ""
    }

    <div class="btn-row">
      <button id="ar-dismiss" class="btn btn-secondary">Отмена</button>
      <button id="ar-confirm" class="btn btn-danger">Закрыть кабинет</button>
    </div>
  `);

  body.querySelector("#ar-dismiss")?.addEventListener("click", closeSheet);

  withSubmitLock(body.querySelector("#ar-confirm"), async () => {
    try {
      const cancelUpcoming = body.querySelector("#ar-cancel")?.checked ?? false;
      const res = await apiFetch("/api/master/archive", {
        method: "POST",
        body: { cancel_upcoming: cancelUpcoming },
      });
      haptic("medium");
      toast(
        res.cancelled_count > 0
          ? `Кабинет закрыт, отменено записей: ${res.cancelled_count}`
          : "Кабинет переведён в архив"
      );
      closeSheet();
      await onArchived();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function openBroadcastSheet() {
  const body = openSheet(`
    <h3 style="margin:0 0 14px; font-size:18px; font-weight:700;">Рассылка по клиентам</h3>
    <div class="field">
      <label>Сегмент получателей</label>
      <select id="bc-seg" class="select">
        <option value="all">Все клиенты в Telegram</option>
        <option value="vip">Только VIP-клиенты</option>
        <option value="sleeping">Спящие (более 30 дней без визита)</option>
      </select>
      <div id="bc-count" class="muted tnum" style="font-size:12px; margin-top:5px;">Считаем получателей…</div>
    </div>
    <div class="field">
      <label>Сообщение</label>
      <textarea id="bc-text" class="textarea" placeholder="Например: Освободилось окно завтра в 15:00"></textarea>
    </div>
    <button id="bc-send" class="btn btn-primary btn-full">${icon("send", 15)}<span>Отправить рассылку</span></button>
  `);

  async function refreshPreview() {
    const seg = body.querySelector("#bc-seg").value;
    const countEl = body.querySelector("#bc-count");
    const sendBtn = body.querySelector("#bc-send");
    try {
      const res = await apiFetch(`/api/master/broadcast/preview?segment=${seg}`);
      countEl.textContent = `Получателей в Telegram: ${res.count}`;
      sendBtn.disabled = res.count === 0;
    } catch {
      countEl.textContent = "";
    }
  }

  body.querySelector("#bc-seg").addEventListener("change", refreshPreview);
  await refreshPreview();

  withSubmitLock(body.querySelector("#bc-send"), async () => {
    try {
      const res = await apiFetch("/api/master/broadcast", {
        method: "POST",
        body: {
          segment: body.querySelector("#bc-seg").value,
          text: body.querySelector("#bc-text").value,
        },
      });
      toast(
        res.simulated
          ? `Демо: рассылка отправлена ${res.sent} клиентам`
          : `Доставлено: ${res.sent} из ${res.total}`
      );
      closeSheet();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

export function openProModal(customReason, onUpgraded) {
  const m = state.bootstrap?.master;
  const cfg = state.bootstrap?.pro_config || { price_stars: 150, duration_days: 30, trial_days: 14 };
  const body = openSheet(`
    <h3 style="margin:0 0 6px; font-size:20px; font-weight:700;">Ритм Pro</h3>
    <p class="muted" style="margin:0 0 14px; font-size:13px;">
      ${customReason ? esc(customReason) : "Полный набор инструментов для частного специалиста."}
    </p>

    <div class="list-group" style="margin-bottom:14px;">
      <div class="list-row list-row-static"><span style="color:var(--green);">${icon("check", 15)}</span><span>Безлимит услуг (клиенты и записи — безлимит и на Free)</span></div>
      <div class="list-row list-row-static"><span style="color:var(--green);">${icon("check", 15)}</span><span>Напоминания за 24ч и за 2ч до визита</span></div>
      <div class="list-row list-row-static"><span style="color:var(--green);">${icon("check", 15)}</span><span>Утренняя сводка расписания</span></div>
      <div class="list-row list-row-static"><span style="color:var(--green);">${icon("check", 15)}</span><span>Теги (VIP), «Спящие» и массовые рассылки</span></div>
      <div class="list-row list-row-static"><span style="color:var(--green);">${icon("check", 15)}</span><span>Полная аналитика и экспорт в CSV</span></div>
    </div>

    ${
      m && !m.trial_used && !m.is_pro
        ? `<button id="pro-trial" class="btn btn-green btn-full" style="margin-bottom:8px;">Попробовать ${cfg.trial_days} дней бесплатно</button>`
        : ""
    }
    <button id="pro-stars" class="btn btn-primary btn-full tnum" style="margin-bottom:12px;">Подключить Pro — ${cfg.price_stars} Stars / ${cfg.duration_days} дн.</button>

    <div style="display:flex; gap:8px;">
      <input id="pro-promo-inp" class="input" placeholder="Промокод (например STARTPRO)" />
      <button id="pro-promo-btn" class="btn btn-secondary">Применить</button>
    </div>
  `);

  body.querySelector("#pro-trial")?.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/pro/trial", { method: "POST" });
      toast(res.message);
      closeSheet();
      onUpgraded();
    } catch (err) {
      toast(err.message, true);
    }
  });

  body.querySelector("#pro-stars").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/pro/invoice", { method: "POST" });
      if (res.activated_demo) {
        toast(res.message);
        closeSheet();
        onUpgraded();
        return;
      }
      openTelegramInvoice(res.invoice_url, (status) => {
        if (status === "paid") {
          toast("Оплата прошла. Pro активирован");
          closeSheet();
          onUpgraded();
        }
      });
    } catch (err) {
      toast(err.message, true);
    }
  });

  body.querySelector("#pro-promo-btn").addEventListener("click", async () => {
    try {
      const code = body.querySelector("#pro-promo-inp").value;
      await apiFetch("/api/pro/promo", { method: "POST", body: { code } });
      toast("Промокод применён");
      closeSheet();
      onUpgraded();
    } catch (err) {
      toast(err.message, true);
    }
  });
}
