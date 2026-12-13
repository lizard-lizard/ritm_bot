// API client and Telegram WebApp SDK bridge

const tg = window.Telegram?.WebApp ?? null;
const THEME_KEY = "solo_crm_theme";
const VALID_THEMES = new Set(["light", "dark", "auto"]);
let themeListenersAttached = false;

export const state = {
  demoMode: false,
  demoRole: "master", // 'master' | 'client'
  bootstrap: null,
  onPaywall: null,
};

export function getThemePreference() {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved && VALID_THEMES.has(saved)) return saved;
  } catch {
    // ignore storage errors
  }
  return "auto";
}

function resolveIsDark(mode) {
  if (mode === "dark") return true;
  if (mode === "light") return false;
  if (tg?.colorScheme === "dark" || tg?.colorScheme === "light") {
    return tg.colorScheme === "dark";
  }
  return Boolean(window.matchMedia?.("(prefers-color-scheme: dark)")?.matches);
}

export function applyTheme(mode = getThemePreference()) {
  const isDark = resolveIsDark(mode);
  document.documentElement.classList.toggle("theme-dark", isDark);
  if (document.body) {
    document.body.classList.toggle("theme-dark", isDark);
  }
  document.documentElement.style.colorScheme = isDark ? "dark" : "light";
  try {
    tg?.setHeaderColor?.(isDark ? "#000000" : "#f2f2f7");
    tg?.setBackgroundColor?.(isDark ? "#000000" : "#f2f2f7");
  } catch {
    // ignore outside Telegram or unsupported versions
  }
}

export function setThemePreference(mode) {
  const normalized = VALID_THEMES.has(mode) ? mode : "auto";
  try {
    localStorage.setItem(THEME_KEY, normalized);
  } catch {
    // ignore storage errors
  }
  applyTheme(normalized);
}

export function initTelegramSdk() {
  applyTheme();
  if (!themeListenersAttached) {
    themeListenersAttached = true;
    window.matchMedia?.("(prefers-color-scheme: dark)")?.addEventListener?.("change", () => {
      if (getThemePreference() === "auto") applyTheme("auto");
    });
    if (tg) {
      tg.onEvent?.("themeChanged", () => {
        if (getThemePreference() === "auto") applyTheme("auto");
      });
    }
  }
  if (!tg) return;
  tg.ready();
  tg.expand();
}

export function haptic(type = "light") {
  try {
    tg?.HapticFeedback?.impactOccurred?.(type);
  } catch {
    // ignore outside Telegram
  }
}

export function openTelegramInvoice(url, cb) {
  if (tg?.openInvoice) {
    tg.openInvoice(url, cb);
  } else {
    window.open(url, "_blank");
  }
}

export function copyText(text) {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text);
  }
  const el = document.createElement("textarea");
  el.value = text;
  document.body.appendChild(el);
  el.select();
  document.execCommand("copy");
  el.remove();
  return Promise.resolve();
}

export class ApiError extends Error {
  constructor(message, status, code) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export async function apiFetch(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  if (tg?.initData) {
    headers["X-Telegram-Init-Data"] = tg.initData;
  } else {
    headers["X-Demo-Role"] = state.demoRole;
  }

  const res = await fetch(path, {
    ...options,
    headers,
    body: options.body && typeof options.body !== "string" ? JSON.stringify(options.body) : options.body,
  });

  if (res.status === 204) return null;
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : await res.text();

  if (!res.ok) {
    const msg = data?.error || "Ошибка запроса";
    const code = data?.code || "ERROR";
    if (res.status === 402 && code === "LIMIT_REACHED" && typeof state.onPaywall === "function") {
      state.onPaywall(msg);
    }
    throw new ApiError(msg, res.status, code);
  }
  return data;
}
