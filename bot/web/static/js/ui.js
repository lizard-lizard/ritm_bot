// Shared UI primitives: HTML escaping, monochrome SVG icon set, calendar math, Bottom Sheet, Toasts, SVG chart

export function esc(val) {
  return String(val ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function formatRub(val) {
  return `${Number(val || 0).toLocaleString("ru-RU")} ₽`;
}

export function initials(name) {
  const parts = String(name || "?")
    .trim()
    .split(/\s+/);
  return ((parts[0]?.[0] || "") + (parts[1]?.[0] || "")).toUpperCase() || "?";
}

const ICONS = {
  plus: `<path d="M12 5v14M5 12h14"/>`,
  lock: `<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>`,
  search: `<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.35-4.35"/>`,
  copy: `<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>`,
  download: `<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>`,
  send: `<line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/>`,
  check: `<polyline points="20 6 9 17 4 12"/>`,
  chevron: `<polyline points="9 18 15 12 9 6"/>`,
  chevronLeft: `<polyline points="15 18 9 12 15 6"/>`,
  chevronRight: `<polyline points="9 18 15 12 9 6"/>`,
  calendar: `<rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/>`,
  users: `<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>`,
  layers: `<line x1="4" y1="7" x2="20" y2="7"/><line x1="4" y1="12" x2="20" y2="12"/><line x1="4" y1="17" x2="14" y2="17"/>`,
  chart: `<line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/>`,
  sliders: `<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>`,
  trash: `<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/>`,
  star: `<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>`,
  starFilled: `<polygon fill="currentColor" points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>`,
  share: `<path d="M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8"/><polyline points="16 6 12 2 8 6"/><line x1="12" y1="2" x2="12" y2="15"/>`,
  refresh: `<polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>`,
  user: `<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>`,
  eye: `<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>`,
  qr: `<rect x="3" y="3" width="7" height="7" rx="1.2"/><rect x="14" y="3" width="7" height="7" rx="1.2"/><rect x="3" y="14" width="7" height="7" rx="1.2"/><path d="M14 14h3v3h-3z"/><path d="M19 14h2v2"/><path d="M14 19h2v2"/><path d="M18 19h3v2"/>`,
  maximize: `<polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/>`,
  edit: `<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>`,
  link: `<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>`,
  flag: `<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><line x1="4" y1="22" x2="4" y2="15"/>`,
  shield: `<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>`,
};

export const NICHE_SHORT_LABELS = {
  beauty: "Красота",
  tutor: "Репетитор",
  other: "Специалист",
};

export function cleanNicheLabel(label) {
  return String(label || "").replace(/^[^\p{L}\p{N}]+/u, "").trim();
}

export function icon(name, size = 16) {
  const body = ICONS[name] || "";
  return `<svg class="inline-icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

export function ritmMark(size = 24) {
  return `<svg class="brand-mark-svg" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="1.5" y="1.5" width="21" height="21" rx="6" stroke="currentColor" stroke-width="1.6" stroke-opacity="0.22"/><path d="M4.5 13h3.2l2.1-5.2 3.1 8.4 2.2-5.4 1.6 2.2h2.8" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
}

export const STATUS_META = {
  pending: { label: "Ожидает", cls: "pending" },
  confirmed: { label: "Подтверждена", cls: "confirmed" },
  completed: { label: "Завершена", cls: "completed" },
  cancelled_client: { label: "Отменена клиентом", cls: "cancelled_client" },
  cancelled_master: { label: "Отменена мастером", cls: "cancelled_master" },
  no_show: { label: "Неявка", cls: "no_show" },
};

export const WEEKDAYS_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
export const WEEKDAYS_FULL = [
  "Понедельник",
  "Вторник",
  "Среда",
  "Четверг",
  "Пятница",
  "Суббота",
  "Воскресенье",
];

export const MONTHS_NOM = [
  "Январь",
  "Февраль",
  "Март",
  "Апрель",
  "Май",
  "Июнь",
  "Июль",
  "Август",
  "Сентябрь",
  "Октябрь",
  "Ноябрь",
  "Декабрь",
];

const MONTHS_GEN = [
  "января",
  "февраля",
  "марта",
  "апреля",
  "мая",
  "июня",
  "июля",
  "августа",
  "сентября",
  "октября",
  "ноября",
  "декабря",
];

export function formatIsoLocal(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function parseIsoLocal(isoDate) {
  const [y, m, d] = isoDate.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function formatDateFullRu(isoDate) {
  if (!isoDate) return "";
  const d = parseIsoLocal(isoDate);
  const wd = WEEKDAYS_FULL[(d.getDay() + 6) % 7];
  return `${wd}, ${d.getDate()} ${MONTHS_GEN[d.getMonth()]}`;
}

export function formatMonthTitleRu(ym) {
  const [y, m] = ym.split("-").map(Number);
  return `${MONTHS_NOM[m - 1]} ${y}`;
}

export function formatShortDate(isoDate) {
  if (!isoDate) return "";
  const [, m, d] = isoDate.split("-");
  return `${d}.${m}`;
}

export function shiftMonth(ym, delta) {
  const [y, m] = ym.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export function getMonthCells(ym) {
  const [y, m] = ym.split("-").map(Number);
  const first = new Date(y, m - 1, 1);
  const startOffset = (first.getDay() + 6) % 7; // Monday=0
  const daysInMonth = new Date(y, m, 0).getDate();
  const totalCells = Math.ceil((startOffset + daysInMonth) / 7) * 7;

  const cells = [];
  for (let i = 0; i < totalCells; i++) {
    const dt = new Date(y, m - 1, 1 - startOffset + i);
    cells.push({
      iso: formatIsoLocal(dt),
      day: dt.getDate(),
      inMonth: dt.getMonth() === m - 1,
      weekday: (dt.getDay() + 6) % 7,
    });
  }
  return cells;
}

export function getWeekCells(selectedIso) {
  const base = parseIsoLocal(selectedIso);
  const offset = (base.getDay() + 6) % 7;
  const monday = new Date(base.getFullYear(), base.getMonth(), base.getDate() - offset);
  const cells = [];
  for (let i = 0; i < 7; i++) {
    const dt = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i);
    cells.push({
      iso: formatIsoLocal(dt),
      day: dt.getDate(),
      inMonth: dt.getMonth() === base.getMonth(),
      weekday: i,
    });
  }
  return cells;
}

export function pluralBookings(n) {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return `${n} запись`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${n} записи`;
  return `${n} записей`;
}

export function toast(message, isError = false) {
  const box = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${isError ? "error" : ""}`;
  el.textContent = message;
  box.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 2800);
}

export function withSubmitLock(btn, fn) {
  if (!btn) return;
  btn.addEventListener("click", async (e) => {
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      await fn(e);
    } finally {
      btn.disabled = false;
    }
  });
}

const backdrop = document.getElementById("sheet-backdrop");
const sheetBody = document.getElementById("sheet-body");

export function openSheet(html) {
  sheetBody.innerHTML = html;
  backdrop.classList.remove("hidden");
  return sheetBody;
}

export function closeSheet() {
  backdrop.classList.add("hidden");
  sheetBody.innerHTML = "";
}

backdrop.addEventListener("click", (e) => {
  if (e.target === backdrop) closeSheet();
});

export function renderRevenueSvg(series) {
  if (!series || !series.length) return "";
  const w = 420;
  const h = 136;
  const padB = 22;
  const padT = 10;
  const plotH = h - padB - padT;
  const maxVal = Math.max(1000, ...series.map((d) => d.revenue));
  const barGap = 8;
  const barW = (w - barGap * (series.length - 1)) / series.length;

  const gridLines = [0.25, 0.5, 0.75, 1]
    .map((ratio) => {
      const y = (padT + plotH * (1 - ratio)).toFixed(1);
      return `<line x1="0" y1="${y}" x2="${w}" y2="${y}" stroke="var(--separator)" stroke-width="0.6" stroke-dasharray="2 3" />`;
    })
    .join("");

  const bars = series
    .map((d, i) => {
      const barH = d.revenue > 0 ? Math.max(4, Math.round((plotH * d.revenue) / maxVal)) : 2;
      const x = i * (barW + barGap);
      const y = h - padB - barH;
      const isActive = d.revenue > 0;
      const showLbl = i === 0 || i === series.length - 1 || i % 4 === 0;
      return `
        <rect x="${x.toFixed(1)}" y="${y}" width="${barW.toFixed(1)}" height="${barH}" rx="3"
          fill="${isActive ? "var(--ink)" : "var(--surface-muted)"}">
          <title>${esc(d.label)}: ${formatRub(d.revenue)}</title>
        </rect>
        ${
          showLbl
            ? `<text x="${(x + barW / 2).toFixed(1)}" y="${h - 4}" text-anchor="middle"
                 font-size="10" fill="var(--muted)">${esc(d.label)}</text>`
            : ""
        }
      `;
    })
    .join("");

  return `
    <div class="chart-wrap">
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">
        ${gridLines}
        <line x1="0" y1="${h - padB}" x2="${w}" y2="${h - padB}" stroke="var(--separator)" stroke-width="0.8" />
        ${bars}
      </svg>
    </div>
  `;
}
