"use strict";
/* Budget tab: Revolut statements, pay cycles (10th to 9th), categories and budgets, recurring bills, goals.
 * Screens: Overview · Transactions · Review · Categories · Recurring · Goals · Import, all under one cycle bar.
 * Vanilla JS, no HTML strings: every server string goes through textContent or attributes.
 * The CSP blocks inline style attributes, so colours and sizes go through the CSSOM (el.style.setProperty / el.style.width)
 * and SVG attributes. api(path, {method, body}) must resolve to {status, ok, data}. Money is always integer cents. */

window.budgetTab = (() => {
  // ---------------------------------------------------------------- chart + money helpers (pure; exported as _t for tests)
  const SVGNS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs = {}, parent) {
    const el = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs)) if (v != null) el.setAttribute(k, String(v));
    if (parent) parent.appendChild(el);
    return el;
  }
  function niceMax(v) {                       // 0 -> 100 cents; else round up to 1/2/5 x 10^n
    if (v <= 0) return 100;
    const p = 10 ** Math.floor(Math.log10(v));
    return [1, 2, 5, 10].map((m) => m * p).find((x) => x >= v);
  }
  function fmtEur(cents, { sign = false } = {}) {
    const neg = cents < 0, c = Math.abs(cents);
    const s = (c % 100 === 0 ? (c / 100).toLocaleString("en-GB") : (c / 100).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
    return (neg ? "-" : sign && cents > 0 ? "+" : "") + "€" + s;
  }
  function cumulative(arr) { let t = 0; return arr.map((v) => (t += v)); }
  // axis: a tick step from niceMax and a top that is a whole number of steps (less dead space than niceMax alone)
  function axis(v) {
    if (!(v > 0)) return { step: 2500, top: 10000 };
    const step = niceMax(v / 4);
    return { step, top: Math.max(step, Math.ceil(v / step) * step) };
  }
  const fmtWhole = (c, o) => fmtEur(Math.round((c || 0) / 100) * 100, o);
  const fmt2 = (c) => (c < 0 ? "-" : "") + "€" + (Math.abs(c) / 100).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  function fmtShort(c) {
    const e = Math.abs(c) / 100, sg = c < 0 ? "-" : "";
    if (e >= 1000) return `${sg}€${(e / 1000).toFixed(e >= 10000 ? 0 : 1).replace(/\.0$/, "")}k`;
    return `${sg}€${Math.round(e)}`;
  }
  function fmtMoney(cents, currency) {
    if (!currency || currency === "EUR") return fmtEur(cents);
    return `${cents < 0 ? "-" : ""}${currency} ${(Math.abs(cents) / 100).toFixed(2)}`;
  }
  function parseEur(text) {
    let t = String(text == null ? "" : text).replace(/[€\s]/g, "");
    if (!t) return 0;
    if (/^\d+,\d{1,2}$/.test(t)) t = t.replace(",", ".");
    else t = t.replace(/,/g, "");
    if (!/^\d+(\.\d{1,2})?$/.test(t)) return NaN;
    return Math.round(parseFloat(t) * 100);
  }
  const toInput = (c) => (!c ? "" : c % 100 === 0 ? String(c / 100) : (c / 100).toFixed(2));

  // dates are ISO "YYYY-MM-DD" strings, handled in UTC so no timezone can shift a day
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const toD = (s) => { const [y, m, d] = String(s).slice(0, 10).split("-").map(Number); return new Date(Date.UTC(y, m - 1, d)); };
  const isoOf = (dt) => dt.toISOString().slice(0, 10);
  const addDays = (s, n) => isoOf(new Date(toD(s).getTime() + n * 864e5));
  const addMonths = (s, n) => { const d = toD(s); return isoOf(new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, d.getUTCDate()))); };
  const daysBetween = (a, b) => Math.round((toD(b) - toD(a)) / 864e5);
  function fmtDate(s, { year = false, dow = false } = {}) {
    if (!s) return "—";
    const d = toD(s);
    return `${dow ? DOW[d.getUTCDay()] + " " : ""}${d.getUTCDate()} ${MON[d.getUTCMonth()]}${year ? " " + d.getUTCFullYear() : ""}`;
  }
  const monthOf = (s) => MON[toD(s).getUTCMonth()];

  // ---------------------------------------------------------------- constants
  const BASE = "/api/budget";
  const CFG = (typeof window !== "undefined" && window.budgetTabConfig) || {};
  const SCREENS = [["overview", "Overview"], ["transactions", "Transactions"], ["review", "Review"], ["categories", "Categories"],
    ["recurring", "Recurring"], ["goals", "Goals"], ["import", "Import"]];
  const KINDS = {
    expense: ["Expense", "Counts as spending. Money coming back into it is a refund."],
    income: ["Income", "Pay and other money in. Never counted as spending."],
    transfer: ["Transfer", "Moves between your own accounts. Left out of every total."],
    savings: ["Savings", "Money put aside. Shown as “moved to savings”, not as spending."],
  };
  const CADENCE = { 7: "weekly", 14: "every 2 weeks", 30: "monthly", 91: "quarterly", 365: "yearly" };
  const RKIND = { bill: "Bill", subscription: "Subscription", other: "Other" };
  const MATCH = { merchant: "Merchant is", starts_with: "Starts with", contains: "Contains" };
  const ORIGIN = { learned: "learned", user: "added by you", legacy: "carried over" };
  const SWATCHES = ["#6ff7e0", "#8fd3ff", "#5b8def", "#a78bfa", "#c084fc", "#f0abfc", "#ff7d9d", "#ffb86b", "#ffd27a", "#7df0a6", "#34d399", "#94a3b8"];
  const EMOJI = ("🏠 💡 📶 🛒 🍜 🍽️ ☕ 🍷 🚆 🚕 🚲 ⛽ ✈️ 🎬 🎵 🎮 📚 🎨 🏋️ 💊 " +
    "❤️ ✂️ 👕 🛍️ 💻 📱 🎁 🐶 🧾 🔁 💶 🔄 🏦 🎯 🧰 🛋️ 🎓 🍼 🌱 •").split(" ");
  const OTHER_COLOUR = "#8490bd";

  // ---------------------------------------------------------------- environment
  const root = () => document.getElementById("view-budget-root");
  const raf = (fn) => (typeof requestAnimationFrame === "function" ? requestAnimationFrame(fn) : setTimeout(fn, 0));
  const mm = (q) => typeof matchMedia === "function" && !!matchMedia(q).matches;
  const reduced = () => mm("(prefers-reduced-motion: reduce)");
  const phone = () => mm("(max-width: 699px)");

  let api = null, active = false, ro = null, seq = 0, toastTimer = null, lastSummary = null, currentStart = null;
  let shellEl = null, layerEl = null, toastEl = null, popClose = null, sheetClose = null, txReload = null;
  const cache = new Map();
  const logoVer = {};
  const ui = {
    screen: "overview", cycle: null, open: new Set(), hidden: new Set(), compare: "",
    tx: { q: "", cat: "", day: "", all: false, rows: [], total: 0, open: new Set(), repeats: new Set() },
    imp: null, impErr: "", impBusy: false,
  };

  // ---------------------------------------------------------------- DOM helpers
  function h(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    if (attrs) for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k === "value") n.value = v;
      else if (k.startsWith("on") && typeof v === "function") n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? "" : String(v));
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) n.append(kid instanceof Node ? kid : String(kid));
    return n;
  }
  function S(tag, attrs, ...kids) {
    const n = svg(tag, attrs || {});
    for (const k of kids) if (k != null) n.append(k instanceof Node ? k : String(k));
    return n;
  }
  const okColour = (c) => typeof c === "string" && /^#[0-9a-fA-F]{6}$/.test(c);
  function tint(el, colour) { el.style.setProperty("--c", okColour(colour) ? colour : OTHER_COLOUR); return el; }
  const pct = (f) => `${(Math.max(0, Math.min(1, f)) * 100).toFixed(2)}%`;
  const safeId = (s) => String(s).replace(/[^A-Za-z0-9_-]/g, "_");
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
  const list = (d, ...keys) => {
    if (Array.isArray(d)) return d;
    for (const k of [...keys, "rows", "items"]) if (d && Array.isArray(d[k])) return d[k];
    return [];
  };
  function btn(label, onClick, { kind = "", cls = "", aria, type = "button", disabled } = {}) {
    return h("button", { type, class: `bt-btn${kind ? " bt-btn-" + kind : ""}${cls ? " " + cls : ""}`, "aria-label": aria, disabled, onclick: onClick }, label);
  }
  function iconBtn(glyph, aria, onClick, cls = "") {
    return h("button", { type: "button", class: `bt-icon-btn ${cls}`, "aria-label": aria, title: aria, onclick: onClick }, h("span", { "aria-hidden": "true", text: glyph }));
  }
  function logoSrc(id) { return CFG.logoSrc ? CFG.logoSrc(id) : `${BASE}/categories/${id}/logo?v=${logoVer[id] || 0}`; }
  function catIcon(c, size = "") {
    const box = tint(h("span", { class: `bt-ico${size ? " bt-ico-" + size : ""}`, "aria-hidden": "true" }), c && c.colour);
    if (c && c.has_logo && c.id != null) {
      const img = h("img", { src: logoSrc(c.id), alt: "", loading: "lazy", decoding: "async" });
      img.addEventListener("error", () => { img.remove(); box.textContent = (c.icon || "•"); });
      box.append(img);
    } else box.textContent = (c && c.icon) || "•";
    return box;
  }
  function dot(colour) { return tint(h("span", { class: "bt-dot", "aria-hidden": "true" }), colour); }
  function switchEl(label, on, onChange) {
    const b = h("button", { type: "button", class: "bt-switch", role: "switch", "aria-checked": String(!!on) },
      h("span", { class: "bt-switch-track", "aria-hidden": "true" }, h("span", { class: "bt-switch-knob" })),
      h("span", { class: "bt-switch-label", text: label }));
    b.addEventListener("click", () => { on = !on; b.setAttribute("aria-checked", String(on)); onChange(on); });
    return b;
  }
  function seg(opts, value, onChange, label, cls = "") {
    const g = h("div", { class: `bt-seg ${cls}`, role: "group", "aria-label": label });
    for (const [v, t] of opts) {
      g.append(h("button", { type: "button", class: "bt-seg-btn", "data-v": v, "aria-pressed": String(v === value), text: t,
        onclick: () => { for (const b of g.children) b.setAttribute("aria-pressed", String(b.dataset.v === v)); onChange(v); } }));
    }
    return g;
  }
  function field(label, control, help, id) {
    const fid = id || control.id || `bt-f-${Math.random().toString(36).slice(2, 8)}`;
    control.id = fid;
    return h("div", { class: "bt-field" }, h("label", { for: fid, class: "bt-label", text: label }), control, help ? h("p", { class: "bt-help", text: help }) : null);
  }
  function card(cls, ...kids) { return h("section", { class: `bt-card ${cls || ""}` }, ...kids); }
  function cardHead(title, ...extra) {
    return h("div", { class: "bt-card-head" }, h("h2", { class: "bt-card-title", text: title }), ...extra);
  }
  function skel(n = 3) {
    const w = h("div", { class: "bt-skel", "aria-busy": "true", "aria-label": "Loading" });
    for (let i = 0; i < n; i++) w.append(h("span", { class: `bt-skel-bar bt-skel-${i % 3}` }));
    return w;
  }
  function screenHead(eyebrow, big, sub, extra) {
    const bigEl = h("p", { class: "bt-big" }, big || "");
    const subEl = h("p", { class: "bt-sub" }, sub || "");
    const el = h("header", { class: "bt-head" }, h("div", { class: "bt-head-main" }, h("h1", { class: "bt-k", id: "bt-screen-title", text: eyebrow }), bigEl, subEl), extra || null);
    return { el, bigEl, subEl };
  }
  function errorCard(e, retry) {
    return card("bt-error", h("p", { class: "bt-err-title", text: "That didn't load." }),
      h("p", { class: "bt-muted", text: (e && e.message) || String(e) }),
      btn("Try again", retry || (() => render()), { kind: "primary" }));
  }

  // ---------------------------------------------------------------- API + cache
  async function call(path, opts) {
    if (!api) throw new Error("The budget isn't connected yet.");
    let r;
    try { r = await api(BASE + path, opts); }
    catch (e) {
      if (e && /auth/i.test(String(e.name || e.message))) throw e;
      throw new Error("Couldn't reach the server. Check the connection and try again.");
    }
    const d = (r && r.data) || {};
    if (!r || !r.ok || d.ok === false) {
      const msg = typeof d.error === "string" ? d.error : typeof d.detail === "string" ? d.detail : `Something went wrong (HTTP ${r ? r.status : "?"}).`;
      const e = new Error(msg); e.status = r ? r.status : 0; throw e;
    }
    return d;
  }
  async function get(path) {
    if (cache.has(path)) return cache.get(path);
    const p = call(path);
    cache.set(path, p);
    try { return await p; } catch (e) { cache.delete(path); throw e; }
  }
  function invalidate() { cache.clear(); }
  async function send(method, path, body) {
    const d = await call(path, body === undefined ? { method } : { method, body });
    invalidate();
    return d;
  }
  const sumPath = () => (ui.cycle ? `/summary?cycle=${ui.cycle}` : "/summary");
  async function summary() {
    const s = await get(sumPath());
    lastSummary = s;
    if (s.cycle && s.cycle.is_current) currentStart = s.cycle.start;
    return s;
  }
  const catalog = () => get("/catalog?archived=1");
  function catIndex(cat) {
    const m = new Map();
    for (const g of cat.groups || []) for (const c of g.categories || []) m.set(c.id, { ...c, group: g });
    for (const c of cat.ungrouped || []) m.set(c.id, { ...c, group: null });
    return m;
  }
  const liveGroups = (cat) => (cat.groups || []).filter((g) => !g.archived);
  function pickable(cat, filter) {
    const keep = (c) => !c.archived && (!filter || filter(c));
    return [...liveGroups(cat).map((g) => ({ g, cats: (g.categories || []).filter(keep) })),
      { g: null, cats: (cat.ungrouped || []).filter(keep) }].filter((x) => x.cats.length);
  }
  function catSelect(cat, value, { all = false, none = false, filter, empty } = {}) {
    const sel = h("select", { class: "bt-select" });
    if (all) sel.append(h("option", { value: "", text: "All categories" }));
    if (empty) sel.append(h("option", { value: "", text: empty }));
    if (none) sel.append(h("option", { value: "none", text: "Uncategorised" }));
    for (const { g, cats } of pickable(cat, filter)) {
      const og = h("optgroup", { label: g ? g.name : "Ungrouped" });
      for (const c of cats) og.append(h("option", { value: String(c.id), text: `${c.icon ? c.icon + " " : ""}${c.name}` }));
      sel.append(og);
    }
    sel.value = value == null ? "" : String(value);
    return sel;
  }

  // ---------------------------------------------------------------- shell
  function render() {
    const r = root();
    if (!r || !api) return;
    closePop(false);
    if (ro) ro.disconnect();
    if (!layerEl) layerEl = h("div", { class: "bt-layer" });
    if (!toastEl) toastEl = h("div", { class: "bt-toast", role: "status", "aria-live": "polite" });
    const cyclebar = h("div", { class: "bt-cyclebar", id: "bt-cyclebar" }, h("span", { class: "bt-cycle-wait", text: "Loading cycle…" }));
    const main = h("section", { class: "bt-main", id: "bt-main", role: "tabpanel", "aria-labelledby": `bt-tab-${ui.screen}`, tabindex: "-1" });
    shellEl = h("div", { class: "bt-shell" }, h("div", { class: "bt-top" }, navEl(), cyclebar), main);
    r.replaceChildren(shellEl, layerEl, toastEl);
    r.classList.add("bt-root");
    const mine = ++seq;
    fillCycleBar(cyclebar, mine);
    main.append(skel(4));
    Promise.resolve().then(() => SCREEN_FN[ui.screen](main, mine)).catch((e) => {
      if (mine !== seq) return;
      main.replaceChildren(errorCard(e));
    });
  }
  function go(screen, opts = {}) {
    ui.screen = screen;
    setHash();
    render();
    if (opts.focusMain) raf(() => { const m = document.getElementById("bt-main"); if (m) m.focus({ preventScroll: false }); });
  }
  function setHash() {
    try {
      if (typeof location !== "undefined" && /^#budget(\/|$)/.test(location.hash || "#budget")) {
        history.replaceState(null, "", ui.screen === "overview" ? "#budget" : `#budget/${ui.screen}`);
      }
    } catch { /* file:// or embedded */ }
  }
  function navEl() {
    const nav = h("div", { class: "bt-nav", role: "tablist", "aria-label": "Budget screens" });
    SCREENS.forEach(([key, label]) => {
      const on = key === ui.screen;
      const b = h("button", { type: "button", role: "tab", id: `bt-tab-${key}`, class: "bt-nav-btn", "aria-selected": String(on),
        "aria-controls": "bt-main", tabindex: on ? "0" : "-1", onclick: () => { if (ui.screen !== key) { go(key); raf(() => { const t = document.getElementById(`bt-tab-${key}`); if (t) t.focus(); }); } } },
      label, key === "review" ? h("span", { class: "bt-badge-n", id: "bt-review-badge", hidden: true }) : null);
      nav.append(b);
    });
    nav.addEventListener("keydown", (e) => {
      const keys = SCREENS.map((x) => x[0]);
      let i = keys.indexOf(ui.screen);
      if (e.key === "ArrowRight") i = (i + 1) % keys.length;
      else if (e.key === "ArrowLeft") i = (i - 1 + keys.length) % keys.length;
      else if (e.key === "Home") i = 0;
      else if (e.key === "End") i = keys.length - 1;
      else return;
      e.preventDefault();
      go(keys[i]);
      raf(() => { const t = document.getElementById(`bt-tab-${keys[i]}`); if (t) { t.focus(); t.scrollIntoView({ block: "nearest", inline: "nearest" }); } });
    });
    raf(() => { const t = document.getElementById(`bt-tab-${ui.screen}`); if (t && t.scrollIntoView && phone()) t.scrollIntoView({ block: "nearest", inline: "center" }); });
    return nav;
  }
  async function fillCycleBar(bar, mine) {
    let s;
    try { s = await summary(); } catch { if (mine === seq) bar.replaceChildren(); return; }
    if (mine !== seq) return;
    const c = s.cycle;
    const badge = document.getElementById("bt-review-badge");
    const unc = (s.totals && s.totals.uncategorized_count) || 0;
    if (badge) { badge.hidden = !unc; badge.textContent = String(unc); badge.setAttribute("aria-label", `${unc} need a category`); }
    const cycles = (s.cycles || []).slice();
    if (!cycles.some((x) => x.start === c.start)) cycles.push({ start: c.start, label: c.label });
    cycles.sort((a, b) => (a.start < b.start ? -1 : 1));
    const sel = h("select", { class: "bt-select bt-cycle-select", "aria-label": "Pay cycle" });
    for (const x of cycles) sel.append(h("option", { value: x.start, text: x.label }));
    sel.value = c.start;
    sel.addEventListener("change", () => setCycle(sel.value));
    const prev = iconBtn("‹", "Previous cycle", () => s.prev && setCycle(s.prev.start), "bt-cycle-step");
    prev.disabled = !s.prev;
    const next = iconBtn("›", "Next cycle", () => setCycle(addMonths(c.start, 1)), "bt-cycle-step");
    next.disabled = !!c.is_current;
    const meta = h("span", { class: "bt-cycle-meta" }, !c.is_current ? (c.start > (currentStart || c.start) ? "Future cycle" : "Past cycle") : c.day ? `Day ${c.day} of ${c.days}` : "No data in this cycle yet");
    const kids = [h("div", { class: "bt-cycle-nav" }, prev, sel, next), meta];
    if (!c.is_current) kids.push(btn("This cycle", () => setCycle(null), { kind: "ghost", cls: "bt-btn-sm" }));
    if (c.partial && c.coverage_until) {
      const coverage = h("p", { class: "bt-partial" }, h("span", { "aria-hidden": "true", text: "◔ " }), `Data up to ${fmtDate(c.coverage_until)}`);
      if (root().dataset.demo !== "true") coverage.append(" — ",
        h("button", { type: "button", class: "bt-link", onclick: () => go("import"), text: "import a newer statement" }));
      kids.push(coverage);
    }
    bar.replaceChildren(...kids);
  }
  function setCycle(start) {
    ui.cycle = start && start !== currentStart ? start : null;
    ui.tx.day = "";
    render();
    raf(() => { const sel = document.querySelector("#view-budget-root .bt-cycle-select"); if (sel) sel.focus(); });
  }

  // ---------------------------------------------------------------- overlays: sheet, popover, toast
  function toast(text) {
    if (!toastEl) return;
    toastEl.textContent = text;
    toastEl.classList.add("bt-toast-on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("bt-toast-on"), 4800);
  }
  const FOCUSABLE = "button:not([disabled]), [href], input:not([disabled]):not([type=hidden]), select:not([disabled]), textarea, [tabindex]:not([tabindex='-1'])";
  function openSheet(title, build, { cls = "" } = {}) {
    closeSheet(false);
    closePop(false);
    const before = document.activeElement;
    const tid = "bt-sheet-title";
    const scrim = h("div", { class: "bt-scrim" });
    const body = h("div", { class: "bt-sheet-body" });
    const foot = h("div", { class: "bt-sheet-foot" });
    const titleEl = h("h2", { class: "bt-sheet-title", id: tid, text: title });
    const panel = h("div", { class: `bt-sheet ${cls}`, role: "dialog", "aria-modal": "true", "aria-labelledby": tid },
      h("div", { class: "bt-sheet-head" }, titleEl, iconBtn("✕", "Close", () => close(), "bt-sheet-x")), body, foot);
    function close(restore = true) {
      if (!panel.isConnected) return;
      scrim.remove(); panel.remove();
      sheetClose = null;
      closePop(false);
      if (restore && before && before.isConnected && before.focus) before.focus();
    }
    scrim.addEventListener("click", () => close());
    panel.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); close(); return; }
      if (e.key !== "Tab") return;
      const f = [...panel.querySelectorAll(FOCUSABLE)].filter((x) => x.offsetParent !== null || x === document.activeElement);
      if (!f.length) return;
      if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
    });
    layerEl.append(scrim, panel);
    sheetClose = close;
    const api2 = { body, foot, close, setTitle: (t) => { titleEl.textContent = t; } };
    Promise.resolve().then(() => build(body, foot, close, api2)).then(() => {
      raf(() => {
        const first = body.querySelector("[data-autofocus]") || body.querySelector("input, select, textarea") || panel.querySelector(".bt-sheet-x");
        if (first && panel.isConnected) first.focus();
      });
    }).catch((e) => body.replaceChildren(h("p", { class: "bt-err", role: "alert", text: e.message || String(e) })));
    return close;
  }
  function closeSheet(restore = true) { if (sheetClose) sheetClose(restore); }
  function closePop(restore = true) { if (popClose) popClose(restore); }

  // Category picker: a popover beside its anchor (a bottom sheet on phones). Type to filter, arrows + Enter to choose.
  function openPicker(o) {
    closePop(false);
    catalog().then((cat) => { if (active) buildPicker(cat, o); }).catch((e) => toast(e.message));
  }
  function buildPicker(cat, o) {
    const groups = pickable(cat, o.filter);
    const lid = "bt-pick-list";
    const input = h("input", { class: "bt-input", type: "search", placeholder: "Find a category", "aria-label": "Find a category",
      role: "combobox", "aria-expanded": "true", "aria-controls": lid, "aria-autocomplete": "list", autocomplete: "off" });
    const ul = h("ul", { class: "bt-pick-list", role: "listbox", id: lid, "aria-label": "Categories" });
    let justOne = false, matches = [], act = 0;
    function setAct(i) {
      act = Math.max(0, Math.min(i, matches.length - 1));
      ul.querySelectorAll(".bt-pick-opt").forEach((li, k) => { li.setAttribute("aria-selected", String(k === act)); });
      const cur = ul.querySelector(`#bt-opt-${act}`);
      if (cur) { input.setAttribute("aria-activedescendant", cur.id); if (cur.scrollIntoView) cur.scrollIntoView({ block: "nearest" }); }
      else input.removeAttribute("aria-activedescendant");
    }
    function fill() {
      const q = input.value.trim().toLowerCase();
      ul.replaceChildren(); matches = [];
      for (const { g, cats } of groups) {
        const hit = cats.filter((c) => !q || c.name.toLowerCase().includes(q) || (g && g.name.toLowerCase().includes(q)));
        if (!hit.length) continue;
        ul.append(h("li", { class: "bt-pick-group", role: "presentation", text: g ? g.name : "Ungrouped" }));
        for (const c of hit) {
          const i = matches.length;
          matches.push(c);
          ul.append(h("li", { class: "bt-pick-opt", role: "option", id: `bt-opt-${i}`, "aria-selected": "false",
            onclick: () => pick(c), onpointermove: () => { if (act !== i) setAct(i); } },
          catIcon(c, "sm"), h("span", { class: "bt-pick-name", text: c.name }),
          c.kind && c.kind !== "expense" ? h("span", { class: "bt-kind", text: KINDS[c.kind][0] }) : null,
          c.id === o.current ? h("span", { class: "bt-pick-cur", text: "current" }) : null));
        }
      }
      if (!matches.length) ul.append(h("li", { class: "bt-pick-empty", role: "presentation", text: "No category matches. Add one on the Categories screen." }));
      setAct(0);
    }
    function pick(c) { close(false); o.onPick(c, !justOne); }
    input.addEventListener("input", fill);
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") { e.preventDefault(); setAct(act + 1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); setAct(act - 1); }
      else if (e.key === "Enter") { e.preventDefault(); if (matches[act]) pick(matches[act]); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    });
    const pop = h("div", { class: "bt-pop", role: "dialog", "aria-label": o.title || "Choose a category" },
      h("div", { class: "bt-pop-head" }, h("p", { class: "bt-pop-title", text: o.title || "Choose a category" }), iconBtn("✕", "Close", () => close(), "bt-pop-x")),
      input, ul);
    if (o.remember) {
      pop.append(h("div", { class: "bt-pop-foot" }, switchEl("Just this one", false, (v) => { justOne = v; }),
        h("p", { class: "bt-help", text: o.merchant ? `Off: also files other ${o.merchant} payments and remembers it.` : "Off: remembers this merchant for next time." })));
    }
    if (o.extra && o.extra.length) pop.append(h("div", { class: "bt-pop-extra" }, ...o.extra.map((x) => btn(x.label, () => { close(false); x.fn(); }, { kind: "ghost", cls: "bt-btn-sm" }))));
    const scrim = h("div", { class: "bt-scrim bt-scrim-pop" });
    const sheetMode = phone() || !o.anchor;
    if (sheetMode) pop.classList.add("bt-pop-sheet");
    function outside(e) { if (!pop.contains(e.target) && !(o.anchor && o.anchor.contains(e.target))) close(false); }
    function close(restore = true) {
      if (!pop.isConnected) return;
      pop.remove(); scrim.remove();
      document.removeEventListener("pointerdown", outside, true);
      popClose = null;
      if (restore && o.anchor && o.anchor.isConnected) o.anchor.focus();
    }
    if (sheetMode) { scrim.addEventListener("click", () => close()); layerEl.append(scrim); }
    layerEl.append(pop);
    popClose = close;
    fill();
    if (!sheetMode) {
      const r = o.anchor.getBoundingClientRect();
      const pw = Math.min(340, window.innerWidth - 16);
      const left = Math.max(8, Math.min(r.left, window.innerWidth - pw - 8));
      pop.style.left = `${left}px`;
      pop.style.width = `${pw}px`;
      const ph = pop.offsetHeight || 420;
      const below = r.bottom + 6;
      pop.style.top = `${below + ph > window.innerHeight - 8 ? Math.max(8, r.top - ph - 6) : below}px`;
    }
    setTimeout(() => document.addEventListener("pointerdown", outside, true), 0);
    raf(() => input.focus());
  }

  // ---------------------------------------------------------------- charts
  const charts = new Set();
  function chartBox(cls, draw) {
    const box = h("div", { class: `bt-chart ${cls || ""}` });
    box._draw = draw;
    charts.add(box);
    if (!ro && typeof ResizeObserver === "function") {
      ro = new ResizeObserver((entries) => {
        for (const e of entries) {
          const b = e.target, w = Math.round(b.clientWidth);
          if (w && w !== b._w) { b._w = w; raf(() => { if (b.isConnected) b._draw(b, Math.round(b.clientWidth) || w); }); }
        }
      });
    }
    if (ro) ro.observe(box);
    else raf(() => draw(box, box.clientWidth || 600));
    return box;
  }
  // Shared hover/keyboard behaviour: pointer or arrow keys pick an index, Enter/click activates it.
  function interact(box, svgEl, n, pick, show, activate, start) {
    const tip = h("div", { class: "bt-tip", "aria-hidden": "true", hidden: true });
    const sr = h("div", { class: "bt-sr", "aria-live": "polite" });
    box.append(tip, sr);
    let idx = -1;
    function set(i, viaKey) {
      if (!(n > 0)) return;
      idx = Math.max(0, Math.min(n - 1, i));
      const r = show(idx);
      if (!r) { tip.hidden = true; return; }
      tip.replaceChildren(...r.lines.map((l, k) => h("div", { class: k ? "bt-tip-l" : "bt-tip-h", text: l })));
      tip.hidden = false;
      const W = box.clientWidth;
      const tw = tip.offsetWidth || 160;
      tip.style.left = `${Math.max(tw / 2 + 2, Math.min(W - tw / 2 - 2, r.x))}px`;
      tip.style.top = `${Math.max(r.y, 4)}px`;
      if (viaKey) sr.textContent = r.lines.join(". ");
    }
    function off() { tip.hidden = true; show(-1); }
    const xAt = (e) => e.clientX - svgEl.getBoundingClientRect().left;
    svgEl.addEventListener("pointermove", (e) => set(pick(xAt(e))));
    svgEl.addEventListener("pointerdown", (e) => set(pick(xAt(e))));
    svgEl.addEventListener("pointerleave", () => { if (document.activeElement !== svgEl) off(); });
    if (activate) svgEl.addEventListener("click", (e) => activate(pick(xAt(e))));
    svgEl.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight") set(idx + 1, true);
      else if (e.key === "ArrowLeft") set(idx - 1, true);
      else if (e.key === "Home") set(0, true);
      else if (e.key === "End") set(n - 1, true);
      else if ((e.key === "Enter" || e.key === " ") && activate && idx >= 0) activate(idx);
      else return;
      e.preventDefault();
    });
    svgEl.addEventListener("focus", () => set(idx < 0 ? (start != null && start >= 0 ? start : n - 1) : idx, true));
    svgEl.addEventListener("blur", off);
  }
  function yGrid(g, W, P, top, step, sy) {
    for (let v = 0; v <= top + 1; v += step) {
      const y = sy(v);
      g.append(S("line", { x1: P.l, x2: W - P.r, y1: y, y2: y, class: v === 0 ? "bt-axis" : "bt-grid" }));
      g.append(S("text", { x: P.l - 6, y: y + 3.5, class: "bt-tick", "text-anchor": "end" }, fmtShort(v)));
    }
  }
  let gid = 0;

  // Chart A: cumulative spend this cycle vs last, with the budget as a line
  function drawCumulative(box, W, s) {
    const H = W < 520 ? 200 : 250, P = { l: 46, r: 12, t: 18, b: 26 };
    const c = s.cycle, daily = s.daily || {};
    const shown = c.is_current || c.partial ? c.day : c.days;
    const a = cumulative((daily.this || []).slice(0, shown));
    const b = cumulative(daily.prev || []);
    const n = Math.max(c.days, b.length, 2);
    const budget = (s.totals && s.totals.budgeted) || 0;
    const { top, step } = axis(Math.max(0, ...a, ...b, budget));
    const iw = W - P.l - P.r, ih = H - P.t - P.b;
    const sx = (i) => P.l + (i / (n - 1)) * iw;
    const sy = (v) => P.t + (1 - Math.max(v, 0) / top) * ih;
    const id = `bt-g${++gid}`;
    const last = a.length ? a[a.length - 1] : 0;
    const svgEl = S("svg", { class: "bt-svg", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0",
      "aria-label": `Spending so far: ${fmtEur(last)} by day ${a.length}; last cycle ${fmtEur(b[Math.max(a.length - 1, 0)] || 0)} by the same day${budget ? `; budget ${fmtEur(budget)}` : ""}. Use arrow keys for each day.` });
    const defs = S("defs", {}, S("linearGradient", { id, x1: 0, y1: 0, x2: 0, y2: 1 },
      S("stop", { offset: "0", class: "bt-stop-a" }), S("stop", { offset: "1", class: "bt-stop-b" })));
    svgEl.append(defs);
    const g = S("g");
    yGrid(g, W, P, top, step, sy);
    const marks = [0, Math.round((n - 1) / 2), n - 1];
    for (const i of marks) g.append(S("text", { x: sx(i), y: H - 8, class: "bt-tick", "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle" }, fmtDate(addDays(c.start, i))));
    if (budget > 0) {
      g.append(S("line", { x1: P.l, x2: W - P.r, y1: sy(budget), y2: sy(budget), class: "bt-ln-budget" }));
      g.append(S("text", { x: W - P.r, y: sy(budget) - 6, class: "bt-tick bt-tick-budget", "text-anchor": "end" }, `Budget ${fmtWhole(budget)}`));
    }
    const path = (arr) => arr.map((v, i) => `${i ? "L" : "M"}${sx(i).toFixed(1)} ${sy(v).toFixed(1)}`).join(" ");
    if (b.length > 1) g.append(S("path", { d: path(b), class: "bt-ln-prev" }));
    if (a.length > 1) {
      g.append(S("path", { d: `${path(a)} L${sx(a.length - 1).toFixed(1)} ${sy(0)} L${sx(0)} ${sy(0)} Z`, fill: `url(#${id})`, class: "bt-area" }));
      g.append(S("path", { d: path(a), class: "bt-ln-this" }));
    }
    if (a.length) g.append(S("circle", { cx: sx(a.length - 1), cy: sy(last), r: 4, class: "bt-dot-this" }));
    const guide = S("line", { y1: P.t, y2: H - P.b, class: "bt-guide", visibility: "hidden" });
    const d1 = S("circle", { r: 4, class: "bt-dot-this", visibility: "hidden" });
    const d2 = S("circle", { r: 3.5, class: "bt-dot-prev", visibility: "hidden" });
    g.append(guide, d2, d1);
    svgEl.append(g);
    box.replaceChildren(svgEl);
    interact(box, svgEl, n, (x) => Math.round(((x - P.l) / iw) * (n - 1)), (i) => {
      const vis = i >= 0 ? "visible" : "hidden";
      guide.setAttribute("visibility", vis);
      if (i < 0) { d1.setAttribute("visibility", "hidden"); d2.setAttribute("visibility", "hidden"); return null; }
      const x = sx(i);
      guide.setAttribute("x1", x); guide.setAttribute("x2", x);
      d1.setAttribute("visibility", i < a.length ? "visible" : "hidden");
      d2.setAttribute("visibility", i < b.length ? "visible" : "hidden");
      if (i < a.length) { d1.setAttribute("cx", x); d1.setAttribute("cy", sy(a[i])); }
      if (i < b.length) { d2.setAttribute("cx", x); d2.setAttribute("cy", sy(b[i])); }
      return { x, y: sy(Math.max(a[i] || 0, b[i] || 0)) - 12, lines: [`Day ${i + 1} · ${fmtDate(addDays(c.start, i), { dow: true })}`,
        `This cycle: ${i < a.length ? fmtEur(a[i]) : "no data yet"}`, `Last cycle: ${i < b.length ? fmtEur(b[i]) : "—"}`] };
    }, null, a.length - 1);
  }

  // Chart B: spend per day; tap a day for its payments
  function drawDaily(box, W, s) {
    const H = W < 520 ? 160 : 180, P = { l: 46, r: 10, t: 20, b: 24 };
    const c = s.cycle, n = c.days;
    const shown = c.is_current || c.partial ? c.day : c.days;
    const vals = ((s.daily && s.daily.this) || []).slice(0, shown);
    const maxV = Math.max(0, ...vals), minV = Math.min(0, ...vals);
    // one huge day (rent) would flatten every other bar: clip outliers at the top and label them instead
    const pos = vals.filter((v) => v > 0).sort((a, b) => a - b);
    let cap = maxV;
    if (pos.length >= 5) { const p85 = pos[Math.floor(pos.length * 0.85)]; if (maxV > p85 * 4) cap = p85 * 2.2; }
    const ax = axis(cap);
    const negRoom = minV < 0 ? Math.min(-minV, ax.top * 0.4) : 0;
    const bottom = negRoom ? -ax.step * Math.ceil(negRoom / ax.step) : 0;
    const iw = W - P.l - P.r, ih = H - P.t - P.b, band = iw / n, bw = Math.max(2, Math.min(18, band * 0.68));
    const sy = (v) => P.t + ((ax.top - Math.max(bottom, Math.min(ax.top, v))) / (ax.top - bottom)) * ih;
    const svgEl = S("svg", { class: "bt-svg bt-svg-click", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0",
      "aria-label": `Spending per day, ${vals.length} days so far, highest ${fmtEur(maxV)}. Arrow keys move between days, Enter shows that day's payments.` });
    const g = S("g");
    yGrid(g, W, P, ax.top, ax.step, sy);
    const bars = [];
    for (let i = 0; i < n; i++) {
      const x = P.l + i * band + (band - bw) / 2;
      if (i < vals.length) {
        const v = vals[i], y0 = sy(0), y1 = sy(v);
        const clipped = v > ax.top || v < bottom;
        const r = S("rect", { x: x.toFixed(1), y: Math.min(y0, y1).toFixed(1), width: bw.toFixed(1), height: Math.max(v ? 2 : 0, Math.abs(y1 - y0)).toFixed(1), rx: Math.min(3, bw / 3), class: v < 0 ? "bt-bar bt-bar-neg" : "bt-bar" });
        g.append(r); bars.push(r);
        if (clipped) {
          const yb = v > 0 ? y1 + 6 : y1 - 8;
          g.append(S("path", { d: `M${x - 1} ${yb + 2} l${bw + 2} -3 M${x - 1} ${yb + 5} l${bw + 2} -3`, class: "bt-break" }));
          if (v > 0) g.append(S("text", { x: x + bw / 2, y: P.t - 6, class: "bt-tick bt-tick-val", "text-anchor": i < 2 ? "start" : "middle" }, fmtShort(v)));
        }
      } else {
        g.append(S("rect", { x: x.toFixed(1), y: sy(0) - 2, width: bw.toFixed(1), height: 2, rx: 1, class: "bt-bar-future" }));
        bars.push(null);
      }
    }
    const perDay = (s.totals && s.totals.budgeted) ? Math.round(s.totals.budgeted / n) : 0;
    if (perDay > 0 && perDay < ax.top) {
      g.append(S("line", { x1: P.l, x2: W - P.r, y1: sy(perDay), y2: sy(perDay), class: "bt-ln-budget" }));
      g.append(S("text", { x: W - P.r, y: sy(perDay) - 5, class: "bt-tick bt-tick-budget", "text-anchor": "end" }, `${fmtWhole(perDay)}/day budget`));
    }
    for (let i = 0; i < n; i += 7) g.append(S("text", { x: P.l + i * band + band / 2, y: H - 8, class: "bt-tick", "text-anchor": i === 0 ? "start" : "middle" }, fmtDate(addDays(c.start, i))));
    svgEl.append(g);
    box.replaceChildren(svgEl);
    let lit = null;
    interact(box, svgEl, n, (x) => Math.floor((x - P.l) / band), (i) => {
      if (lit) lit.classList.remove("bt-bar-on");
      lit = null;
      if (i < 0) return null;
      if (bars[i]) { lit = bars[i]; lit.classList.add("bt-bar-on"); }
      const v = vals[i], day = addDays(c.start, i);
      const lines = i < vals.length ? [fmtDate(day, { dow: true }), v < 0 ? `${fmtEur(-v)} back (refunds)` : `${fmtEur(v)} spent`, v ? "Click for the payments" : "No spending"]
        : [fmtDate(day, { dow: true }), "No data yet"];
      return { x: P.l + i * band + band / 2, y: (i < vals.length ? Math.min(sy(v), sy(0)) : sy(0)) - 10, lines };
    }, (i) => {
      if (i < 0 || i >= vals.length) return;
      ui.tx.day = addDays(c.start, i); ui.tx.q = ""; ui.tx.cat = ""; ui.tx.all = false;
      go("transactions", { focusMain: true });
    }, vals.length - 1);
  }

  // Chart C (and the category sheet): one bar per cycle, stacked by series when given
  function drawCycles(box, W, cycles, o) {
    const H = o.height || (W < 520 ? 190 : 220), P = { l: 46, r: 10, t: 24, b: 26 };
    const n = cycles.length;
    if (!n) { box.replaceChildren(h("p", { class: "bt-muted bt-empty-chart", text: "No history yet." })); return; }
    const series = o.series;      // [{key, name, colour}] or null for a single colour
    const totalOf = (cy) => (series ? series.reduce((a, sr) => a + Math.max(0, (cy.by_group || {})[sr.key] || 0), 0) : Math.max(0, cy.spent || 0));
    const totals = cycles.map(totalOf);
    const { top, step } = axis(Math.max(0, ...totals, ...cycles.map((cy) => (o.showBudget === false ? 0 : cy.budget || 0))));
    const iw = W - P.l - P.r, ih = H - P.t - P.b, band = iw / n, bw = Math.max(10, Math.min(58, band * 0.56));
    const sy = (v) => P.t + (1 - v / top) * ih;
    const svgEl = S("svg", { class: "bt-svg bt-svg-click", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0",
      "aria-label": `${o.label || "Spending"} per cycle: ${cycles.map((cy, i) => `${cy.label} ${fmtWhole(totals[i])}`).join(", ")}.` });
    const g = S("g");
    yGrid(g, W, P, top, step, sy);
    const cols = [];
    cycles.forEach((cy, i) => {
      const x = P.l + i * band + (band - bw) / 2;
      const col = S("g", { class: cy.partial ? "bt-col bt-col-partial" : "bt-col" });
      let acc = 0;
      if (series) {
        for (const sr of series) {
          const v = Math.max(0, (cy.by_group || {})[sr.key] || 0);
          if (!v) continue;
          const y1 = sy(acc + v), y0 = sy(acc);
          col.append(S("rect", { x: x.toFixed(1), y: y1.toFixed(1), width: bw.toFixed(1), height: Math.max(1, y0 - y1).toFixed(1), fill: okColour(sr.colour) ? sr.colour : OTHER_COLOUR, class: "bt-seg-rect" }));
          acc += v;
        }
      } else {
        const v = totals[i];
        col.append(S("rect", { x: x.toFixed(1), y: sy(v).toFixed(1), width: bw.toFixed(1), height: Math.max(v ? 1 : 0, sy(0) - sy(v)).toFixed(1), rx: 3, fill: okColour(o.colour) ? o.colour : null, class: okColour(o.colour) ? "bt-seg-rect" : "bt-bar" }));
      }
      if (o.showBudget !== false && cy.budget > 0) col.append(S("line", { x1: x - 5, x2: x + bw + 5, y1: sy(cy.budget), y2: sy(cy.budget), class: "bt-ln-budget bt-ln-tick" }));
      col.append(S("text", { x: x + bw / 2, y: sy(totals[i]) - 6, class: "bt-tick bt-tick-val", "text-anchor": "middle" }, fmtShort(totals[i]) + (cy.partial ? "*" : "")));
      col.append(S("text", { x: x + bw / 2, y: H - 8, class: "bt-tick", "text-anchor": "middle" }, monthOf(cy.start)));
      g.append(col); cols.push(col);
    });
    svgEl.append(g);
    const notes = cycles.some((cy) => cy.partial) ? h("p", { class: "bt-chart-note", text: "* so far: this cycle isn't over or the data stops early." }) : null;
    box.replaceChildren(svgEl);
    if (notes) box.append(notes);
    interact(box, svgEl, n, (x) => Math.floor((x - P.l) / band), (i) => {
      cols.forEach((cl, k) => cl.classList.toggle("bt-col-dim", i >= 0 && k !== i));
      if (i < 0) return null;
      const cy = cycles[i];
      const lines = [cy.label, `${fmtEur(totals[i])} spent${cy.budget ? ` of ${fmtWhole(cy.budget)} budget` : ""}${cy.partial ? " (so far)" : ""}`];
      if (series) {
        const top3 = series.map((sr) => [sr.name, (cy.by_group || {})[sr.key] || 0]).filter((x) => x[1] > 0).sort((a, b) => b[1] - a[1]).slice(0, 4);
        for (const [nm, v] of top3) lines.push(`${nm}: ${fmtWhole(v)}`);
      }
      return { x: P.l + i * band + band / 2, y: sy(totals[i]) - 14, lines };
    }, o.onPick ? (i) => o.onPick(cycles[i]) : null);
  }

  // ---------------------------------------------------------------- shared rows
  function meter(spent, budget, scale, colour) {
    const m = tint(h("div", { class: "bt-meter", "aria-hidden": "true" }), colour);
    const max = Math.max(scale || 0, spent, budget, 1);
    const within = budget > 0 ? Math.min(spent, budget) : spent;
    const fill = h("span", { class: "bt-meter-fill" });
    fill.style.width = pct(Math.max(within, 0) / max);
    m.append(fill);
    if (budget > 0 && spent > budget) {
      const o = h("span", { class: "bt-meter-over" });
      o.style.left = pct(budget / max); o.style.width = pct((spent - budget) / max);
      m.append(o);
    }
    if (budget > 0 && budget < max) { const mk = h("span", { class: "bt-meter-mark" }); mk.style.left = pct(budget / max); m.append(mk); }
    return m;
  }
  function deltaEl(spent, prev, current) {
    if (prev == null || (!prev && !spent)) return null;
    const d = spent - prev, when = current ? "than this point last cycle" : "than last cycle";
    if (Math.abs(d) < 100) return h("span", { class: "bt-delta", text: `= about the same ${when.replace("than", "as")}` });
    return h("span", { class: `bt-delta ${d > 0 ? "bt-delta-up" : "bt-delta-down"}` }, h("span", { "aria-hidden": "true", text: d > 0 ? "▲ " : "▼ " }), `${fmtWhole(Math.abs(d))} ${d > 0 ? "more" : "less"} ${when}`);
  }
  function carriedEl(c) {
    const ci = c.carried_in || 0;
    if (!ci) return null;
    return h("span", { class: `bt-carry ${ci < 0 ? "bt-carry-neg" : ""}`, text: ci > 0 ? `+${fmtWhole(ci)} rolled over` : `−${fmtWhole(-ci)} from last cycle` });
  }
  function statusEl(spent, budget) {
    if (!(budget > 0)) return h("span", { class: "bt-muted", text: "no budget" });
    if (spent > budget) return h("span", { class: "bt-over" }, h("span", { "aria-hidden": "true", text: "! " }), `over by ${fmtWhole(spent - budget)}`);
    return h("span", { class: "bt-left", text: `${fmtWhole(budget - spent)} left` });
  }
  function spendRow(o) {
    const amount = o.budget > 0 ? [h("b", { text: fmtWhole(o.spent) }), h("span", { class: "bt-of", text: ` of ${fmtWhole(o.budget)}` })]
      : [h("b", { text: fmtWhole(o.spent) }), h("span", { class: "bt-of", text: " spent" })];
    const foot = h("span", { class: "bt-row-foot" }, statusEl(o.spent, o.budget), deltaEl(o.spent, o.prev, o.current), o.carry || null);
    const attrs = { type: "button", class: `bt-row ${o.sub ? "bt-row-sub" : ""}`, onclick: o.onClick, id: o.id };
    if (o.expanded != null) { attrs["aria-expanded"] = String(o.expanded); attrs["aria-controls"] = o.controls; }
    return h("button", attrs,
      h("span", { class: "bt-row-top" }, o.icon, h("span", { class: "bt-row-name" }, h("span", { class: "bt-row-label", text: o.name }),
        o.count != null ? h("span", { class: "bt-row-count", text: plural(o.count, "payment") }) : null),
      h("span", { class: "bt-row-amt" }, ...amount),
      o.expanded != null ? h("span", { class: "bt-chev", "aria-hidden": "true", text: "›" }) : h("span", { class: "bt-chev bt-chev-go", "aria-hidden": "true", text: "›" })),
      meter(o.spent, o.budget, o.scale, o.colour), foot);
  }

  // ================================================================ OVERVIEW
  async function screenOverview(el, mine) {
    const s = await summary();
    if (mine !== seq) return;
    const t = s.totals || {}, c = s.cycle;
    el.replaceChildren();
    if (!c.coverage_until && !t.spent && !(s.groups || []).length) {
      el.append(card("bt-welcome", h("p", { class: "bt-k", text: "Budget" }), h("p", { class: "bt-big", text: "Let's get your spending in." }),
        h("p", { class: "bt-sub", text: "Import a Revolut statement (CSV) and every payment lands here, sorted into your categories." }),
        btn("Import a statement", () => go("import"), { kind: "primary" })));
      return;
    }
    const grid = h("div", { class: "bt-ov" });
    if (s.uncategorized && s.uncategorized.count > 0) {
      grid.append(h("button", { type: "button", class: "bt-banner", onclick: () => go("review", { focusMain: true }) },
        h("span", { class: "bt-banner-ico", "aria-hidden": "true", text: "?" }),
        h("span", { class: "bt-banner-text" }, h("b", { text: `${plural(s.uncategorized.count, "payment")} ${s.uncategorized.count === 1 ? "needs" : "need"} a category` }),
          h("span", { class: "bt-muted", text: ` · ${fmtWhole(s.uncategorized.spent || 0)} not in any budget yet` })),
        h("span", { class: "bt-banner-go", "aria-hidden": "true", text: "→" })));
    }
    grid.append(heroCard(s), cumulativeCard(s), groupsCard(s), upcomingCard(s), dailyCard(s), goalsStrip(s), compareCard(s, mine));
    el.append(grid);
  }
  function heroCard(s) {
    const t = s.totals || {}, c = s.cycle;
    const hasPlan = !!(t.budgeted || t.planned || t.carried_in);
    const left = t.days_left != null ? t.days_left : c.is_current ? Math.max(c.days - c.day, 0) : 0;
    const payday = addDays(c.end, 1);
    const kids = [];
    if (hasPlan && c.is_current) {
      const safe = t.safe_to_spend || 0;
      kids.push(h("p", { class: "bt-k", id: "bt-hero-k", text: `Budget left before payday · ${fmtDate(payday)}` }));
      kids.push(safe >= 0 ? h("p", { class: "bt-hero-num" }, fmtWhole(safe))
        : h("p", { class: "bt-hero-num bt-hero-neg" }, h("span", { class: "bt-hero-word", text: "Over by " }), fmtWhole(-safe)));
      const parts = [];
      if (left > 0 && safe > 0) parts.push(`${fmtWhole(t.per_day || 0)}/day for ${plural(left, "day")}`);
      if (t.bills_due) {
        const unb = t.bills_due_unbudgeted;
        parts.push(unb ? `after reserving ${fmtWhole(unb)} for bills outside budgets` : "bills still due are already budgeted");
      }
      if (parts.length) kids.push(h("p", { class: "bt-hero-line", text: parts.join(" · ") }));
    } else if (hasPlan) {
      const lft = t.left || 0;
      kids.push(h("p", { class: "bt-k", id: "bt-hero-k", text: "Budget left in this cycle" }));
      kids.push(lft >= 0 ? h("p", { class: "bt-hero-num" }, fmtWhole(lft)) : h("p", { class: "bt-hero-num bt-hero-neg" }, h("span", { class: "bt-hero-word", text: "Over by " }), fmtWhole(-lft)));
    } else {
      kids.push(h("p", { class: "bt-k", id: "bt-hero-k", text: c.is_current ? "Spent this cycle" : "Spent in this cycle" }));
      kids.push(h("p", { class: "bt-hero-num" }, fmtWhole(t.spent || 0)));
      const prev = t.spent_prev_same_day || 0;
      if (prev > 0) {
        const p = Math.round(((t.spent - prev) / prev) * 100);
        kids.push(h("p", { class: "bt-hero-line" }, h("span", { "aria-hidden": "true", text: p >= 0 ? "▲ " : "▼ " }), `${Math.abs(p)}% ${p >= 0 ? "more" : "less"} than the same point last cycle`));
      }
      kids.push(btn("Set a budget", () => go("categories"), { kind: "ghost", cls: "bt-btn-sm bt-hero-cta" }));
    }
    if (hasPlan) {
      const rollover = t.carried_in ? ` (${fmtEur(t.carried_in, { sign: true })} rollover)` : "";
      kids.push(h("p", { class: "bt-hero-line", text: `Budgeted categories: ${fmtEur(t.spent_budgeted)} spent of ${fmtEur(t.budgeted)} available${rollover}.` }),
        h("p", { class: "bt-hero-line", text: `${fmtEur(t.spent)} total spent, including ${fmtEur(t.spent_unbudgeted)} outside budgets.` }),
        h("p", { class: "bt-hero-line", text: "Outside spending includes uncategorised payments and does not reduce your remaining budget. This is not a bank balance." }));
    }
    if (t.budgeted > 0) {
      const box = h("div", { class: "bt-hero-meter" });
      const m = meter(t.spent_budgeted, t.budgeted, 0, null);
      m.classList.add("bt-meter-hero");
      if (c.is_current) { const pace = h("span", { class: "bt-meter-pace" }); pace.style.left = pct(c.day / c.days); m.append(pace); }
      box.append(m, h("p", { class: "bt-hero-meter-l" }, h("span", { text: `${Math.round((t.spent_budgeted / t.budgeted) * 100)}% of budget used` }),
        c.is_current && c.day ? h("span", { text: `day ${c.day} of ${c.days}` }) : null));
      kids.push(box);
    }
    const stats = h("dl", { class: "bt-stats" });
    const stat = (k, v, sub) => stats.append(h("div", { class: "bt-stat" }, h("dt", { text: k }), h("dd", {}, v, sub ? h("small", { text: sub }) : null)));
    if (hasPlan && (t.spent_prev_same_day || 0) > 0) {
      const d = (t.spent || 0) - t.spent_prev_same_day;
      stat("Total vs last cycle", `${d >= 0 ? "▲" : "▼"} ${fmtWhole(Math.abs(d))}`, d >= 0 ? "more by now" : "less by now");
    }
    stat("Income", fmtWhole(t.income || 0), t.income_planned ? `of ${fmtWhole(t.income_planned)} planned` : null);
    stat("Moved to savings", fmtWhole(t.saved || 0), (t.saved || 0) < 0 ? "taken out" : null);
    kids.push(stats);
    return h("section", { class: "bt-card bt-hero", "aria-labelledby": "bt-hero-k" }, ...kids);
  }
  function legendLine(items) {
    return h("ul", { class: "bt-legend-static" }, ...items.map(([cls, label]) => h("li", {}, h("span", { class: `bt-key ${cls}`, "aria-hidden": "true" }), label)));
  }
  function cumulativeCard(s) {
    const items = [["bt-key-this", "This cycle"], ["bt-key-prev", "Last cycle"]];
    if (s.totals && s.totals.budgeted) items.push(["bt-key-budget", "Budget"]);
    return card("bt-cum", cardHead("All spending so far", legendLine(items)), chartBox("bt-chart-cum", (b, w) => drawCumulative(b, w, s)));
  }
  function dailyCard(s) {
    return card("bt-daily", cardHead("Day by day", h("span", { class: "bt-card-meta", text: "Tap a day for its payments" })), chartBox("bt-chart-daily", (b, w) => drawDaily(b, w, s)));
  }
  function groupsCard(s) {
    const c = s.cycle, current = !!c.is_current;
    const groups = (s.groups || []).map((g) => ({ ...g, categories: (g.categories || []).filter((x) => !x.kind || x.kind === "expense") }));
    if ((s.ungrouped || []).length) {
      const cats = s.ungrouped.filter((x) => !x.kind || x.kind === "expense");
      if (cats.length) {
        const sum = (k) => cats.reduce((a, x) => a + (x[k] || 0), 0);
        groups.push({ id: "other", name: "Ungrouped", colour: OTHER_COLOUR, icon: "•", spent: sum("spent"), budget: sum("budget"), prev_same_day: sum("prev_same_day"), prev_full: sum("prev_full"), categories: cats });
      }
    }
    const shown = groups.filter((g) => g.spent || g.budget || g.prev_same_day);
    const scale = Math.max(1, ...shown.map((g) => Math.max(g.spent || 0, g.budget || 0)));
    const ul = h("ul", { class: "bt-rows" });
    shown.forEach((g) => {
      const key = String(g.id), open = ui.open.has(key), lid = `bt-grp-${safeId(key)}`;
      const sub = h("ul", { class: "bt-rows bt-rows-sub", id: lid, hidden: !open });
      const cscale = Math.max(1, ...g.categories.map((x) => Math.max(x.spent || 0, x.budget || 0)));
      for (const cat of g.categories) {
        sub.append(h("li", {}, spendRow({ sub: true, icon: catIcon(cat), name: cat.name, colour: cat.colour, spent: cat.spent || 0, budget: cat.budget || 0,
          prev: cat.prev_same_day, current, count: cat.count, scale: cscale, carry: carriedEl(cat), id: `bt-cat-row-${cat.id}`, onClick: () => openCategory(cat, s) })));
      }
      if (!g.categories.length) sub.append(h("li", { class: "bt-muted bt-pad", text: "Nothing spent here yet." }));
      const row = spendRow({ icon: catIcon(g), name: g.name, colour: g.colour, spent: g.spent || 0, budget: g.budget || 0, prev: g.prev_same_day, current, scale,
        expanded: open, controls: lid, id: `bt-grp-row-${safeId(key)}`,
        onClick: (e) => { const b = e.currentTarget; const now = !ui.open.has(key); if (now) ui.open.add(key); else ui.open.delete(key); b.setAttribute("aria-expanded", String(now)); sub.hidden = !now; } });
      ul.append(h("li", { class: "bt-group" }, row, sub));
    });
    if (s.uncategorized && s.uncategorized.count) {
      ul.append(h("li", { class: "bt-group" }, h("button", { type: "button", class: "bt-row bt-row-unc", onclick: () => go("review", { focusMain: true }) },
        h("span", { class: "bt-row-top" }, h("span", { class: "bt-ico bt-ico-unc", "aria-hidden": "true", text: "?" }),
          h("span", { class: "bt-row-name" }, h("span", { class: "bt-row-label", text: "Uncategorised" }), h("span", { class: "bt-row-count", text: plural(s.uncategorized.count, "payment") })),
          h("span", { class: "bt-row-amt" }, h("b", { text: fmtWhole(s.uncategorized.spent || 0) }), h("span", { class: "bt-of", text: " spent" })),
          h("span", { class: "bt-chev bt-chev-go", "aria-hidden": "true", text: "›" })),
        h("span", { class: "bt-row-foot" }, h("span", { class: "bt-link-text", text: "Give them a category →" })))));
    }
    if (!shown.length && !(s.uncategorized && s.uncategorized.count)) ul.append(h("li", { class: "bt-muted bt-pad", text: "No spending in this cycle yet." }));
    return card("bt-groups", cardHead("Where it went", h("span", { class: "bt-card-meta", text: current ? "vs the same day last cycle" : "vs the cycle before" })), ul);
  }
  function upcomingCard(s) {
    const items = (s.upcoming || []).slice().sort((a, b) => (a.next_due < b.next_due ? -1 : 1));
    const total = items.reduce((a, x) => a + (x.typical_cents || 0), 0);
    const ul = h("ul", { class: "bt-list" });
    const from = s.cycle.coverage_until || s.cycle.start;
    for (const x of items) {
      const inDays = daysBetween(from, x.next_due);
      ul.append(h("li", { class: "bt-up" },
        h("span", { class: "bt-up-date" }, h("b", { text: String(toD(x.next_due).getUTCDate()) }), h("small", { text: monthOf(x.next_due) })),
        h("span", { class: "bt-up-main" }, h("span", { class: "bt-up-label", text: x.label }),
          h("small", { class: "bt-muted", text: `${RKIND[x.kind] || "Payment"} · ${inDays <= 0 ? "due now" : inDays === 1 ? "tomorrow" : `in ${inDays} days`}` })),
        h("span", { class: "bt-up-amt", text: `${x.varies ? "about " : ""}${fmtEur(x.typical_cents || 0)}` })));
    }
    if (!items.length) ul.append(h("li", { class: "bt-muted bt-pad", text: "Nothing else due before payday." }));
    return card("bt-upcoming", cardHead("Before payday", items.length ? h("span", { class: "bt-card-meta", text: `${fmtWhole(total)} still due` }) : null), ul,
      h("button", { type: "button", class: "bt-link bt-card-link", onclick: () => go("recurring"), text: "Recurring payments →" }));
  }
  function goalLine(g) {
    if (g.done) return { tone: "ok", word: "Done", text: `Reached${g.saved_cents > g.target_cents ? ` · ${fmtWhole(g.saved_cents - g.target_cents)} over` : ""}` };
    if (g.target_date && g.per_cycle_needed != null) {
      const need = g.per_cycle_needed || 0, got = g.this_cycle_cents || 0;
      const tail = g.on_track ? " (on track)" : ` (behind by ${fmtWhole(Math.max(need - got, 0))})`;
      return { tone: g.on_track ? "ok" : "warn", word: g.on_track ? "On track" : "Behind",
        text: `${fmtWhole(need)} a cycle to reach it by ${fmtDate(g.target_date, { year: true })} · this cycle ${fmtWhole(got)}${tail}` };
    }
    return { tone: "", word: "No deadline", text: `This cycle ${fmtWhole(g.this_cycle_cents || 0, { sign: true })} · no target date` };
  }
  function goalBar(g) {
    const m = tint(h("div", { class: "bt-meter bt-meter-goal", "aria-hidden": "true" }), g.colour);
    const f = h("span", { class: "bt-meter-fill" });
    f.style.width = pct((g.saved_cents || 0) / Math.max(g.target_cents || 1, 1));
    m.append(f);
    return m;
  }
  function goalsStrip(s) {
    const goals = (s.goals || []).filter((g) => !g.archived);
    const wrap = h("div", { class: "bt-goal-strip" });
    for (const g of goals) {
      const l = goalLine(g);
      wrap.append(h("button", { type: "button", class: "bt-goal-mini", onclick: () => go("goals") },
        h("span", { class: "bt-goal-mini-top" }, catIcon(g, "sm"), h("span", { class: "bt-goal-mini-name", text: g.name }), h("span", { class: `bt-chip-word bt-tone-${l.tone}`, text: l.word })),
        goalBar(g), h("span", { class: "bt-goal-mini-amt" }, h("b", { text: fmtWhole(g.saved_cents || 0) }), ` of ${fmtWhole(g.target_cents)}`)));
    }
    if (!goals.length) wrap.append(h("p", { class: "bt-muted", text: "No savings goals yet." }));
    return card("bt-goals-card", cardHead("Goals", h("button", { type: "button", class: "bt-link", onclick: () => go("goals"), text: goals.length ? "All goals →" : "Add a goal →" })), wrap);
  }
  function compareCard(s, mine) {
    const body = h("div", { class: "bt-compare-body" }, skel(2));
    const sel = h("select", { class: "bt-select bt-select-sm", "aria-label": "Show cycles for" });
    const legend = h("div", { class: "bt-legend", role: "group", "aria-label": "Show or hide groups" });
    const el = card("bt-compare", cardHead("Last 6 cycles", sel), legend, body);
    (async () => {
      const cat = await catalog();
      if (mine !== seq) return;
      sel.append(h("option", { value: "", text: "All groups" }));
      for (const { g, cats } of pickable(cat, (c) => c.kind === "expense")) {
        const og = h("optgroup", { label: g ? g.name : "Ungrouped" });
        for (const c of cats) og.append(h("option", { value: String(c.id), text: c.name }));
        sel.append(og);
      }
      sel.value = ui.compare;
      if (sel.value !== ui.compare) { ui.compare = ""; sel.value = ""; }
      sel.addEventListener("change", () => { ui.compare = sel.value; draw(); });
      const idx = catIndex(cat);
      async function draw() {
        body.replaceChildren(skel(2));
        legend.replaceChildren();
        const q = ui.compare ? `/trends?n=6&category=${ui.compare}` : "/trends?n=6";
        let d;
        try { d = await get(q); } catch (e) { body.replaceChildren(h("p", { class: "bt-err", text: e.message })); return; }
        if (mine !== seq) return;
        const cycles = list(d, "cycles");
        const pick = (cy) => setCycle(cy.start);
        if (ui.compare) {
          const c = idx.get(Number(ui.compare)) || {};
          legend.hidden = true;
          body.replaceChildren(chartBox("bt-chart-cmp", (b, w) => drawCycles(b, w, cycles, { colour: c.colour, label: c.name, onPick: pick })));
          return;
        }
        legend.hidden = false;
        const order = (s.groups || []).map((g) => ({ key: String(g.id), name: g.name, colour: g.colour }));
        const known = new Set(order.map((x) => x.key));
        const extra = new Set();
        for (const cy of cycles) for (const k of Object.keys(cy.by_group || {})) if (!known.has(k)) extra.add(k);
        for (const k of extra) {
          const g = (cat.groups || []).find((x) => String(x.id) === k);
          const nm = g ? g.name : k === "uncategorized" ? "Uncategorised" : k === "ungrouped" || k === "null" || k === "" ? "Ungrouped" : "Other";
          order.push({ key: k, name: nm, colour: g ? g.colour : k === "uncategorized" ? "#5d6690" : OTHER_COLOUR });
        }
        const visible = () => order.filter((x) => !ui.hidden.has(x.key));
        const box = chartBox("bt-chart-cmp", (b, w) => drawCycles(b, w, cycles, { series: visible(), label: "Spending", onPick: pick }));
        for (const sr of order) {
          const on = !ui.hidden.has(sr.key);
          legend.append(h("button", { type: "button", class: "bt-legend-btn", "aria-pressed": String(on),
            onclick: (e) => { const b = e.currentTarget; if (ui.hidden.has(sr.key)) ui.hidden.delete(sr.key); else ui.hidden.add(sr.key); b.setAttribute("aria-pressed", String(!ui.hidden.has(sr.key))); box._draw(box, box.clientWidth); } },
          dot(sr.colour), sr.name));
        }
        body.replaceChildren(box);
      }
      draw();
    })().catch((e) => body.replaceChildren(h("p", { class: "bt-err", text: e.message })));
    return el;
  }

  // Category sheet: 6-cycle bars, budget vs spent, top merchants and the cycle's payments
  function openCategory(cat, s) {
    openSheet(cat.name, async (body) => {
      const head = h("div", { class: "bt-cs-head" }, catIcon(cat, "lg"), h("div", {},
        h("p", { class: "bt-cs-num" }, h("b", { text: fmtWhole(cat.spent || 0) }), cat.budget ? ` of ${fmtWhole(cat.budget)}` : " spent"),
        h("p", { class: "bt-row-foot" }, statusEl(cat.spent || 0, cat.budget || 0), carriedEl(cat))));
      const m = meter(cat.spent || 0, cat.budget || 0, 0, cat.colour);
      const chartWrap = h("div", { class: "bt-cs-chart" }, skel(2));
      const merch = h("div", { class: "bt-cs-merch" }, skel(2));
      const txs = h("div", { class: "bt-cs-tx" });
      const editB = btn("Edit category", async () => { const cg = await catalog(); const c2 = catIndex(cg).get(cat.id); closeSheet(false); openCategoryEditor(c2 || cat, cg); }, { kind: "ghost", cls: "bt-btn-sm" });
      const allB = btn("Open in Transactions", () => { closeSheet(false); ui.tx.cat = String(cat.id); ui.tx.q = ""; ui.tx.day = ""; ui.tx.all = false; go("transactions", { focusMain: true }); }, { kind: "ghost", cls: "bt-btn-sm" });
      body.append(head, m, h("h3", { class: "bt-h3", text: "Last 6 cycles" }), chartWrap, h("h3", { class: "bt-h3", text: "Top merchants this cycle" }), merch,
        h("h3", { class: "bt-h3", text: "Payments this cycle" }), txs, h("div", { class: "bt-row-actions" }, allB, editB));
      const [tr, tx] = await Promise.all([get(`/trends?n=6&category=${cat.id}`), get(`/transactions?cycle=${s.cycle.start}&category=${cat.id}&limit=200&offset=0`)]);
      chartWrap.replaceChildren(chartBox("bt-chart-cat", (b, w) => drawCycles(b, w, list(tr, "cycles"), { colour: cat.colour, label: cat.name, height: 170 })));
      const rows = list(tx, "rows");
      const by = new Map();
      for (const r of rows) { const k = r.description; const v = by.get(k) || { n: 0, out: 0 }; v.n++; v.out -= (r.amount_cents - (r.fee_cents || 0)); by.set(k, v); }
      const top = [...by.entries()].sort((a, b) => b[1].out - a[1].out).slice(0, 5);
      const mx = Math.max(1, ...top.map((x) => x[1].out));
      merch.replaceChildren(...(top.length ? top.map(([name, v]) => {
        const bar = tint(h("span", { class: "bt-hbar" }), cat.colour);
        const f = h("span", {}); f.style.width = pct(Math.max(v.out, 0) / mx); bar.append(f);
        return h("div", { class: "bt-merch" }, h("span", { class: "bt-merch-name", text: name }), h("span", { class: "bt-merch-amt", text: `${fmtWhole(v.out)} · ${plural(v.n, "payment")}` }), bar);
      }) : [h("p", { class: "bt-muted", text: "No payments in this cycle." })]));
      txs.replaceChildren(h("ul", { class: "bt-mini-tx" }, ...rows.slice(0, 30).map((r) => h("li", {},
        h("span", { class: "bt-mini-date", text: fmtDate(r.date) }), h("span", { class: "bt-mini-desc", text: r.description }), amountEl(r, cat)))));
      if (rows.length > 30) txs.append(h("p", { class: "bt-muted", text: `and ${rows.length - 30} more` }));
    }, { cls: "bt-sheet-cat" });
  }

  // ================================================================ TRANSACTIONS
  function amountEl(t, c) {
    let amt = t.amount_cents || 0;
    if (!amt && t.fee_cents) amt = -t.fee_cents;              // fee-only rows (e.g. a plan fee) are money out
    if (amt < 0) return h("span", { class: "bt-amt bt-amt-out", text: fmtMoney(amt, t.currency) });
    const word = !c ? "in" : c.kind === "expense" ? "refund" : c.kind === "income" ? "income" : "in";
    return h("span", { class: "bt-amt bt-amt-in" }, `${t.currency && t.currency !== "EUR" ? fmtMoney(amt, t.currency).replace(/^/, "+") : fmtEur(amt, { sign: true })} `, h("small", { text: word }));
  }
  async function screenTransactions(el, mine) {
    const [s, cat] = await Promise.all([summary(), catalog()]);
    if (mine !== seq) return;
    const idx = catIndex(cat);
    const hd = screenHead("Transactions", "", "");
    const q = h("input", { class: "bt-input bt-search", type: "search", id: "bt-q", placeholder: "Search payments", "aria-label": "Search payments", autocomplete: "off", value: ui.tx.q });
    let timer = null;
    q.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => { ui.tx.q = q.value.trim(); reload(); }, 260); });
    const sel = catSelect(cat, ui.tx.cat, { all: true, none: true });
    sel.id = "bt-cat"; sel.setAttribute("aria-label", "Filter by category");
    sel.addEventListener("change", () => { ui.tx.cat = sel.value; reload(); });
    const scope = seg([["cycle", "This cycle"], ["all", "All time"]], ui.tx.all ? "all" : "cycle", (v) => { ui.tx.all = v === "all"; reload(); }, "Date range");
    const tools = h("div", { class: "bt-toolbar" }, q, sel, scope);
    if (ui.tx.day) {
      tools.append(h("button", { type: "button", class: "bt-filter-chip", "aria-label": `Showing ${fmtDate(ui.tx.day, { dow: true })} only. Remove the day filter`,
        onclick: () => { ui.tx.day = ""; render(); } }, fmtDate(ui.tx.day, { dow: true }), h("span", { "aria-hidden": "true", text: " ✕" })));
    }
    const listEl = h("div", { class: "bt-txlist" }, skel(6));
    const moreEl = h("div", { class: "bt-more" });
    el.replaceChildren(hd.el, tools, listEl, moreEl);
    const pathFor = (offset, limit) => {
      const p = new URLSearchParams();
      if (!ui.tx.all || ui.tx.day) p.set("cycle", s.cycle.start);
      if (ui.tx.q) p.set("q", ui.tx.q);
      if (ui.tx.cat === "none") p.set("uncategorized", "1"); else if (ui.tx.cat) p.set("category", ui.tx.cat);
      if (ui.tx.day) p.set("day", ui.tx.day);
      p.set("limit", String(limit)); p.set("offset", String(offset));
      return `/transactions?${p}`;
    };
    async function reload(keepFocusId) {
      const want = Math.min(200, Math.max(100, ui.tx.rows.length && keepFocusId ? ui.tx.rows.length : 100));
      let d;
      try { d = await call(pathFor(0, want)); } catch (e) { listEl.replaceChildren(errorCard(e, () => reload())); return; }
      if (mine !== seq) return;
      ui.tx.rows = list(d, "rows"); ui.tx.total = d.total != null ? d.total : ui.tx.rows.length;
      draw(keepFocusId);
    }
    async function more() {
      let d;
      try { d = await call(pathFor(ui.tx.rows.length, 100)); } catch (e) { toast(e.message); return; }
      if (mine !== seq) return;
      const firstNew = list(d, "rows")[0];
      ui.tx.rows = ui.tx.rows.concat(list(d, "rows"));
      ui.tx.total = d.total != null ? d.total : ui.tx.rows.length;
      draw(firstNew ? `bt-tx-main-${safeId(firstNew.id)}` : null);
    }
    function draw(focusId) {
      const rows = ui.tx.rows;
      const counted = rows.filter((r) => r.counted !== false);
      const out = counted.reduce((a, r) => a + (r.amount_cents < 0 ? -(r.amount_cents - (r.fee_cents || 0)) : 0), 0);
      const inn = counted.reduce((a, r) => a + (r.amount_cents > 0 ? r.amount_cents : 0), 0);
      hd.bigEl.textContent = plural(ui.tx.total, "payment");
      hd.subEl.textContent = rows.length >= ui.tx.total ? `${fmtWhole(out)} out · ${fmtWhole(inn)} in${ui.tx.all && !ui.tx.day ? " · all time" : ` · ${s.cycle.label}`}`
        : `Showing the newest ${rows.length}`;
      const frag = [];
      let day = null, ul = null;
      for (const t of rows) {
        if (t.date !== day) {
          day = t.date;
          const dayRows = rows.filter((r) => r.date === day && r.counted !== false);
          const dayOut = dayRows.reduce((a, r) => a + (r.amount_cents < 0 ? -(r.amount_cents - (r.fee_cents || 0)) : 0), 0);
          ul = h("ul", { class: "bt-txday-list" });
          frag.push(h("section", { class: "bt-txday", "aria-label": fmtDate(day, { dow: true, year: true }) },
            h("h3", { class: "bt-txday-head" }, h("span", { text: fmtDate(day, { dow: true }) }), dayOut ? h("span", { class: "bt-muted", text: `${fmtWhole(dayOut)} out` }) : null), ul));
        }
        ul.append(txRow(t, idx, reload));
      }
      if (!rows.length) frag.push(card("bt-empty", h("p", { text: ui.tx.q || ui.tx.cat || ui.tx.day ? "No payments match these filters." : "No payments in this cycle yet." }),
        ui.tx.q || ui.tx.cat || ui.tx.day ? btn("Clear filters", () => { ui.tx.q = ""; ui.tx.cat = ""; ui.tx.day = ""; render(); }, { kind: "ghost" }) : btn("Import a statement", () => go("import"), { kind: "primary" })));
      listEl.replaceChildren(...frag);
      moreEl.replaceChildren();
      if (rows.length < ui.tx.total) moreEl.append(btn(`Show ${Math.min(100, ui.tx.total - rows.length)} more`, more, { kind: "ghost" }), h("span", { class: "bt-muted", text: `${rows.length} of ${ui.tx.total}` }));
      if (focusId) raf(() => { const f = document.getElementById(focusId); if (f) f.focus(); });
    }
    txReload = reload;
    ui.tx.rows = [];
    reload();
  }
  function txRow(t, idx, reload) {
    const sid = safeId(t.id);
    const c = t.category_id != null ? idx.get(t.category_id) : null;
    const isSplit = Array.isArray(t.split) && t.split.length > 0;
    const open = ui.tx.open.has(t.id);
    const panelId = `bt-tx-panel-${sid}`;
    const li = h("li", { class: `bt-tx${open ? " bt-tx-open" : ""}${t.counted === false ? " bt-tx-nc" : ""}` });
    const toggle = () => { if (ui.tx.open.has(t.id)) ui.tx.open.delete(t.id); else ui.tx.open.add(t.id); li.replaceWith(txRow(t, idx, reload)); raf(() => { const b = document.getElementById(`bt-tx-main-${sid}`); if (b) b.focus(); }); };
    const ico = isSplit ? h("span", { class: "bt-ico bt-ico-split", "aria-hidden": "true", text: "÷" }) : c ? catIcon(c) : h("span", { class: "bt-ico bt-ico-unc", "aria-hidden": "true", text: "?" });
    const mainB = h("button", { type: "button", class: "bt-tx-main", id: `bt-tx-main-${sid}`, "aria-expanded": String(open), "aria-controls": panelId, onclick: toggle },
      h("span", { class: "bt-tx-desc", text: t.description }));
    let pill;
    if (isSplit) {
      pill = h("button", { type: "button", class: "bt-pill bt-pill-split", id: `bt-pill-${sid}`, "aria-expanded": String(open), "aria-controls": panelId, onclick: toggle },
        `Split · ${plural(t.split.length, "category", "categories")}`);
    } else {
      pill = h("button", { type: "button", class: `bt-pill${c ? "" : " bt-pill-empty"}`, id: `bt-pill-${sid}`, "aria-haspopup": "dialog",
        "aria-label": c ? `Category: ${c.name}. Change` : "No category yet. Choose one" }, c ? dot(c.colour) : null, c ? c.name : "Choose category", h("span", { class: "bt-pill-caret", "aria-hidden": "true", text: "▾" }));
      pill.addEventListener("click", () => openPicker({ anchor: pill, current: t.category_id, remember: true, merchant: t.description, title: `File “${t.description}”`,
        extra: [{ label: "Split…", fn: () => openSplit(t, idx, reload) }],
        onPick: (cc, remember) => fileTx(t, cc, remember, reload) }));
    }
    const tags = h("span", { class: "bt-tags" });
    if (!isSplit && c && t.category_source === "rule") tags.append(h("span", { class: "bt-tag", title: "Filed automatically by a remembered merchant or rule", text: "auto" }));
    if (t.state && t.state !== "COMPLETED") tags.append(h("span", { class: "bt-tag bt-tag-warn", text: t.state.toLowerCase() }));
    if (t.counted === false) tags.append(h("span", { class: "bt-tag", text: "not in totals" }));
    if (t.fee_cents) tags.append(h("span", { class: "bt-tag", text: `fee ${fmtEur(t.fee_cents)}` }));
    if (t.note) tags.append(h("span", { class: "bt-tag bt-tag-note", text: `“${t.note.length > 40 ? t.note.slice(0, 40) + "…" : t.note}”` }));
    li.append(ico, mainB, amountEl(t, c), h("div", { class: "bt-tx-meta" }, pill, tags));
    if (open) li.append(txPanel(t, idx, reload, panelId, c, isSplit));
    return li;
  }
  function txPanel(t, idx, reload, panelId, c, isSplit) {
    const p = h("div", { class: "bt-tx-panel", id: panelId });
    const typ = t.type ? String(t.type).replace(/_/g, " ").toLowerCase().replace(/^./, (x) => x.toUpperCase()) : null;
    const facts = [typ, t.product ? `${t.product} account` : null, t.state === "PENDING" ? "pending" : t.completed_at ? `completed ${fmtDate(t.completed_at)}` : null, t.currency && t.currency !== "EUR" ? `${t.currency} — not in totals` : null].filter(Boolean);
    if (facts.length) p.append(h("p", { class: "bt-muted bt-tx-facts", text: facts.join(" · ") }));
    if (isSplit) {
      p.append(h("ul", { class: "bt-split-view" }, ...t.split.map((l) => {
        const lc = idx.get(l.category_id);
        return h("li", {}, lc ? catIcon(lc, "sm") : null, h("span", { class: "bt-split-name", text: lc ? lc.name : "Unknown category" }),
          l.note ? h("span", { class: "bt-muted", text: l.note }) : null, h("span", { class: "bt-split-amt", text: fmtEur(l.amount_cents, { sign: l.amount_cents > 0 }) }));
      })));
    }
    const note = h("input", { class: "bt-input", maxlength: "200", placeholder: "Add a note", value: t.note || "", id: `bt-note-${safeId(t.id)}` });
    const noteMsg = h("span", { class: "bt-saved", "aria-live": "polite" });
    let saved = t.note || "";
    async function saveNote() {
      const v = note.value.trim();
      if (v === saved) return;
      try { await send("PATCH", `/transactions/${encodeURIComponent(t.id)}`, { note: v }); saved = v; t.note = v; noteMsg.textContent = "Saved"; }
      catch (e) { noteMsg.textContent = e.message; }
    }
    note.addEventListener("change", saveNote);
    note.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); saveNote(); } });
    p.append(h("div", { class: "bt-field bt-note" }, h("label", { class: "bt-label", for: note.id, text: "Note" }), h("div", { class: "bt-inline" }, note, noteMsg)));
    const rep = h("div", { class: "bt-repeat", hidden: !ui.tx.repeats.has(t.id) });
    const cad = h("select", { class: "bt-select", "aria-label": "How often" }, ...Object.entries(CADENCE).map(([v, l]) => h("option", { value: v, text: l })));
    cad.value = "30";
    const kind = h("select", { class: "bt-select", "aria-label": "Kind" }, ...Object.entries(RKIND).map(([v, l]) => h("option", { value: v, text: l })));
    kind.value = Math.abs(t.amount_cents) >= 4000 ? "bill" : "subscription";
    rep.append(h("span", { class: "bt-muted", text: "Repeats" }), cad, h("span", { class: "bt-muted", text: "as a" }), kind,
      btn("Track it", async () => {
        try {
          await send("POST", "/recurring/track", { transaction_id: t.id, cadence_days: Number(cad.value), kind: kind.value });
          ui.tx.repeats.delete(t.id); rep.hidden = true;
          toast(`Tracking ${t.description} as a ${CADENCE[cad.value]} ${RKIND[kind.value].toLowerCase()}`);
        } catch (e) { toast(e.message); }
      }, { kind: "primary", cls: "bt-btn-sm" }));
    const actions = h("div", { class: "bt-row-actions" },
      btn(isSplit ? "Edit split…" : "Split…", () => openSplit(t, idx, reload), { kind: "ghost", cls: "bt-btn-sm" }),
      isSplit ? null : btn("Repeats…", (e) => { const now = rep.hidden; rep.hidden = !now; if (now) ui.tx.repeats.add(t.id); else ui.tx.repeats.delete(t.id); e.currentTarget.setAttribute("aria-expanded", String(now)); if (now) cad.focus(); }, { kind: "ghost", cls: "bt-btn-sm" }),
      btn("Same merchant", () => { ui.tx.q = t.description; ui.tx.cat = ""; ui.tx.day = ""; ui.tx.all = true; render(); }, { kind: "ghost", cls: "bt-btn-sm" }));
    p.append(actions, rep);
    return p;
  }
  async function fileTx(t, cc, remember, reload) {
    try {
      const r = await send("PATCH", `/transactions/${encodeURIComponent(t.id)}`, { category_id: cc.id, remember });
      const also = r.also_filed || 0;
      toast(`Filed under ${cc.name}${also ? ` · also filed ${also} other ${t.description} payment${also === 1 ? "" : "s"}` : remember ? " · remembered for next time" : ""}`);
      await reload(`bt-pill-${safeId(t.id)}`);
      refreshBadge();
    } catch (e) { toast(e.message); }
  }
  async function refreshBadge() {
    try {
      const s = await summary();
      const b = document.getElementById("bt-review-badge");
      const n = (s.totals && s.totals.uncategorized_count) || 0;
      if (b) { b.hidden = !n; b.textContent = String(n); b.setAttribute("aria-label", `${n} need a category`); }
    } catch { /* the badge can wait */ }
  }

  // Split sheet: lines with a category and an amount; the counter must reach €0.00 before Save
  function openSplit(t, idx, reload) {
    const net = (t.amount_cents || 0) - (t.fee_cents || 0);
    const sign = net < 0 ? -1 : 1, total = Math.abs(net);
    const had = Array.isArray(t.split) && t.split.length > 0;
    const lines = had ? t.split.map((l) => ({ cid: l.category_id, amt: Math.abs(l.amount_cents), note: l.note || "" }))
      : [{ cid: t.category_id != null ? t.category_id : null, amt: total, note: "" }, { cid: null, amt: 0, note: "" }];
    let remember = true;
    openSheet(`Split “${t.description}”`, (body, foot, close) => {
      body.append(h("p", { class: "bt-sub" }, `${fmtEur(net, { sign: net > 0 })} on ${fmtDate(t.date, { year: true })}. Give each part a category; the parts must add up to the full amount.`));
      const linesEl = h("div", { class: "bt-split-lines" });
      const counter = h("p", { class: "bt-split-left", "aria-live": "polite" });
      const hint = h("p", { class: "bt-help" });
      const err = h("p", { class: "bt-err", role: "alert" });
      const save = btn("Save split", doSave, { kind: "primary" });
      const add = btn("+ Add a line", () => { if (lines.length < 10) { lines.push({ cid: null, amt: 0, note: "" }); draw(lines.length - 1); } }, { kind: "ghost", cls: "bt-btn-sm" });
      function draw(focusLine) {
        linesEl.replaceChildren(...lines.map((l, i) => lineEl(l, i)));
        add.disabled = lines.length >= 10;
        update();
        if (focusLine != null) raf(() => { const b = linesEl.querySelector(`[data-line="${focusLine}"] .bt-pill`); if (b) b.focus(); });
      }
      function lineEl(l, i) {
        const c = l.cid != null ? idx.get(l.cid) : null;
        const pick = h("button", { type: "button", class: `bt-pill${c ? "" : " bt-pill-empty"}`, "aria-label": `Line ${i + 1} category: ${c ? c.name : "none"}. Change` },
          c ? dot(c.colour) : null, c ? c.name : "Choose category", h("span", { class: "bt-pill-caret", "aria-hidden": "true", text: "▾" }));
        pick.addEventListener("click", () => openPicker({ anchor: pick, current: l.cid, title: `Line ${i + 1}`, onPick: (cc) => {
          l.cid = cc.id; draw();
          raf(() => { const a = linesEl.querySelector(`[data-line="${i}"] .bt-amt-in`); if (a) a.focus(); });
        } }));
        const amt = h("input", { class: "bt-input bt-amt-in", inputmode: "decimal", autocomplete: "off", "aria-label": `Line ${i + 1} amount in euros`, value: l.amt ? toInput(l.amt) : "", placeholder: "0.00" });
        amt.addEventListener("input", () => { const v = parseEur(amt.value); l.amt = v; amt.setAttribute("aria-invalid", String(Number.isNaN(v))); update(); });
        const note = h("input", { class: "bt-input", maxlength: "200", placeholder: "Note (optional)", "aria-label": `Line ${i + 1} note`, value: l.note });
        note.addEventListener("input", () => { l.note = note.value; });
        const rest = btn("Rest", () => {
          const others = lines.reduce((a, x, k) => a + (k === i || !Number.isFinite(x.amt) ? 0 : x.amt), 0);
          l.amt = Math.max(total - others, 0); amt.value = toInput(l.amt); amt.removeAttribute("aria-invalid"); update();
        }, { kind: "ghost", cls: "bt-btn-sm bt-rest", aria: `Put the rest of the amount on line ${i + 1}` });
        const rm = lines.length > 2 ? iconBtn("✕", `Remove line ${i + 1}`, () => { lines.splice(i, 1); draw(); }, "bt-rm") : null;
        return h("div", { class: "bt-split-line", "data-line": String(i) }, h("span", { class: "bt-split-n", "aria-hidden": "true", text: String(i + 1) }), pick,
          h("div", { class: "bt-amt-wrap" }, h("span", { class: "bt-cur", "aria-hidden": "true", text: "€" }), amt), rest, rm, note);
      }
      function update() {
        const bad = lines.some((l) => !Number.isFinite(l.amt));
        const sum = lines.reduce((a, l) => a + (Number.isFinite(l.amt) ? l.amt : 0), 0);
        const left = total - sum;
        counter.className = `bt-split-left ${left === 0 && !bad ? "bt-tone-ok" : "bt-tone-warn"}`;
        counter.textContent = bad ? "Fix the amount marked as not a number" : left === 0 ? "✓ €0.00 left to assign" : left > 0 ? `${fmt2(left)} left to assign` : `${fmt2(-left)} too much — take it off a line`;
        const missing = lines.some((l) => l.cid == null || !(l.amt > 0));
        save.disabled = bad || left !== 0 || missing || lines.length < 2;
        hint.textContent = left === 0 && missing ? "Every line needs a category and an amount above €0." : "";
      }
      async function doSave() {
        err.textContent = "";
        save.disabled = true;
        try {
          await send("PUT", `/transactions/${encodeURIComponent(t.id)}/split`, { lines: lines.map((l) => ({ category_id: l.cid, amount_cents: sign * l.amt, note: l.note.trim() })), remember });
          close(false);
          toast(`Split into ${plural(lines.length, "category", "categories")}${remember ? ` · remembered for ${fmtEur(total)} from ${t.description}` : ""}`);
          ui.tx.open.add(t.id);
          if (reload) await reload(`bt-tx-main-${safeId(t.id)}`);
        } catch (e) { err.textContent = e.message; update(); }
      }
      body.append(linesEl, h("div", { class: "bt-split-tools" }, add), counter, hint,
        h("div", { class: "bt-switch-wrap" }, switchEl(`Remember for future payments of ${fmtEur(total)} from ${t.description}`, true, (v) => { remember = v; }),
          h("p", { class: "bt-help", text: "A payment with a different amount is left for you to review." })), err);
      foot.append(save, btn("Cancel", () => close(), { kind: "ghost" }));
      if (had) foot.append(btn("Remove split", async () => {
        try {
          await send("DELETE", `/transactions/${encodeURIComponent(t.id)}/split`);
          close(false); toast("Split removed · the payment needs a category again");
          if (reload) await reload(`bt-tx-main-${safeId(t.id)}`);
        } catch (e) { err.textContent = e.message; }
      }, { kind: "danger", cls: "bt-push" }));
      draw();
    }, { cls: "bt-sheet-split" });
  }

  // ================================================================ REVIEW
  async function screenReview(el, mine) {
    const [d, cat, s] = await Promise.all([call("/review"), catalog(), summary()]);
    if (mine !== seq) return;
    const rows = list(d, "rows", "queue");
    const cats = pickable(cat).flatMap((x) => x.cats);
    const popular = [];
    for (const g of s.groups || []) for (const c of g.categories || []) popular.push(c);
    popular.sort((a, b) => (b.count || 0) - (a.count || 0));
    const quick = popular.map((p) => cats.find((c) => c.id === p.id)).filter(Boolean).slice(0, 5);
    const hd = screenHead("Review", "", "");
    const listEl = h("div", { class: "bt-review" });
    el.replaceChildren(hd.el, listEl);
    function updateHead() {
      const n = rows.length, pays = rows.reduce((a, r) => a + (r.count || 0), 0), tot = rows.reduce((a, r) => a + Math.abs(r.total_cents || 0), 0);
      hd.bigEl.textContent = n ? `${plural(n, "merchant")} to sort` : "All sorted";
      hd.subEl.textContent = n ? `${plural(pays, "payment")} · ${fmtWhole(tot)} · type a category, press Enter to file all of them` : "Every payment has a category. New imports land here when a merchant is new.";
    }
    updateHead();
    if (!rows.length) {
      listEl.append(card("bt-empty", h("p", { class: "bt-big-ok", text: "✓" }), h("p", { text: "Nothing to review." }), btn("Back to Overview", () => go("overview"), { kind: "ghost" })));
      return;
    }
    rows.forEach((r, i) => listEl.append(reviewCard(r, i)));
    function reviewCard(r, i) {
      const cid = `bt-rv-${safeId(r.merchant_key)}`;
      const lid = `${cid}-list`;
      const input = h("input", { class: "bt-input bt-rv-input", id: `${cid}-in`, placeholder: "Type a category…", autocomplete: "off", role: "combobox",
        "aria-expanded": "true", "aria-controls": lid, "aria-autocomplete": "list", "aria-label": `Category for ${r.label}` });
      const sugg = h("ul", { class: "bt-rv-sugg", id: lid, role: "listbox", "aria-label": `Suggestions for ${r.label}` });
      let matches = [], act = 0;
      const first = r.first ? monthOf(r.first) : null, last = r.last ? monthOf(r.last) : null;
      const span = first && last ? (first === last ? first : `${first}–${last}`) : "";
      const el2 = h("article", { class: "bt-card bt-rv-card", id: cid, "aria-labelledby": `${cid}-t` },
        h("div", { class: "bt-rv-head" }, h("h3", { class: "bt-rv-title", id: `${cid}-t`, text: r.label }),
          h("p", { class: "bt-muted", text: [plural(r.count || 0, "payment"), fmtWhole(Math.abs(r.total_cents || 0)), span].filter(Boolean).join(" · ") })),
        input, sugg,
        h("div", { class: "bt-rv-tools" },
          h("button", { type: "button", class: "bt-link", text: "Browse all categories", onclick: (e) => openPicker({ anchor: e.currentTarget, title: `File every ${r.label} payment`, onPick: (c) => file(c) }) }),
          h("button", { type: "button", class: "bt-link", text: "See the payments", onclick: () => { ui.tx.q = r.label; ui.tx.cat = ""; ui.tx.day = ""; ui.tx.all = true; go("transactions"); } })));
      function fill() {
        const q = input.value.trim().toLowerCase();
        matches = q ? cats.filter((c) => c.name.toLowerCase().includes(q)).sort((a, b) => a.name.toLowerCase().indexOf(q) - b.name.toLowerCase().indexOf(q)).slice(0, 6) : quick;
        act = 0;
        sugg.replaceChildren(...matches.map((c, k) => h("li", { role: "option", id: `${cid}-o${k}`, class: "bt-rv-opt", "aria-selected": String(k === act), onclick: () => file(c) }, catIcon(c, "sm"), c.name)));
        if (!matches.length) sugg.append(h("li", { class: "bt-muted bt-rv-none", role: "presentation", text: "No match. Browse all categories below." }));
        setAct(0);
      }
      function setAct(k) {
        act = Math.max(0, Math.min(k, matches.length - 1));
        sugg.querySelectorAll(".bt-rv-opt").forEach((li, j) => li.setAttribute("aria-selected", String(j === act)));
        if (matches.length) input.setAttribute("aria-activedescendant", `${cid}-o${act}`); else input.removeAttribute("aria-activedescendant");
      }
      input.addEventListener("input", fill);
      input.addEventListener("keydown", (e) => {
        if (e.key === "ArrowDown" || (e.key === "Tab" && !e.shiftKey && input.value && matches.length > 1 && act < matches.length - 1 && false)) { e.preventDefault(); setAct(act + 1); }
        else if (e.key === "ArrowUp") { e.preventDefault(); setAct(act - 1); }
        else if (e.key === "Enter") { e.preventDefault(); if (matches[act]) file(matches[act]); }
      });
      async function file(c) {
        el2.classList.add("bt-busy");
        try {
          const res = await send("POST", "/review", { merchant_key: r.merchant_key, category_id: c.id });
          const n = res.filed != null ? res.filed : r.count;
          toast(`Filed ${plural(n, `${r.label} payment`)} under ${c.name} · remembered`);
          const pos = rows.indexOf(r);
          rows.splice(pos, 1);
          updateHead(); refreshBadge();
          const next = listEl.children[[...listEl.children].indexOf(el2) + 1] || listEl.children[[...listEl.children].indexOf(el2) - 1];
          const done = () => {
            el2.remove();
            if (!rows.length) { render(); return; }
            const ni = next && next.querySelector(".bt-rv-input");
            if (ni) ni.focus();
          };
          if (reduced()) done();
          else {
            el2.style.setProperty("--h", `${el2.offsetHeight}px`);
            el2.classList.add("bt-leaving");
            setTimeout(done, 320);
          }
        } catch (e) { el2.classList.remove("bt-busy"); toast(e.message); }
      }
      fill();
      return el2;
    }
    raf(() => { const f = listEl.querySelector(".bt-rv-input"); if (f && !phone()) f.focus({ preventScroll: true }); });
  }

  // ================================================================ CATEGORIES + BUDGET BUILDER
  async function screenCategories(el, mine) {
    const s = await summary();
    const [cat, plan] = await Promise.all([catalog(), get(`/plan?cycle=${s.cycle.start}`)]);
    if (mine !== seq) return;
    const start = s.cycle.start;
    const items = {};
    for (const [k, v] of Object.entries(plan.items || {})) items[Number(k)] = v;
    let income = plan.income_cents != null ? plan.income_cents : (s.totals && s.totals.income_planned) || 0;
    const avail = plan.available || {};
    const summaryCats = new Map();
    for (const g of s.groups || []) for (const c of g.categories || []) summaryCats.set(c.id, c);
    for (const c of s.ungrouped || []) summaryCats.set(c.id, c);

    const hd = screenHead("Budget for this cycle", "", "");
    const incomeIn = h("input", { class: "bt-input bt-money-in", inputmode: "decimal", autocomplete: "off", value: toInput(income), id: "bt-income" });
    const budgetedEl = h("b", {});
    const leftEl = h("b", {});
    const leftLabel = h("span", { class: "bt-eq-k" });
    const incomeMsg = h("span", { class: "bt-saved", "aria-live": "polite" });
    const eq = h("div", { class: "bt-eq" },
      h("div", { class: "bt-eq-part" }, h("label", { class: "bt-eq-k", for: "bt-income", text: "Planned income" }), h("div", { class: "bt-amt-wrap" }, h("span", { class: "bt-cur", "aria-hidden": "true", text: "€" }), incomeIn), incomeMsg),
      h("span", { class: "bt-eq-op", "aria-hidden": "true", text: "−" }),
      h("div", { class: "bt-eq-part" }, h("span", { class: "bt-eq-k", text: "Budgeted" }), budgetedEl),
      h("span", { class: "bt-eq-op", "aria-hidden": "true", text: "=" }),
      h("div", { class: "bt-eq-part bt-eq-result" }, leftLabel, leftEl));
    const groupTotals = new Map();
    const expenseIds = () => [...cat.groups || [], { categories: cat.ungrouped || [] }].flatMap((g) => (g.categories || []).filter((c) => !c.archived && c.kind === "expense").map((c) => c.id));
    function recompute() {
      const ids = expenseIds();
      const budgeted = ids.reduce((a, id) => a + (items[id] || 0), 0);
      const left = income - budgeted;
      budgetedEl.textContent = fmtWhole(budgeted);
      leftEl.textContent = left >= 0 ? fmtWhole(left) : `over by ${fmtWhole(-left)}`;
      leftEl.className = left < 0 ? "bt-over" : "";
      leftLabel.textContent = left >= 0 ? "Left to assign" : "More than income";
      hd.bigEl.textContent = left >= 0 ? `${fmtWhole(left)} left to assign` : `Over by ${fmtWhole(-left)}`;
      hd.bigEl.classList.toggle("bt-big-neg", left < 0);
      hd.subEl.textContent = `${fmtWhole(budgeted)} budgeted of ${fmtWhole(income)} income · ${s.cycle.label}`;
      for (const [gidk, elx] of groupTotals) {
        const g = gidk === "u" ? { categories: cat.ungrouped || [] } : (cat.groups || []).find((x) => String(x.id) === gidk);
        const tot = ((g && g.categories) || []).filter((c) => !c.archived && c.kind === "expense").reduce((a, c) => a + (items[c.id] || 0), 0);
        elx.textContent = tot ? fmtWhole(tot) : "";
      }
    }
    async function saveIncome() {
      const v = parseEur(incomeIn.value);
      if (Number.isNaN(v)) { incomeIn.setAttribute("aria-invalid", "true"); incomeMsg.textContent = "Use a number like 2100"; return; }
      incomeIn.removeAttribute("aria-invalid");
      if (v === income) return;
      try { await send("PUT", "/plan", { cycle: start, income_cents: v, items: [] }); income = v; incomeMsg.textContent = "Saved"; recompute(); }
      catch (e) { incomeMsg.textContent = e.message; }
    }
    incomeIn.addEventListener("change", saveIncome);
    incomeIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); incomeIn.blur(); } });

    const top = card("bt-plan-top", eq, h("p", { class: "bt-help", text: `Budgets for ${s.cycle.label}. Changes apply from this cycle on; earlier cycles keep their budgets.` }),
      h("div", { class: "bt-row-actions" },
        btn("+ Category", () => openCategoryEditor(null, cat), { kind: "primary", cls: "bt-btn-sm" }),
        btn("+ Group", () => openGroupEditor(null), { kind: "ghost", cls: "bt-btn-sm" })));

    const sections = h("div", { class: "bt-cat-sections" });
    const live = liveGroups(cat);
    live.forEach((g, gi) => sections.append(groupSection(g, gi, live.length)));
    const ung = (cat.ungrouped || []).filter((c) => !c.archived);
    if (ung.length) sections.append(groupSection({ id: null, name: "Ungrouped", colour: OTHER_COLOUR, icon: "•", categories: cat.ungrouped }, 0, 0));
    el.replaceChildren(hd.el, top, sections, rulesPanel(cat));
    recompute();

    function groupSection(g, gi, n) {
      const key = g.id == null ? "u" : String(g.id);
      const tot = h("span", { class: "bt-grp-total" });
      groupTotals.set(key, tot);
      const tools = g.id == null ? null : h("div", { class: "bt-mini-tools" },
        moveBtn("↑", `Move ${g.name} up`, gi === 0, () => move("groups", g.id, "up")),
        moveBtn("↓", `Move ${g.name} down`, gi === n - 1, () => move("groups", g.id, "down")),
        iconBtn("✎", `Edit group ${g.name}`, () => openGroupEditor(g)));
      const cats = (g.categories || []).filter((c) => !c.archived);
      const ul = h("ul", { class: "bt-cat-list" });
      cats.forEach((c, ci) => ul.append(catRow(c, ci, cats.length)));
      if (!cats.length) ul.append(h("li", { class: "bt-muted bt-pad", text: "No categories in this group yet." }));
      return h("section", { class: "bt-card bt-cat-section", "aria-label": g.name },
        h("div", { class: "bt-cat-head" }, catIcon(g), h("h2", { class: "bt-cat-gname", text: g.name }), tot, tools,
          g.id == null ? null : h("button", { type: "button", class: "bt-link bt-add-in", "aria-label": `Add a category to ${g.name}`, text: "+ Add",
            onclick: () => openCategoryEditor({ group_id: g.id, kind: "expense", colour: g.colour, icon: "" }, cat) })),
        ul);
    }
    function moveBtn(glyph, label, disabled, fn) { const b = iconBtn(glyph, label, fn, "bt-move"); b.disabled = disabled; return b; }
    async function move(kind, id, direction) {
      try { await send("POST", `/${kind}/${id}/move`, { direction }); render(); raf(() => { const b = document.querySelector(`#view-budget-root [aria-label^="Move"][data-id="${kind}-${id}-${direction}"]`); if (b) b.focus(); }); }
      catch (e) { toast(e.message); }
    }
    function catRow(c, ci, n) {
      const sc = { ...(summaryCats.get(c.id) || {}) };
      if (avail[c.id] && avail[c.id].carried_in != null) sc.carried_in = avail[c.id].carried_in;
      const isExp = c.kind === "expense";
      const iid = `bt-plan-${c.id}`;
      let inp = null, msg = null;
      if (isExp) {
        inp = h("input", { class: "bt-input bt-money-in", inputmode: "decimal", autocomplete: "off", id: iid, value: toInput(items[c.id] || 0), placeholder: "0", "aria-label": `Budget for ${c.name} in euros` });
        msg = h("span", { class: "bt-saved", "aria-live": "polite" });
        inp.addEventListener("change", async () => {
          const v = parseEur(inp.value);
          if (Number.isNaN(v)) { inp.setAttribute("aria-invalid", "true"); msg.textContent = "Use a number like 320 or 12.50"; return; }
          inp.removeAttribute("aria-invalid");
          if (v === (items[c.id] || 0)) { msg.textContent = ""; return; }
          try { await send("PUT", "/plan", { cycle: start, items: [{ category_id: c.id, amount_cents: v }] }); items[c.id] = v; msg.textContent = "Saved"; recompute(); }
          catch (e) { msg.textContent = e.message; }
        });
        inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); inp.blur(); } });
      }
      const up = moveBtn("↑", `Move ${c.name} up`, ci === 0, () => move("categories", c.id, "up"));
      up.dataset.id = `categories-${c.id}-up`;
      const dn = moveBtn("↓", `Move ${c.name} down`, ci === n - 1, () => move("categories", c.id, "down"));
      dn.dataset.id = `categories-${c.id}-down`;
      const sub = [];
      if (isExp && c.rollover) sub.push(h("span", { class: "bt-tag", text: "rolls over" }));
      const ce = carriedEl(sc);
      if (ce) sub.push(ce);
      if (isExp && sc.spent) sub.push(h("span", { class: "bt-muted", text: `${fmtWhole(sc.spent)} spent so far` }));
      return h("li", { class: "bt-cat-row" }, catIcon(c),
        h("div", { class: "bt-cat-name" }, h("span", { class: "bt-cat-title" }, c.name, !isExp ? h("span", { class: "bt-kind", text: KINDS[c.kind] ? KINDS[c.kind][0] : c.kind }) : null),
          sub.length ? h("span", { class: "bt-cat-sub" }, ...sub) : null),
        isExp ? h("div", { class: "bt-cat-amt" }, h("div", { class: "bt-amt-wrap" }, h("span", { class: "bt-cur", "aria-hidden": "true", text: "€" }), inp), msg)
          : h("div", { class: "bt-cat-amt bt-muted", text: "not budgeted" }),
        h("div", { class: "bt-mini-tools" }, up, dn, iconBtn("✎", `Edit ${c.name}`, () => openCategoryEditor(c, cat))));
    }
  }
  function colourField(value) {
    let cur = okColour(value) ? value.toLowerCase() : SWATCHES[0];
    const input = h("input", { type: "color", class: "bt-color", value: cur, "aria-label": "Custom colour" });
    const sw = h("div", { class: "bt-swatches", role: "group", "aria-label": "Preset colours" });
    function sync() {
      input.value = cur;
      for (const b of sw.children) b.setAttribute("aria-pressed", String(b.dataset.c === cur));
    }
    for (const c of SWATCHES) sw.append(tint(h("button", { type: "button", class: "bt-swatch", "data-c": c, "aria-label": `Colour ${c}`, onclick: () => { cur = c; sync(); } }), c));
    input.addEventListener("input", () => { cur = input.value.toLowerCase(); sync(); });
    sync();
    return { el: h("div", { class: "bt-field" }, h("span", { class: "bt-label", text: "Colour" }), h("div", { class: "bt-colour-row" }, input, sw)), get: () => cur };
  }
  function iconField(value) {
    const input = h("input", { class: "bt-input bt-icon-in", maxlength: "8", value: value || "", "aria-label": "Icon (an emoji or short text)" });
    const grid = h("div", { class: "bt-emoji", role: "group", "aria-label": "Pick an emoji" });
    for (const e of EMOJI) grid.append(h("button", { type: "button", class: "bt-emoji-btn", "aria-label": `Use ${e}`, text: e, onclick: () => { input.value = e; sync(); } }));
    function sync() { for (const b of grid.children) b.setAttribute("aria-pressed", String(b.textContent === input.value)); }
    input.addEventListener("input", sync);
    sync();
    return { el: h("div", { class: "bt-field" }, h("span", { class: "bt-label", text: "Icon" }), input, grid), get: () => input.value.trim() };
  }
  function confirmBtn(label, sure, fn, kind = "danger") {
    let armed = false, t = null;
    const b = btn(label, async () => {
      if (!armed) { armed = true; b.textContent = sure; clearTimeout(t); t = setTimeout(() => { armed = false; b.textContent = label; }, 4000); return; }
      clearTimeout(t); await fn();
    }, { kind });
    return b;
  }
  function openCategoryEditor(c, cat) {
    const isNew = !c || c.id == null;
    c = c || { kind: "expense" };
    openSheet(isNew ? "New category" : `Edit ${c.name}`, (body, foot, close) => {
      const name = h("input", { class: "bt-input", maxlength: "40", value: c.name || "", required: true, "data-autofocus": "" });
      const grp = h("select", { class: "bt-select" }, h("option", { value: "", text: "Ungrouped" }), ...liveGroups(cat).map((g) => h("option", { value: String(g.id), text: `${g.icon ? g.icon + " " : ""}${g.name}` })));
      grp.value = c.group_id != null ? String(c.group_id) : c.group && c.group.id != null ? String(c.group.id) : "";
      let kind = c.kind || "expense";
      const kinds = h("div", { class: "bt-kinds", role: "radiogroup", "aria-label": "Kind" });
      const rollWrap = h("div", { class: "bt-switch-wrap" });
      let rollover = !!c.rollover;
      rollWrap.append(switchEl("Unspent money rolls into next cycle", rollover, (v) => { rollover = v; }),
        h("p", { class: "bt-help", text: "Overspending rolls over too, and lowers next cycle's budget." }));
      for (const [k, [label, help]] of Object.entries(KINDS)) {
        const rid = `bt-kind-${k}`;
        const r = h("input", { type: "radio", name: "bt-kind", id: rid, value: k, class: "bt-radio" });
        r.checked = k === kind;
        r.addEventListener("change", () => { kind = k; rollWrap.hidden = kind !== "expense"; });
        kinds.append(h("label", { class: "bt-kind-opt", for: rid }, r, h("span", {}, h("b", { text: label }), h("small", { text: help }))));
      }
      rollWrap.hidden = kind !== "expense";
      const colour = colourField(c.colour);
      const icon = iconField(c.icon);
      const err = h("p", { class: "bt-err", role: "alert" });
      body.append(field("Name", name), field("Group", grp), h("fieldset", { class: "bt-fieldset" }, h("legend", { class: "bt-label", text: "Kind" }), kinds), rollWrap, colour.el, icon.el);
      if (!isNew) body.append(logoField(c));
      if (!isNew) {
        const into = catSelect(cat, "", { empty: "Choose a category…", filter: (x) => x.id !== c.id });
        into.setAttribute("aria-label", "Merge into");
        const mergeB = confirmBtn("Merge", "Merge — sure?", async () => {
          if (!into.value) { err.textContent = "Choose the category to merge into."; return; }
          try { await send("POST", `/categories/${c.id}/merge`, { into: Number(into.value) }); close(false); toast(`${c.name} merged`); render(); } catch (e) { err.textContent = e.message; }
        });
        body.append(h("details", { class: "bt-danger" }, h("summary", { text: "Merge or archive" }),
          h("p", { class: "bt-help", text: "Merging moves every payment, rule and budget into the other category, then archives this one." }),
          h("div", { class: "bt-inline" }, into, mergeB),
          h("p", { class: "bt-help", text: "Archiving hides it from pickers. Old payments keep it." }),
          confirmBtn("Archive category", "Archive — sure?", async () => {
            try { await send("POST", `/categories/${c.id}/archive`, {}); close(false); toast(`${c.name} archived`); render(); } catch (e) { err.textContent = e.message; }
          })));
      }
      body.append(err);
      const save = btn(isNew ? "Create category" : "Save", async () => {
        err.textContent = "";
        const nm = name.value.trim();
        if (!nm) { err.textContent = "Give it a name."; name.focus(); return; }
        const payload = { name: nm, group_id: grp.value ? Number(grp.value) : null, kind, colour: colour.get(), icon: icon.get(), rollover: kind === "expense" ? rollover : false };
        try {
          if (isNew) await send("POST", "/categories", payload); else await send("PATCH", `/categories/${c.id}`, payload);
          close(false); toast(isNew ? `${nm} created` : `${nm} saved`); render();
        } catch (e) { err.textContent = e.message; }
      }, { kind: "primary" });
      foot.append(save, btn("Cancel", () => close(), { kind: "ghost" }));
    });
  }
  function logoField(c) {
    const prev = h("span", { class: "bt-logo-prev" });
    const msg = h("p", { class: "bt-help", "aria-live": "polite" });
    const file = h("input", { type: "file", accept: "image/png,image/jpeg,image/webp", class: "bt-file", tabindex: "-1", "aria-hidden": "true" });
    let has = !!c.has_logo;
    const rm = btn("Remove logo", async () => {
      try { await send("DELETE", `/categories/${c.id}/logo`); has = false; c.has_logo = false; logoVer[c.id] = Date.now(); draw(); msg.textContent = "Logo removed. The icon shows instead."; }
      catch (e) { msg.textContent = e.message; }
    }, { kind: "ghost", cls: "bt-btn-sm" });
    function draw() { prev.replaceChildren(catIcon({ ...c, has_logo: has }, "lg")); rm.hidden = !has; }
    file.addEventListener("change", () => {
      const f = file.files && file.files[0];
      file.value = "";
      if (!f) return;
      if (!/^image\/(png|jpeg|webp)$/.test(f.type)) { msg.textContent = "Use a PNG, JPG or WebP image."; return; }
      if (f.size > 256 * 1024) { msg.textContent = "That image is over 256 KB. Use a smaller one."; return; }
      const rd = new FileReader();
      rd.onload = async () => {
        try { await send("PUT", `/categories/${c.id}/logo`, { data_url: String(rd.result) }); has = true; c.has_logo = true; logoVer[c.id] = Date.now(); draw(); msg.textContent = "Logo saved."; }
        catch (e) { msg.textContent = e.message; }
      };
      rd.onerror = () => { msg.textContent = "Couldn't read that file."; };
      rd.readAsDataURL(f);
    });
    draw();
    return h("div", { class: "bt-field" }, h("span", { class: "bt-label", text: "Logo" }),
      h("div", { class: "bt-inline" }, prev, btn("Upload logo", () => file.click(), { kind: "ghost", cls: "bt-btn-sm" }), rm, file),
      h("p", { class: "bt-help", text: "PNG, JPG or WebP up to 256 KB. It replaces the icon." }), msg);
  }
  function openGroupEditor(g) {
    const isNew = !g;
    g = g || {};
    openSheet(isNew ? "New group" : `Edit ${g.name}`, (body, foot, close) => {
      const name = h("input", { class: "bt-input", maxlength: "40", value: g.name || "", "data-autofocus": "" });
      const colour = colourField(g.colour);
      const icon = iconField(g.icon);
      const err = h("p", { class: "bt-err", role: "alert" });
      body.append(field("Name", name), colour.el, icon.el);
      if (!isNew) body.append(h("details", { class: "bt-danger" }, h("summary", { text: "Archive group" }),
        h("p", { class: "bt-help", text: "Its categories move to Ungrouped. Nothing is deleted." }),
        confirmBtn("Archive group", "Archive — sure?", async () => {
          try { await send("POST", `/groups/${g.id}/archive`, {}); close(false); toast(`${g.name} archived`); render(); } catch (e) { err.textContent = e.message; }
        })));
      body.append(err);
      foot.append(btn(isNew ? "Create group" : "Save", async () => {
        const nm = name.value.trim();
        if (!nm) { err.textContent = "Give it a name."; name.focus(); return; }
        const payload = { name: nm, colour: colour.get(), icon: icon.get() };
        try { if (isNew) await send("POST", "/groups", payload); else await send("PATCH", `/groups/${g.id}`, payload); close(false); toast(`${nm} ${isNew ? "created" : "saved"}`); render(); }
        catch (e) { err.textContent = e.message; }
      }, { kind: "primary" }), btn("Cancel", () => close(), { kind: "ghost" }));
    });
  }
  function rulesPanel(cat) {
    const box = h("div", { class: "bt-rules-body" });
    const det = h("details", { class: "bt-card bt-rules" }, h("summary", { class: "bt-rules-sum" }, h("span", { class: "bt-card-title", text: "Rules" }),
      h("span", { class: "bt-card-meta", text: "how payments get filed automatically" })), box);
    let loaded = false;
    det.addEventListener("toggle", () => { if (det.open && !loaded) { loaded = true; load(); } });
    async function load() {
      box.replaceChildren(skel(3));
      let d;
      try { d = await call("/rules"); } catch (e) { box.replaceChildren(h("p", { class: "bt-err", text: e.message })); loaded = false; return; }
      const idx = catIndex(cat);
      const rows = list(d, "rows", "rules");
      const ul = h("ul", { class: "bt-rule-list" });
      for (const r of rows) {
        const c = idx.get(r.category_id);
        const n = r.files_now != null ? r.files_now : r.files != null ? r.files : r.count;
        ul.append(h("li", { class: "bt-rule" },
          h("span", { class: "bt-rule-type", text: MATCH[r.match_type] || r.match_type }),
          h("code", { class: "bt-rule-pat", text: r.pattern }),
          h("span", { class: "bt-rule-cat" }, h("span", { "aria-hidden": "true", text: "→ " }), c ? dot(c.colour) : null, r.category_name || (c ? c.name : `#${r.category_id}`)),
          h("span", { class: "bt-muted bt-rule-meta", text: [ORIGIN[r.origin] || r.origin, n != null ? `files ${n}` : null].filter(Boolean).join(" · ") }),
          iconBtn("✕", `Delete rule ${MATCH[r.match_type] || ""} ${r.pattern}`, async () => {
            try { const res = await send("DELETE", `/rules/${r.id}`); toast(`Rule deleted${res.refiled ? ` · ${res.refiled} payments re-filed` : ""}`); load(); }
            catch (e) { toast(e.message); }
          }, "bt-rm")));
      }
      if (!rows.length) ul.append(h("li", { class: "bt-muted bt-pad", text: "No rules yet. Filing a payment teaches one." }));
      const type = h("select", { class: "bt-select", "aria-label": "Match type" }, ...Object.entries(MATCH).map(([v, l]) => h("option", { value: v, text: l })));
      type.value = "starts_with";
      const pat = h("input", { class: "bt-input", maxlength: "80", placeholder: "e.g. cash withdrawal", "aria-label": "Text to match" });
      const cs = catSelect(cat, "", { empty: "Category…" });
      cs.setAttribute("aria-label", "File under");
      const err = h("p", { class: "bt-err", role: "alert" });
      const form = h("form", { class: "bt-rule-add" }, type, pat, h("span", { class: "bt-muted", "aria-hidden": "true", text: "→" }), cs, btn("Add rule", null, { kind: "primary", type: "submit", cls: "bt-btn-sm" }));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        err.textContent = "";
        if (!pat.value.trim() || !cs.value) { err.textContent = "Type the text to match and pick a category."; return; }
        try { const res = await send("POST", "/rules", { match_type: type.value, pattern: pat.value.trim(), category_id: Number(cs.value) }); toast(`Rule added${res.filed ? ` · ${plural(res.filed, "payment")} filed` : ""}`); load(); }
        catch (e2) { err.textContent = e2.message; }
      });
      box.replaceChildren(ul, h("h3", { class: "bt-h3", text: "Add a rule" }), form, err,
        h("p", { class: "bt-help", text: "Your own filings always win over rules. “Merchant is” beats “Starts with”, which beats “Contains”." }));
    }
    return det;
  }

  // ================================================================ RECURRING
  async function screenRecurring(el, mine) {
    const d = await get("/recurring");
    if (mine !== seq) return;
    const rows = list(d, "rows", "recurring", "items");
    const dismissed = Array.isArray(d.dismissed) ? d.dismissed : rows.filter((r) => r.status === "dismissed");
    const suggested = rows.filter((r) => r.status === "detected");
    const tracked = rows.filter((r) => r.status === "confirmed");
    const per = (r) => Math.round(((r.typical_cents || 0) * 30) / Math.max(r.cadence_days || 30, 1));
    const sum = (k) => tracked.filter((r) => r.kind === k).reduce((a, r) => a + per(r), 0);
    const bills = sum("bill"), subs = sum("subscription"), other = sum("other");
    const hd = screenHead("Regular payments", `≈ ${fmtWhole(bills + subs + other)} a cycle`,
      `Bills ≈ ${fmtWhole(bills)} / cycle · Subscriptions ≈ ${fmtWhole(subs)} / cycle${other ? ` · Other ≈ ${fmtWhole(other)}` : ""}`);
    el.replaceChildren(hd.el);
    const kindSeg = (r) => seg(Object.entries(RKIND), r.kind, async (v) => {
      try { await send("PATCH", `/recurring/${encodeURIComponent(r.merchant_key)}`, { kind: v }); r.kind = v; toast(`${r.label}: ${RKIND[v]}`); } catch (e) { toast(e.message); }
    }, `Kind of payment for ${r.label}`, "bt-seg-sm");
    const every = (r) => `${CADENCE[r.cadence_days] || `every ${r.cadence_days} days`}`;
    const amt = (r) => `${r.varies ? "about " : ""}${fmtEur(r.typical_cents || 0)}`;
    async function setStatus(r, status, msg) {
      try { await send("PATCH", `/recurring/${encodeURIComponent(r.merchant_key)}`, { status }); toast(msg); render(); } catch (e) { toast(e.message); }
    }
    if (suggested.length) {
      const sec = h("section", { class: "bt-rec-sec", "aria-labelledby": "bt-rec-sug" }, h("h2", { class: "bt-sec-title", id: "bt-rec-sug" }, "Suggested ", h("span", { class: "bt-count", text: String(suggested.length) })),
        h("p", { class: "bt-help", text: "These look like they repeat. Confirm the real ones; dismissed suggestions never come back." }));
      const grid = h("div", { class: "bt-rec-grid" });
      for (const r of suggested) {
        grid.append(card("bt-rec-sug-card", h("h3", { class: "bt-rv-title", text: r.label }),
          h("p", { class: "bt-muted", text: `${amt(r)} ${every(r)} · last ${fmtDate(r.last_date)} · next ${fmtDate(r.next_due)}` }),
          kindSeg(r),
          h("div", { class: "bt-row-actions" }, btn("Confirm", () => setStatus(r, "confirmed", `Tracking ${r.label}`), { kind: "primary", cls: "bt-btn-sm" }),
            btn("Not recurring", () => setStatus(r, "dismissed", `${r.label} dismissed`), { kind: "ghost", cls: "bt-btn-sm" }))));
      }
      sec.append(grid);
      el.append(sec);
    }
    const tsec = h("section", { class: "bt-rec-sec", "aria-labelledby": "bt-rec-tr" }, h("h2", { class: "bt-sec-title", id: "bt-rec-tr" }, "Tracked ", h("span", { class: "bt-count", text: String(tracked.length) })));
    const ul = h("ul", { class: "bt-card bt-rec-list" });
    for (const r of tracked.slice().sort((a, b) => (a.next_due < b.next_due ? -1 : 1))) {
      const lab = h("input", { class: "bt-input bt-rec-label", maxlength: "60", value: r.label, "aria-label": `Name for ${r.label}` });
      const msg = h("span", { class: "bt-saved", "aria-live": "polite" });
      lab.addEventListener("change", async () => {
        const v = lab.value.trim();
        if (!v) { lab.value = r.label; return; }
        try { await send("PATCH", `/recurring/${encodeURIComponent(r.merchant_key)}`, { label: v }); r.label = v; msg.textContent = "Saved"; } catch (e) { msg.textContent = e.message; }
      });
      const ks = h("select", { class: "bt-select bt-select-sm", "aria-label": `Kind for ${r.label}` }, ...Object.entries(RKIND).map(([v, l]) => h("option", { value: v, text: l })));
      ks.value = r.kind;
      ks.addEventListener("change", async () => { try { await send("PATCH", `/recurring/${encodeURIComponent(r.merchant_key)}`, { kind: ks.value }); toast(`${r.label}: ${RKIND[ks.value]}`); render(); } catch (e) { toast(e.message); } });
      ul.append(h("li", { class: "bt-rec-row" },
        h("span", { class: "bt-up-date" }, h("b", { text: String(toD(r.next_due).getUTCDate()) }), h("small", { text: monthOf(r.next_due) })),
        h("div", { class: "bt-rec-main" }, h("div", { class: "bt-inline" }, lab, msg), h("p", { class: "bt-muted", text: `${every(r)} · next ${fmtDate(r.next_due, { dow: true })} · ≈ ${fmtWhole(per(r))} a cycle` })),
        h("span", { class: "bt-rec-amt", text: amt(r) }), ks,
        iconBtn("✕", `Stop tracking ${r.label}`, () => setStatus(r, "dismissed", `Stopped tracking ${r.label}`), "bt-rm")));
    }
    if (!tracked.length) ul.append(h("li", { class: "bt-muted bt-pad", text: "Nothing tracked yet. Confirm a suggestion, or open a payment and choose “Repeats…”." }));
    tsec.append(ul);
    el.append(tsec);
    if (dismissed.length) {
      el.append(h("details", { class: "bt-card bt-dismissed" }, h("summary", { class: "bt-rules-sum" }, h("span", { class: "bt-card-title", text: `Dismissed (${dismissed.length})` })),
        h("ul", { class: "bt-list" }, ...dismissed.map((r) => h("li", { class: "bt-dis-row" }, h("span", { text: r.label }), h("span", { class: "bt-muted", text: `${amt(r)} ${every(r)}` }),
          btn("Restore", () => setStatus(r, "detected", `${r.label} is a suggestion again`), { kind: "ghost", cls: "bt-btn-sm" }))))));
    }
  }

  // ================================================================ GOALS
  async function screenGoals(el, mine) {
    const d = await get("/goals");
    if (mine !== seq) return;
    const goals = list(d, "rows", "goals").filter((g) => !g.archived);
    const saved = goals.reduce((a, g) => a + (g.saved_cents || 0), 0), target = goals.reduce((a, g) => a + (g.target_cents || 0), 0);
    const hd = screenHead("Savings goals", goals.length ? `${fmtWhole(saved)} saved` : "No goals yet",
      goals.length ? `of ${fmtWhole(target)} across ${plural(goals.length, "goal")}` : "Set a target and see how much each cycle needs to put aside.",
      btn("+ New goal", () => openGoalEditor(null), { kind: "primary" }));
    const grid = h("div", { class: "bt-goal-grid" });
    for (const g of goals) {
      const l = goalLine(g);
      const p = Math.min(100, Math.round(((g.saved_cents || 0) / Math.max(g.target_cents, 1)) * 100));
      const src = g.product ? `Tracks the ${g.product} balance` : g.category_id ? "Tracks a savings category" : "Updated by hand";
      grid.append(h("article", { class: "bt-card bt-goal", "aria-labelledby": `bt-goal-${g.id}` },
        h("div", { class: "bt-goal-head" }, catIcon(g, "lg"), h("div", { class: "bt-goal-title" }, h("h2", { id: `bt-goal-${g.id}`, text: g.name }), h("p", { class: "bt-muted", text: src })),
          h("span", { class: `bt-chip-word bt-tone-${l.tone}`, text: l.word }), iconBtn("✎", `Edit goal ${g.name}`, () => openGoalEditor(g))),
        h("p", { class: "bt-goal-num" }, h("b", { text: fmtWhole(g.saved_cents || 0) }), ` of ${fmtWhole(g.target_cents)}`, h("span", { class: "bt-muted", text: ` · ${p}%` })),
        goalBar(g), h("p", { class: "bt-goal-pace", text: l.text })));
    }
    if (!goals.length) grid.append(card("bt-empty", h("p", { text: "A goal can follow an account balance (like a savings vault) or a savings category." }), btn("Create a goal", () => openGoalEditor(null), { kind: "primary" })));
    el.replaceChildren(hd.el, grid);
  }
  function openGoalEditor(g) {
    const isNew = !g;
    g = g || { colour: "#5fc6e8", icon: "🎯" };
    openSheet(isNew ? "New goal" : `Edit ${g.name}`, async (body, foot, close) => {
      const [cat, pd] = await Promise.all([catalog(), get("/products").catch(() => ({ rows: [] }))]);
      const products = list(pd, "rows", "products");
      const name = h("input", { class: "bt-input", maxlength: "40", value: g.name || "", "data-autofocus": "" });
      const target = h("input", { class: "bt-input bt-money-in", inputmode: "decimal", value: toInput(g.target_cents || 0), placeholder: "4000" });
      const date = h("input", { class: "bt-input", type: "date", value: g.target_date || "" });
      let mode = g.product ? "product" : g.category_id ? "category" : "manual";
      const prodSel = h("select", { class: "bt-select", "aria-label": "Account" }, ...products.map((p) => h("option", { value: p.product,
        text: `${p.product} · ${fmtEur(p.last_balance_cents || 0)}${p.last_date ? ` on ${fmtDate(p.last_date)}` : ""}${p.counted ? "" : " · not in totals"}` })));
      if (g.product) prodSel.value = g.product;
      const catSel = catSelect(cat, g.category_id || "", { filter: (c) => c.kind === "savings", empty: "Choose a savings category…" });
      catSel.setAttribute("aria-label", "Savings category");
      const hasSavingsCats = pickable(cat, (c) => c.kind === "savings").length > 0;
      const start = h("input", { class: "bt-input bt-money-in", inputmode: "decimal", value: toInput(g.start_cents || 0), placeholder: "0" });
      const startLabel = h("label", { class: "bt-label" });
      const startHelp = h("p", { class: "bt-help" });
      const prodBox = h("div", { class: "bt-track-detail" }, products.length ? prodSel : h("p", { class: "bt-help", text: "No accounts found yet. Import a statement first." }),
        h("p", { class: "bt-help", text: "Progress is that account's latest balance, interest included." }));
      const catBox = h("div", { class: "bt-track-detail" }, hasSavingsCats ? catSel : h("p", { class: "bt-help", text: "No savings categories yet. Create one with the kind “Savings” on the Categories screen." }),
        h("p", { class: "bt-help", text: "Every payment filed under it counts as a contribution; money taken back out reduces it." }));
      const radios = h("div", { class: "bt-kinds", role: "radiogroup", "aria-label": "What tracks progress" });
      const opts = [["product", "An account balance", "Follow a Revolut account, like a savings vault."], ["category", "A savings category", "Add up the payments you file under it."], ["manual", "By hand", "Type in what you've saved."]];
      function syncMode() {
        prodBox.hidden = mode !== "product"; catBox.hidden = mode !== "category";
        startLabel.textContent = mode === "manual" ? "Saved so far" : mode === "product" ? "Add to the balance" : "Already saved before these payments";
        startHelp.textContent = mode === "product" ? "Usually €0. Use it for money held somewhere else." : "";
      }
      for (const [k, label, help] of opts) {
        const rid = `bt-track-${k}`;
        const r = h("input", { type: "radio", name: "bt-track", id: rid, value: k, class: "bt-radio" });
        r.checked = k === mode;
        r.addEventListener("change", () => { mode = k; syncMode(); });
        radios.append(h("label", { class: "bt-kind-opt", for: rid }, r, h("span", {}, h("b", { text: label }), h("small", { text: help }))));
        if (k === "product") radios.append(prodBox);
        if (k === "category") radios.append(catBox);
      }
      const sid = "bt-goal-start"; start.id = sid; startLabel.setAttribute("for", sid);
      const colour = colourField(g.colour);
      const icon = iconField(g.icon);
      const err = h("p", { class: "bt-err", role: "alert" });
      body.append(field("Name", name), h("div", { class: "bt-two" }, field("Target (€)", target), field("Target date (optional)", date)),
        h("fieldset", { class: "bt-fieldset" }, h("legend", { class: "bt-label", text: "What tracks progress" }), radios),
        h("div", { class: "bt-field" }, startLabel, start, startHelp), colour.el, icon.el);
      syncMode();
      if (!isNew) body.append(h("details", { class: "bt-danger" }, h("summary", { text: "Archive goal" }), h("p", { class: "bt-help", text: "Hides the goal. Nothing else changes." }),
        confirmBtn("Archive goal", "Archive — sure?", async () => { try { await send("POST", `/goals/${g.id}/archive`, {}); close(false); toast(`${g.name} archived`); render(); } catch (e) { err.textContent = e.message; } })));
      body.append(err);
      foot.append(btn(isNew ? "Create goal" : "Save", async () => {
        err.textContent = "";
        const tc = parseEur(target.value), sc = parseEur(start.value);
        if (!name.value.trim()) { err.textContent = "Give the goal a name."; name.focus(); return; }
        if (!(tc > 0)) { err.textContent = "Set a target above €0."; target.focus(); return; }
        if (Number.isNaN(sc)) { err.textContent = "The starting amount isn't a number."; start.focus(); return; }
        if (mode === "product" && !prodSel.value) { err.textContent = "Choose an account."; return; }
        if (mode === "category" && !catSel.value) { err.textContent = "Choose a savings category."; return; }
        const payload = { name: name.value.trim(), target_cents: tc, target_date: date.value || null, start_cents: sc,
          product: mode === "product" ? prodSel.value : null, category_id: mode === "category" ? Number(catSel.value) : null, colour: colour.get(), icon: icon.get() || "🎯" };
        try { if (isNew) await send("POST", "/goals", payload); else await send("PATCH", `/goals/${g.id}`, payload); close(false); toast(`${payload.name} ${isNew ? "created" : "saved"}`); render(); }
        catch (e) { err.textContent = e.message; }
      }, { kind: "primary" }), btn("Cancel", () => close(), { kind: "ghost" }));
    });
  }

  // ================================================================ IMPORT
  async function screenImport(el, mine) {
    if (root().dataset.demo === "true") {
      el.replaceChildren(screenHead("Import a statement", "Statement imports are disabled in the demo.").el,
        card("bt-imp-hist-card", cardHead("Import into your own budget"),
          h("p", {}, "Start a separate budget with ", h("code", { text: "paycycle serve" }), ", then open Import and choose your Revolut CSV."),
          h("p", {}, "From the terminal, select your budget and run ", h("code", { text: "paycycle import FILE" }), "."),
          h("p", {}, h("a", { href: "https://github.com/brookewhatnall/paycycle#import-your-statement", text: "Import instructions" }))));
      return;
    }
    const [s, imps] = await Promise.all([summary(), get("/imports").catch(() => ({ rows: [] }))]);
    if (mine !== seq) return;
    const hist = list(imps, "rows", "imports");
    const cov = s.cycle && s.cycle.coverage_until;
    const hd = screenHead("Import a statement", cov ? `Data up to ${fmtDate(cov, { year: true })}` : "No data yet",
      hist.length ? `Last import ${fmtDate(String(hist[0].created_at).slice(0, 10))} · ${plural(hist.length, "import")} so far` : "Drop a Revolut CSV below to start.");
    const file = h("input", { type: "file", accept: ".csv,text/csv", class: "bt-file", tabindex: "-1", "aria-hidden": "true" });
    const status = h("div", { class: "bt-imp-status", "aria-live": "polite" });
    const chooseB = btn(ui.impBusy ? "Importing…" : "Choose a CSV file", () => file.click(), { kind: "primary", disabled: ui.impBusy });
    const zone = h("div", { class: "bt-drop" },
      h("span", { class: "bt-drop-ico", "aria-hidden": "true", text: "⇪" }),
      h("p", { class: "bt-drop-title", text: "Drop the CSV here" }), h("p", { class: "bt-muted", text: "or" }), chooseB, file,
      h("p", { class: "bt-help", text: "Revolut app → Accounts → Statement → Excel/CSV, all accounts, choose the date range." }),
      h("p", { class: "bt-help", text: "Importing the same months again is safe: payments already here are skipped or updated, never doubled." }));
    function drawStatus() {
      status.replaceChildren();
      if (ui.impErr) status.append(card("bt-error", h("p", { class: "bt-err-title", text: "That file wasn't imported" }), h("p", { text: ui.impErr })));
      const r = ui.imp;
      if (r) {
        const parts = [`${r.new || 0} new`, `${r.updated || 0} updated`, `${r.skipped || 0} skipped (reverted)`, `${r.auto_filed || 0} filed automatically`];
        const kids = [h("p", { class: "bt-k", text: "Imported" }), h("p", { class: "bt-imp-line", text: parts.join(" · ") })];
        if (r.uncategorized) kids.push(btn(`${plural(r.uncategorized, "payment")} need a category → Review`, () => go("review", { focusMain: true }), { kind: "primary", cls: "bt-btn-sm" }));
        else kids.push(h("p", { class: "bt-tone-ok", text: "✓ Everything has a category." }));
        status.append(card("bt-imp-ok", ...kids));
      }
    }
    async function handle(f) {
      ui.impErr = ""; ui.imp = null;
      if (!f) return;
      if (!/\.csv$/i.test(f.name) && !/csv|text\/plain/.test(f.type)) { ui.impErr = "That isn't a CSV file. Export the statement as Excel/CSV in the Revolut app."; drawStatus(); return; }
      if (f.size > 5e6) { ui.impErr = "That file is larger than 5 MB. Export a shorter date range."; drawStatus(); return; }
      ui.impBusy = true; chooseB.disabled = true; chooseB.textContent = "Importing…";
      status.replaceChildren(h("p", { class: "bt-muted", text: `Reading ${f.name}…` }));
      const text = await new Promise((res, rej) => { const rd = new FileReader(); rd.onload = () => res(String(rd.result)); rd.onerror = () => rej(new Error("Couldn't read that file.")); rd.readAsText(f); }).catch((e) => { ui.impErr = e.message; return null; });
      if (text != null) {
        try { ui.imp = await send("POST", "/import", { filename: f.name, text }); toast(`Imported ${ui.imp.new || 0} new payments`); }
        catch (e) { ui.impErr = e.message; }
      }
      ui.impBusy = false;
      if (active && ui.screen === "import") render();
    }
    file.addEventListener("change", () => { const f = file.files && file.files[0]; file.value = ""; handle(f); });
    zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("bt-drop-on"); });
    zone.addEventListener("dragleave", () => zone.classList.remove("bt-drop-on"));
    zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("bt-drop-on"); handle(e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]); });
    drawStatus();
    const hl = h("ul", { class: "bt-list bt-imp-hist" });
    for (const r of hist) {
      const when = String(r.created_at || "");
      hl.append(h("li", { class: "bt-imp-row" },
        h("span", { class: "bt-imp-when" }, h("b", { text: fmtDate(when.slice(0, 10), { year: true }) }), h("small", { class: "bt-muted", text: when.length > 15 ? when.slice(11, 16) : "" })),
        h("span", { class: "bt-imp-file" }, h("span", { class: "bt-imp-name", text: r.filename || "statement.csv" }), h("small", { class: "bt-muted", text: `via ${r.via || "tab"}` })),
        h("span", { class: "bt-imp-counts", text: `${r.rows_new || 0} new · ${r.rows_updated || 0} updated · ${r.rows_skipped || 0} skipped` })));
    }
    if (!hist.length) hl.append(h("li", { class: "bt-muted bt-pad", text: "No imports yet." }));
    el.replaceChildren(hd.el, h("div", { class: "bt-imp-grid" }, zone, status), card("bt-imp-hist-card", cardHead("Import history"), hl));
  }

  const SCREEN_FN = { overview: screenOverview, transactions: screenTransactions, review: screenReview, categories: screenCategories,
    recurring: screenRecurring, goals: screenGoals, import: screenImport };

  // ---------------------------------------------------------------- lifecycle
  function open(apiFn) {
    api = apiFn; active = true;
    invalidate();
    try {
      const m = /^#budget\/([a-z]+)/.exec((typeof location !== "undefined" && location.hash) || "");
      if (m && SCREEN_FN[m[1]]) ui.screen = m[1];
    } catch { /* no location */ }
    render();
  }
  function clear() {
    active = false; seq++;
    closePop(false); closeSheet(false);
    if (ro) ro.disconnect();
    charts.clear();
    clearTimeout(toastTimer);
  }
  if (typeof window.addEventListener === "function") {
    window.addEventListener("hashchange", () => {
      if (!active) return;
      const m = /^#budget\/([a-z]+)/.exec(location.hash || "");
      if (m && SCREEN_FN[m[1]] && m[1] !== ui.screen) { ui.screen = m[1]; render(); }
    });
  }

  return { open, clear, _t: { niceMax, fmtEur, cumulative, axis, parseEur, fmtShort } };
})();
