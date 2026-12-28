// Tiny DOM + formatting helpers. All text goes in via textContent (el()),
// never innerHTML: listing data comes from third-party sites.
import { getLocale, t } from "./i18n.js";

/**
 * @template {keyof HTMLElementTagNameMap} K
 * @param {K} tag
 * @param {Record<string, any>} [attrs]
 * @param {...any} children
 * @returns {HTMLElementTagNameMap[K]}
 */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v === null || v === undefined) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on") && typeof v === "function")
      node.addEventListener(k.slice(2), v);
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

// replaceChildren/append turn null into the text "null": always go through these.
function clean(kids) {
  return kids
    .flat(Infinity)
    .filter((k) => k !== null && k !== undefined && k !== false);
}
export function mount(parent, ...kids) {
  parent.replaceChildren(...clean(kids));
  return parent;
}
export function add(parent, ...kids) {
  parent.append(...clean(kids));
  return parent;
}

export function pct(v, digits = 1) {
  return `${new Intl.NumberFormat(getLocale(), { maximumFractionDigits: digits ? 1 : 0, minimumFractionDigits: digits ? 1 : 0, signDisplay: "exceptZero" }).format(v)}%`;
}

// Only http(s) links from listing data (no javascript: URLs).
export function safeUrl(url) {
  try {
    const u = new URL(url);
    return u.protocol === "http:" || u.protocol === "https:" ? u.href : null;
  } catch {
    return null;
  }
}

// Reuse the formatter across cards while respecting live language changes.
const numberFormats = new Map();
function numberFormat(maximumFractionDigits) {
  const locale = getLocale();
  const key = `${locale}:${maximumFractionDigits}`;
  if (!numberFormats.has(key)) {
    numberFormats.set(
      key,
      new Intl.NumberFormat(locale, { maximumFractionDigits }),
    );
  }
  return numberFormats.get(key);
}

export function num(v) {
  return v === null || v === undefined || v === ""
    ? "—"
    : numberFormat(0).format(Number(v));
}

export function dec(v) {
  return v === null || v === undefined || v === ""
    ? "—"
    : numberFormat(2).format(Number(v));
}

export function money(currency, v) {
  return v === null || v === undefined ? "—" : `${currency || "USD"} ${num(v)}`;
}

export function fmtDate(d, short = false) {
  const date = d instanceof Date ? d : new Date(d);
  return new Intl.DateTimeFormat(
    getLocale(),
    short
      ? { day: "2-digit", month: "2-digit", year: "2-digit" }
      : { day: "2-digit", month: "2-digit", year: "numeric" },
  ).format(date);
}

export function ago(d, now = new Date()) {
  if (!d) return t("time.never");
  const secs = Math.floor((now.getTime() - new Date(d).getTime()) / 1000);
  if (secs < 60) return t("time.now");
  if (secs < 3600)
    return t("time.minutes", { count: num(Math.floor(secs / 60)) });
  if (secs < 86400 - 1800)
    return t("time.hours", {
      count: num(Math.max(1, Math.round(secs / 3600))),
    });
  const days = Math.max(1, Math.floor(secs / 86400));
  return t(days === 1 ? "time.days_one" : "time.days_many", {
    count: num(days),
  });
}

let toastTimer;
export function toast(message, action = null, ms = 3000) {
  let node = /** @type {HTMLElement} */ (document.querySelector(".toast"));
  if (!node) {
    node = el("div", { class: "toast", role: "status" });
    document.body.append(node);
  }
  node.textContent = message;
  if (action) {
    // One inline action (e.g. Undo) that runs once and closes the toast.
    const button = el(
      "button",
      { type: "button", class: "toast-action" },
      action.label,
    );
    button.addEventListener("click", () => {
      node.hidden = true;
      clearTimeout(toastTimer);
      action.run();
    });
    node.append(" ", button);
  }
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(
    () => {
      node.hidden = true;
    },
    action ? Math.max(ms, 8000) : ms,
  );
}

// ---- whole-card click (was card-click.js; merged to save a request on the critical path) ----
// A whole listing card opens the listing, but a click on a real control, a link, or the end of a text
// selection must keep doing what it always did. The title link stays the keyboard and screen reader way in.
export const INTERACTIVE_SELECTOR =
  "a, button, input, select, textarea, label, summary, details, [role='button']";

/**
 * @param {{target?: any, button?: number, defaultPrevented?: boolean, ctrlKey?: boolean, metaKey?: boolean, shiftKey?: boolean, altKey?: boolean}} ev
 * @param {string} selectionText what window.getSelection() currently holds
 */
export function shouldOpenCard(ev, selectionText = "") {
  if (ev.defaultPrevented || (ev.button ?? 0) !== 0) return false;
  if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) return false;
  if (selectionText.length > 0) return false;
  const target = ev.target;
  if (!target || typeof target.closest !== "function") return false;
  return !target.closest(INTERACTIVE_SELECTOR);
}

// ---- page structure (Issue #426): the answer first, the detail on request ----

/** The views of one section, as links: [hash, label] with the open one marked. */
export function subnav(label, items, current) {
  return el(
    "nav",
    { class: "subnav", "aria-label": label },
    items.map(([href, text]) =>
      el("a", { href, "aria-current": href === current ? "page" : null }, text),
    ),
  );
}

export const exploreNav = (current) =>
  subnav(
    t("nav.all"),
    [
      ["#/all", t("explore.list")],
      ["#/map", t("map.title")],
      ["#/market", t("market.title")],
    ],
    current,
  );

export const sitesNav = (current) =>
  subnav(
    t("nav.sites"),
    [
      ["#/sites", t("nav.sites")],
      ["#/requests", t("nav.requests")],
    ],
    current,
  );

const FOLDS_KEY = "pw-open-folds";
function openFolds() {
  try {
    const saved = JSON.parse(localStorage.getItem(FOLDS_KEY) || "[]");
    return Array.isArray(saved) ? saved : [];
  } catch {
    return [];
  }
}

/**
 * A closed section whose title row already gives the answer. The ones a person opens stay open on the
 * next page (this browser only), unless `open` decides it.
 * @param {{key: string, title: any, answer?: any, open?: boolean}} head
 * @param {...any} body
 */
export function fold({ key, title, answer = null, open }, ...body) {
  const remember = open === undefined;
  const node = el(
    "details",
    {
      class: `fold ${key}`,
      open: remember ? openFolds().includes(key) : open,
    },
    el(
      "summary",
      {},
      el("h2", {}, title),
      el("span", { class: "fold-answer" }, answer),
    ),
    el("div", { class: "fold-body" }, clean(body)),
  );
  if (remember)
    node.addEventListener("toggle", () => {
      const others = openFolds().filter((k) => k !== key);
      try {
        localStorage.setItem(
          FOLDS_KEY,
          JSON.stringify(node.open ? [...others, key] : others),
        );
      } catch {
        /* storage blocked: closed again next time */
      }
    });
  return node;
}

const panelOpen = new Map();
/**
 * The less used filters behind one button that says how many are on. It starts open when the page arrives
 * with some of them set, and keeps the person's choice while they filter.
 * @param {string} id
 * @param {number} active
 * @param {boolean} startOpen
 * @param {...any} controls
 */
export function filterPanel(id, active, startOpen, ...controls) {
  const open = panelOpen.get(id) ?? startOpen;
  const panel = el(
    "div",
    { class: "filter-panel", id: `${id}-panel`, hidden: !open },
    clean(controls),
  );
  const button = el(
    "button",
    {
      type: "button",
      class: `btn filter-toggle${active ? " on" : ""}`,
      id: `${id}-toggle`,
      "aria-expanded": String(open),
      "aria-controls": panel.id,
      onclick: () => {
        panel.hidden = !panel.hidden;
        panelOpen.set(id, !panel.hidden);
        button.setAttribute("aria-expanded", String(!panel.hidden));
      },
    },
    active ? t("filters.n", { count: num(active) }) : t("filters.button"),
  );
  return { button, panel };
}
