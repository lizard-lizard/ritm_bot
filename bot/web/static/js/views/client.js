import { apiFetch, getThemePreference, haptic, openExternalUrl, setThemePreference, state } from "../api.js";
import {
  STATUS_META,
  WEEKDAYS_SHORT,
  cleanNicheLabel,
  closeSheet,
  esc,
  formatDateFullRu,
  formatIsoLocal,
  formatMonthTitleRu,
  formatRub,
  getMonthCells,
  icon,
  initials,
  openSheet,
  shiftMonth,
  toast,
  withSubmitLock,
} from "../ui.js";

const PHONE_STORAGE_KEY = "solo_crm_client_phone";

export async function renderClientTab(
  tab,
  container,
  { targetSlug, targetServiceId, onConsumeServiceId, onSelectMaster, onSwitchTab, onBooked, onOpenMaster, onMasterRestored, onStartOnboarding }
) {
  if (tab === "search") {
    return renderSearchSpecialists(container, { onSelectMaster });
  }
  if (tab === "book") {
    return renderBookingFlow(container, { targetSlug, targetServiceId, onConsumeServiceId, onSwitchTab, onBooked, onStartOnboarding });
  }
  if (tab === "profile") {
    return renderClientProfile(container, { onOpenMaster, onMasterRestored, onStartOnboarding });
  }
  return renderMyBookings(container, {
    onBookMaster: (slug) => onSelectMaster(slug),
    onGoSearch: () => onSwitchTab("search"),
  });
}

// =====================================================================
// CLIENT TAB 1: ПОИСК СПЕЦИАЛИСТОВ ПО СПЕЦИАЛЬНОСТИ
// =====================================================================

async function renderSearchSpecialists(container, { onSelectMaster }) {
  let activeNiche = "all";
  let activeSort = "rating";
  let query = "";

  const nicheTabs = [
    ["all", "Все"],
    ["beauty", "Красота"],
    ["tutor", "Репетиторы"],
    ["other", "Другое"],
  ];

  // Mount shell once so search input never loses focus on keystrokes
  container.innerHTML = `
    <div class="agenda-head">
      <div>
        <h1 class="page-title">Специалисты</h1>
        <div id="pub-count" class="page-sub tnum">Загружаем…</div>
      </div>
    </div>

    <div class="search-wrap">
      <span class="search-icon">${icon("search", 15)}</span>
      <input id="pub-search" class="input" type="search" placeholder="Специальность, услуга или имя (ЕГЭ, маникюр)" value="" />
    </div>

    <div class="sort-row">
      <div class="seg-tabs" style="margin-bottom:0; border-bottom:none;">
        ${nicheTabs
          .map(
            ([id, label]) =>
              `<button class="seg-tab ${id === activeNiche ? "active" : ""}" data-niche="${id}">${esc(label)}</button>`
          )
          .join("")}
      </div>
      <select id="pub-sort" class="select sort-select" aria-label="Сортировка">
        <option value="rating">По рейтингу</option>
        <option value="price">Дешевле</option>
        <option value="name">По имени</option>
      </select>
    </div>
    <div style="border-bottom:0.5px solid var(--separator); margin-bottom:12px;"></div>

    <div id="pub-results"></div>
  `;

  async function refreshResults() {
    const data = await apiFetch(
      `/api/public/masters?niche=${activeNiche}&sort=${activeSort}&q=${encodeURIComponent(query)}`
    );
    const masters = data.masters || [];
    container.querySelector("#pub-count").textContent = `Доступно для записи: ${masters.length}`;
    const box = container.querySelector("#pub-results");

    box.innerHTML = masters.length
      ? `<div class="list-group">
          ${masters
            .map(
              (m) => `
            <button class="list-row" data-pick-slug="${esc(m.slug)}">
              <div class="avatar-circle">${esc(initials(m.display_name))}</div>
              <div class="row-main">
                <div class="row-title" style="display:flex; align-items:center; gap:6px;">
                  <span style="overflow:hidden; text-overflow:ellipsis;">${esc(m.display_name)}</span>
                  ${
                    m.rating_avg !== null && m.rating_avg !== undefined
                      ? `<span class="rating-inline tnum">${icon("starFilled", 11)}${m.rating_avg} <span class="muted" style="font-weight:500;">(${m.reviews_count})</span></span>`
                      : ""
                  }
                </div>
                <div class="row-sub">${esc(m.business_title)}</div>
                <div class="row-sub" style="font-size:12px; opacity:0.85;">${esc((m.service_names || []).slice(0, 2).join(", "))}</div>
              </div>
              <div class="row-right">
                <div style="text-align:right;">
                  <div class="row-price tnum">от ${formatRub(m.min_price)}</div>
                  <div class="row-sub tnum">${m.services_count} усл.</div>
                </div>
                <span class="chevron">${icon("chevron", 15)}</span>
              </div>
            </button>
          `
            )
            .join("")}
        </div>`
      : `<div class="empty-state">По вашему запросу специалисты не найдены.<br/>Попробуйте изменить фильтр или запрос.</div>`;

    box.querySelectorAll("[data-pick-slug]").forEach((btn) => {
      btn.addEventListener("click", () => {
        haptic();
        onSelectMaster(btn.dataset.pickSlug);
      });
    });
  }

  const inp = container.querySelector("#pub-search");
  let timer = null;
  inp.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      query = inp.value;
      refreshResults();
    }, 180);
  });

  container.querySelector("#pub-sort").addEventListener("change", (e) => {
    activeSort = e.target.value;
    haptic();
    refreshResults();
  });

  container.querySelectorAll("[data-niche]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeNiche = btn.dataset.niche;
      container.querySelectorAll("[data-niche]").forEach((b) => b.classList.toggle("active", b === btn));
      haptic();
      refreshResults();
    });
  });

  await refreshResults();
}

// =====================================================================
// CLIENT TAB 2: ЗАПИСЬ К СПЕЦИАЛИСТУ
// =====================================================================

function groupSlotsByPeriod(slots) {
  const groups = [
    { label: "Утро", items: [] },
    { label: "День", items: [] },
    { label: "Вечер", items: [] },
  ];
  for (const tm of slots) {
    const hour = Number(tm.slice(0, 2));
    if (hour < 12) groups[0].items.push(tm);
    else if (hour < 17) groups[1].items.push(tm);
    else groups[2].items.push(tm);
  }
  return groups.filter((g) => g.items.length > 0);
}

const REPORT_REASON_OPTIONS = [
  ["profanity", "Мат или оскорбления"],
  ["spam", "Спам или реклама"],
  ["fraud", "Мошенничество / обман"],
  ["adult", "Запрещённый контент (18+)"],
  ["other", "Другое нарушение"],
];

function openReportSheet({ targetType, targetId, title }) {
  let chosenReason = "profanity";
  const body = openSheet(`
    <div style="display:flex; align-items:center; gap:8px; margin-bottom:6px;">
      <span style="color:var(--red); display:inline-flex;">${icon("flag", 17)}</span>
      <h3 style="margin:0; font-size:18px; font-weight:700;">Пожаловаться</h3>
    </div>
    <p class="muted" style="font-size:13px; margin:0 0 12px;">${esc(title)}</p>
    <div class="reason-chip-list" id="rp-reasons">
      ${REPORT_REASON_OPTIONS.map(
        ([key, label]) => `
        <button type="button" class="reason-chip ${key === chosenReason ? "active" : ""}" data-rp-reason="${key}">
          ${esc(label)}
        </button>`
      ).join("")}
    </div>
    <div class="field" style="margin-top:12px;">
      <label>Комментарий (необязательно)</label>
      <textarea id="rp-details" class="textarea" maxlength="300" placeholder="Опишите коротко, что нарушено…"></textarea>
    </div>
    <div class="btn-row">
      <button id="rp-cancel" type="button" class="btn btn-secondary">Отмена</button>
      <button id="rp-send" type="button" class="btn btn-danger">Отправить жалобу</button>
    </div>
  `);

  body.querySelectorAll("[data-rp-reason]").forEach((btn) => {
    btn.addEventListener("click", () => {
      chosenReason = btn.dataset.rpReason;
      haptic();
      body.querySelectorAll("[data-rp-reason]").forEach((b) => {
        b.classList.toggle("active", b.dataset.rpReason === chosenReason);
      });
    });
  });

  body.querySelector("#rp-cancel")?.addEventListener("click", closeSheet);
  withSubmitLock(body.querySelector("#rp-send"), async () => {
    try {
      const details = body.querySelector("#rp-details")?.value || "";
      const res = await apiFetch("/api/public/report", {
        method: "POST",
        body: {
          target_type: targetType,
          target_id: targetId,
          reason: chosenReason,
          details,
        },
      });
      haptic();
      closeSheet();
      toast(res.message || "Жалоба отправлена на проверку");
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function openReviewsSheet(slug, masterName) {
  const data = await apiFetch(`/api/public/master/${encodeURIComponent(slug)}/reviews`);
  const reviews = data.reviews || [];
  const body = openSheet(`
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
      <h3 style="margin:0; font-size:18px; font-weight:700;">Отзывы · ${esc(masterName)}</h3>
      ${
        data.rating_avg !== null && data.rating_avg !== undefined
          ? `<span class="rating-inline tnum">${icon("starFilled", 14)}<span>${data.rating_avg} (${data.reviews_count})</span></span>`
          : ""
      }
    </div>
    ${
      reviews.length
        ? `<div class="list-group">
            ${reviews
              .map(
                (r) => `
              <div class="list-row list-row-static" style="flex-direction:column; align-items:stretch; gap:4px;">
                <div style="display:flex; justify-content:space-between; align-items:center;">
                  <strong style="font-size:14px;">${esc(r.client_name)}</strong>
                  <span class="rating-inline tnum">${icon("starFilled", 12)}<span>${r.rating}.0</span></span>
                </div>
                <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
                  <div class="muted" style="font-size:12px;">${esc(r.service_name)}</div>
                  <button type="button" class="report-link-btn" data-report-review="${r.id}">
                    ${icon("flag", 12)}<span>Пожаловаться</span>
                  </button>
                </div>
                ${r.comment ? `<div style="font-size:14px; margin-top:2px;">${esc(r.comment)}</div>` : ""}
              </div>
            `
              )
              .join("")}
          </div>`
        : `<div class="empty-state">Проверенных отзывов пока нет.</div>`
    }
  `);

  body.querySelectorAll("[data-report-review]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const reviewId = Number(btn.dataset.reportReview);
      openReportSheet({
        targetType: "review",
        targetId: reviewId,
        title: `Отзыв на странице «${masterName}»`,
      });
    });
  });
}

async function renderBookingFlow(container, { targetSlug, targetServiceId, onConsumeServiceId, onSwitchTab, onBooked, onStartOnboarding }) {
  let slug = targetSlug;
  if (!slug) {
    const my = await apiFetch("/api/client/bookings");
    if (my.masters?.length) {
      slug = my.masters[0].slug;
    } else if (window.location.search.includes("slug=")) {
      slug = new URLSearchParams(window.location.search).get("slug");
    }
  }

  if (!slug) {
    container.innerHTML = `
      <div class="empty-state" style="margin-top:16px;">
        <div style="font-weight:700; color:var(--ink); margin-bottom:6px;">Выберите специалиста</div>
        <p style="margin:0 0 14px;">Найдите нужного мастера или репетитора по специальности в каталоге.</p>
        <button id="go-search-btn" class="btn btn-primary btn-sm">Перейти к поиску</button>
      </div>
    `;
    container.querySelector("#go-search-btn")?.addEventListener("click", () => onSwitchTab("search"));
    return;
  }

  let data;
  try {
    data = await apiFetch(`/api/public/master/${encodeURIComponent(slug)}`);
  } catch (err) {
    container.innerHTML = `
      <div class="empty-state" style="margin-top:16px;">
        <div style="font-weight:700; color:var(--ink); margin-bottom:6px;">Страница недоступна</div>
        <p style="margin:0 0 14px;">${esc(err.message)}</p>
        <button id="cl-err-search" class="btn btn-primary btn-sm">Найти другого специалиста</button>
      </div>
    `;
    container.querySelector("#cl-err-search")?.addEventListener("click", () => onSwitchTab("search"));
    return;
  }

  const m = data.master;
  if (m.is_accepting_bookings === false) {
    container.innerHTML = `
      <div style="margin-bottom:10px;">
        <button id="cl-paused-search-top" style="border:none; background:transparent; color:var(--tint); font-family:inherit; font-size:13px; font-weight:600; padding:4px 0; display:inline-flex; align-items:center; gap:4px; cursor:pointer;">
          ${icon("chevronLeft", 14)}
          <span>Все специалисты</span>
        </button>
      </div>
      <div class="panel" style="margin-bottom:12px;">
        <div style="display:flex; align-items:center; gap:12px;">
          <div class="avatar-circle avatar-circle-lg">${esc(initials(m.display_name))}</div>
          <div style="flex:1; min-width:0;">
            <h1 style="margin:0; font-size:19px; font-weight:700; letter-spacing:-0.015em;">${esc(m.display_name)}</h1>
            <div class="muted" style="font-size:13px; margin-top:2px;">${esc(m.business_title)}</div>
          </div>
        </div>
        ${m.bio ? `<p style="margin:10px 0 0; font-size:13px; color:var(--ink);">${esc(m.bio)}</p>` : ""}
      </div>
      <div class="notice-box">
        Специалист временно приостановил приём новых записей.
      </div>
      <button id="cl-paused-search-btn" class="btn btn-primary btn-full">Найти другого специалиста</button>
    `;
    container.querySelector("#cl-paused-search-top")?.addEventListener("click", () => onSwitchTab("search"));
    container.querySelector("#cl-paused-search-btn")?.addEventListener("click", () => onSwitchTab("search"));
    return;
  }
  const services = data.services;
  const todayIso = formatIsoLocal(new Date());
  let selectedSvc = null;
  let selectedDate = null;
  let calMonth = todayIso.slice(0, 7);
  let availMap = {};
  let slotsList = [];
  let availLoading = false;
  let slotsLoading = false;

  async function draw(scrollSlots = false) {
    const cells = getMonthCells(calMonth);
    const slotGroups = groupSlotsByPeriod(slotsList);

    container.innerHTML = `
      <div style="margin-bottom:10px;">
        <button id="cl-back-search" style="border:none; background:transparent; color:var(--tint); font-family:inherit; font-size:13px; font-weight:600; padding:4px 0; display:inline-flex; align-items:center; gap:4px; cursor:pointer;">
          ${icon("chevronLeft", 14)}
          <span>Все специалисты</span>
        </button>
      </div>

      <div class="panel" style="margin-bottom:6px;">
        <div style="display:flex; align-items:center; gap:12px;">
          <div class="avatar-circle avatar-circle-lg">${esc(initials(m.display_name))}</div>
          <div style="flex:1; min-width:0;">
            <h1 style="margin:0; font-size:19px; font-weight:700; letter-spacing:-0.015em;">${esc(m.display_name)}</h1>
            <div class="muted" style="font-size:13px; margin-top:2px;">${esc(m.business_title)}</div>
          </div>
          ${
            m.reviews_count > 0
              ? `<button id="cl-open-reviews" class="btn btn-secondary btn-sm tnum" style="min-height:30px; padding:4px 9px;">
                   <span class="rating-inline">${icon("starFilled", 12)}<span>${m.rating_avg}</span></span>
                   <span class="muted">(${m.reviews_count})</span>
                 </button>`
              : ""
          }
        </div>
        ${m.bio ? `<p style="margin:10px 0 0; font-size:13px; color:var(--ink);">${esc(m.bio)}</p>` : ""}
      </div>

      ${
        selectedSvc
          ? `
        <div class="group-label">Услуга</div>
        <div class="list-group">
          <button id="cl-change-svc" class="list-row">
            <div class="row-main">
              <div class="row-title">${esc(selectedSvc.name)}</div>
              <div class="row-sub tnum">${formatRub(selectedSvc.price)} · ${selectedSvc.duration_min} мин</div>
            </div>
            <span style="font-size:13px; font-weight:600; color:var(--tint);">Изменить</span>
          </button>
        </div>

        <div class="group-label">Выберите дату</div>
        ${
          availLoading
            ? `<div class="empty-state">Загружаем доступные даты…</div>`
            : Object.keys(availMap).length
            ? `
          <div class="cal-card">
            <div class="cal-head">
              <div class="cal-month-label">${esc(formatMonthTitleRu(calMonth))}</div>
              <div class="cal-controls">
                <button id="cl-cal-prev" class="cal-nav-btn" aria-label="Предыдущий месяц">${icon("chevronLeft", 15)}</button>
                <button id="cl-cal-next" class="cal-nav-btn" aria-label="Следующий месяц">${icon("chevronRight", 15)}</button>
              </div>
            </div>
            <div class="cal-weekdays">
              ${WEEKDAYS_SHORT.map((w) => `<div class="cal-wd">${w}</div>`).join("")}
            </div>
            <div class="cal-grid">
              ${cells
                .map((c) => {
                  const cnt = availMap[c.iso] || 0;
                  const isAvail = cnt > 0;
                  const isSel = c.iso === selectedDate;
                  const isToday = c.iso === todayIso;
                  return `
                    <button
                      class="cal-cell ${c.inMonth ? "" : "is-out"} ${isAvail ? "is-avail" : "is-off"} ${isToday ? "is-today" : ""} ${isSel ? "is-selected" : ""}"
                      data-dt="${c.iso}"
                      ${isAvail ? "" : "disabled"}
                    >
                      <span class="cal-day-num tnum">${c.day}</span>
                      <span class="cal-dots">${isAvail ? `<span class="cal-dot avail"></span>` : ""}</span>
                    </button>
                  `;
                })
                .join("")}
            </div>
          </div>
        `
            : `<div class="empty-state">На ближайший месяц свободных окон нет</div>`
        }

        ${
          selectedDate
            ? `
          <div id="cl-slots-section">
            <div class="group-label">${esc(formatDateFullRu(selectedDate))}</div>
            ${
              slotsLoading
                ? `<div class="empty-state">Загружаем свободное время…</div>`
                : slotGroups.length
                ? slotGroups
                    .map(
                      (g) => `
                    <div class="time-period-label">${g.label}</div>
                    <div class="slot-grid">
                      ${g.items.map((tm) => `<button class="slot-btn tnum" data-tm="${tm}">${tm}</button>`).join("")}
                    </div>
                  `
                    )
                    .join("")
                : `<div class="empty-state">На выбранную дату нет свободного времени</div>`
            }
          </div>
        `
            : ""
        }
      `
          : `
        <div class="group-label">Выберите услугу</div>
        ${
          services.length
            ? `<div class="list-group">
                ${services
                  .map(
                    (s) => `
                  <button class="list-row" data-svc="${s.id}">
                    <div class="row-main">
                      <div class="row-title">${esc(s.name)}</div>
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
            : `<div class="empty-state">Мастер ещё не добавил услуги</div>`
        }
      `
      }

      ${
        m.show_branding
          ? !state.bootstrap?.master
            ? `<div style="text-align:center; margin-top:22px;">
                 <button id="cl-viral-cta" type="button" class="viral-footer-btn">
                   Онлайн-запись на Ритм · Сделать себе бесплатно →
                 </button>
               </div>`
            : `<div class="muted" style="text-align:center; font-size:12px; margin-top:24px;">Онлайн-запись работает на Ритм</div>`
          : ""
      }
      <div style="display:flex; justify-content:center; margin-top:12px;">
        <button id="cl-report-master" type="button" class="report-link-btn">
          ${icon("flag", 12)}<span>Пожаловаться на профиль</span>
        </button>
      </div>
    `;

    container.querySelector("#cl-back-search")?.addEventListener("click", () => onSwitchTab("search"));
    container.querySelector("#cl-viral-cta")?.addEventListener("click", () => {
      haptic();
      onStartOnboarding?.();
    });
    container.querySelector("#cl-open-reviews")?.addEventListener("click", () => openReviewsSheet(m.slug, m.display_name));
    container.querySelector("#cl-report-master")?.addEventListener("click", () => {
      openReportSheet({
        targetType: "master",
        targetId: m.id,
        title: `Профиль специалиста «${m.display_name}»`,
      });
    });

    container.querySelector("#cl-change-svc")?.addEventListener("click", () => {
      selectedSvc = null;
      selectedDate = null;
      availMap = {};
      slotsList = [];
      draw();
    });

    container.querySelectorAll("[data-svc]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const svc = services.find((x) => x.id === Number(btn.dataset.svc));
        if (!svc) return;
        haptic();
        await selectServiceAndLoad(svc);
      });
    });

    container.querySelector("#cl-cal-prev")?.addEventListener("click", () => {
      calMonth = shiftMonth(calMonth, -1);
      haptic();
      draw();
    });

    container.querySelector("#cl-cal-next")?.addEventListener("click", () => {
      calMonth = shiftMonth(calMonth, 1);
      haptic();
      draw();
    });

    container.querySelectorAll("[data-dt]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        selectedDate = btn.dataset.dt;
        calMonth = selectedDate.slice(0, 7);
        slotsLoading = true;
        haptic();
        await draw();
        try {
          const sr = await apiFetch(
            `/api/public/master/${encodeURIComponent(m.slug)}/slots?service_id=${selectedSvc.id}&date=${selectedDate}`
          );
          slotsList = sr.slots;
        } finally {
          slotsLoading = false;
          await draw(true);
        }
      });
    });

    container.querySelectorAll("[data-tm]").forEach((btn) => {
      btn.addEventListener("click", () => {
        openConfirmBookingSheet(m, selectedSvc, selectedDate, btn.dataset.tm, () => {
          onBooked();
          onSwitchTab("my");
        });
      });
    });

    if (scrollSlots) {
      container.querySelector("#cl-slots-section")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  async function selectServiceAndLoad(svc) {
    selectedSvc = svc;
    selectedDate = null;
    availMap = {};
    slotsList = [];
    availLoading = true;
    slotsLoading = false;
    await draw();
    try {
      const res = await apiFetch(
        `/api/public/master/${encodeURIComponent(m.slug)}/dates?service_id=${selectedSvc.id}&days=35`
      );
      availMap = {};
      for (const item of res.dates || []) {
        availMap[item.date] = item.slots_count;
      }
      availLoading = false;
      if (res.dates?.length) {
        selectedDate = res.dates[0].date;
        calMonth = selectedDate.slice(0, 7);
        slotsLoading = true;
        await draw();
        const sr = await apiFetch(
          `/api/public/master/${encodeURIComponent(m.slug)}/slots?service_id=${selectedSvc.id}&date=${selectedDate}`
        );
        slotsList = sr.slots;
      }
    } finally {
      availLoading = false;
      slotsLoading = false;
      await draw();
    }
  }

  if (targetServiceId) {
    const preselected = services.find((x) => x.id === Number(targetServiceId));
    onConsumeServiceId?.();
    if (preselected) {
      await selectServiceAndLoad(preselected);
      return;
    }
  }

  await draw();
}

function openConfirmBookingSheet(master, svc, dateStr, timeStr, onSuccess) {
  const prettyDate = dateStr.split("-").reverse().join(".");
  let savedPhone = "";
  try {
    savedPhone = localStorage.getItem(PHONE_STORAGE_KEY) || "";
  } catch {
    savedPhone = "";
  }

  const body = openSheet(`
    <h3 style="margin:0 0 12px; font-size:18px; font-weight:700;">Подтвердите запись</h3>
    <div class="list-group" style="margin-bottom:14px;">
      <div class="list-row list-row-static">
        <div class="row-main">
          <div class="row-title">${esc(master.display_name)}</div>
          <div class="row-sub">${esc(master.business_title)}</div>
        </div>
      </div>
      <div class="list-row list-row-static">
        <div class="row-main">
          <div class="row-title">${esc(svc.name)}</div>
          <div class="row-sub tnum">${prettyDate} в ${timeStr} · ${svc.duration_min} мин</div>
        </div>
        <div class="row-price tnum">${formatRub(svc.price)}</div>
      </div>
    </div>
    <div class="field">
      <label>Телефон для связи (необязательно)</label>
      <input id="cb-phone" class="input tnum" value="${esc(savedPhone)}" placeholder="+7 999 000-00-00" />
    </div>
    <div class="field">
      <label>Комментарий или пожелание</label>
      <textarea id="cb-comment" class="textarea" placeholder="Например: нужен дизайн или уточнить адрес"></textarea>
    </div>
    <button id="cb-go" class="btn btn-primary btn-full">Подтвердить запись</button>
  `);

  withSubmitLock(body.querySelector("#cb-go"), async () => {
    const phone = body.querySelector("#cb-phone").value.trim();
    if (phone) {
      try {
        localStorage.setItem(PHONE_STORAGE_KEY, phone);
      } catch {
        // ignore storage errors
      }
    }
    try {
      const res = await apiFetch(`/api/public/master/${encodeURIComponent(master.slug)}/book`, {
        method: "POST",
        body: {
          service_id: svc.id,
          date: dateStr,
          time: timeStr,
          phone,
          comment: body.querySelector("#cb-comment").value,
        },
      });
      haptic("medium");
      toast("Вы успешно записаны");
      const bookedAppt = res?.appointment || {};
      const gcalUrl = bookedAppt.calendar_google_url || "";
      const icsUrl = bookedAppt.calendar_ics_url || "";
      if (gcalUrl || icsUrl) {
        const doneBody = openSheet(`
          <div style="text-align:center;">
            <div style="width:44px; height:44px; border-radius:50%; background:var(--green-soft); color:var(--green); display:inline-grid; place-items:center; margin-bottom:10px;">
              ${icon("check", 22)}
            </div>
            <h3 style="margin:0 0 4px; font-size:19px; font-weight:700;">Вы записаны!</h3>
            <div class="muted" style="font-size:13.5px; margin-bottom:14px;">
              ${esc(master.display_name)} · ${esc(svc.name)}<br/>
              <span class="tnum">${esc(prettyDate)} в ${esc(timeStr)}</span>
            </div>
            <div class="group-label" style="text-align:left; margin-top:0;">Добавить визит в календарь</div>
            <div class="btn-row" style="margin-bottom:10px;">
              ${gcalUrl ? `<button id="cb-add-google" type="button" class="btn btn-secondary btn-sm">${icon("calendar", 14)}<span>Google Календарь</span></button>` : ""}
              ${icsUrl ? `<button id="cb-add-apple" type="button" class="btn btn-secondary btn-sm">${icon("calendar", 14)}<span>Apple Календарь</span></button>` : ""}
            </div>
            <button id="cb-go-my" type="button" class="btn btn-primary btn-full">К моим записям</button>
          </div>
        `);
        doneBody.querySelector("#cb-add-google")?.addEventListener("click", () => {
          haptic();
          openExternalUrl(gcalUrl);
        });
        doneBody.querySelector("#cb-add-apple")?.addEventListener("click", () => {
          haptic();
          openExternalUrl(icsUrl);
        });
        doneBody.querySelector("#cb-go-my")?.addEventListener("click", () => {
          closeSheet();
          onSuccess();
        });
      } else {
        closeSheet();
        onSuccess();
      }
    } catch (err) {
      toast(err.message, true);
    }
  });
}

// =====================================================================
// CLIENT TAB 3: МОИ ЗАПИСИ
// =====================================================================

async function renderMyBookings(container, { onBookMaster, onGoSearch }) {
  const data = await apiFetch("/api/client/bookings");
  const upcoming = data.upcoming || [];
  const history = data.history || [];

  container.innerHTML = `
    <div class="agenda-head">
      <h1 class="page-title">Мои записи</h1>
      <button id="my-find-btn" class="btn btn-secondary btn-sm">${icon("search", 14)}<span>Найти мастера</span></button>
    </div>

    ${
      data.masters?.length
        ? `
      <div class="seg-tabs" style="margin-bottom:10px;">
        ${data.masters
          .map(
            (m) =>
              `<button class="seg-tab" data-rebook="${esc(m.slug)}">+ Записаться к ${esc(m.display_name)}</button>`
          )
          .join("")}
      </div>
    `
        : ""
    }

    <div class="group-label">Предстоящие</div>
    ${
      upcoming.length
        ? `<div class="list-group">${upcoming.map((a) => bookingRowHtml(a)).join("")}</div>`
        : `<div class="empty-state">Предстоящих визитов пока нет</div>`
    }

    ${
      history.length
        ? `
      <div class="group-label">Недавняя история</div>
      <div class="list-group">
        ${history.slice(0, 8).map((a) => bookingRowHtml(a)).join("")}
      </div>
    `
        : ""
    }
  `;

  container.querySelector("#my-find-btn")?.addEventListener("click", onGoSearch);

  container.querySelectorAll("[data-rebook]").forEach((btn) => {
    btn.addEventListener("click", () => onBookMaster(btn.dataset.rebook));
  });

  const allItems = [...upcoming, ...history];
  container.querySelectorAll("[data-my-appt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = allItems.find((x) => x.id === Number(btn.dataset.myAppt));
      if (item) openClientApptSheet(item, () => renderMyBookings(container, { onBookMaster, onGoSearch }));
    });
  });
}

function bookingRowHtml(a) {
  const st = STATUS_META[a.status] || { label: a.status, cls: "pending" };
  return `
    <button class="list-row" data-my-appt="${a.id}">
      <div class="appt-time-block tnum">
        <div class="appt-time-val">${esc(a.local_time)}</div>
        <div class="appt-dur-val">${esc(a.local_date.slice(5).split("-").reverse().join("."))}</div>
      </div>
      <span class="status-bar ${st.cls}"></span>
      <div class="row-main">
        <div class="row-title">${esc(a.master_name)}</div>
        <div class="row-sub">${esc(a.service_name)} · ${esc(st.label)}</div>
      </div>
      <div class="row-right">
        <span class="row-price tnum">${formatRub(a.paid_amount ?? a.price)}</span>
        <span class="chevron">${icon("chevron", 15)}</span>
      </div>
    </button>
  `;
}

function openClientApptSheet(item, onChanged) {
  const st = STATUS_META[item.status] || { label: item.status, cls: "pending" };
  let pickedRating = 5;

  const body = openSheet(`
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
      <h3 style="margin:0; font-size:18px; font-weight:700;">Визит #${item.id}</h3>
      <span class="status-tag ${st.cls}">${esc(st.label)}</span>
    </div>
    <div class="list-group" style="margin-bottom:14px;">
      <div class="list-row list-row-static">
        <div class="row-main">
          <div class="row-title">${esc(item.master_name)}</div>
          <div class="row-sub">${esc(item.master_business_title)}</div>
        </div>
      </div>
      <div class="list-row list-row-static">
        <div class="row-main">
          <div class="row-title">${esc(item.service_name)}</div>
          <div class="row-sub tnum">${esc(item.local_label)} · ${item.duration_min} мин</div>
        </div>
        <div class="row-price tnum">${formatRub(item.price)}</div>
      </div>
      ${
        item.client_comment
          ? `<div class="list-row list-row-static"><div class="row-main"><div class="row-sub">Комментарий</div><div style="font-size:14px; margin-top:2px;">${esc(item.client_comment)}</div></div></div>`
          : ""
      }
    </div>

    ${
      (item.status === "pending" || item.status === "confirmed") && (item.calendar_google_url || item.calendar_ics_url)
        ? `
      <div class="group-label" style="margin-top:0;">Добавить в календарь</div>
      <div class="btn-row" style="margin-bottom:12px;">
        ${item.calendar_google_url ? `<button id="cl-cal-google" type="button" class="btn btn-secondary btn-sm">${icon("calendar", 14)}<span>Google Календарь</span></button>` : ""}
        ${item.calendar_ics_url ? `<button id="cl-cal-apple" type="button" class="btn btn-secondary btn-sm">${icon("calendar", 14)}<span>Apple Календарь</span></button>` : ""}
      </div>
    `
        : ""
    }

    ${
      item.can_cancel
        ? `
      <div class="btn-row" style="margin-bottom:10px;">
        <button id="cl-resch-open" class="btn btn-secondary">Перенести</button>
        <button id="cl-can" class="btn btn-danger">Отменить</button>
      </div>
      <div id="cl-resch-box" class="panel hidden" style="margin-bottom:12px;">
        <div class="field">
          <label>Новая дата</label>
          <input id="cl-resch-date" class="input tnum" type="date" value="${esc(item.local_date)}" />
        </div>
        <div id="cl-resch-slots" class="field"></div>
        <button id="cl-resch-go" class="btn btn-primary btn-full" disabled>Подтвердить перенос</button>
      </div>
    `
        : item.status === "pending" || item.status === "confirmed"
          ? `<div class="muted" style="font-size:13px;">Отмена и перенос онлайн закрыты менее чем за ${item.cancel_limit_hours} ч до визита — свяжитесь с мастером лично.</div>`
          : ""
    }

    ${
      item.can_review
        ? `
      <button id="cl-rev-open" class="btn btn-primary btn-full">Оставить отзыв</button>
      <div id="cl-rev-box" class="panel hidden" style="margin-top:10px;">
        <div class="field">
          <label>Оценка визита</label>
          <div class="star-picker">
            ${[1, 2, 3, 4, 5]
              .map(
                (n) =>
                  `<button type="button" class="star-btn ${n <= pickedRating ? "active" : ""}" data-rate="${n}">${icon("starFilled", 18)}</button>`
              )
              .join("")}
          </div>
        </div>
        <div class="field">
          <label>Комментарий (необязательно)</label>
          <textarea id="cl-rev-text" class="textarea" placeholder="Расскажите, как прошёл визит…"></textarea>
        </div>
        <button id="cl-rev-go" class="btn btn-primary btn-full">Отправить отзыв</button>
      </div>
    `
        : ""
    }
  `);

  let chosenReschTime = "";
  body.querySelector("#cl-cal-google")?.addEventListener("click", () => {
    haptic();
    openExternalUrl(item.calendar_google_url);
  });
  body.querySelector("#cl-cal-apple")?.addEventListener("click", () => {
    haptic();
    openExternalUrl(item.calendar_ics_url);
  });
  async function loadClientRescheduleSlots() {
    const dt = body.querySelector("#cl-resch-date")?.value;
    const slotsBox = body.querySelector("#cl-resch-slots");
    const goBtn = body.querySelector("#cl-resch-go");
    if (!dt || !slotsBox || !goBtn) return;
    chosenReschTime = "";
    goBtn.disabled = true;
    const res = await apiFetch(
      `/api/public/master/${encodeURIComponent(item.master_slug)}/slots?service_id=${item.service_id}&date=${dt}`
    );
    const slots = res.slots || [];
    if (!slots.length) {
      slotsBox.innerHTML = `<div class="muted" style="font-size:12px;">Свободных окон на эту дату нет</div>`;
      return;
    }
    slotsBox.innerHTML = `
      <label>Свободное время</label>
      <div class="slot-grid">
        ${slots.map((tm) => `<button type="button" class="slot-btn tnum" data-rtm="${tm}">${tm}</button>`).join("")}
      </div>
    `;
    slotsBox.querySelectorAll("[data-rtm]").forEach((btn) => {
      btn.addEventListener("click", () => {
        chosenReschTime = btn.dataset.rtm;
        goBtn.disabled = false;
        slotsBox.querySelectorAll("[data-rtm]").forEach((b) => b.classList.toggle("active", b === btn));
      });
    });
  }

  body.querySelector("#cl-resch-open")?.addEventListener("click", async () => {
    const box = body.querySelector("#cl-resch-box");
    box.classList.toggle("hidden");
    if (!box.classList.contains("hidden")) {
      await loadClientRescheduleSlots();
    }
  });
  body.querySelector("#cl-resch-date")?.addEventListener("change", loadClientRescheduleSlots);

  withSubmitLock(body.querySelector("#cl-resch-go"), async () => {
    const dt = body.querySelector("#cl-resch-date").value;
    if (!chosenReschTime) return;
    try {
      await apiFetch(`/api/client/bookings/${item.id}/reschedule`, {
        method: "POST",
        body: { date: dt, time: chosenReschTime },
      });
      haptic("medium");
      toast("Запись перенесена");
      closeSheet();
      onChanged();
    } catch (err) {
      toast(err.message, true);
    }
  });

  withSubmitLock(body.querySelector("#cl-can"), async () => {
    try {
      await apiFetch(`/api/client/bookings/${item.id}/cancel`, { method: "POST" });
      toast("Запись отменена");
      closeSheet();
      onChanged();
    } catch (err) {
      toast(err.message, true);
    }
  });

  body.querySelector("#cl-rev-open")?.addEventListener("click", () => {
    body.querySelector("#cl-rev-box").classList.toggle("hidden");
  });

  body.querySelectorAll("[data-rate]").forEach((btn) => {
    btn.addEventListener("click", () => {
      pickedRating = Number(btn.dataset.rate);
      body.querySelectorAll("[data-rate]").forEach((b) => {
        b.classList.toggle("active", Number(b.dataset.rate) <= pickedRating);
      });
    });
  });

  withSubmitLock(body.querySelector("#cl-rev-go"), async () => {
    try {
      await apiFetch(`/api/client/bookings/${item.id}/review`, {
        method: "POST",
        body: {
          rating: pickedRating,
          comment: body.querySelector("#cl-rev-text").value,
        },
      });
      haptic("medium");
      toast("Спасибо за отзыв!");
      closeSheet();
      onChanged();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

// =====================================================================
// CLIENT TAB 4: МОЙ ПРОФИЛЬ
// =====================================================================

function renderClientProfile(container, { onOpenMaster, onMasterRestored, onStartOnboarding }) {
  const b = state.bootstrap;
  const u = b?.user || { full_name: "Пользователь", username: null };
  const activeMaster = b?.master || null;
  const archivedMaster = b?.archived_master || null;
  const savedPhone = localStorage.getItem(PHONE_STORAGE_KEY) || "";
  const currentTheme = getThemePreference();
  const niches = b?.niches || [];

  let cabinetHtml = "";
  if (activeMaster) {
    cabinetHtml = `
      <div class="panel">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:10px;">
          <div style="min-width:0;">
            <div style="font-weight:700; font-size:15px;">${esc(activeMaster.business_title)}</div>
            <div class="muted" style="font-size:13px; margin-top:2px;">${esc(activeMaster.display_name)}</div>
          </div>
          <span class="status-pill ${activeMaster.is_accepting_bookings ? "ok" : "paused"}">
            ${activeMaster.is_accepting_bookings ? "Активен" : "На паузе"}
          </span>
        </div>
        <button id="cp-go-master" class="btn btn-primary btn-full" style="margin-top:12px;">Перейти в кабинет мастера</button>
      </div>
    `;
  } else if (archivedMaster) {
    cabinetHtml = `
      <div class="panel">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; margin-bottom:6px;">
          <div style="font-weight:700; font-size:15px;">Кабинет закрыт</div>
          <span class="status-pill paused">В архиве</span>
        </div>
        <div class="muted" style="font-size:13px; margin-bottom:12px;">
          Прошлая специализация: ${esc(archivedMaster.business_title)}. Клиенты и история визитов сохранены.
        </div>
        <div class="btn-row">
          <button id="cp-restore" class="btn btn-primary btn-sm">Восстановить</button>
          <button id="cp-reopen-new" class="btn btn-secondary btn-sm">В новой сфере</button>
        </div>
      </div>
    `;
  } else {
    cabinetHtml = `
      <div class="panel">
        <div style="font-weight:700; font-size:15px;">Работаете на себя?</div>
        <div class="muted" style="font-size:13px; margin:4px 0 12px;">
          Принимайте онлайн-записи, ведите календарь, базу клиентов и учёт доходов прямо в Telegram.
        </div>
        <button id="cp-become-master" class="btn btn-primary btn-full">Стать специалистом</button>
      </div>
    `;
  }

  container.innerHTML = `
    <h1 class="page-title" style="margin-bottom:12px;">Мой профиль</h1>

    <div class="profile-card">
      <div class="profile-card-head">
        <div class="avatar-circle avatar-circle-lg">${esc(initials(u.full_name))}</div>
        <div style="min-width:0; flex:1;">
          <div style="font-size:17px; font-weight:700; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${esc(u.full_name)}</div>
          <div class="muted" style="font-size:13px; margin-top:2px;">${u.username ? `@${esc(u.username)}` : "Профиль Telegram"}</div>
        </div>
        <span class="status-pill">Клиент</span>
      </div>
    </div>

    <div class="group-label">Контакты для записи</div>
    <div class="panel">
      <div class="field">
        <label>Телефон (подставляется при записи)</label>
        <input id="cp-phone" class="input tnum" type="tel" value="${esc(savedPhone)}" placeholder="+7 999 000-00-00" />
      </div>
      <button id="cp-save-phone" class="btn btn-secondary btn-full">Сохранить контакт</button>
    </div>

    <div class="group-label">Оформление</div>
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
    </div>

    <div class="group-label">Кабинет специалиста</div>
    ${cabinetHtml}
  `;

  container.querySelector("#cp-save-phone")?.addEventListener("click", () => {
    const val = container.querySelector("#cp-phone").value.trim();
    localStorage.setItem(PHONE_STORAGE_KEY, val);
    haptic();
    toast(val ? "Телефон сохранён" : "Контакт очищен");
  });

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

  container.querySelector("#cp-go-master")?.addEventListener("click", () => {
    onOpenMaster?.();
  });

  withSubmitLock(container.querySelector("#cp-restore"), async () => {
    try {
      await apiFetch("/api/master/restore", { method: "POST", body: {} });
      haptic("medium");
      toast("Кабинет специалиста восстановлен");
      await onMasterRestored?.();
    } catch (err) {
      toast(err.message, true);
    }
  });

  container.querySelector("#cp-reopen-new")?.addEventListener("click", () => {
    openRestoreNewNicheSheet(archivedMaster, niches, onMasterRestored);
  });

  container.querySelector("#cp-become-master")?.addEventListener("click", () => {
    onStartOnboarding?.();
  });
}

function openRestoreNewNicheSheet(archivedMaster, niches, onRestored) {
  let chosenNiche = niches.find((n) => n.key !== archivedMaster.niche)?.key || niches[0]?.key || "other";
  const getObj = (k) => niches.find((n) => n.key === k) || niches[0];
  const initObj = getObj(chosenNiche);

  const body = openSheet(`
    <h3 style="margin:0 0 6px; font-size:18px; font-weight:700;">Открыть кабинет в новой сфере</h3>
    <p class="muted" style="margin:0 0 12px; font-size:13px;">
      Прежняя клиентская база и история сохранятся, а активные услуги обновятся под новую сферу.
    </p>
    <div class="list-group" style="margin-bottom:12px;">
      ${niches
        .map(
          (n) => `
        <button type="button" class="list-row" data-rn-niche="${esc(n.key)}" style="${
            n.key === chosenNiche ? "background:var(--tint-soft);" : ""
          }">
          <div class="row-main">
            <div class="row-title">${esc(cleanNicheLabel(n.label))}</div>
            <div class="row-sub">${esc(n.default_title)}</div>
          </div>
          <span class="rn-check" style="color:var(--tint); display:${n.key === chosenNiche ? "inline-flex" : "none"};">${icon("check", 16)}</span>
        </button>
      `
        )
        .join("")}
    </div>
    <div class="field">
      <label>Новая специализация</label>
      <input id="rn-title" class="input" value="${esc(initObj?.default_title || "")}" />
    </div>
    <div class="field">
      <label>Описание и адрес приёма</label>
      <textarea id="rn-bio" class="textarea">${esc(initObj?.default_bio || "")}</textarea>
    </div>
    <button id="rn-submit" class="btn btn-primary btn-full">Открыть в новой сфере</button>
  `);

  const titleInp = body.querySelector("#rn-title");
  const bioInp = body.querySelector("#rn-bio");

  body.querySelectorAll("[data-rn-niche]").forEach((btn) => {
    btn.addEventListener("click", () => {
      chosenNiche = btn.dataset.rnNiche;
      const obj = getObj(chosenNiche);
      body.querySelectorAll("[data-rn-niche]").forEach((b) => {
        const active = b.dataset.rnNiche === chosenNiche;
        b.style.background = active ? "var(--tint-soft)" : "transparent";
        b.querySelector(".rn-check").style.display = active ? "inline-flex" : "none";
      });
      if (obj) {
        titleInp.value = obj.default_title;
        bioInp.value = obj.default_bio;
      }
    });
  });

  withSubmitLock(body.querySelector("#rn-submit"), async () => {
    try {
      await apiFetch("/api/master/restore", {
        method: "POST",
        body: {
          niche: chosenNiche,
          business_title: titleInp.value,
          bio: bioInp.value,
          replace_services: true,
        },
      });
      haptic("medium");
      toast("Кабинет открыт в новой сфере");
      closeSheet();
      await onRestored?.();
    } catch (err) {
      toast(err.message, true);
    }
  });
}
