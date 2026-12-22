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
