/* LLM Gateway console: chat playground + admin console.
 *
 * Plain JavaScript, no build step, no dependencies. It talks to the gateway's
 * own HTTP API with relative URLs (same origin), exactly like any other client:
 * /v1 with an API key, /admin with the admin key.
 */
(() => {
"use strict";

/* ================================================================== helpers */
const $ = (sel, root = document) => root.querySelector(sel);

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "html") el.innerHTML = v;
      else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
      else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
      else if (v === true) el.setAttribute(k, "");
      else el.setAttribute(k, String(v));
    }
  }
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false || c === "") continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const ICONS = {
  logo: '<path d="M16 4h4v4"/><path d="M8 4H4v4"/><path d="M12 21v-7.5a4 4 0 0 0-1.17-2.83L4 4"/><path d="m14.5 9.5 5.5-5.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  newChat: '<path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.4 2.6a2.1 2.1 0 1 1 3 3L12 15l-4 1 1-4Z"/>',
  chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  chart: '<path d="M3 3v18h18"/><path d="M18 17V9M13 17V5M8 17v-3"/>',
  server: '<rect x="3" y="3" width="18" height="7" rx="2"/><rect x="3" y="14" width="18" height="7" rx="2"/><path d="M7 6.5h.01M7 17.5h.01"/>',
  key: '<circle cx="7.5" cy="15.5" r="4.5"/><path d="m21 2-9.6 9.6M15.5 7.5l3 3L22 7l-3-3"/>',
  lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  settings: '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
  sliders: '<path d="M21 4h-7M10 4H3M21 12h-9M8 12H3M21 20h-5M12 20H3M14 2v4M8 10v4M16 18v4"/>',
  arrowUp: '<path d="M12 19V5M5 12l7-7 7 7"/>',
  arrowDown: '<path d="M12 5v14M19 12l-7 7-7-7"/>',
  arrowRight: '<path d="M5 12h14M12 5l7 7-7 7"/>',
  stop: '<rect x="6.5" y="6.5" width="11" height="11" rx="2" fill="currentColor" stroke="none"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  refresh: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
  pencil: '<path d="M17 3a2.85 2.85 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>',
  trash: '<path d="M3 6h18M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>',
  more: '<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>',
  chevronDown: '<path d="m6 9 6 6 6-6"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
  alertCircle: '<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>',
  alert: '<path d="m21.7 18-8-14a2 2 0 0 0-3.4 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3Z"/><path d="M12 9v4M12 17h.01"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  eyeOff: '<path d="M9.9 4.24A9 9 0 0 1 12 4c6.4 0 10 7 10 7a18.5 18.5 0 0 1-2.16 3.19M6.61 6.61A13.5 13.5 0 0 0 2 12s3.6 7 10 7a9.7 9.7 0 0 0 5.39-1.61M14.12 14.12a3 3 0 1 1-4.24-4.24M2 2l20 20"/>',
  sidebar: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>',
  route: '<circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/>',
  cpu: '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
  cloud: '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>',
  flask: '<path d="M9 3h6M10 3v6.5L4.5 19a1.5 1.5 0 0 0 1.3 2.2h12.4a1.5 1.5 0 0 0 1.3-2.2L14 9.5V3"/><path d="M7 15h10"/>',
  bug: '<path d="m8 2 1.88 1.88M14.12 3.88 16 2M9 7.13v-1a3 3 0 1 1 6 0v1"/><path d="M12 20c-3.3 0-6-2.7-6-6v-3a4 4 0 0 1 4-4h4a4 4 0 0 1 4 4v3c0 3.3-2.7 6-6 6M12 20v-9M6.53 9C4.6 8.8 3 7.1 3 5M6 13H2M3 21c0-2.1 1.7-3.9 3.8-4M20.97 5c0 2.1-1.6 3.8-3.5 4M22 13h-4M17.2 17c2.1.1 3.8 1.9 3.8 4"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
  users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
  external: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  code: '<path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/>',
  book: '<path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/>',
  bulb: '<path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5M9 18h6M10 22h4"/>',
  scale: '<path d="m16 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1ZM2 16l3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1ZM7 21h10M12 3v18M3 7h2c2 0 5-1 7-2 2 1 5 2 7 2h2"/>',
  layers: '<path d="m12 2 10 5-10 5L2 7z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>',
};

function icSvg(name, size = 16, sw = 2) {
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
}
function ic(name, size, sw) {
  const t = document.createElement("template");
  t.innerHTML = icSvg(name, size, sw);
  return t.content.firstChild;
}

const canStore = (() => {
  try { localStorage.setItem("gw.__probe", "1"); localStorage.removeItem("gw.__probe"); return true; } catch { return false; }
})();
const store = {
  get(key, fallback) {
    if (!canStore) return fallback;
    try { const raw = localStorage.getItem("gw." + key); return raw == null ? fallback : JSON.parse(raw); } catch { return fallback; }
  },
  set(key, value) {
    if (!canStore) return false;
    try { localStorage.setItem("gw." + key, JSON.stringify(value)); return true; } catch { return false; }
  },
};

const uid = () => (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, "").slice(0, 16) : Math.random().toString(36).slice(2, 14) + Date.now().toString(36));
function debounce(fn, ms) { let t; return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); }; }
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const escapeHtml = s => String(s).replace(/[&<>"']/g, c => ESC[c]);
const isMobile = () => window.matchMedia("(max-width: 820px)").matches;
const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

const nf = new Intl.NumberFormat();
const fmtInt = n => nf.format(Math.round(n || 0));
const fmtCompact = n => (n >= 10000 ? new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(n) : fmtInt(n));
function fmtUSD(n) {
  if (!n) return "$0.00";
  if (n < 0.01) return "$" + n.toFixed(4);
  return new Intl.NumberFormat(undefined, { style: "currency", currency: "USD" }).format(n);
}
function fmtMs(ms) {
  if (ms == null || Number.isNaN(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(ms < 10000 ? 2 : 1)} s`;
}
const fmtPct = x => `${(x * 100).toFixed(x === 0 || x >= 0.995 ? 0 : 1)}%`;
function fmtDuration(sec) {
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.round(sec / 60)} min`;
  if (sec < 86400) return `${+(sec / 3600).toFixed(1)} h`;
  return `${+(sec / 86400).toFixed(1)} days`;
}
// The server sends naive UTC timestamps ("2026-11-16T03:32:26"); read them as UTC.
const parseTs = s => new Date(typeof s === "string" && !/(Z|[+-]\d\d:?\d\d)$/.test(s) ? s + "Z" : s);
const fmtDate = (s, utc = false) => parseTs(s).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric", ...(utc ? { timeZone: "UTC" } : {}) });
function timeAgo(s) {
  const d = (Date.now() - parseTs(s).getTime()) / 1000;
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)}m ago`;
  if (d < 86400) return `${Math.floor(d / 3600)}h ago`;
  if (d < 86400 * 30) return `${Math.floor(d / 86400)}d ago`;
  return fmtDate(s);
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* fall back below */ }
  const ta = h("textarea", { style: { position: "fixed", opacity: "0", top: "0" } });
  ta.value = text;
  document.body.append(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  ta.remove();
  return ok;
}
async function copyWithToast(text, message = "Copied") {
  const ok = await copyText(text);
  toast(ok ? message : "Couldn't copy", ok ? "ok" : "bad");
}
function copyButton(text, label = "Copy") {
  const b = h("button", { class: "btn sm", type: "button", onclick: async () => {
    if (await copyText(text)) {
      b.replaceChildren(ic("check", 14), "Copied");
      setTimeout(() => b.replaceChildren(ic("copy", 14), label), 1500);
    } else toast("Couldn't copy", "bad");
  } }, ic("copy", 14), label);
  return b;
}
function download(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = h("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
const slug = s => (s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 50) || "chat");

function toast(text, kind = "ok") {
  let host = $(".toasts");
  if (!host) { host = h("div", { class: "toasts", "aria-live": "polite" }); document.body.append(host); }
  const t = h("div", { class: `toast ${kind}`, role: "status" }, ic(kind === "bad" ? "alertCircle" : "check", 16), h("span", null, text));
  host.append(t);
  setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 220); }, kind === "bad" ? 4200 : 2400);
}

/* ================================================================== API */
class ApiError extends Error {
  constructor(status, body, headers) {
    const e = (body && body.error) || {};
    super(e.message || (status ? `Request failed (HTTP ${status})` : "Request failed"));
    this.status = status;
    this.code = e.code || null;
    this.type = e.type || null;
    this.attempts = Array.isArray(e.attempts) ? e.attempts : [];
    this.retryAfter = headers ? headers.get("retry-after") : null;
  }
}

async function api(path, { method = "GET", body, admin = false, key, headers = {}, signal } = {}) {
  const token = key !== undefined ? key : admin ? S.adminKey : S.apiKey;
  // No fetch `cache` option here: "no-store"/"no-cache" make the browser send
  // Cache-Control: no-cache, which the gateway honours as a cache bypass.
  const init = { method, headers: { ...headers }, signal };
  if (token) init.headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
  let res;
  try { res = await fetch(path, init); } catch (err) {
    if (err && err.name === "AbortError") throw err;
    throw new ApiError(0, { error: { message: "Can't reach the gateway.", code: "network_error" } });
  }
  if (!res.ok) {
    let parsed = null;
    try { parsed = await res.json(); } catch { parsed = null; }
    throw new ApiError(res.status, parsed, res.headers);
  }
  return res;
}
const apiJson = async (path, opts) => (await api(path, opts)).json();
const serializeError = e => ({ status: e.status || 0, message: e.message, code: e.code, type: e.type, attempts: e.attempts || [], retryAfter: e.retryAfter || null });

/* ================================================================== state */
const DEFAULT_PREFS = { stream: true, cache: true, memory: true, temperature: null, maxTokens: null };

(function migrateLegacyKey() {
  // The first playground kept the API key under "gw_key".
  try {
    const old = localStorage.getItem("gw_key");
    if (old && store.get("apiKey", null) == null) store.set("apiKey", old.trim());
    if (old) localStorage.removeItem("gw_key");
  } catch { /* storage unavailable */ }
})();

const S = {
  apiKey: store.get("apiKey", "sk-gw-dev-local"),
  adminKey: store.get("adminKey", ""),
  theme: store.get("theme", "system"),
  prefs: { ...DEFAULT_PREFS, ...store.get("prefs", {}) },
  model: store.get("model", ""),
  collapsed: store.get("collapsed", false),
  convs: sanitizeConvs(store.get("convs", [])),
  view: "chat",
  convId: null,
  lastConvId: null,
  models: [],
  modelsLoaded: false,
  modelsError: null,
  routes: null,
  teams: null,
  health: { state: "idle", data: null },
  busy: null,          // { convId, msgId, controller }
  stick: true,         // keep the thread pinned to the bottom while streaming
  fresh: new Set(),    // message ids that should animate in on next paint
  drafts: {},
  pendingSystem: "",
  consoleReload: null,
};
let UI = {};

function sanitizeConvs(list) {
  if (!Array.isArray(list)) return [];
  return list.filter(c => c && c.id && Array.isArray(c.messages)).map(c => ({
    ...c,
    // A reply that was still streaming when the page closed was never saved: drop it.
    messages: c.messages.filter(m => m && (m.role !== "assistant" || m.content || m.meta)),
  }));
}
function saveConvs() {
  if (!canStore) return;
  const list = [...S.convs].sort((a, b) => (b.updated || 0) - (a.updated || 0)).slice(0, 200);
  while (!store.set("convs", list) && list.length > 1) list.pop(); // over quota: drop the oldest
}
const touch = conv => { conv.updated = Date.now(); };
function titleFrom(text) {
  const t = text.replace(/\s+/g, " ").trim();
  return t.length > 60 ? `${t.slice(0, 57).trimEnd()}…` : t;
}
function createConv(model) {
  const conv = { id: uid(), title: "New chat", autoTitle: true, model, system: S.pendingSystem || "", messages: [], created: Date.now(), updated: Date.now() };
  S.convs.unshift(conv);
  S.pendingSystem = "";
  return conv;
}
const currentConv = () => S.convs.find(c => c.id === S.convId) || null;
const chatModels = () => S.models.filter(m => m.kind === "chat");
const validModel = id => chatModels().some(m => m.id === id);
function activeModel() {
  const conv = currentConv();
  if (conv && validModel(conv.model)) return conv.model;
  if (validModel(S.model)) return S.model;
  const first = chatModels()[0];
  return first ? first.id : "";
}

async function loadModels() {
  try {
    const data = await apiJson("/v1/models");
    S.models = data.data.map(m => ({ id: m.id, kind: m.kind || "chat" }));
    S.modelsError = null;
  } catch (e) {
    S.models = [];
    S.modelsError = e;
  }
  S.modelsLoaded = true;
  if (S.view === "chat") updateComposer();
}
async function loadRoutes() {
  if (!S.adminKey) { S.routes = null; return; }
  try {
    const data = await apiJson("/admin/routes", { admin: true });
    S.routes = new Map(data.data.map(r => [r.name, r]));
  } catch { S.routes = null; }
}

async function pollHealth() {
  const before = S.health.state;
  try {
    const res = await fetch("/ready", { cache: "no-store" });
    const data = await res.json().catch(() => null);
    S.health = { state: res.ok ? "ok" : "warn", data };
  } catch {
    S.health = { state: "bad", data: null };
  }
  renderStatus();
  if (before === "bad" && S.health.state !== "bad") { loadModels(); loadRoutes(); }
  if (S.view === "chat" && UI.banner) paintBanner();
}

function applyTheme() {
  const root = document.documentElement;
  if (S.theme === "light" || S.theme === "dark") root.dataset.theme = S.theme;
  else delete root.dataset.theme;
}

/* ================================================================== floating layer */
let openPop = null;
const modals = [];

function popover(anchor, content, { place = "bottom", align = "start", className = "", focus = false } = {}) {
  if (openPop && openPop.anchor === anchor) { closePop(); return null; }
  closePop();
  const pop = h("div", { class: `pop ${className}` }, content);
  $("#layer").append(pop);
  positionPop(pop, anchor, place, align);
  anchor.setAttribute("aria-expanded", "true");
  const onDown = e => { if (!pop.contains(e.target) && !anchor.contains(e.target)) closePop(); };
  const onScroll = e => { if (!pop.contains(e.target)) closePop(); };
  const onKey = e => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const items = [...pop.querySelectorAll(".menu-item, .model-item")];
    if (!items.length) return;
    e.preventDefault();
    const i = items.indexOf(document.activeElement);
    const next = e.key === "ArrowDown" ? (i + 1) % items.length : (i <= 0 ? items.length - 1 : i - 1);
    items[next].focus();
  };
  setTimeout(() => document.addEventListener("pointerdown", onDown), 0);
  document.addEventListener("scroll", onScroll, true);
  window.addEventListener("resize", closePop);
  pop.addEventListener("keydown", onKey);
  openPop = {
    pop, anchor,
    cleanup() {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", closePop);
      anchor.setAttribute("aria-expanded", "false");
      pop.remove();
    },
  };
  if (focus) {
    const target = pop.querySelector('[aria-selected="true"]') || pop.querySelector(".menu-item, .model-item, input, button");
    if (target) target.focus({ preventScroll: true });
  }
  return pop;
}
function closePop() {
  if (!openPop) return;
  const p = openPop;
  openPop = null;
  p.cleanup();
}
function positionPop(pop, anchor, place, align) {
  const r = anchor.getBoundingClientRect();
  const pw = pop.offsetWidth, ph = pop.offsetHeight, vw = window.innerWidth, vh = window.innerHeight, m = 8;
  const above = r.top - 6 - ph, below = r.bottom + 6;
  let top = place === "top" ? (above >= m ? above : below) : (below + ph <= vh - m ? below : above);
  let left = align === "end" ? r.right - pw : r.left;
  left = Math.min(Math.max(m, left), vw - pw - m);
  top = Math.min(Math.max(m, top), vh - ph - m);
  pop.style.left = `${left}px`;
  pop.style.top = `${top}px`;
}

function modal({ title, body, actions = [], wide = false, onClose } = {}) {
  closePop();
  const prevFocus = document.activeElement;
  const box = h("div", { class: `modal${wide ? " wide" : ""}`, role: "dialog", "aria-modal": "true", "aria-label": title },
    h("div", { class: "modal-head" }, h("h2", null, title), h("button", { class: "icon-btn", type: "button", "aria-label": "Close", onclick: () => close() }, ic("x", 18))),
    h("div", { class: "modal-body" }, body),
    actions.length ? h("div", { class: "modal-foot" }, actions) : null);
  const back = h("div", { class: "modal-backdrop", onpointerdown: e => { if (e.target === back) close(); } }, box);
  back.addEventListener("keydown", e => {
    if (e.key !== "Tab") return;
    const f = [...box.querySelectorAll("button:not([disabled]), input, textarea, select, a[href]")].filter(el => el.offsetParent !== null);
    if (!f.length) return;
    if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
    else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
  });
  $("#layer").append(back);
  let closed = false;
  function close() {
    if (closed) return;
    closed = true;
    back.remove();
    const i = modals.indexOf(close);
    if (i >= 0) modals.splice(i, 1);
    if (onClose) onClose();
    if (prevFocus && prevFocus.isConnected && prevFocus.focus) prevFocus.focus({ preventScroll: true });
  }
  modals.push(close);
  requestAnimationFrame(() => {
    const target = box.querySelector(".modal-body input:not([type=checkbox]), .modal-body textarea, .modal-body select") || box.querySelector(".btn.primary, .btn.danger-solid") || box.querySelector("button");
    if (target) target.focus({ preventScroll: true });
  });
  return { close, box };
}

function confirmDialog({ title, message, confirm = "Confirm", danger = false }) {
  return new Promise(resolve => {
    let done = false;
    const finish = v => { if (done) return; done = true; dlg.close(); resolve(v); };
    const dlg = modal({
      title, body: h("p", null, message),
      onClose: () => { if (!done) { done = true; resolve(false); } },
      actions: [
        h("button", { class: "btn", type: "button", onclick: () => finish(false) }, "Cancel"),
        h("button", { class: `btn ${danger ? "danger-solid" : "primary"}`, type: "button", onclick: () => finish(true) }, confirm),
      ],
    });
  });
}
function promptDialog({ title, label, value = "", confirm = "Save" }) {
  return new Promise(resolve => {
    let done = false;
    const input = h("input", { class: "input", "aria-label": label, maxlength: "120" });
    input.value = value;
    const finish = v => { if (done) return; done = true; dlg.close(); resolve(v); };
    input.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); finish(input.value.trim() || null); } });
    const dlg = modal({
      title, body: h("div", { class: "field" }, h("label", { class: "label" }, label), input),
      onClose: () => { if (!done) { done = true; resolve(null); } },
      actions: [
        h("button", { class: "btn", type: "button", onclick: () => finish(null) }, "Cancel"),
        h("button", { class: "btn primary", type: "button", onclick: () => finish(input.value.trim() || null) }, confirm),
      ],
    });
    requestAnimationFrame(() => input.select());
  });
}
function revealWrap(input) {
  const b = h("button", { type: "button", class: "icon-btn sm", "aria-label": "Show key", onclick: () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    b.replaceChildren(ic(show ? "eyeOff" : "eye", 16));
    b.setAttribute("aria-label", show ? "Hide key" : "Show key");
  } }, ic("eye", 16));
  return h("div", { class: "input-wrap" }, input, b);
}
function iconBtn(icon, label, onclick, { small = true, tipPos, disabled } = {}) {
  return h("button", { class: `icon-btn${small ? " sm" : ""}`, type: "button", "aria-label": label, "data-tip": label, "data-tip-pos": tipPos, onclick, disabled }, ic(icon, small ? 15 : 17));
}

/* ================================================================== layout */
const NAV = [
  { view: "chat", label: "Chat", icon: "chat" },
  { view: "overview", label: "Overview", icon: "chart", admin: true },
  { view: "providers", label: "Providers", icon: "server", admin: true },
  { view: "keys", label: "API keys", icon: "key", admin: true },
];

function renderSidebar() {
  $("#nav").replaceChildren(...NAV.map(item => {
    const active = S.view === item.view;
    const href = item.view === "chat" && S.view !== "chat" && S.lastConvId ? `#/chat/${S.lastConvId}` : `#/${item.view}`;
    return h("a", { class: `nav-item${active ? " active" : ""}`, href, "aria-current": active ? "page" : null },
      ic(item.icon, 17), h("span", null, item.label),
      item.admin && !S.adminKey ? h("span", { class: "lock", title: "Needs the admin key" }, ic("lock", 13)) : null);
  }));

  const list = $("#conv-list");
  const convs = [...S.convs].sort((a, b) => (b.updated || 0) - (a.updated || 0));
  if (!convs.length) { list.replaceChildren(h("div", { class: "conv-empty" }, "No chats yet")); return; }
  list.replaceChildren(...groupConvs(convs).flatMap(([label, items]) => [h("div", { class: "conv-group" }, label), ...items.map(convItem)]));
}
function groupConvs(convs) {
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const day = 86400000;
  const groups = [["Today", []], ["Yesterday", []], ["Previous 7 days", []], ["Older", []]];
  for (const c of convs) {
    const t = c.updated || c.created || 0;
    groups[t >= today ? 0 : t >= today - day ? 1 : t >= today - 7 * day ? 2 : 3][1].push(c);
  }
  return groups.filter(([, items]) => items.length);
}
function convItem(c) {
  const active = S.view === "chat" && S.convId === c.id;
  const generating = S.busy && S.busy.convId === c.id;
  return h("div", { class: `conv${active ? " active" : ""}`, role: "listitem" },
    h("a", { class: "conv-link", href: `#/chat/${encodeURIComponent(c.id)}`, title: c.title }, c.title),
    generating ? h("span", { class: "dot ok", title: "Generating", style: { width: "6px", height: "6px", marginRight: "6px" } }) : null,
    h("button", { class: "icon-btn sm conv-more", type: "button", "aria-label": `Options for ${c.title}`, "aria-haspopup": "menu", onclick: e => { e.preventDefault(); openConvMenu(e.currentTarget, c); } }, ic("more", 16)));
}
function openConvMenu(anchor, c) {
  popover(anchor, h("div", { role: "menu" },
    h("button", { class: "menu-item", role: "menuitem", onclick: () => { closePop(); renameConv(c); } }, ic("pencil", 15), "Rename"),
    h("button", { class: "menu-item", role: "menuitem", onclick: () => { closePop(); exportConv(c); } }, ic("download", 15), "Export as Markdown"),
    h("div", { class: "menu-sep" }),
    h("button", { class: "menu-item danger", role: "menuitem", onclick: () => { closePop(); deleteConv(c); } }, ic("trash", 15), "Delete")),
  { place: "bottom", focus: true });
}
async function renameConv(c) {
  const title = await promptDialog({ title: "Rename chat", label: "Name", value: c.title });
  if (!title) return;
  c.title = title;
  c.autoTitle = false;
  saveConvs();
  renderSidebar();
  if (S.view === "chat" && S.convId === c.id && UI.title) UI.title.textContent = title;
}
function exportConv(c) {
  const out = [`# ${c.title}`, ""];
  if (c.system) out.push(`> System prompt: ${c.system.replace(/\n/g, " ")}`, "");
  for (const m of c.messages) {
    if (m.role === "user") out.push("**You**", "", m.content, "");
    else if (m.role === "assistant") out.push(`**${c.model}**${m.meta && m.meta.provider ? ` _(${m.meta.provider}/${m.meta.model})_` : ""}`, "", m.content, "");
    else if (m.role === "error") out.push(`> Error: ${m.error.message}`, "");
  }
  download(`${slug(c.title)}.md`, out.join("\n"), "text/markdown");
}
async function deleteConv(c) {
  const ok = await confirmDialog({ title: "Delete chat?", message: `“${c.title}” will be removed from this browser.`, confirm: "Delete", danger: true });
  if (!ok) return;
  if (S.busy && S.busy.convId === c.id) S.busy.controller.abort();
  S.convs = S.convs.filter(x => x.id !== c.id);
  if (S.lastConvId === c.id) S.lastConvId = null;
  saveConvs();
  if (S.view === "chat" && S.convId === c.id) navigate("#/chat");
  else renderSidebar();
  toast("Chat deleted");
}

function renderStatus() {
  const st = S.health.state;
  const label = { ok: "Gateway online", warn: "Gateway degraded", bad: "Gateway offline", idle: "Connecting…" }[st];
  $("#status").replaceChildren(h("span", { class: `dot ${st}` }), h("span", { class: "status-text" }, label));
  $("#status").setAttribute("aria-label", label);
}
function openStatus(anchor) {
  const checks = (S.health.data && S.health.data.checks) || {};
  const label = { ok: "Online", warn: "Degraded", bad: "Offline", idle: "Connecting" }[S.health.state];
  const rows = [
    ["Status", label],
    checks.database ? ["Database", checks.database === "ok" ? "OK" : checks.database] : null,
    checks.state_backend ? ["State", `${checks.state_backend}${checks.state && checks.state !== "ok" ? " (error)" : ""}`] : null,
    checks.providers ? ["Providers", checks.providers.split(",").join(", ")] : null,
  ].filter(Boolean);
  popover(anchor, h("div", { class: "details" },
    h("h4", null, "Gateway"),
    h("dl", { class: "kv" }, rows.map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
    h("div", { class: "menu-sep", style: { margin: "12px -6px 6px" } }),
    h("a", { class: "menu-item", href: "/docs", target: "_blank", rel: "noopener", style: { margin: "0 -8px" } }, ic("book", 15), "API reference", h("span", { style: { marginLeft: "auto" } }, ic("external", 13)))),
  { place: "top" });
}

function sidebarToggle() {
  return h("button", { class: "icon-btn open-side", type: "button", "aria-label": "Open sidebar", "data-tip": "Open sidebar", "data-tip-pos": "bottom", onclick: openSidebar }, ic("sidebar", 18));
}
function newChatButton() {
  return h("button", { class: "icon-btn open-side", type: "button", "aria-label": "New chat", "data-tip": "New chat", "data-tip-pos": "bottom", onclick: newChat }, ic("newChat", 18));
}
function openSidebar() { if (isMobile()) $("#app").classList.add("mobile-open"); else setCollapsed(false); }
function closeSidebar() { if (isMobile()) $("#app").classList.remove("mobile-open"); else setCollapsed(true); }
function setCollapsed(v) { S.collapsed = v; store.set("collapsed", v); $("#app").classList.toggle("collapsed", v); }
function newChat() {
  if (S.view === "chat" && !S.convId) { closeSidebarIfMobile(); if (UI.input) UI.input.focus(); return; }
  navigate("#/chat");
}
const closeSidebarIfMobile = () => $("#app").classList.remove("mobile-open");

/* ================================================================== routing */
function parseHash() {
  const [view, id] = location.hash.replace(/^#\/?/, "").split("/");
  return { view: NAV.some(n => n.view === view) ? view : "chat", id: id ? decodeURIComponent(id) : null };
}
function navigate(hash) { if (location.hash === hash) route(); else location.hash = hash; }
function route() {
  const { view, id } = parseHash();
  closePop();
  clearConsoleTimers();
  S.consoleReload = null;
  S.view = view;
  if (view === "chat") {
    S.convId = id && S.convs.some(c => c.id === id) ? id : null;
    if (id && !S.convId) history.replaceState(null, "", "#/chat");
    if (S.convId) S.lastConvId = S.convId;
    renderChat();
  } else {
    renderConsole(view);
  }
  renderSidebar();
  closeSidebarIfMobile();
  document.title = view === "chat" ? (currentConv() ? `${currentConv().title} · LLM Gateway` : "LLM Gateway") : `${NAV.find(n => n.view === view).label} · LLM Gateway`;
}

/* ================================================================== chat */
const SUGGESTIONS = [
  { icon: "bulb", text: "Explain how a token bucket rate limiter works" },
  { icon: "code", text: "Write a Python retry decorator with exponential backoff" },
  { icon: "book", text: "Summarize the CAP theorem in three bullet points" },
  { icon: "scale", text: "Compare SQLite and PostgreSQL for a side project" },
];
const draftKey = () => S.convId || "new";

function renderChat() {
  const conv = currentConv();
  UI = {};
  UI.title = h("div", { class: "topbar-title" }, conv ? conv.title : "");
  UI.scroll = h("div", { class: "chat-scroll" });
  UI.scroll.addEventListener("scroll", onScroll, { passive: true });
  UI.jump = h("button", { class: "jump", type: "button", "aria-label": "Scroll to latest", onclick: () => UI.scroll.scrollTo({ top: UI.scroll.scrollHeight, behavior: "smooth" }) }, ic("arrowDown", 16));
  UI.banner = h("div");
  UI.input = h("textarea", { rows: "1", "aria-label": "Message", placeholder: "Message" });
  UI.input.value = S.drafts[draftKey()] || "";
  UI.input.addEventListener("input", onInput);
  UI.input.addEventListener("keydown", onComposerKey);
  UI.modelBtn = h("button", { class: "model-btn", type: "button", "aria-haspopup": "listbox", "aria-label": "Choose model", onclick: e => openModelPicker(e.currentTarget, e.detail === 0) });
  UI.optsBtn = h("button", { class: "icon-btn", type: "button", "aria-label": "Request options", "data-tip": "Options", onclick: e => openOptions(e.currentTarget, e.detail === 0) });
  UI.chips = h("div", { class: "chips" });
  UI.send = h("button", { class: "send", type: "button", onclick: onSendClick });
  const composer = h("div", { class: "composer" }, UI.input, h("div", { class: "composer-row" }, UI.modelBtn, UI.optsBtn, UI.chips, UI.send));
  $("#main").replaceChildren(h("section", { class: "chat" },
    h("header", { class: "topbar" }, sidebarToggle(), newChatButton(), UI.title),
    UI.scroll,
    h("div", { class: "composer-wrap" }, UI.jump, UI.banner, composer)));
  paintThread();
  updateComposer();
  autosize();
  scrollToBottom(true);
  if (!isMobile()) UI.input.focus({ preventScroll: true });
}

function paintThread() {
  const conv = currentConv();
  if (!conv || !conv.messages.length) {
    UI.thread = null;
    UI.scroll.replaceChildren(emptyState());
  } else {
    UI.thread = h("div", { class: "thread" });
    const last = conv.messages.length - 1;
    conv.messages.forEach((m, i) => UI.thread.append(messageEl(conv, m, i === last)));
    UI.scroll.replaceChildren(UI.thread);
  }
  S.fresh.clear();
}
function messageEl(conv, m, isLast) {
  const cls = base => `${base}${isLast ? " last" : ""}${S.fresh.has(m.id) ? " enter" : ""}`;
  if (m.role === "user") return userEl(conv, m, cls("msg user"));
  if (m.role === "error") return errorEl(conv, m, isLast, cls("msg assistant"));
  return assistantEl(conv, m, isLast, cls("msg assistant"));
}
function userEl(conv, m, className) {
  const el = h("div", { class: className, "data-mid": m.id });
  el.append(
    h("div", { class: "bubble" }, m.content),
    h("div", { class: "msg-actions" },
      iconBtn("copy", "Copy", () => copyWithToast(m.content)),
      iconBtn("pencil", "Edit", () => startEdit(conv, m, el), { disabled: !!S.busy })));
  return el;
}
function startEdit(conv, m, el) {
  if (S.busy) return;
  const ta = h("textarea", { rows: "1", "aria-label": "Edit message" });
  ta.value = m.content;
  const save = () => {
    const text = ta.value.trim();
    if (!text || S.busy) return;
    const idx = conv.messages.indexOf(m);
    if (idx < 0) return;
    m.content = text;
    conv.messages.splice(idx + 1);
    if (conv.autoTitle && conv.messages.findIndex(x => x.role === "user") === idx) {
      conv.title = titleFrom(text);
      UI.title.textContent = conv.title;
    }
    touch(conv);
    saveConvs();
    runCompletion(conv);
  };
  ta.addEventListener("keydown", e => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); save(); }
    if (e.key === "Escape") { e.stopPropagation(); paintThread(); }
  });
  ta.addEventListener("input", () => fit(ta, 300));
  el.replaceChildren(h("div", { class: "edit-box" }, ta, h("div", { class: "edit-actions" },
    h("button", { class: "btn sm ghost", type: "button", onclick: () => paintThread() }, "Cancel"),
    h("button", { class: "btn sm primary", type: "button", onclick: save }, "Send"))));
  fit(ta, 300);
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
}
function fit(ta, max) { ta.style.height = "auto"; ta.style.height = `${Math.min(ta.scrollHeight, max)}px`; }

const avatar = () => h("div", { class: "avatar", "aria-hidden": "true" }, ic("logo", 16, 1.9));
function assistantEl(conv, m, isLast, className) {
  const live = !!S.busy && S.busy.msgId === m.id;
  const el = h("div", { class: className + (live && m.content ? " streaming" : ""), "data-mid": m.id });
  const body = h("div", { class: "msg-body" });
  if (live && !m.content) body.append(h("div", { class: "typing", role: "status", "aria-label": "Waiting for the reply" }, h("i"), h("i"), h("i")));
  else if (m.content) body.append(h("div", { class: "md", html: renderMarkdown(m.content) }));
  else body.append(h("div", { class: "stopped-note" }, "Empty response"));
  if (m.stopped) body.append(h("div", { class: "stopped-note", style: { marginTop: "6px" } }, "Stopped"));
  if (!live) body.append(footEl(conv, m, isLast));
  el.append(avatar(), body);
  return el;
}
function footEl(conv, m, isLast) {
  return h("div", { class: "msg-foot" },
    m.meta ? metaEl(m.meta) : h("div", { class: "meta" }),
    h("div", { class: "meta-actions" },
      m.content ? iconBtn("copy", "Copy", () => copyWithToast(m.content)) : null,
      isLast ? iconBtn("refresh", "Regenerate", () => regenerate(conv), { disabled: !!S.busy }) : null,
      m.meta ? iconBtn("info", "Details", e => openDetails(e.currentTarget, m), { tipPos: "left" }) : null));
}
function metaEl(meta) {
  const el = h("div", { class: "meta" });
  if (meta.cache === "exact") {
    el.append(h("span", { class: "badge", title: "Exact cache hit: answered without calling a model" }, h("span", { class: "swatch", style: { background: "var(--s1)" } }), "Cached"));
  } else if (meta.cache === "semantic") {
    el.append(h("span", { class: "badge", title: "Matched an earlier, similar question and verified it before serving" },
      h("span", { class: "swatch", style: { background: "var(--s2)" } }),
      meta.similarity != null ? `Similar question · ${Math.round(meta.similarity * 100)}% match` : "Similar question"));
  }
  if (meta.attempts > 1) {
    el.append(h("span", { class: "badge warn", title: `${meta.attempts - 1} earlier target(s) failed or were skipped` }, ic("route", 12), `Failover · ${meta.attempts} attempts`));
  }
  const text = [];
  if (meta.provider) text.push(`${meta.provider} · ${meta.model}`);
  if (meta.ms != null) text.push(fmtMs(meta.ms));
  if (meta.usage) text.push(`${fmtInt(meta.usage.prompt + meta.usage.completion)} tokens`);
  text.forEach((t, i) => { if (i > 0) el.append(h("span", { class: "meta-sep" })); el.append(h("span", null, t)); });
  return el;
}
function cacheLabel(x) {
  if (x.cache === "exact") return "Exact hit";
  if (x.cache === "semantic") return x.similarity != null ? `Similar question (${x.similarity.toFixed(3)})` : "Similar question";
  if (x.cache === "miss") return "Miss";
  if (x.cache === "bypass") return "Bypassed";
  return "—";
}
function openDetails(anchor, m) {
  const x = m.meta;
  const rows = [
    ["Model", x.route],
    ["Served by", x.provider ? `${x.provider}/${x.model}` : "—"],
    ["Cache", cacheLabel(x)],
    ["Attempts", Number.isFinite(x.attempts) ? String(x.attempts) : "—"],
    ["Total time", fmtMs(x.ms)],
    x.streamed && x.ttfb != null ? ["First token", fmtMs(x.ttfb)] : null,
    x.usage ? ["Tokens", `${fmtInt(x.usage.prompt)} in · ${fmtInt(x.usage.completion)} out`] : null,
    x.rateRemaining != null ? ["Rate limit left", `${x.rateRemaining} req`] : null,
  ].filter(Boolean);
  popover(anchor, h("div", { class: "details" },
    h("h4", null, "Request details"),
    h("dl", { class: "kv" }, rows.map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
    x.requestId ? h("div", { class: "secret-box", style: { marginTop: "12px", fontSize: "12px" } }, h("span", null, x.requestId),
      iconBtn("copy", "Copy request ID", () => copyWithToast(x.requestId, "Request ID copied"), { tipPos: "left" })) : null),
  { place: "top", align: "end" });
}

function errorTitle(e) {
  switch (e.code) {
    case "invalid_api_key": return "API key rejected";
    case "missing_api_key": return "No API key";
    case "rate_limit_exceeded": return "Rate limit reached";
    case "budget_exceeded": return "Monthly budget reached";
    case "model_not_found": return "Model not found";
    case "model_kind_mismatch": return "Not a chat model";
    case "no_provider_available":
    case "all_providers_unavailable": return "No provider available";
    case "upstream_error": return "All providers failed";
    case "upstream_timeout": return "Providers timed out";
    case "upstream_rejected": return "The provider rejected the request";
    case "stream_interrupted": return "The reply was cut off";
    case "network_error": return "Can't reach the gateway";
    default: return e.status >= 500 ? "Gateway error" : "Request failed";
  }
}
function errorEl(conv, m, isLast, className) {
  const e = m.error;
  const message = e.code === "network_error" ? "The gateway isn't responding. Make sure it's running, then retry." : e.message;
  const card = h("div", { class: "err-card", role: "alert" },
    h("div", { class: "err-head" }, ic("alertCircle", 16), errorTitle(e)),
    h("div", { class: "err-msg" }, message),
    e.status || e.code ? h("div", { class: "err-code" }, [e.status ? `HTTP ${e.status}` : null, e.code].filter(Boolean).join(" · ")) : null,
    e.attempts && e.attempts.length ? attemptsEl(e.attempts) : null);
  const actions = [];
  if (isLast) actions.push(h("button", { class: "btn sm", type: "button", onclick: () => retry(conv), disabled: !!S.busy }, ic("refresh", 14), "Retry"));
  if (e.code === "invalid_api_key" || e.code === "missing_api_key") actions.push(h("button", { class: "btn sm", type: "button", onclick: openSettings }, ic("settings", 14), "Open settings"));
  if (isLast && ["model_not_found", "model_kind_mismatch", "no_provider_available", "all_providers_unavailable", "upstream_error", "upstream_timeout"].includes(e.code) && UI.modelBtn) {
    actions.push(h("button", { class: "btn sm", type: "button", onclick: () => openModelPicker(UI.modelBtn, true) }, "Switch model"));
  }
  if (actions.length) card.append(h("div", { class: "err-actions" }, actions));
  return h("div", { class: className, "data-mid": m.id }, avatar(), h("div", { class: "msg-body" }, card));
}
function attemptsEl(attempts) {
  return h("div", { class: "attempts" }, attempts.map((a, i) => h("div", { class: "attempt" },
    h("span", { class: "attempt-step" }, String(i + 1)),
    h("span", { class: "attempt-target" }, `${a.provider}/${a.model}`),
    h("span", { class: "attempt-detail", title: a.error || "" }, attemptText(a)))));
}
function attemptText(a) {
  const label = { success: "succeeded", error: "failed", timeout: "timed out", circuit_open: "skipped, circuit open", rejected: "rejected" }[a.outcome] || a.outcome;
  const bits = [label];
  if (a.status) bits.push(`HTTP ${a.status}`);
  if (a.latency_ms) bits.push(fmtMs(a.latency_ms));
  if (a.error && a.outcome !== "circuit_open") bits.push(a.error);
  return bits.join(" · ");
}
function emptyState() {
  return h("div", { class: "empty" },
    h("div", { class: "empty-mark" }, ic("logo", 24, 1.9)),
    h("h1", null, "What can I help with?"),
    h("div", { class: "suggestions" }, SUGGESTIONS.map(s => h("button", { class: "suggestion", type: "button", onclick: () => sendText(s.text) }, ic(s.icon, 16), h("span", null, s.text)))));
}

/* composer */
function updateComposer() {
  if (!UI.send) return;
  const model = activeModel();
  UI.modelBtn.replaceChildren(h("span", { class: "name" }, model || "No models"), ic("chevronDown", 14));
  UI.modelBtn.disabled = !chatModels().length;
  UI.input.placeholder = model ? `Message ${model}` : "Message";

  const p = S.prefs;
  const conv = currentConv();
  const system = conv ? conv.system : S.pendingSystem;
  const chips = [];
  if (!p.stream) chips.push(chip("No streaming", () => setPref("stream", true)));
  if (!p.cache) chips.push(chip("Cache off", () => setPref("cache", true)));
  if (!p.memory) chips.push(chip("No memory", () => setPref("memory", true)));
  if (p.temperature != null) chips.push(chip(`Temp ${p.temperature.toFixed(1)}`, () => setPref("temperature", null)));
  if (p.maxTokens) chips.push(chip(`Max ${fmtInt(p.maxTokens)} tokens`, () => setPref("maxTokens", null)));
  if (system && system.trim()) chips.push(h("button", { class: "chip", type: "button", style: { paddingRight: "9px" }, onclick: () => openOptions(UI.optsBtn, false) }, "System prompt"));
  UI.chips.replaceChildren(...chips);
  UI.optsBtn.replaceChildren(...[ic("sliders", 17), chips.length ? h("span", { class: "opt-dot" }) : null].filter(Boolean));
  updateSend();
  paintBanner();
}
function chip(label, onRemove) {
  return h("span", { class: "chip" }, label, h("button", { type: "button", "aria-label": `Reset ${label}`, onclick: onRemove }, ic("x", 12, 2.4)));
}
function updateSend() {
  if (!UI.send) return;
  const busyHere = !!S.busy && S.busy.convId === S.convId && S.convId !== null;
  UI.send.replaceChildren(ic(busyHere ? "stop" : "arrowUp", busyHere ? 16 : 18, 2.2));
  UI.send.setAttribute("aria-label", busyHere ? "Stop generating" : "Send message");
  UI.send.disabled = busyHere ? false : (!UI.input.value.trim() || !!S.busy || !activeModel());
}
function paintBanner() {
  let content = null;
  const retryBtn = () => h("button", { class: "btn sm", type: "button", onclick: () => { pollHealth(); loadModels(); } }, "Retry");
  if (S.health.state === "bad") {
    content = banner("bad", "alertCircle", h("span", null, "Can't reach the gateway. Start it with ", h("code", null, "python -m app"), "."), retryBtn());
  } else if (S.modelsError && S.modelsError.status === 401) {
    content = banner("bad", "key", S.modelsError.code === "missing_api_key" ? "Add an API key to start chatting." : "Your API key was rejected.",
      h("button", { class: "btn sm", type: "button", onclick: openSettings }, "Open settings"));
  } else if (S.modelsError) {
    content = banner("warn", "alert", `Couldn't load models: ${S.modelsError.message}`, retryBtn());
  } else if (S.modelsLoaded && !chatModels().length) {
    content = banner("warn", "alert", "No chat models are available. Check the routes in config/gateway.yaml.", retryBtn());
  }
  UI.banner.replaceChildren(content || "");
}
const banner = (kind, icon, text, action) => h("div", { class: `banner ${kind === "bad" ? "bad" : ""}`, role: "status" }, ic(icon, 16), h("span", null, text), action);

function onInput() {
  S.drafts[draftKey()] = UI.input.value;
  autosize();
  updateSend();
}
function autosize() { if (UI.input) fit(UI.input, 240); }
function onComposerKey(e) {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    if (!S.busy) submit();
  }
}
function onSendClick() {
  if (S.busy && S.busy.convId === S.convId) stopGeneration();
  else submit();
}
function submit() { const text = UI.input.value.trim(); if (text) sendText(text); }

function sendText(text) {
  if (S.busy) return;
  const model = activeModel();
  if (!model) { toast("No chat model is available", "bad"); return; }
  let conv = currentConv();
  if (!conv) {
    conv = createConv(model);
    delete S.drafts.new;
    S.convId = conv.id;
    S.lastConvId = conv.id;
    history.replaceState(null, "", `#/chat/${conv.id}`);
  } else {
    conv.model = model;
    delete S.drafts[conv.id];
  }
  UI.input.value = "";
  autosize();
  const msg = { id: uid(), role: "user", content: text, created: Date.now() };
  conv.messages.push(msg);
  if (conv.autoTitle && conv.messages.filter(m => m.role === "user").length === 1) conv.title = titleFrom(text);
  UI.title.textContent = conv.title;
  document.title = `${conv.title} · LLM Gateway`;
  S.fresh.add(msg.id);
  touch(conv);
  saveConvs();
  runCompletion(conv);
}

async function runCompletion(conv, { bypassCache = false } = {}) {
  if (S.busy) return;
  const route = validModel(conv.model) ? conv.model : activeModel();
  conv.model = route;
  const p = S.prefs;
  const history = conv.messages.filter(m => (m.role === "user" || m.role === "assistant") && m.content);
  let messages;
  if (p.memory) messages = history.map(m => ({ role: m.role, content: m.content }));
  else {
    const lastUser = history.filter(m => m.role === "user").pop();
    messages = lastUser ? [{ role: "user", content: lastUser.content }] : [];
  }
  if (conv.system && conv.system.trim()) messages.unshift({ role: "system", content: conv.system.trim() });
  const body = { model: route, messages, stream: p.stream };
  if (p.stream) body.stream_options = { include_usage: true };
  if (p.temperature != null) body.temperature = p.temperature;
  if (p.maxTokens) body.max_tokens = p.maxTokens;
  const headers = {};
  // Regenerate asks for a fresh answer: the cache would hand back the same one.
  if (!p.cache || bypassCache) headers["x-gateway-cache"] = "bypass";

  const msg = { id: uid(), role: "assistant", content: "", created: Date.now() };
  conv.messages.push(msg);
  S.fresh.add(msg.id);
  const controller = new AbortController();
  S.busy = { convId: conv.id, msgId: msg.id, controller };
  S.stick = true;
  refreshChat(conv);
  renderSidebar();

  const started = performance.now();
  let meta = null;
  let failure = null;
  try {
    const res = await api("/v1/chat/completions", { method: "POST", body, headers, signal: controller.signal });
    meta = readMeta(res.headers, route);
    meta.streamed = !!p.stream;
    if (p.stream) {
      await readStream(res, msg, meta, started);
    } else {
      const data = await res.json();
      const choice = data.choices && data.choices[0];
      msg.content = (choice && choice.message && choice.message.content) || "";
      if (data.usage) meta.usage = { prompt: data.usage.prompt_tokens, completion: data.usage.completion_tokens };
    }
  } catch (err) {
    if (err && err.name === "AbortError") msg.stopped = true;
    else failure = err instanceof ApiError ? err : new ApiError(0, { error: { message: String((err && err.message) || err), code: "network_error" } });
  }
  if (meta) { meta.ms = Math.round(performance.now() - started); msg.meta = meta; }
  if (liveFrame) { cancelAnimationFrame(liveFrame); liveFrame = 0; }
  S.busy = null;
  if (failure) {
    if (!msg.content) conv.messages.splice(conv.messages.indexOf(msg), 1);
    const entry = { id: uid(), role: "error", error: serializeError(failure), created: Date.now() };
    conv.messages.push(entry);
    S.fresh.add(entry.id);
  } else if (msg.stopped && !msg.content) {
    conv.messages.splice(conv.messages.indexOf(msg), 1);
  }
  touch(conv);
  saveConvs();
  refreshChat(conv);
  renderSidebar();
}
function readMeta(headers, route) {
  const attempts = parseInt(headers.get("x-gateway-attempts") || "", 10);
  const sim = parseFloat(headers.get("x-gateway-similarity") || "");
  const rate = headers.get("x-ratelimit-remaining-requests");
  return {
    route,
    provider: headers.get("x-gateway-provider"),
    model: headers.get("x-gateway-model"),
    cache: headers.get("x-gateway-cache"),
    similarity: Number.isFinite(sim) ? sim : null,
    attempts: Number.isFinite(attempts) ? attempts : null,
    requestId: headers.get("x-gateway-request-id") || headers.get("x-request-id"),
    rateRemaining: rate != null ? Number(rate) : null,
    ttfb: null,
    usage: null,
  };
}
async function readStream(res, msg, meta, started) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    // SSE frames end with a blank line and can be split across reads.
    while ((cut = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      const data = frame.split("\n").filter(l => l.startsWith("data:")).map(l => l.slice(5).replace(/^ /, "")).join("\n");
      if (!data || data === "[DONE]") continue;
      let obj;
      try { obj = JSON.parse(data); } catch { continue; }
      if (obj.error) {
        // In-band error: the upstream died after the response had started.
        reader.cancel().catch(() => {});
        throw new ApiError(0, obj);
      }
      if (obj.usage) meta.usage = { prompt: obj.usage.prompt_tokens, completion: obj.usage.completion_tokens };
      const delta = obj.choices && obj.choices[0] && obj.choices[0].delta;
      if (delta && typeof delta.content === "string" && delta.content) {
        if (meta.ttfb == null) meta.ttfb = Math.round(performance.now() - started);
        msg.content += delta.content;
        scheduleLive(msg);
      }
    }
  }
}
let liveFrame = 0;
let liveMsg = null;
function scheduleLive(msg) {
  liveMsg = msg;
  if (!liveFrame) liveFrame = requestAnimationFrame(paintLive);
}
function paintLive() {
  liveFrame = 0;
  const msg = liveMsg;
  if (!msg || !UI.thread || !S.busy || S.busy.msgId !== msg.id) return;
  const el = UI.thread.querySelector(`[data-mid="${msg.id}"]`);
  if (!el) return;
  const body = el.querySelector(".msg-body");
  let md = body.querySelector(".md");
  if (!md) { md = h("div", { class: "md" }); body.replaceChildren(md); }
  el.classList.add("streaming");
  md.innerHTML = renderMarkdown(msg.content);
  if (S.stick) scrollToBottom();
}
function refreshChat(conv) {
  if (S.view !== "chat" || !UI.scroll || !UI.scroll.isConnected) return;
  if (S.convId === conv.id) {
    paintThread();
    if (S.stick) scrollToBottom();
  }
  updateComposer();
}
function onScroll() {
  const s = UI.scroll;
  const dist = s.scrollHeight - s.scrollTop - s.clientHeight;
  S.stick = dist < 80;
  UI.jump.classList.toggle("show", dist > 240);
}
function scrollToBottom(force) {
  if (!UI.scroll) return;
  if (force) S.stick = true;
  UI.scroll.scrollTop = UI.scroll.scrollHeight;
}
function stopGeneration() { if (S.busy) S.busy.controller.abort(); }
function trimToLastUser(conv) {
  let i = conv.messages.length - 1;
  while (i >= 0 && conv.messages[i].role !== "user") i--;
  if (i < 0) return false;
  conv.messages.splice(i + 1);
  return true;
}
function regenerate(conv) { if (!S.busy && trimToLastUser(conv)) runCompletion(conv, { bypassCache: true }); }
function retry(conv) { if (!S.busy && trimToLastUser(conv)) runCompletion(conv); }

function openModelPicker(anchor, viaKeyboard) {
  const current = activeModel();
  const items = chatModels().map(m => {
    const route = S.routes && S.routes.get(m.id);
    const desc = route ? routeSummary(route) : "";
    const selected = m.id === current;
    return h("button", {
      class: `model-item${route && !route.available ? " unavailable" : ""}`, type: "button", role: "option", "aria-selected": selected ? "true" : "false",
      onclick: () => { selectModel(m.id); closePop(); if (UI.input) UI.input.focus(); },
    },
    h("span", { class: "mi-text" },
      h("span", { class: "mi-name" }, m.id, route && route.strategy !== "priority" ? h("span", { class: "badge", style: { height: "18px", fontSize: "11px", padding: "0 6px" } }, route.strategy) : null),
      desc ? h("span", { class: "mi-desc", title: desc }, desc) : null),
    h("span", { class: `mi-check${selected ? "" : " hidden"}` }, ic("check", 16)));
  });
  popover(anchor, h("div", { role: "listbox", "aria-label": "Models" }, items), { place: "top", className: "models-pop", focus: viaKeyboard });
}
function routeSummary(route) {
  const on = route.targets.filter(t => t.enabled);
  if (!on.length) return "No provider configured";
  return on.map(t => `${t.provider}/${t.model}`).join("  →  ");
}
function selectModel(id) {
  S.model = id;
  store.set("model", id);
  const conv = currentConv();
  if (conv) { conv.model = id; saveConvs(); }
  updateComposer();
}
function setPref(key, value) {
  S.prefs[key] = value;
  store.set("prefs", S.prefs);
  updateComposer();
}
function startChatWith(model) {
  S.convId = null;
  S.model = model;
  store.set("model", model);
  navigate("#/chat");
}

function openOptions(anchor, viaKeyboard) {
  const p = S.prefs;
  const toggle = (key, title, desc) => h("label", { class: "opt-row" },
    h("span", { class: "opt-text" }, h("span", { class: "opt-title" }, title), h("span", { class: "opt-desc" }, desc)),
    h("span", { class: "switch" }, h("input", { type: "checkbox", checked: p[key], "aria-label": title, onchange: e => setPref(key, e.target.checked) }), h("span")));

  const tempVal = h("span", { class: "opt-val" }, p.temperature == null ? "Default" : p.temperature.toFixed(1));
  const range = h("input", { type: "range", class: "range", min: "0", max: "2", step: "0.1", "aria-label": "Temperature" });
  range.value = p.temperature == null ? "1" : String(p.temperature);
  const tempReset = h("button", { class: "opt-reset", type: "button", onclick: () => { setPref("temperature", null); range.value = "1"; tempVal.textContent = "Default"; tempReset.hidden = true; } }, "Reset");
  tempReset.hidden = p.temperature == null;
  range.addEventListener("input", () => {
    const v = Number(range.value);
    setPref("temperature", v);
    tempVal.textContent = v.toFixed(1);
    tempReset.hidden = false;
  });

  const maxIn = h("input", { type: "number", class: "input", min: "1", step: "1", placeholder: "Default", "aria-label": "Max tokens" });
  maxIn.value = p.maxTokens ? String(p.maxTokens) : "";
  maxIn.addEventListener("change", () => {
    const v = parseInt(maxIn.value, 10);
    setPref("maxTokens", v > 0 ? v : null);
    if (!(v > 0)) maxIn.value = "";
  });

  const conv = currentConv();
  const sys = h("textarea", { class: "textarea", rows: "3", placeholder: "e.g. Answer in one short paragraph.", "aria-label": "System prompt", style: { minHeight: "72px" } });
  sys.value = conv ? conv.system || "" : S.pendingSystem;
  const saveSystem = debounce(() => {
    const c = currentConv();
    if (c) { c.system = sys.value; saveConvs(); } else S.pendingSystem = sys.value;
    updateComposer();
  }, 250);
  sys.addEventListener("input", saveSystem);

  popover(anchor, h("div", { class: "opts" },
    toggle("stream", "Stream responses", "Show the reply as it's written"),
    toggle("cache", "Use cache", "Repeat questions are answered from cache"),
    toggle("memory", "Conversation memory", "Send earlier messages with each request"),
    h("div", { class: "menu-sep" }),
    h("div", { class: "opt-block" }, h("div", { class: "opt-head" }, h("span", { class: "opt-title" }, "Temperature"), h("span", null, tempVal, " ", tempReset)), range),
    h("div", { class: "opt-block" }, h("div", { class: "opt-head" }, h("span", { class: "opt-title" }, "Max tokens")), maxIn),
    h("div", { class: "opt-block" }, h("div", { class: "opt-head" }, h("span", { class: "opt-title" }, "System prompt"), h("span", { class: "opt-val" }, "This chat")), sys)),
  { place: "top", focus: viaKeyboard });
}

/* ================================================================== markdown */
// A deliberately small, safe Markdown renderer: everything is HTML-escaped
// first, then a known set of constructs is turned back into markup. Raw HTML in
// a model's reply is shown as text, never rendered.
const FENCE_RE = /^(\s*)(`{3,}|~{3,})\s*([^`\s]*)[^`]*$/;
const FENCE_CLOSE_RE = /^\s*(`{3,}|~{3,})\s*$/;
const LIST_RE = /^(\s*)([-*+]|\d{1,9}[.)])(\s+)(.*)$/;
const HR_RE = /^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/;
const HEAD_RE = /^\s{0,3}(#{1,6})\s+(.*?)(?:\s+#+)?\s*$/;
const QUOTE_RE = /^\s{0,3}>/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$/;

const renderMarkdown = src => renderBlocks(String(src).replace(/\r\n?/g, "\n").split("\n"));

function isTableStart(line, next) {
  return line.includes("|") && next != null && next.includes("|") && TABLE_SEP_RE.test(next);
}
function isBlockStart(line, next) {
  return FENCE_RE.test(line) || HEAD_RE.test(line) || QUOTE_RE.test(line) || HR_RE.test(line) || LIST_RE.test(line) || isTableStart(line, next);
}
function renderBlocks(lines) {
  let html = "";
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    let m;
    if ((m = line.match(FENCE_RE))) {
      const fence = m[2], indent = m[1].length, lang = m[3];
      const body = [];
      i++;
      while (i < lines.length) {
        const l = lines[i];
        const close = l.match(FENCE_CLOSE_RE);
        if (close && close[1][0] === fence[0] && close[1].length >= fence.length) { i++; break; }
        body.push(indent ? l.replace(new RegExp(`^ {0,${indent}}`), "") : l);
        i++;
      }
      html += codeBlock(body.join("\n"), lang);
      continue;
    }
    if ((m = line.match(HEAD_RE))) { const n = m[1].length; html += `<h${n}>${inline(m[2])}</h${n}>`; i++; continue; }
    if (HR_RE.test(line)) { html += "<hr>"; i++; continue; }
    if (QUOTE_RE.test(line)) {
      const body = [];
      while (i < lines.length && lines[i].trim() && QUOTE_RE.test(lines[i])) { body.push(lines[i].replace(/^\s{0,3}>\s?/, "")); i++; }
      html += `<blockquote>${renderBlocks(body)}</blockquote>`;
      continue;
    }
    if (isTableStart(line, lines[i + 1])) {
      const head = splitRow(line);
      const aligns = splitRow(lines[i + 1]).map(c => (c.startsWith(":") && c.endsWith(":") ? "center" : c.endsWith(":") ? "right" : c.startsWith(":") ? "left" : ""));
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) { rows.push(splitRow(lines[i])); i++; }
      const cell = (tag, text, j) => `<${tag}${aligns[j] ? ` style="text-align:${aligns[j]}"` : ""}>${inline(text || "")}</${tag}>`;
      html += `<div class="table-wrap"><table><thead><tr>${head.map((c, j) => cell("th", c, j)).join("")}</tr></thead><tbody>${
        rows.map(r => `<tr>${head.map((_, j) => cell("td", r[j], j)).join("")}</tr>`).join("")}</tbody></table></div>`;
      continue;
    }
    if (LIST_RE.test(line)) {
      const res = parseList(lines, i);
      html += res.html;
      i = res.next;
      continue;
    }
    const para = [line.trim()];
    i++;
    while (i < lines.length && lines[i].trim() && !isBlockStart(lines[i], lines[i + 1])) { para.push(lines[i].trim()); i++; }
    html += `<p>${para.map(l => inline(l)).join("<br>")}</p>`;
  }
  return html;
}
function parseList(lines, start) {
  const first = lines[start].match(LIST_RE);
  const base = first[1].length;
  const ordered = /\d/.test(first[2]);
  const items = [];
  let cur = null;
  let loose = false;
  let i = start;
  const sibling = m => m && m[1].length <= base + 1 && /\d/.test(m[2]) === ordered;
  while (i < lines.length) {
    const line = lines[i];
    const m = line.match(LIST_RE);
    if (m && m[1].length <= base + 1) {
      if (!sibling(m)) break;            // a different kind of list starts here
      cur = { lines: [m[4]], col: m[1].length + m[2].length + m[3].length };
      items.push(cur);
      i++;
      continue;
    }
    if (!line.trim()) {
      let j = i + 1;
      while (j < lines.length && !lines[j].trim()) j++;
      if (j >= lines.length) break;
      const next = lines[j];
      const nm = next.match(LIST_RE);
      const indent = next.length - next.trimStart().length;
      if (sibling(nm) || indent > base) {
        if (sibling(nm)) loose = true;
        for (let k = i; k < j; k++) cur.lines.push("");
        i = j;
        continue;
      }
      break;
    }
    const indent = line.length - line.trimStart().length;
    if (indent > base) { cur.lines.push(line.slice(Math.min(indent, cur.col))); i++; continue; }
    if (isBlockStart(line, lines[i + 1])) break;
    cur.lines.push(line.trim());          // lazy continuation of the item's text
    i++;
  }
  const tag = ordered ? "ol" : "ul";
  const startNum = ordered ? parseInt(first[2], 10) : 1;
  const lis = items.map(item => {
    let inner = renderBlocks(item.lines);
    if (!loose && !item.lines.includes("")) inner = inner.replace(/^<p>([\s\S]*?)<\/p>/, "$1");
    return `<li>${inner}</li>`;
  }).join("");
  return { html: `<${tag}${ordered && startNum !== 1 ? ` start="${startNum}"` : ""}>${lis}</${tag}>`, next: i };
}
function splitRow(row) {
  let s = row.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
  return s.split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, "|"));
}
const isSafeUrl = url => /^(https?:\/\/|mailto:)/i.test(url);
function inline(text) {
  const stash = [];
  const keep = html => `\u0000${stash.push(html) - 1}\u0000`;
  let s = text.replace(/(`+)(.+?)\1/g, (_, ticks, code) => keep(`<code>${escapeHtml(code)}</code>`));
  s = escapeHtml(s);
  s = s.replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1");     // images: alt text only, never load remote content
  s = s.replace(/\[([^\]]+)\]\(\s*([^)\s]+)(?:\s+&quot;.*?&quot;)?\s*\)/g, (whole, label, url) =>
    (isSafeUrl(url) ? keep(`<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`) : label));
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<\u0000]+[^\s<\u0000.,;:!?)\]'"*_])/g, (whole, pre, url) =>
    pre + keep(`<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>`));
  s = s.replace(/\*\*(?=\S)([\s\S]*?\S)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^\w])__(?=\S)([\s\S]*?\S)__(?!\w)/g, "$1<strong>$2</strong>");
  s = s.replace(/(^|[^*\w])\*(?=[^\s*])([^*]*?[^\s*])?\*(?![*\w])/g, (whole, pre, body) => (body === undefined ? whole : `${pre}<em>${body}</em>`));
  s = s.replace(/(^|[^_\w])_(?=[^\s_])([^_]*?[^\s_])_(?![_\w])/g, "$1<em>$2</em>");
  s = s.replace(/~~(?=\S)([\s\S]*?\S)~~/g, "<del>$1</del>");
  return s.replace(/\u0000(\d+)\u0000/g, (_, n) => stash[Number(n)]);
}
function codeBlock(code, lang) {
  return `<div class="codeblock"><div class="codeblock-head"><span>${escapeHtml(lang || "text")}</span>` +
    `<button type="button" class="copy-btn" data-copy-code>${icSvg("copy", 13)}<span>Copy</span></button></div>` +
    `<pre><code>${escapeHtml(code)}</code></pre></div>`;
}

/* ================================================================== console */
const consoleTimers = new Set();
function clearConsoleTimers() { for (const t of consoleTimers) clearInterval(t); consoleTimers.clear(); }

function renderConsole(view) {
  UI = {};
  clearConsoleTimers();
  const inner = h("div", { class: "page-inner" });
  $("#main").replaceChildren(
    h("header", { class: "topbar slim" }, sidebarToggle(), newChatButton()),
    h("div", { class: "page" }, inner));
  if (!S.adminKey) { inner.append(lockCard()); return; }
  ({ overview: viewOverview, providers: viewProviders, keys: viewKeys })[view](inner);
}
function pageHead(title, sub, ...actions) {
  return h("div", { class: "page-head" },
    h("div", null, h("h1", null, title), sub ? h("p", null, sub) : null),
    actions.length ? h("div", { class: "actions" }, actions) : null);
}
function card(title, body, ...headExtras) {
  return h("div", { class: "card" },
    title ? h("div", { class: "card-head" }, h("h2", null, title), headExtras) : null,
    body);
}
function emptyCard(icon, title, text, action) {
  return h("div", { class: "card empty-card" },
    h("div", { class: "icon-wrap" }, ic(icon, 20)),
    h("h3", null, title),
    text ? h("p", null, text) : null,
    action ? h("div", { style: { marginTop: "16px" } }, action) : null);
}
function lockCard(message) {
  const input = h("input", { class: "input", type: "password", placeholder: "Admin key", autocomplete: "off", spellcheck: "false", "aria-label": "Admin key" });
  const status = h("div", { class: `field-status${message ? " bad" : ""}` }, message || "");
  const btn = h("button", { class: "btn primary", type: "submit" }, "Unlock");
  const form = h("form", {
    onsubmit: async e => {
      e.preventDefault();
      const key = input.value.trim();
      if (!key) { input.focus(); return; }
      btn.disabled = true;
      status.className = "field-status";
      status.textContent = "Checking…";
      try {
        await apiJson("/admin/providers", { admin: true, key });
        S.adminKey = key;
        store.set("adminKey", key);
        await loadRoutes();
        toast("Console unlocked");
        renderSidebar();
        renderConsole(S.view);
      } catch (err) {
        status.className = "field-status bad";
        status.textContent = err.status === 401 ? "That key was rejected." : err.message;
        btn.disabled = false;
      }
    },
  }, revealWrap(input), btn, status);
  requestAnimationFrame(() => input.focus({ preventScroll: true }));
  return h("div", { class: "card lock-card" },
    h("div", { class: "icon-wrap" }, ic("lock", 22)),
    h("h1", null, "Admin access"),
    h("p", null, "Enter ", h("code", null, "GATEWAY_ADMIN_KEY"), " from your .env to see usage, providers and keys."),
    form);
}
function handleConsoleError(e, inner, retryFn) {
  if (!inner.isConnected) return;
  if (e.status === 401) {
    S.adminKey = "";
    store.set("adminKey", "");
    S.routes = null;
    renderSidebar();
    inner.replaceChildren(lockCard("Your saved admin key was rejected."));
    return;
  }
  inner.replaceChildren(emptyCard("alertCircle", e.code === "network_error" ? "Can't reach the gateway" : "Something went wrong", e.message,
    h("button", { class: "btn", type: "button", onclick: retryFn }, ic("refresh", 14), "Try again")));
}
const skel = (w, hgt, extra = {}) => h("div", { class: "skeleton", style: { width: w, height: hgt, ...extra } });
const skeletonKpis = () => h("div", { class: "kpis" }, Array.from({ length: 5 }, () => h("div", { class: "card kpi" }, skel("50%", "12px"), skel("70%", "26px", { marginTop: "10px" }))));

/* overview */
const WINDOWS = [["1", "24 hours"], ["7", "7 days"], ["month", "This month"]];
const CACHE_PARTS = [["exact", "Exact hits", "var(--s1)"], ["semantic", "Similar-question hits", "var(--s2)"], ["miss", "Misses", "var(--s3)"], ["bypass", "Bypassed", "var(--s4)"]];

async function viewOverview(inner) {
  const win = store.get("window", "month");
  const seg = h("div", { class: "seg", role: "group", "aria-label": "Time window" }, WINDOWS.map(([v, label]) =>
    h("button", { type: "button", "aria-pressed": v === win ? "true" : "false", onclick: () => { store.set("window", v); renderConsole("overview"); } }, label)));
  const sub = h("p", null, " ");
  const head = h("div", { class: "page-head" }, h("div", null, h("h1", null, "Overview"), sub),
    h("div", { class: "actions" }, seg, iconBtn("refresh", "Refresh", () => renderConsole("overview"), { small: false, tipPos: "bottom" })));
  const body = h("div", { class: "stack" }, skeletonKpis());
  inner.append(head, body);
  try {
    const qs = win === "month" ? "" : `?days=${win}`;
    const [usage, cache] = await Promise.all([apiJson(`/admin/usage${qs}`, { admin: true }), apiJson("/admin/cache", { admin: true })]);
    if (!inner.isConnected) return;
    sub.textContent = win === "1" ? "Last 24 hours" : win === "7" ? "Last 7 days" : `Since ${fmtDate(usage.since, true)}`;
    body.replaceChildren(...overviewContent(usage, cache));
  } catch (e) {
    handleConsoleError(e, inner, () => renderConsole("overview"));
  }
}
function overviewContent(usage, cache) {
  const rows = usage.data;
  const total = usage.total_requests || 0;
  const promptTok = rows.reduce((s, r) => s + r.prompt_tokens, 0);
  const complTok = rows.reduce((s, r) => s + r.completion_tokens, 0);
  const byCache = { exact: 0, semantic: 0, miss: 0, bypass: 0 };
  for (const r of rows) byCache[r.cache in byCache ? r.cache : "bypass"] += r.requests;
  const hits = byCache.exact + byCache.semantic;
  const avgLatency = total ? rows.reduce((s, r) => s + r.avg_latency_ms * r.requests, 0) / total : null;

  const kpis = h("div", { class: "kpis" },
    kpi("Requests", fmtInt(total)),
    kpi("Spend", fmtUSD(usage.total_cost_usd)),
    kpi("Tokens", fmtCompact(promptTok + complTok), total ? `${fmtCompact(promptTok)} in · ${fmtCompact(complTok)} out` : null),
    kpi("Cache hit rate", total ? fmtPct(hits / total) : "—", total ? `${fmtInt(hits)} answered from cache` : null),
    kpi("Avg latency", avgLatency == null ? "—" : fmtMs(avgLatency)));
  if (!total) {
    return [kpis, emptyCard("chart", "No traffic in this window", "Send a few messages from Chat and they'll show up here.",
      h("a", { class: "btn", href: "#/chat" }, ic("chat", 15), "Open chat"))];
  }
  return [kpis, h("div", { class: "grid side" }, modelsCard(rows), cacheCard(byCache, total, cache)), teamsUsageCard(rows)];
}
const kpi = (label, value, sub) => h("div", { class: "card kpi" }, h("div", { class: "kpi-label" }, label), h("div", { class: "kpi-value" }, value), h("div", { class: "kpi-sub" }, sub || " "));

function modelsCard(rows) {
  const map = new Map();
  for (const r of rows) {
    const key = r.provider ? `${r.provider}/${r.model}` : "No provider reached";
    const e = map.get(key) || { key, requests: 0, tokens: 0, cost: 0, latSum: 0 };
    e.requests += r.requests;
    e.tokens += r.prompt_tokens + r.completion_tokens;
    e.cost += r.cost_usd;
    e.latSum += r.avg_latency_ms * r.requests;
    map.set(key, e);
  }
  const list = [...map.values()].sort((a, b) => b.requests - a.requests);
  const max = Math.max(1, ...list.map(e => e.requests));
  const total = list.reduce((s, e) => s + e.requests, 0);
  const table = h("table", { class: "table" },
    h("thead", null, h("tr", null, h("th", null, "Model"), h("th", null, "Requests"), h("th", { class: "r" }, "Tokens"), h("th", { class: "r" }, "Cost"), h("th", { class: "r" }, "Avg latency"))),
    h("tbody", null, list.map(e => h("tr", null,
      h("td", { class: "cell-main mono" }, e.key),
      h("td", null, h("div", { class: "barcell", title: `${fmtPct(e.requests / total)} of requests` },
        h("div", { class: "track" }, h("div", { class: "fill", style: { width: `${(e.requests / max) * 100}%` } })),
        h("span", { class: "v" }, fmtInt(e.requests)))),
      h("td", { class: "r" }, fmtCompact(e.tokens)),
      h("td", { class: "r" }, fmtUSD(e.cost)),
      h("td", { class: "r" }, fmtMs(e.latSum / e.requests))))));
  return card("By model", h("div", { class: "card-body flush table-wrap" }, table));
}
function cacheCard(byCache, total, cache) {
  const parts = CACHE_PARTS.map(([key, label, color]) => ({ key, label, color, n: byCache[key] }));
  const summary = parts.map(p => `${p.label}: ${fmtInt(p.n)}`).join(", ");
  const segbar = h("div", { class: "segbar", role: "img", "aria-label": `Cache outcomes. ${summary}` },
    parts.filter(p => p.n > 0).map(p => h("span", { style: { flexGrow: String(p.n), background: p.color }, title: `${p.label}: ${fmtInt(p.n)} (${fmtPct(p.n / total)})` })));
  const list = h("div", { class: "seglist" }, parts.map(p => h("div", { class: "seglist-row" },
    h("span", { class: "swatch", style: { background: p.color } }),
    h("span", { class: "name" }, p.label),
    h("span", { class: "count" }, fmtInt(p.n)),
    h("span", { class: "share" }, fmtPct(p.n / total)))));
  const sem = cache.semantic || {};
  const facts = h("div", { class: "facts" },
    fact("Exact cache", cache.enabled ? `On · keeps answers ${fmtDuration(cache.ttl_seconds)}` : "Off"),
    fact("Shared between", cache.scope === "team" ? "Keys of the same team" : cache.scope === "global" ? "Everyone" : cache.scope),
    fact("Similar questions", sem.enabled ? `${sem.embedder || "?"} · threshold ${sem.threshold}` : "Off"),
    fact("Verified by", sem.enabled ? (sem.judge_model || "Guard only") : "—"),
    sem.enabled ? fact("Stored answers", fmtInt(sem.entries || 0)) : null);
  const clear = h("button", { class: "btn sm", type: "button", onclick: async () => {
    const ok = await confirmDialog({ title: "Clear the cache?", message: "Every stored answer is removed. The next request for each one goes to a model again.", confirm: "Clear cache", danger: true });
    if (!ok) return;
    try { await apiJson("/admin/cache", { method: "DELETE", admin: true }); toast("Cache cleared"); renderConsole("overview"); } catch (e) { toast(e.message, "bad"); }
  } }, ic("trash", 14), "Clear");
  return card("Cache", h("div", { class: "card-body" }, segbar, list, facts), clear);
}
const fact = (label, value) => h("div", null, h("div", { class: "fact-label" }, label), h("div", { class: "fact-value" }, value));
function teamsUsageCard(rows) {
  const map = new Map();
  for (const r of rows) {
    const e = map.get(r.team) || { team: r.team, requests: 0, tokens: 0, cost: 0 };
    e.requests += r.requests;
    e.tokens += r.prompt_tokens + r.completion_tokens;
    e.cost += r.cost_usd;
    map.set(r.team, e);
  }
  const list = [...map.values()].sort((a, b) => b.cost - a.cost || b.requests - a.requests);
  return card("By team", h("div", { class: "card-body flush table-wrap" }, h("table", { class: "table" },
    h("thead", null, h("tr", null, h("th", null, "Team"), h("th", { class: "r" }, "Requests"), h("th", { class: "r" }, "Tokens"), h("th", { class: "r" }, "Spend"))),
    h("tbody", null, list.map(e => h("tr", null,
      h("td", { class: "cell-main" }, e.team),
      h("td", { class: "r" }, fmtInt(e.requests)),
      h("td", { class: "r" }, fmtCompact(e.tokens)),
      h("td", { class: "r" }, fmtUSD(e.cost))))))));
}

/* providers */
const TYPE_ICON = { ollama: "cpu", openai: "cloud", anthropic: "cloud", mock: "flask", fault: "bug" };
const TYPE_LABEL = { ollama: "Ollama · runs locally", openai: "OpenAI-compatible API", anthropic: "Anthropic API", mock: "Simulated, for testing", fault: "Simulated, breakable on demand" };
const FAULT_MODES = [["none", "Healthy"], ["error", "Error"], ["flaky", "Flaky"], ["slow", "Slow"], ["timeout", "Timeout"], ["midstream", "Mid-stream"]];

async function viewProviders(inner) {
  const head = pageHead("Providers", null,
    h("span", { class: "live", title: "Refreshes every few seconds" }, h("span", { class: "dot ok", style: { width: "7px", height: "7px" } }), "Live"),
    iconBtn("refresh", "Refresh", () => renderConsole("providers"), { small: false, tipPos: "bottom" }));
  const grid = h("div", { class: "providers" }, Array.from({ length: 4 }, () => h("div", { class: "card prov" }, skel("60%", "14px"), skel("40%", "12px"), skel("80%", "12px"))));
  const faultHost = h("div");
  const routesHost = h("div");
  inner.append(head, grid, faultHost, h("div", { class: "section-title" }, h("h2", null, "Routes")), routesHost);
  let faultPainted = false;
  const load = async () => {
    const [prov, routes] = await Promise.all([
      apiJson("/admin/providers", { admin: true }),
      apiJson("/admin/routes", { admin: true }).catch(e => (e.status === 404 ? null : Promise.reject(e))),
    ]);
    if (!inner.isConnected) return;
    if (routes) S.routes = new Map(routes.data.map(r => [r.name, r]));
    const latency = prov.latency_ewma_seconds || {};
    grid.replaceChildren(...[...prov.data].sort((a, b) => Number(b.enabled) - Number(a.enabled)).map(p => providerCard(p, latency)));
    if (!faultPainted) {
      faultPainted = true;
      faultHost.replaceChildren(...prov.data.filter(p => p.fault).map(p => faultPanel(p, routes)));
    }
    paintRoutes(routesHost, routes);
  };
  S.consoleReload = () => load().catch(() => {});
  try { await load(); } catch (e) { handleConsoleError(e, inner, () => renderConsole("providers")); return; }
  consoleTimers.add(setInterval(() => { if (document.visibilityState === "visible" && inner.isConnected) load().catch(() => {}); }, 4000));
}
function providerState(p) {
  if (!p.enabled) return ["idle", "Not configured"];
  if (p.circuit === "open") return ["bad", "Circuit open"];
  if (p.circuit === "half_open") return ["warn", "Recovering"];
  if (p.fault && p.fault.mode !== "none") return ["warn", `Fault injected: ${(FAULT_MODES.find(f => f[0] === p.fault.mode) || [0, p.fault.mode])[1]}`];
  return ["ok", "Healthy"];
}
function providerCard(p, latency) {
  const [dot, label] = providerState(p);
  const models = Object.entries(latency).filter(([k]) => k.startsWith(`${p.name}/`));
  const reason = p.reason && /env var (\w+) is not set/.exec(p.reason);
  return h("div", { class: `card prov${p.enabled ? "" : " off"}` },
    h("div", { class: "prov-head" },
      h("div", { class: "prov-icon" }, ic(TYPE_ICON[p.type] || "server", 17)),
      h("div", { class: "grow" }, h("div", { class: "prov-name" }, p.name), h("div", { class: "prov-type" }, TYPE_LABEL[p.type] || p.type))),
    h("div", { class: "prov-state" }, h("span", { class: `dot ${dot}` }), label),
    p.enabled
      ? h("div", { class: "prov-stats" },
        h("div", null, h("span", null, "Consecutive failures"), h("span", null, String(p.consecutive_failures))),
        models.map(([k, v]) => h("div", { title: "Moving-average response time" }, h("span", null, `${k.slice(p.name.length + 1)}`), h("span", null, fmtMs(v * 1000)))))
      : h("div", { class: "prov-reason" }, reason ? h("span", null, "Set ", h("code", { class: "mono" }, reason[1]), " in .env to enable") : (p.reason || "Disabled")),
    p.enabled && p.circuit !== "closed" ? h("div", { class: "prov-foot" }, h("button", { class: "btn sm", type: "button", onclick: () => resetBreaker(p.name) }, ic("refresh", 14), "Reset breaker")) : null);
}
async function resetBreaker(name) {
  try {
    await apiJson(`/admin/providers/${encodeURIComponent(name)}/breaker/reset`, { method: "POST", admin: true });
    toast(`${name}: circuit closed`);
    if (S.consoleReload) S.consoleReload();
  } catch (e) { toast(e.message, "bad"); }
}
function faultDescription(f) {
  switch (f.mode) {
    case "none": return "Requests succeed normally.";
    case "error": return `Every request fails with HTTP ${f.status}.`;
    case "flaky": return `${Math.round(f.fail_rate * 100)}% of requests fail with HTTP ${f.status}.`;
    case "slow": return `Every request waits an extra ${fmtInt(f.extra_latency_ms)} ms.`;
    case "timeout": return "Requests hang until the gateway's timeout gives up on them.";
    case "midstream": return `Streams die after ${f.fail_after_chunks} chunks, too late to fail over.`;
    default: return "";
  }
}
function faultPanel(p, routes) {
  let f = { ...p.fault };
  const usedBy = routes ? routes.data.filter(r => r.kind === "chat" && r.targets.some(t => t.provider === p.name)).map(r => r.name) : [];
  const badge = h("span", { class: "badge" });
  const desc = h("div", { class: "fault-desc" });
  const seg = h("div", { class: "seg", role: "group", "aria-label": "Fault mode" });
  const params = h("div", { class: "fault-params" });
  const save = debounce(async () => {
    try {
      const res = await apiJson(`/admin/providers/${encodeURIComponent(p.name)}/fault`, {
        method: "PUT", admin: true,
        body: { mode: f.mode, fail_rate: f.fail_rate, status: f.status, extra_latency_ms: f.extra_latency_ms, fail_after_chunks: f.fail_after_chunks },
      });
      f = { ...res.fault };
      paintText();
      if (S.consoleReload) S.consoleReload();
    } catch (e) { toast(e.message, "bad"); }
  }, 200);
  function paintText() {
    const label = (FAULT_MODES.find(m => m[0] === f.mode) || [0, f.mode])[1];
    badge.className = `badge ${f.mode === "none" ? "good" : "warn"}`;
    badge.textContent = label;
    desc.textContent = faultDescription(f);
  }
  function paint() {
    seg.replaceChildren(...FAULT_MODES.map(([mode, label]) => h("button", {
      type: "button", "aria-pressed": f.mode === mode ? "true" : "false",
      onclick: () => {
        if (f.mode === mode) return;
        f.mode = mode;
        paint();
        save();
        toast(mode === "none" ? `${p.name} is healthy again` : `${p.name}: ${label.toLowerCase()} mode on`);
      },
    }, label)));
    const fields = [];
    if (f.mode === "error" || f.mode === "flaky") {
      const sel = h("select", { class: "select", "aria-label": "HTTP status" }, [429, 500, 502, 503, 504].map(code => h("option", { value: String(code), selected: f.status === code }, `HTTP ${code}`)));
      sel.addEventListener("change", () => { f.status = Number(sel.value); paintText(); save(); });
      fields.push(h("div", { class: "field" }, h("label", { class: "label" }, "Status code"), sel));
    }
    if (f.mode === "flaky") {
      const val = h("span", { class: "opt-val" }, `${Math.round(f.fail_rate * 100)}%`);
      const range = h("input", { type: "range", class: "range", min: "0.05", max: "1", step: "0.05", "aria-label": "Failure rate" });
      range.value = String(f.fail_rate);
      range.addEventListener("input", () => { f.fail_rate = Number(range.value); val.textContent = `${Math.round(f.fail_rate * 100)}%`; paintText(); save(); });
      fields.push(h("div", { class: "field" }, h("div", { class: "opt-head", style: { display: "flex", justifyContent: "space-between" } }, h("label", { class: "label" }, "Failure rate"), val), range));
    }
    if (f.mode === "slow") {
      const input = h("input", { class: "input", type: "number", min: "0", step: "100", "aria-label": "Extra latency in milliseconds" });
      input.value = String(f.extra_latency_ms);
      input.addEventListener("change", () => { f.extra_latency_ms = Math.max(0, Number(input.value) || 0); paintText(); save(); });
      fields.push(h("div", { class: "field" }, h("label", { class: "label" }, "Extra latency (ms)"), input));
    }
    if (f.mode === "midstream") {
      const input = h("input", { class: "input", type: "number", min: "0", step: "1", "aria-label": "Chunks before failure" });
      input.value = String(f.fail_after_chunks);
      input.addEventListener("change", () => { f.fail_after_chunks = Math.max(0, parseInt(input.value, 10) || 0); paintText(); save(); });
      fields.push(h("div", { class: "field" }, h("label", { class: "label" }, "Chunks before the stream dies"), input));
    }
    params.replaceChildren(...fields);
    params.hidden = !fields.length;
    paintText();
  }
  paint();
  const tryBtn = usedBy.length ? h("button", { class: "btn sm", type: "button", onclick: () => startChatWith(usedBy[0]) }, ic("chat", 14), `Chat with ${usedBy[0]}`) : null;
  return h("div", { class: "card fault", style: { marginTop: "16px" } },
    h("div", { class: "fault-head" },
      h("div", { class: "grow" },
        h("h2", null, `Fault injection · ${p.name}`, badge),
        h("p", null, usedBy.length ? `Break ${p.name} on purpose, then chat with ${usedBy.join(", ")} to watch failover take over.` : `Break ${p.name} on purpose to test resilience.`)),
      tryBtn),
    h("div", { class: "fault-modes" }, seg),
    desc,
    params);
}
function paintRoutes(host, routes) {
  if (!routes) {
    host.replaceChildren(emptyCard("route", "Route details unavailable", "Update the gateway to see each model's failover order here."));
    return;
  }
  const strategy = { priority: "In listed order", cheapest: "Cheapest first", fastest: "Fastest first" };
  host.replaceChildren(h("div", { class: "card" }, h("div", { class: "card-body flush table-wrap" }, h("table", { class: "table" },
    h("thead", null, h("tr", null, h("th", null, "Model"), h("th", null, "Failover order"), h("th", null, ""))),
    h("tbody", null, routes.data.map(r => h("tr", null,
      h("td", null, h("div", { class: "cell-main" }, r.name), h("div", { class: "cell-sub" }, r.kind === "embedding" ? "Embeddings" : strategy[r.strategy] || r.strategy)),
      h("td", { style: { whiteSpace: "normal" } }, h("div", { class: "chain" }, r.targets.map((t, i) => [
        i ? h("span", { class: "chain-arrow", "aria-hidden": "true" }, ic("arrowRight", 13)) : null,
        h("span", { class: `target${t.enabled ? "" : " off"}`, title: targetTitle(t) }, h("span", { class: `dot ${targetDot(t)}` }), `${t.provider}/${t.model}`),
      ]))),
      h("td", { class: "r" }, r.kind === "chat" && r.available
        ? h("button", { class: "btn sm ghost", type: "button", onclick: () => startChatWith(r.name) }, "Chat") : null))))))));
}
function targetDot(t) {
  if (!t.enabled) return "idle";
  if (t.circuit === "open") return "bad";
  if (t.circuit === "half_open") return "warn";
  return "ok";
}
function targetTitle(t) {
  if (!t.enabled) return "Provider not configured";
  const state = { open: "Circuit open", half_open: "Recovering", closed: "Healthy" }[t.circuit] || "";
  const price = t.price_per_million && (t.price_per_million.input || t.price_per_million.output)
    ? ` · $${t.price_per_million.input} in / $${t.price_per_million.output} out per 1M tokens` : "";
  return state + price;
}

/* keys */
async function viewKeys(inner) {
  const head = pageHead("API keys", null,
    h("button", { class: "btn", type: "button", onclick: () => teamDialog() }, ic("users", 15), "New team"),
    h("button", { class: "btn primary", type: "button", onclick: () => keyDialog() }, ic("plus", 15), "Create key"));
  const teamsHost = h("div", null, h("div", { class: "card", style: { padding: "18px" } }, skel("30%", "14px"), skel("100%", "12px", { marginTop: "14px" }), skel("90%", "12px", { marginTop: "10px" })));
  const keysHost = h("div");
  inner.append(head, h("div", { class: "stack" }, teamsHost, keysHost));
  let showRevoked = false;
  let cached = null;
  const paint = () => {
    const [teams, keys] = cached;
    paintTeams(teamsHost, teams, keys);
    paintKeys(keysHost, keys, teams, showRevoked, v => { showRevoked = v; paint(); });
  };
  const load = async () => {
    const [teams, keys] = await Promise.all([apiJson("/admin/teams", { admin: true }), apiJson("/admin/keys", { admin: true })]);
    if (!inner.isConnected) return;
    S.teams = teams.data;
    cached = [teams.data, keys.data];
    paint();
  };
  S.consoleReload = () => load().catch(e => toast(e.message, "bad"));
  try { await load(); } catch (e) { handleConsoleError(e, inner, () => renderConsole("keys")); }
}
function meter(spend, budget) {
  const ratio = budget > 0 ? spend / budget : 0;
  const level = ratio >= 1 ? "crit" : ratio >= 0.8 ? "warn" : "";
  return h("div", { class: "meter" },
    h("div", { class: "meter-track", role: "img", "aria-label": `${fmtPct(Math.min(ratio, 1))} of budget used` },
      h("div", { class: `meter-fill ${level}`, style: { width: `${Math.min(100, ratio * 100)}%` } })),
    h("span", { class: "meter-text" }, `${fmtUSD(spend)} / ${fmtUSD(budget)}${ratio >= 1 ? " · limit reached" : ""}`));
}
function paintTeams(host, teams, keys) {
  const activeKeys = id => keys.filter(k => k.team_id === id && !k.revoked_at).length;
  host.replaceChildren(card("Teams", h("div", { class: "card-body flush table-wrap" }, h("table", { class: "table" },
    h("thead", null, h("tr", null, h("th", null, "Team"), h("th", null, "Spend this month"), h("th", null, "Rate limit"), h("th", { class: "r" }, "Active keys"), h("th", null, ""))),
    h("tbody", null, teams.map(t => h("tr", null,
      h("td", null, h("div", { class: "cell-main" }, t.name), h("div", { class: "cell-sub" }, `Created ${fmtDate(t.created_at)}`)),
      h("td", null, t.monthly_budget_usd != null
        ? meter(t.spend_this_month_usd || 0, t.monthly_budget_usd)
        : h("div", null, h("div", null, fmtUSD(t.spend_this_month_usd || 0)), h("div", { class: "cell-sub" }, "No budget"))),
      h("td", null, t.rpm != null
        ? h("div", null, `${fmtInt(t.rpm)} req/min`, t.burst ? h("div", { class: "cell-sub" }, `Burst ${t.burst}`) : null)
        : h("span", { class: "muted" }, "Gateway default")),
      h("td", { class: "r" }, String(activeKeys(t.id))),
      h("td", null, h("div", { class: "row-actions" },
        iconBtn("pencil", "Edit limits", () => teamDialog(t), { tipPos: "left" }),
        iconBtn("key", "Create key", () => keyDialog(t), { tipPos: "left" }))))))))));
}
function paintKeys(host, keys, teams, showRevoked, setShowRevoked) {
  const names = new Map(teams.map(t => [t.id, t.name]));
  const revokedCount = keys.filter(k => k.revoked_at).length;
  const visible = keys.filter(k => showRevoked || !k.revoked_at).sort((a, b) => parseTs(b.created_at) - parseTs(a.created_at));
  const toggle = revokedCount ? h("label", { class: "live", style: { cursor: "pointer", gap: "8px" } },
    `Show revoked (${revokedCount})`,
    h("span", { class: "switch" }, h("input", { type: "checkbox", checked: showRevoked, "aria-label": "Show revoked keys", onchange: e => setShowRevoked(e.target.checked) }), h("span"))) : null;
  const body = visible.length
    ? h("div", { class: "card-body flush table-wrap" }, h("table", { class: "table" },
      h("thead", null, h("tr", null, h("th", null, "Name"), h("th", null, "Team"), h("th", null, "Key"), h("th", null, "Rate limit"), h("th", null, "Created"), h("th", null, "Status"), h("th", null, ""))),
      h("tbody", null, visible.map(k => {
        const mine = !k.revoked_at && S.apiKey && S.apiKey.startsWith(k.prefix.replace(/\.\.\.$/, ""));
        return h("tr", { class: k.revoked_at ? "revoked" : "" },
          h("td", { class: "cell-main" }, k.name),
          h("td", null, names.get(k.team_id) || k.team_id),
          h("td", { class: "mono" }, k.prefix),
          h("td", null, k.rpm ? `${fmtInt(k.rpm)} req/min` : h("span", { class: "muted" }, "Team limit")),
          h("td", { title: parseTs(k.created_at).toLocaleString() }, timeAgo(k.created_at)),
          h("td", null, k.revoked_at ? h("span", { class: "badge" }, "Revoked") : h("span", { style: { display: "inline-flex", gap: "6px" } },
            h("span", { class: "badge good" }, "Active"), mine ? h("span", { class: "badge accent", title: "The key this browser's chat uses" }, "This browser") : null)),
          h("td", null, h("div", { class: "row-actions" }, k.revoked_at ? null : iconBtn("trash", "Revoke", () => revokeKey(k, mine), { tipPos: "left" }))));
      }))))
    : h("div", { class: "card-body" }, h("p", { class: "muted", style: { margin: 0 } }, "No keys yet."));
  host.replaceChildren(card("Keys", body, toggle));
}
async function revokeKey(k, mine) {
  const ok = await confirmDialog({
    title: `Revoke “${k.name}”?`,
    message: mine
      ? "This is the key this browser's chat uses. Chat stops working until you set another key in Settings. This can't be undone."
      : "Anything using this key gets an authentication error from now on. This can't be undone.",
    confirm: "Revoke key", danger: true,
  });
  if (!ok) return;
  try {
    await apiJson(`/admin/keys/${encodeURIComponent(k.id)}`, { method: "DELETE", admin: true });
    toast("Key revoked");
    if (S.consoleReload) S.consoleReload();
    if (mine) loadModels();
  } catch (e) { toast(e.message, "bad"); }
}
function numberInput(placeholder, value, step = "1") {
  const el = h("input", { class: "input", type: "number", min: "0", step, placeholder });
  if (value != null) el.value = String(value);
  return el;
}
const numOrNull = el => (el.value.trim() === "" ? null : Number(el.value));
function teamDialog(team) {
  const editing = !!team;
  const name = h("input", { class: "input", placeholder: "e.g. research", maxlength: "100" });
  const budget = numberInput("No budget", team && team.monthly_budget_usd, "0.01");
  const rpm = numberInput("Gateway default", team && team.rpm);
  const burst = numberInput("Default", team && team.burst);
  const status = h("div", { class: "field-status bad" });
  const submit = h("button", { class: "btn primary", type: "button" }, editing ? "Save" : "Create team");
  submit.addEventListener("click", async () => {
    status.textContent = "";
    const body = {
      monthly_budget_usd: numOrNull(budget),
      rpm: numOrNull(rpm) == null ? null : Math.round(numOrNull(rpm)),
      burst: numOrNull(burst) == null ? null : Math.round(numOrNull(burst)),
    };
    if (!editing) {
      body.name = name.value.trim();
      if (!body.name) { status.textContent = "Give the team a name."; name.focus(); return; }
    }
    submit.disabled = true;
    try {
      if (editing) await apiJson(`/admin/teams/${encodeURIComponent(team.id)}`, { method: "PATCH", body, admin: true });
      else await apiJson("/admin/teams", { method: "POST", body, admin: true });
      dlg.close();
      toast(editing ? "Limits saved" : `Team “${body.name}” created`);
      if (S.consoleReload) S.consoleReload();
    } catch (e) {
      status.textContent = e.message;
      submit.disabled = false;
    }
  });
  const dlg = modal({
    title: editing ? `Limits for ${team.name}` : "New team",
    body: [
      editing ? null : h("div", { class: "field" }, h("label", { class: "label" }, "Name"), name),
      h("div", { class: "field" }, h("label", { class: "label" }, "Monthly budget (USD)"), budget, h("span", { class: "hint" }, "Requests are refused once this month's spend reaches it.")),
      h("div", { class: "field-row", style: { marginTop: "14px" } },
        h("div", { class: "field" }, h("label", { class: "label" }, "Requests per minute"), rpm),
        h("div", { class: "field" }, h("label", { class: "label" }, "Burst"), burst)),
      h("div", { style: { marginTop: "12px" } }, status),
    ],
    actions: [h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "Cancel"), submit],
  });
}
async function keyDialog(team) {
  let teams = S.teams;
  if (!teams) {
    try { teams = (await apiJson("/admin/teams", { admin: true })).data; S.teams = teams; } catch (e) { toast(e.message, "bad"); return; }
  }
  const sel = h("select", { class: "select", "aria-label": "Team" }, teams.map(t => h("option", { value: t.id, selected: team ? t.id === team.id : null }, t.name)));
  const name = h("input", { class: "input", placeholder: "e.g. laptop", maxlength: "100" });
  const rpm = h("input", { class: "input", type: "number", min: "1", step: "1", placeholder: "Team limit" });
  const status = h("div", { class: "field-status bad" });
  const submit = h("button", { class: "btn primary", type: "button" }, "Create key");
  submit.addEventListener("click", async () => {
    status.textContent = "";
    submit.disabled = true;
    try {
      const res = await apiJson("/admin/keys", {
        method: "POST", admin: true,
        body: { team: sel.value, name: name.value.trim() || "default", rpm: rpm.value ? parseInt(rpm.value, 10) : null },
      });
      dlg.close();
      secretDialog(res);
      if (S.consoleReload) S.consoleReload();
    } catch (e) {
      status.textContent = e.message;
      submit.disabled = false;
    }
  });
  const dlg = modal({
    title: "Create API key",
    body: [
      h("div", { class: "field" }, h("label", { class: "label" }, "Team"), sel, h("span", { class: "hint" }, "Spend and limits are tracked per team.")),
      h("div", { class: "field-row", style: { marginTop: "14px" } },
        h("div", { class: "field" }, h("label", { class: "label" }, "Name"), name),
        h("div", { class: "field" }, h("label", { class: "label" }, "Requests per minute"), rpm)),
      h("div", { style: { marginTop: "12px" } }, status),
    ],
    actions: [h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "Cancel"), submit],
  });
}
function secretDialog(k) {
  const dlg = modal({
    title: "Your new API key",
    body: [
      h("p", null, "Copy it now. Only a hash is stored, so it can't be shown again."),
      h("div", { class: "secret-box" }, h("span", null, k.key), copyButton(k.key)),
    ],
    actions: [
      h("button", { class: "btn", type: "button", onclick: () => {
        S.apiKey = k.key;
        store.set("apiKey", k.key);
        loadModels();
        dlg.close();
        toast("This browser now uses the new key");
        if (S.consoleReload) S.consoleReload();
      } }, "Use in this browser"),
      h("button", { class: "btn primary", type: "button", onclick: () => dlg.close() }, "Done"),
    ],
  });
}

/* ================================================================== settings */
function openSettings() {
  const apiIn = h("input", { class: "input", type: "password", autocomplete: "off", spellcheck: "false", "aria-label": "API key" });
  apiIn.value = S.apiKey;
  const adminIn = h("input", { class: "input", type: "password", autocomplete: "off", spellcheck: "false", placeholder: "Optional", "aria-label": "Admin key" });
  adminIn.value = S.adminKey;
  const apiStatus = h("div", { class: "field-status" }, "Used for chat. Create more under API keys.");
  const adminStatus = h("div", { class: "field-status" }, "Unlocks Overview, Providers and API keys.");
  const themeSeg = h("div", { class: "seg", role: "group", "aria-label": "Theme" }, [["system", "System"], ["light", "Light"], ["dark", "Dark"]].map(([v, label]) =>
    h("button", { type: "button", "aria-pressed": v === S.theme ? "true" : "false", onclick: e => {
      S.theme = v;
      store.set("theme", v);
      applyTheme();
      for (const b of themeSeg.children) b.setAttribute("aria-pressed", b === e.currentTarget ? "true" : "false");
    } }, label)));
  const setStatus = (el, kind, text) => {
    el.className = `field-status${kind ? ` ${kind}` : ""}`;
    el.replaceChildren(kind === "ok" ? ic("check", 14) : kind === "bad" ? ic("alertCircle", 14) : "", text);
  };
  const saveBtn = h("button", { class: "btn primary", type: "button" }, "Save");
  async function save() {
    saveBtn.disabled = true;
    const apiKey = apiIn.value.trim();
    const adminKey = adminIn.value.trim();
    let ok = true;
    setStatus(apiStatus, "", "Checking…");
    try { await apiJson("/v1/models", { key: apiKey }); setStatus(apiStatus, "ok", "Key works"); } catch (e) {
      if (e.status === 401) { ok = false; setStatus(apiStatus, "bad", apiKey ? "This key was rejected." : "An API key is required."); }
      else setStatus(apiStatus, "", `Couldn't verify: ${e.message}`);
    }
    if (adminKey) {
      setStatus(adminStatus, "", "Checking…");
      try { await apiJson("/admin/providers", { key: adminKey }); setStatus(adminStatus, "ok", "Admin access confirmed"); } catch (e) {
        if (e.status === 401) { ok = false; setStatus(adminStatus, "bad", "This admin key was rejected."); }
        else setStatus(adminStatus, "", `Couldn't verify: ${e.message}`);
      }
    }
    if (!ok) { saveBtn.disabled = false; return; }
    const apiChanged = apiKey !== S.apiKey;
    const adminChanged = adminKey !== S.adminKey;
    S.apiKey = apiKey;
    S.adminKey = adminKey;
    store.set("apiKey", apiKey);
    store.set("adminKey", adminKey);
    dlg.close();
    toast("Settings saved");
    if (apiChanged) loadModels();
    if (adminChanged) await loadRoutes();
    renderSidebar();
    if (S.view !== "chat") renderConsole(S.view);
    else updateComposer();
  }
  saveBtn.addEventListener("click", save);
  for (const input of [apiIn, adminIn]) input.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); save(); } });
  const count = S.convs.length;
  const dlg = modal({
    title: "Settings", wide: true,
    body: [
      h("div", { class: "modal-section" }, h("h3", null, "Connection"),
        h("div", { class: "field" }, h("label", { class: "label" }, "API key"), revealWrap(apiIn), apiStatus),
        h("div", { class: "field" }, h("label", { class: "label" }, "Admin key"), revealWrap(adminIn), adminStatus)),
      h("div", { class: "modal-section" }, h("h3", null, "Appearance"), themeSeg),
      h("div", { class: "modal-section" }, h("h3", null, "Keyboard shortcuts"), shortcutsList()),
      h("div", { class: "modal-section" }, h("h3", null, "Data"),
        h("div", { style: { display: "flex", alignItems: "center", gap: "12px" } },
          h("span", { class: "hint grow" }, count ? `${count} chat${count === 1 ? "" : "s"} saved in this browser` : "No chats saved"),
          count ? h("button", { class: "btn sm danger", type: "button", onclick: () => { dlg.close(); deleteAllChats(); } }, ic("trash", 14), "Delete all") : null)),
    ],
    actions: [h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "Cancel"), saveBtn],
  });
}
function shortcutsList() {
  const mod = isMac ? "⌘" : "Ctrl";
  const rows = [["Send", ["Enter"]], ["New line", ["Shift", "Enter"]], ["Stop generating", ["Esc"]], ["New chat", [mod, "Shift", "O"]], ["Focus the message box", ["/"]]];
  return h("dl", { class: "kv" }, rows.map(([label, keys]) => [
    h("dt", null, label),
    h("dd", null, h("span", { style: { display: "inline-flex", gap: "4px" } }, keys.map(k => h("kbd", null, k)))),
  ]));
}
async function deleteAllChats() {
  const ok = await confirmDialog({ title: "Delete all chats?", message: "Every conversation saved in this browser is removed. This can't be undone.", confirm: "Delete all", danger: true });
  if (!ok) return;
  if (S.busy) S.busy.controller.abort();
  S.convs = [];
  S.lastConvId = null;
  saveConvs();
  toast("All chats deleted");
  navigate("#/chat");
}

/* ================================================================== global events */
document.addEventListener("keydown", e => {
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.shiftKey && e.key.toLowerCase() === "o") { e.preventDefault(); newChat(); return; }
  if (e.key === "Escape") {
    if (openPop) { closePop(); return; }
    if (modals.length) { modals[modals.length - 1](); return; }
    if ($("#app").classList.contains("mobile-open")) { closeSidebarIfMobile(); return; }
    if (S.busy) { stopGeneration(); return; }
  }
  if (e.key === "/" && !mod && !e.altKey && S.view === "chat" && UI.input && !modals.length && !e.target.closest("input, textarea, select, [contenteditable]")) {
    e.preventDefault();
    UI.input.focus();
  }
});
document.addEventListener("click", async e => {
  const btn = e.target.closest("[data-copy-code]");
  if (!btn) return;
  const code = btn.closest(".codeblock").querySelector("code").textContent;
  if (await copyText(code)) {
    btn.innerHTML = `${icSvg("check", 13)}<span>Copied</span>`;
    setTimeout(() => { if (btn.isConnected) btn.innerHTML = `${icSvg("copy", 13)}<span>Copy</span>`; }, 1500);
  }
});
window.addEventListener("hashchange", route);
window.addEventListener("focus", () => pollHealth());

/* ================================================================== boot */
function init() {
  applyTheme();
  const app = $("#app");
  app.classList.toggle("collapsed", !!S.collapsed);
  $(".brand-mark").append(ic("logo", 16, 1.9));
  $("#collapse-btn").append(ic("sidebar", 18));
  $("#collapse-btn").addEventListener("click", closeSidebar);
  const newBtn = $("#new-chat");
  newBtn.append(ic("newChat", 16), h("span", null, "New chat"), h("kbd", null, isMac ? "⌘⇧O" : "Ctrl+Shift+O"));
  newBtn.addEventListener("click", newChat);
  $("#settings-btn").append(ic("settings", 18));
  $("#settings-btn").addEventListener("click", openSettings);
  $("#status").addEventListener("click", e => openStatus(e.currentTarget));
  $("#backdrop").addEventListener("click", closeSidebarIfMobile);
  window.matchMedia("(max-width: 820px)").addEventListener("change", () => app.classList.remove("mobile-open"));
  renderStatus();
  route();
  pollHealth();
  setInterval(pollHealth, 15000);
  loadModels();
  loadRoutes().then(() => { if (S.view === "chat") updateComposer(); });
}
init();
})();
