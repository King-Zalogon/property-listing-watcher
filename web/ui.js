// Tiny DOM + formatting helpers. All text goes in via textContent (el()),
// never innerHTML: listing data comes from third-party sites.

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v === null || v === undefined) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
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
  return kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false);
}
export function mount(parent, ...kids) {
  parent.replaceChildren(...clean(kids));
  return parent;
}
export function add(parent, ...kids) {
  parent.append(...clean(kids));
  return parent;
}

const PCT = new Intl.NumberFormat("es-AR", { maximumFractionDigits: 1, minimumFractionDigits: 1, signDisplay: "exceptZero" });
const PCT0 = new Intl.NumberFormat("es-AR", { maximumFractionDigits: 0, signDisplay: "exceptZero" });
export function pct(v, digits = 1) {
  return `${(digits ? PCT : PCT0).format(v)}%`;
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

const NUM = new Intl.NumberFormat("es-AR", { maximumFractionDigits: 0 });
const DEC = new Intl.NumberFormat("es-AR", { maximumFractionDigits: 2 });

export function num(v) {
  return v === null || v === undefined || v === "" ? "—" : NUM.format(Number(v));
}

export function dec(v) {
  return v === null || v === undefined || v === "" ? "—" : DEC.format(Number(v));
}

export function money(currency, v) {
  return v === null || v === undefined ? "—" : `${currency || "USD"} ${num(v)}`;
}

export function fmtDate(d, short = false) {
  const date = d instanceof Date ? d : new Date(d);
  const dd = String(date.getDate()).padStart(2, "0");
  const mm = String(date.getMonth() + 1).padStart(2, "0");
  const yyyy = date.getFullYear();
  return short ? `${dd}/${mm}/${String(yyyy).slice(2)}` : `${dd}/${mm}/${yyyy}`;
}

export function ago(d, now = new Date()) {
  if (!d) return "never";
  const secs = Math.floor((now - new Date(d)) / 1000);
  if (secs < 60) return "just now";
  if (secs < 3600) return `${Math.floor(secs / 60)} min ago`;
  if (secs < 86400 - 1800) return `${Math.max(1, Math.round(secs / 3600))} h ago`;
  const days = Math.max(1, Math.floor(secs / 86400));
  return days === 1 ? "1 day ago" : `${days} days ago`;
}

let toastTimer;
export function toast(message) {
  let node = document.querySelector(".toast");
  if (!node) {
    node = el("div", { class: "toast", role: "status" });
    document.body.append(node);
  }
  node.textContent = message;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, 3000);
}
