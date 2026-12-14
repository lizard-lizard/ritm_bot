import { apiFetch, initTelegramSdk, state } from "./api.js";
import { cleanNicheLabel, esc, formatRub, icon, ritmMark, toast } from "./ui.js";
import { openFullscreenQrSheet, openProModal, renderMasterTab } from "./views/master.js";
import { renderClientTab } from "./views/client.js";

const MASTER_TABS = [
  { id: "bookings", label: "Записи", iconName: "calendar" },
  { id: "clients", label: "Клиенты", iconName: "users" },
  { id: "catalog", label: "Услуги", iconName: "layers" },
  { id: "money", label: "Деньги", iconName: "chart" },
  { id: "profile", label: "Профиль", iconName: "user" },
];

const CLIENT_TABS = [
  { id: "search", label: "Поиск", iconName: "search" },
  { id: "book", label: "Запись", iconName: "plus" },
  { id: "my", label: "Мои записи", iconName: "calendar" },
  { id: "profile", label: "Профиль", iconName: "user" },
];

let role = "master"; // 'master' | 'client' | 'onboard'
let masterTab = "bookings";
let clientTab = "search";
let activeSlug = null;
let activeServiceId = null;
let initialProfileSub = null;
let initialQrServiceId = null;
let renderSeq = 0;

async function loadBootstrap(fresh = false) {
  const sp = new URLSearchParams(window.location.search);
  const urlSlug = sp.get("slug") || "";
  const urlServiceId = sp.get("service_id") || "";
  const qsParams = new URLSearchParams();
  if (urlSlug) qsParams.set("slug", urlSlug);
  if (urlServiceId) qsParams.set("service_id", urlServiceId);
  const qs = qsParams.toString() ? `?${qsParams.toString()}` : "";
  const data = await apiFetch(`/api/bootstrap${qs}`, fresh ? { fresh: true } : {});
  state.bootstrap = data;
  state.demoMode = data.demo_mode;
  if (data.target_slug) {
    activeSlug = data.target_slug;
  } else if (data.master && !activeSlug) {
    activeSlug = data.master.slug;
  }
  if (data.target_service_id) {
    activeServiceId = data.target_service_id;
  }
  return data;
}

function renderTopbar() {
  const b = state.bootstrap;
  const topbar = document.getElementById("topbar");
  const isClientMode = role === "client";
  const showSwitch = Boolean(b?.master || b?.demo_mode);
  const titleText =
    role === "master" && b?.master
      ? b.master.display_name
      : role === "client"
        ? "Поиск и запись"
        : "Ритм";

  topbar.innerHTML = `
    <div class="topbar-title-group">
      ${role !== "master" || !b?.master ? `<span class="brand-mark-wrap">${ritmMark(22)}</span>` : ""}
      <div class="topbar-title">${esc(titleText)}</div>
      ${b?.demo_mode ? `<span class="demo-tag">Демо</span>` : ""}
    </div>
    ${
      showSwitch
        ? `<div class="seg-control">
             <button class="seg-btn ${!isClientMode ? "active" : ""}" data-role="master">Мастер</button>
             <button class="seg-btn ${isClientMode ? "active" : ""}" data-role="client">Клиент</button>
           </div>`
        : ""
    }
  `;

  topbar.querySelectorAll("[data-role]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const nextRole = btn.dataset.role;
      state.demoRole = nextRole;
      if (state.demoMode || !state.bootstrap) {
        await loadBootstrap();
      }
      if (nextRole === "master") {
        role = state.bootstrap?.master ? "master" : "onboard";
      } else {
        role = "client";
        clientTab = state.bootstrap?.target_slug ? "book" : "search";
      }
      renderApp();
    });
  });
}

function renderTabbar() {
  const tabbar = document.getElementById("tabbar");
  if (role === "onboard") {
    tabbar.classList.add("hidden");
    return;
  }
  tabbar.classList.remove("hidden");
  const items = role === "master" ? MASTER_TABS : CLIENT_TABS;
  const current = role === "master" ? masterTab : clientTab;

  tabbar.innerHTML = items
    .map(
      (t) => `
      <button class="tab-btn ${t.id === current ? "active" : ""}" data-nav="${t.id}">
        ${icon(t.iconName, 20)}
        <span>${t.label}</span>
      </button>
    `
    )
    .join("");

  tabbar.querySelectorAll("[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (role === "master") masterTab = btn.dataset.nav;
      else clientTab = btn.dataset.nav;
      renderApp();
    });
  });
}

function renderOnboarding(main) {
  const niches = state.bootstrap?.niches || [];
  const archived = state.bootstrap?.archived_master;
  let chosenNiche = niches[0]?.key || "beauty";

  function nicheSummary(n) {
    const svcs = n.starter_services || [];
    if (!svcs.length) return n.default_title || "";
    const minP = Math.min(...svcs.map((s) => Number(s.price || 0)));
    return `${svcs.length} стартовые услуги · от ${formatRub(minP)}`;
  }

  main.innerHTML = `
    <div class="onboard-hero">
      <div class="onboard-hero-icon">${ritmMark(24)}</div>
      <div style="min-width:0;">
        <h1 class="page-title">Добро пожаловать в Ритм</h1>
        <p class="page-sub" style="margin-top:4px;">
          Настройте личную страницу записи, календарь и напоминания за 30 секунд.
        </p>
      </div>
    </div>

    ${
      archived
        ? `
      <div class="panel" style="margin-bottom:14px;">
        <div style="font-weight:700; font-size:15px;">Есть закрытый кабинет</div>
        <div class="muted" style="font-size:13px; margin:4px 0 12px;">
          ${esc(archived.display_name)} · ${esc(archived.business_title)}. Клиенты и история записей сохранены.
        </div>
        <div class="btn-row">
          <button id="ob-restore" class="btn btn-primary btn-sm">Восстановить</button>
          <button id="ob-back-client" class="btn btn-secondary btn-sm">В профиль</button>
        </div>
      </div>
    `
        : ""
    }

    <div class="group-label">Выберите направление</div>
    <div class="list-group" id="ob-niches" style="margin-bottom:14px;">
      ${niches
        .map(
          (n) => `
        <button type="button" class="list-row" data-niche="${n.key}" style="${
            n.key === chosenNiche ? "background:var(--tint-soft);" : ""
          }">
          <div class="row-main">
            <div class="row-title">${esc(cleanNicheLabel(n.label))}</div>
            <div class="row-sub tnum">${esc(nicheSummary(n))}</div>
          </div>
          <span class="ob-check" style="color:var(--tint); display:${n.key === chosenNiche ? "inline-flex" : "none"};">${icon("check", 16)}</span>
        </button>
      `
        )
        .join("")}
    </div>

    <div class="panel">
      <div class="field">
        <label>Как вас представить клиентам</label>
        <input id="ob-name" class="input" value="${esc(state.bootstrap?.user?.full_name || "")}" placeholder="Анна Соколова" />
      </div>

      <div class="field">
        <label>Специализация</label>
        <input id="ob-title" class="input" placeholder="${esc(niches[0]?.default_title || "Мастер маникюра")}" />
      </div>

      <button id="ob-submit" class="btn btn-primary btn-full">Открыть кабинет</button>
    </div>
  `;

  main.querySelectorAll("[data-niche]").forEach((btn) => {
    btn.addEventListener("click", () => {
      chosenNiche = btn.dataset.niche;
      const obj = niches.find((x) => x.key === chosenNiche);
      const titleInput = main.querySelector("#ob-title");
      if (obj && titleInput && !titleInput.value.trim()) {
        titleInput.placeholder = obj.default_title || "";
      }
      main.querySelectorAll("[data-niche]").forEach((b) => {
        const active = b.dataset.niche === chosenNiche;
        b.style.background = active ? "var(--tint-soft)" : "transparent";
        b.querySelector(".ob-check").style.display = active ? "inline-flex" : "none";
      });
    });
  });

  main.querySelector("#ob-restore")?.addEventListener("click", async () => {
    try {
      await apiFetch("/api/master/restore", { method: "POST", body: {} });
      toast("Кабинет восстановлен");
      await loadBootstrap();
      role = "master";
      masterTab = "profile";
      renderApp();
    } catch (err) {
      toast(err.message, true);
    }
  });

  main.querySelector("#ob-back-client")?.addEventListener("click", () => {
    role = "client";
    clientTab = "profile";
    renderApp();
  });

  main.querySelector("#ob-submit").addEventListener("click", async () => {
    try {
      const created = await apiFetch("/api/master/onboard", {
        method: "POST",
        body: {
          niche: chosenNiche,
          display_name: main.querySelector("#ob-name").value,
          business_title: main.querySelector("#ob-title").value,
          acquisition_source: state.bootstrap?.acquisition_source || "",
        },
      });
      toast("Кабинет создан");
      await loadBootstrap(true);
      role = "master";
      masterTab = "bookings";
      await renderApp();
      if (created?.qr_matrix && created?.links?.primary) {
        openFullscreenQrSheet({
          matrix: created.qr_matrix,
          style: "rounded",
          includeBrand: true,
          master: created.master,
          service: null,
          url: created.links.primary,
          target: created.links.bot ? "bot" : "webapp",
          title: "Кабинет готов!",
          subtitle: "Ваша ссылка и QR-код для клиентов уже созданы",
        });
      }
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function renderApp() {
  const seq = ++renderSeq;
  renderTopbar();
  renderTabbar();
  const main = document.getElementById("main");
  const view = document.createElement("div");
  let settled = false;
  const spinTimer = setTimeout(() => {
    if (!settled && seq === renderSeq) {
      main.innerHTML = `<div class="loading-state"><div class="spinner"></div><p>Загружаем…</p></div>`;
    }
  }, 150);

  try {
    if (role === "onboard") {
      renderOnboarding(view);
      settled = true;
      clearTimeout(spinTimer);
      if (seq === renderSeq) main.replaceChildren(view);
      return;
    }

    const openProSheet = (reason = "") =>
      openProModal(reason, async () => {
        await loadBootstrap(true);
        renderApp();
      });

    state.onPaywall = openProSheet;

    if (role === "master") {
      const subToPass = masterTab === "profile" ? initialProfileSub : null;
      const qrSvcToPass = masterTab === "profile" ? initialQrServiceId : null;
      await renderMasterTab(masterTab, view, {
        openProSheet,
        refreshBootstrap: () => loadBootstrap(true),
        initialProfileSub: subToPass,
        onConsumeProfileSub: () => {
          initialProfileSub = null;
        },
        initialQrServiceId: qrSvcToPass,
        onConsumeQrServiceId: () => {
          initialQrServiceId = null;
        },
        onOpenQrStudio: (serviceId = null) => {
          role = "master";
          masterTab = "profile";
          initialProfileSub = "links";
          initialQrServiceId = serviceId || null;
          renderApp();
        },
        onPreviewAsClient: (slug, serviceId = null) => {
          role = "client";
          activeSlug = slug;
          activeServiceId = serviceId || null;
          clientTab = "book";
          renderApp();
        },
        onMasterArchived: async () => {
          await loadBootstrap(true);
          role = "client";
          clientTab = "profile";
          renderApp();
        },
      });
    } else {
      await renderClientTab(clientTab, view, {
        targetSlug: activeSlug,
        targetServiceId: activeServiceId,
        onConsumeServiceId: () => {
          activeServiceId = null;
        },
        onSelectMaster: (slug) => {
          activeSlug = slug;
          activeServiceId = null;
          clientTab = "book";
          renderApp();
        },
        onSwitchTab: (next) => {
          clientTab = next;
          renderApp();
        },
        onBooked: () => {},
        onOpenMaster: async () => {
          if (!state.bootstrap?.master && state.demoMode) {
            state.demoRole = "master";
          }
          if (state.demoMode || !state.bootstrap) {
            await loadBootstrap(true);
          }
          role = state.bootstrap?.master ? "master" : "onboard";
          masterTab = "bookings";
          renderApp();
        },
        onMasterRestored: async () => {
          await loadBootstrap(true);
          role = "master";
          masterTab = "profile";
          renderApp();
        },
        onStartOnboarding: () => {
          role = "onboard";
          renderApp();
        },
      });
    }
    settled = true;
    clearTimeout(spinTimer);
    if (seq === renderSeq) {
      main.replaceChildren(view);
    }
  } catch (err) {
    settled = true;
    clearTimeout(spinTimer);
    if (seq === renderSeq) {
      main.innerHTML = `<div class="empty-state">${esc(err.message || "Ошибка загрузки")}</div>`;
    }
  }
}

async function boot() {
  initTelegramSdk();
  const sp = new URLSearchParams(window.location.search);
  const requestedTab = sp.get("tab") || "";
  try {
    const b = await loadBootstrap();
    if (b.target_slug) {
      role = "client";
      clientTab = "book";
    } else if (requestedTab === "links" && b.master) {
      role = "master";
      masterTab = "profile";
      initialProfileSub = "links";
      initialQrServiceId = b.target_service_id || null;
    } else if (b.master) {
      role = "master";
    } else if (b.archived_master) {
      role = "client";
      clientTab = "profile";
    } else if (b.client_masters?.length) {
      role = "client";
      clientTab = "search";
    } else {
      role = "onboard";
    }
    await renderApp();
  } catch (err) {
    document.getElementById("main").innerHTML = `
      <div class="empty-state" style="margin-top:32px;">
        <div style="font-weight:700; color:var(--ink); margin-bottom:6px;">Не удалось открыть приложение</div>
        <div>${esc(err.message)}</div>
      </div>
    `;
  }
}

boot();
