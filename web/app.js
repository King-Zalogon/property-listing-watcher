// Property Watcher web viewer: hash-routed single page over the cloud copy.
//   #/                 matches (filters in the hash query: show, sort, search, hide_seen)
//   #/listing/<id>     one listing: price history, triage, note
//   #/all              every active listing, matching or not (filter: no neighborhood)
//   #/searches         the search criteria (filters): edit, add, delete; the laptop applies them
//   #/sites            site health + recent runs + the Run now button
//   #/requests         ask the laptop to start watching a new site
import { api, ApiError, currentEmail, currentUserId, isConfigured, isSignedIn, signIn, signOut } from "./api.js";
import { missingAgencyUrls, normalizeAgencyUrl, parseAgencyList, PUBLIC_AGENCY_LIST_URL } from "./agency-list.js";
import { priceChart } from "./chart.js";
import { getLang, hasChosenLang, setLang, t } from "./i18n.js";
import { noSearchBanner, renderStart, renderWelcomePage, welcomeCard } from "./onboarding.js";
import { DEFAULT_PAGE_SIZE, PAGE_SIZES, pageCount, pageWindow } from "./pager.js";
import { add, ago, dec, el, fmtDate, money, mount, num, pct, safeUrl, toast } from "./ui.js";

const main = document.getElementById("main");
const topbar = document.querySelector(".topbar");
const ZALONLINE_WORKSPACE_URL = "https://zalonline.vercel.app/";

function workspaceLink() {
  return el("div", { class: "workspace-return" },
    el("a", { class: "btn", href: ZALONLINE_WORKSPACE_URL }, "Back to Zalonline"));
}

// ---- routing ----------------------------------------------------------------

function parseHash() {
  const raw = location.hash.replace(/^#/, "") || "/";
  const [path, query = ""] = raw.split("?");
  return { path, params: new URLSearchParams(query) };
}

function setParams(params) {
  const { path } = parseHash();
  const q = params.toString();
  history.replaceState(null, "", `#${path}${q ? `?${q}` : ""}`);
  route();
}

const langToggle = document.getElementById("lang-toggle");
if (langToggle) {
  langToggle.addEventListener("click", () => {
    setLang(getLang() === "es" ? "en" : "es");
    route();
  });
}

async function route() {
  if (langToggle) langToggle.textContent = getLang() === "es" ? "EN" : "ES";   // the language you would switch to
  document.documentElement.lang = getLang();
  renderVersion();
  renderNewBadge();
  if (!isConfigured()) return renderUnconfigured();
  if (!isSignedIn()) return renderLogin();
  topbar.hidden = false;
  const { path, params } = parseHash();
  const section = path.startsWith("/listing/") ? "matches" : path.slice(1) || "matches";
  document.querySelectorAll("[data-nav]").forEach((a) => {
    const on = a.dataset.nav === section;
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  try {
    if (path.startsWith("/listing/")) await renderListing(path.split("/")[2]);
    else if (path === "/all") await renderAll(params);
    else if (path === "/account") await renderAccount();
    else if (path === "/start") await renderStart(main);
    else if (path === "/welcome") renderWelcomePage(main);
    else if (path === "/searches") await renderSearches();
    else if (path === "/sites") await renderSites();
    else if (path === "/requests") await renderRequests();
    else await renderMatches(params);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return renderLogin("Your session ended. Please sign in again.");
    mount(main, el("h1", {}, "Something went wrong"),
      el("div", { class: "banner bad", role: "alert" }, err.message || String(err)),
      el("button", { class: "btn", type: "button", onclick: route }, "Try again"));
  }
}

window.addEventListener("hashchange", route);

// ---- new matches badge (Issue #164) ---------------------------------------------------------

let newBadgeCache = { at: 0, count: 0 };
// The number of new matches since the previous visit, on the Matches tab. Cheap (one count in the database) and
// cached for 30 s; `force` after the Matches page has just moved the baseline.
async function renderNewBadge(force = false) {
  const slot = document.getElementById("nav-new");
  if (!slot) return;
  if (!isSignedIn()) { slot.hidden = true; return; }
  if (force || Date.now() - newBadgeCache.at > 30000) {
    try {
      const state = await api.userState();
      const baseline = state && state.previous_visit_at ? new Date(state.previous_visit_at) : null;
      newBadgeCache = { at: Date.now(), count: await api.newMatchesSince(baseline) };
    } catch { newBadgeCache = { at: Date.now(), count: 0 }; }
  }
  const n = newBadgeCache.count;
  slot.hidden = n <= 0;
  slot.textContent = n > 0 ? String(n) : "";
  slot.title = n > 0 ? `${n} new since your last visit` : "";
}

// ---- version ------------------------------------------------------------------------

const versionText = (v) => v ? `v${v.version}${v.commit ? ` (${v.commit}${v.branch && v.branch !== "main" ? `, ${v.branch}` : ""})` : ""}` : "unknown";

// "Viewer v0.5.0 (64ad320) · laptop v0.5.0 (64ad320)", with a warning when the two differ (Issue #180).
let syncVersionCache = { at: 0, value: null };
async function renderVersion() {
  const slot = document.getElementById("app-version");
  if (!slot) return;
  const viewer = api.buildVersion();
  let laptop = null;
  if (isSignedIn()) {
    if (Date.now() - syncVersionCache.at > 30000) {      // not on every navigation
      syncVersionCache = { at: Date.now(), value: await api.syncVersion().catch(() => null) };
    }
    laptop = syncVersionCache.value;
  }
  const mine = viewer && viewer.version ? viewer : null;
  const parts = [`Viewer ${versionText(mine)}`];
  if (laptop) parts.push(`${laptop.where === "hosted" ? "hosted runner" : "laptop"} ${versionText(laptop)}`);
  const differ = mine && laptop && (mine.version !== laptop.version || (mine.commit && laptop.commit && mine.commit !== laptop.commit));
  slot.textContent = parts.join(" · ") + (differ ? " · ⚠ different versions: update the older one" : "");
  slot.classList.toggle("warn", Boolean(differ));
}

// ---- sign in ------------------------------------------------------------------

function renderUnconfigured() {
  topbar.hidden = true;
  mount(main, el("div", { class: "login card" },
    el("h1", {}, "Not configured"),
    el("p", { class: "muted" }, "config.js has no Supabase URL / anon key. Set SUPABASE_URL and SUPABASE_ANON_KEY in the Vercel project and redeploy."),
    workspaceLink()));
}

function renderLogin(message) {
  topbar.hidden = true;
  const error = el("div", { class: "banner bad", role: "alert", hidden: !message }, message || "");
  const email = el("input", { type: "email", name: "email", autocomplete: "username", required: true, id: "email" });
  const password = el("input", { type: "password", name: "password", autocomplete: "current-password", required: true, id: "password" });
  const submit = el("button", { class: "btn btn-primary", type: "submit" }, "Sign in");
  const form = el("form", { class: "login card", onsubmit: async (e) => {
    e.preventDefault();
    submit.disabled = true;
    error.hidden = true;
    try {
      await signIn(email.value.trim(), password.value);
      route();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
      submit.disabled = false;
    }
  } },
    el("h1", {}, "🏠 Property Watcher"),
    el("p", { class: "muted" }, "Sign in to browse the listings your laptop found."),
    error,
    el("label", { class: "field", for: "email" }, el("span", {}, "E-mail"), email),
    el("label", { class: "field", for: "password" }, el("span", {}, "Password"), password),
    submit,
    workspaceLink());
  mount(main, form);
  email.focus();
}

document.getElementById("sign-out").addEventListener("click", async () => {
  await signOut();
  location.hash = "#/";
  renderLogin();
});

document.getElementById("theme-toggle").addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme") || "dark";
  const next = cur === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  try { localStorage.setItem("pw-theme", next); } catch { /* ignore */ }
});

// ---- shared bits ----------------------------------------------------------------

function triageOf(listing) {
  return listing.triage || { seen: false, dismissed_at: null, note: "" };
}

async function saveTriage(listing, fields) {
  const merged = { ...triageOf(listing), ...fields };
  const rows = await api.saveTriage(listing.id, {
    seen: merged.seen, dismissed_at: merged.dismissed_at, note: merged.note || "",
  });
  listing.triage = rows && rows[0] ? rows[0] : merged;
  return listing.triage;
}

const pct0 = (v) => pct(v, 0);

function vsArea(listing) {
  if (listing.vs_area_pct === null || listing.vs_area_pct === undefined) return null;
  const value = listing.vs_area_pct;
  const cls = value <= -5 ? "below" : value >= 5 ? "above" : "";
  return el("span", { class: `vs-area ${cls}`,
    title: `Area median USD ${num(listing.area_median)}/m² across ${listing.area_count} active listings in ${listing.neighborhood}` },
    `${pct0(value)} vs area`);
}

// ---- since your last visit (Issue #159) -------------------------------------------------

const VISIT_GAP_MS = 30 * 60 * 1000;   // a load this soon after the last one is the same visit
const VISIT_WRITE_EVERY_MS = 60 * 1000;

// Records this visit and returns the baseline to compare against (the visit before this one), or null on
// the first visit ever. Stored per person in user_state, so it follows them across browsers.
async function trackVisit() {
  const state = await api.userState().catch(() => null);
  if (state && state.prefs && state.prefs.lang && !hasChosenLang()) setLang(state.prefs.lang);
  const now = Date.now();
  const last = state && state.last_visit_at ? new Date(state.last_visit_at).getTime() : null;
  let baseline = state && state.previous_visit_at ? new Date(state.previous_visit_at).getTime() : null;
  if (last === null || now - last > VISIT_GAP_MS) {          // a new visit: the previous one becomes the baseline
    baseline = last;
    await api.saveVisit({ previous_visit_at: last === null ? null : new Date(last).toISOString(),
      last_visit_at: new Date(now).toISOString() }).catch(() => {});
  } else if (now - last > VISIT_WRITE_EVERY_MS) {            // same visit: just keep "last" fresh
    await api.saveVisit({ last_visit_at: new Date(now).toISOString() }).catch(() => {});
  }
  return baseline === null ? null : new Date(baseline);
}

// A dismissed listing comes back once its price drops again after the dismissal (as in the local app).
function isDismissed(listing, drops) {
  const t = triageOf(listing);
  if (!t.dismissed_at) return false;
  const dropped = drops.get(listing.id);
  return !(dropped && new Date(dropped) > new Date(t.dismissed_at));
}

function badges(listing) {
  const out = [];
  if (listing.is_new) out.push(el("span", { class: "badge badge-new" }, "NEW"));
  if (listing.status === "reserved") out.push(el("span", { class: "badge badge-reserved" }, "RESERVED"));
  if (listing.price_change_pct !== null && listing.price_change_pct !== undefined) {
    const down = listing.price_change_pct < 0;
    out.push(el("span", { class: `badge ${down ? "badge-down" : "badge-up"}` },
      `${down ? "down" : "up"} ${pct(listing.price_change_pct, 0)}`));
  }
  const dismissed = listing.eff_dismissed !== undefined ? listing.eff_dismissed : Boolean(triageOf(listing).dismissed_at);
  if (dismissed) out.push(el("span", { class: "badge badge-muted" }, "DISMISSED"));
  else if (listing.restored_by_drop) out.push(el("span", { class: "badge badge-down" }, "BACK: PRICE DROPPED"));
  return out;
}

async function freshnessLine() {
  const last = await api.lastPush().catch(() => null);
  return el("p", { class: "muted kind" },
    last ? `Last synced from the laptop ${ago(last)} (${fmtDate(new Date(last))}).` : "Not synced from the laptop yet.");
}

// ---- matches ----------------------------------------------------------------------

// key -> [label, ascending value fn (null = missing), default direction]. Mirrors
// watcher/services/matching.py SORTS; missing values sort last in both directions.
const sortText = (v) => ((v || "").trim().normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase() || null);
const sortNum = (v) => (v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? null : Number(v));
const SORTS = {
  cost_m2: ["Cost/m²", (m) => sortNum(m.cost_per_m2), "asc"],
  price: ["Price", (m) => sortNum(m.usd_price), "asc"],
  newest: ["First seen", (m) => (m.first_seen ? new Date(m.first_seen).getTime() : null), "desc"],
  vs_area: ["Cheapest vs area", (m) => sortNum(m.vs_area_pct), "asc"],
  m2: ["m²", (m) => sortNum(m.m2), "desc"],
  rooms: ["Rooms", (m) => sortNum(m.rooms), "asc"],
  neighborhood: ["Neighborhood", (m) => sortText(m.neighborhood), "asc"],
  address: ["Address", (m) => sortText(m.address_block), "asc"],
  site: ["Site", (m) => sortText(m.site && m.site.name), "asc"],
};

function sortRows(rows, sort, dir) {
  const [, value] = SORTS[sort];
  const sign = dir === "desc" ? -1 : 1;
  const keyed = rows.map((r) => [value(r), r]);
  const present = keyed.filter(([v]) => v !== null)
    .sort(([a], [b]) => sign * (typeof a === "string" ? a.localeCompare(b) : a - b));
  return [...present, ...keyed.filter(([v]) => v === null)].map(([, r]) => r);
}

const HIDE_SEEN_KEY = "pw.hideSeen";
function loadHideSeen() {
  try { return localStorage.getItem(HIDE_SEEN_KEY) === "1"; } catch { return false; }
}
function saveHideSeen(on) {
  try { localStorage.setItem(HIDE_SEEN_KEY, on ? "1" : "0"); } catch { /* storage blocked: stay per-URL */ }
}

async function renderMatches(params) {
  const [rows, fresh, drops, baseline] = await Promise.all([api.matches(), freshnessLine(), api.priceDrops(), trackVisit()]);
  for (const r of rows) {
    r.eff_dismissed = isDismissed(r, drops);
    r.restored_by_drop = Boolean(triageOf(r).dismissed_at) && !r.eff_dismissed;
  }
  const show = params.get("show") || "open";
  const sort = SORTS[params.get("sort")] ? params.get("sort") : "cost_m2";
  // "Hide seen" is remembered per browser (Issue #46): an explicit 0/1 in the hash wins,
  // otherwise the last choice from localStorage (default off).
  const hideSeen = params.has("hide_seen") ? params.get("hide_seen") === "1" : loadHideSeen();
  const search = params.get("search") || "";
  const searches = [...new Set(rows.flatMap((r) => r.searches || []))].sort();

  const scoped = rows.filter((r) => !search || (r.searches || []).includes(search));
  const dismissed = scoped.filter((r) => r.eff_dismissed);
  let visible = show === "dismissed" ? dismissed : scoped.filter((r) => !r.eff_dismissed);
  // New / price-dropped since the previous visit (open listings only), for the strip and "show only these".
  const sinceNew = baseline ? scoped.filter((r) => !r.eff_dismissed && new Date(r.first_seen) > baseline) : [];
  const sinceDrops = baseline ? scoped.filter((r) => !r.eff_dismissed && !sinceNew.includes(r)
    && drops.get(r.id) && new Date(drops.get(r.id)) > baseline) : [];
  const changedOnly = params.get("changed") === "1";
  if (changedOnly) visible = visible.filter((r) => sinceNew.includes(r) || sinceDrops.includes(r));
  const seenCount = visible.filter((r) => triageOf(r).seen).length;  // what the toggle would hide
  if (hideSeen) visible = visible.filter((r) => !triageOf(r).seen);
  const dir = params.get("dir") === "asc" || params.get("dir") === "desc" ? params.get("dir") : SORTS[sort][2];
  visible = sortRows(visible, sort, dir);

  const update = (k, v) => {
    const p = new URLSearchParams(params);
    if (v === null || v === "" || v === false) p.delete(k);
    else p.set(k, v);
    setParams(p);
  };
  const seg = (value, label) => el("button", { type: "button", class: show === value ? "on" : "",
    "aria-pressed": String(show === value), onclick: () => update("show", value === "open" ? null : value) }, label);
  const setSort = (k) => {  // choosing a key resets to that key's default direction
    const p = new URLSearchParams(params);
    p.delete("dir");
    if (k === "cost_m2") p.delete("sort"); else p.set("sort", k);
    setParams(p);
  };
  const sortSelect = el("select", { onchange: (e) => setSort(e.target.value),
    "aria-label": "Sort" }, Object.entries(SORTS).map(([k, [label]]) => el("option", { value: k, selected: k === sort }, label)));
  const dirButton = el("button", { type: "button", class: "btn sort-dir", "data-dir": dir,
    "aria-label": `Sort direction: ${dir === "asc" ? "ascending" : "descending"}. Activate to reverse.`,
    title: dir === "asc" ? "Ascending (click to reverse)" : "Descending (click to reverse)",
    onclick: () => update("dir", dir === "asc" ? "desc" : "asc") }, dir === "asc" ? "▲" : "▼");
  let seenN = seenCount;  // ticking a card's box updates the count in place (no re-render)
  const hideSeenBtn = el("button", { type: "button", id: "hide-seen", class: hideSeen ? "on" : "",
    "aria-pressed": String(hideSeen),
    title: hideSeen ? "Showing only unseen listings. Click to show seen ones again."
      : "Hide the listings you have marked as seen.",
    onclick: () => { saveHideSeen(!hideSeen); update("hide_seen", hideSeen ? "0" : "1"); } },
  `Hide seen (${seenN})`);
  const onSeenChange = (delta) => { seenN += delta; hideSeenBtn.textContent = `Hide seen (${seenN})`; };
  const filters = el("div", { class: "filter-bar" },
    el("div", { class: "segmented", role: "group", "aria-label": "Show" },
      seg("open", `Open (${scoped.length - dismissed.length})`), seg("dismissed", `Dismissed (${dismissed.length})`)),
    searches.length > 1 ? el("label", { class: "inline-field" }, "Search",
      el("select", { onchange: (e) => update("search", e.target.value) },
        el("option", { value: "" }, "All searches"),
        searches.map((s) => el("option", { value: s, selected: s === search }, s)))) : null,
    el("label", { class: "inline-field" }, "Sort", sortSelect), dirButton,
    el("div", { class: "segmented", role: "group", "aria-label": "Seen listings" }, hideSeenBtn));

  renderNewBadge(true);
  const strip = baseline && (sinceNew.length || sinceDrops.length)
    ? el("div", { class: "since-strip", id: "since-strip", role: "status" },
      el("span", {}, "Since your last visit ", el("span", { class: "muted", title: fmtDate(baseline, true) }, `(${ago(baseline)})`), ": "),
      sinceNew.length ? el("strong", {}, `${sinceNew.length} new`) : null,
      sinceNew.length && sinceDrops.length ? " · " : null,
      sinceDrops.length ? el("strong", {}, `${sinceDrops.length} price drop${sinceDrops.length === 1 ? "" : "s"}`) : null,
      changedOnly ? el("a", { href: "#/", onclick: (e) => { e.preventDefault(); update("changed", null); } }, "show all matches")
        : el("a", { href: "#/", onclick: (e) => { e.preventDefault(); update("changed", "1"); } }, "show only these"))
    : (baseline ? el("p", { class: "muted kind", id: "since-strip" }, `Nothing new since your last visit (${ago(baseline)}).`) : null);

  const noSearches = !rows.length && (await api.searches().catch(() => [null])).length === 0;
  const list = visible.length
    ? el("div", { class: "matches" }, visible.map((m) => matchCard(m, searches.length > 1, onSeenChange)))
    : noSearches ? welcomeCard()
      : el("p", { class: "empty" }, rows.length
        ? "No listings in this view."
        : "No matches yet. They appear here after the laptop's next sync.");

  mount(main, 
    el("h1", {}, "Matches"),
    el("p", { class: "sub" }, `${rows.length} listing(s) match your searches${dismissed.length ? `, ${dismissed.length} dismissed` : ""}.`),
    fresh, strip, rows.length ? filters : null, list);
}

function matchCard(m, showSearches, onSeenChange = () => {}) {
  const t = triageOf(m);
  const source = safeUrl(m.canonical_url);
  const card = el("article", { class: `match${t.seen ? " seen" : ""}` });
  const seen = el("input", { type: "checkbox", checked: t.seen,
    "aria-label": `Mark ${m.address_block || m.property_type} as seen` });
  seen.addEventListener("change", async () => {
    seen.disabled = true;
    try {
      await saveTriage(m, { seen: seen.checked });
      card.classList.toggle("seen", seen.checked);
      onSeenChange(seen.checked ? 1 : -1);
    } catch (err) {
      seen.checked = !seen.checked;
      toast(`Couldn't save: ${err.message}`);
    } finally {
      seen.disabled = false;
    }
  });
  const dismissed = m.eff_dismissed !== undefined ? m.eff_dismissed : Boolean(t.dismissed_at);
  const dismissBtn = el("button", { class: "btn btn-small", type: "button",
    title: dismissed ? "Back to open matches" : "Not interested: hide from open matches (comes back if the price drops)" },
    dismissed ? "↺ Restore" : "✕ Dismiss");
  dismissBtn.addEventListener("click", async () => {
    dismissBtn.disabled = true;
    try {
      await saveTriage(m, { dismissed_at: dismissed ? null : new Date().toISOString() });
      toast(dismissed ? "Restored." : "Dismissed. It comes back if the price drops.");
      route();
    } catch (err) {
      toast(`Couldn't save: ${err.message}`);
      dismissBtn.disabled = false;
    }
  });
  add(card,
    el("div", { class: "match-badges" }, badges(m)),
    el("div", { class: "match-price" }, money("USD", m.usd_price),
      m.cost_per_m2 ? el("span", { class: "kind" }, `USD ${sortNum(m.cost_per_m2)}/m²`) : null),
    vsArea(m),
    el("div", { class: "match-title" },
      el("a", { href: `#/listing/${m.id}` }, `${m.property_type || "Listing"} · ${m.address_block || "(no address)"}`)),
    el("div", { class: "match-meta" },
      [m.neighborhood, m.m2 ? `${dec(m.m2)} m² ${m.surface_kind}` : null, m.rooms ? `${m.rooms} rooms` : null]
        .filter(Boolean).join(" · ")),
    el("div", { class: "match-meta" }, `${m.site ? m.site.name : ""} · first seen ${ago(m.first_seen)}`),
    m.converted ? el("div", { class: "kind" }, "Priced in ARS; USD converted (approx.)") : null,
    showSearches && m.searches && m.searches.length ? el("div", { class: "kind" }, `🔎 ${m.searches.join(", ")}`) : null,
    t.note ? el("div", { class: "note-snippet" }, `📝 ${t.note}`) : null,
    el("div", { class: "match-actions" },
      el("label", { class: "seen-toggle" }, seen, "Seen"), dismissBtn,
      source ? el("a", { href: source, target: "_blank", rel: "noopener noreferrer" }, "Source ↗") : null));
  return card;
}

// ---- all listings -------------------------------------------------------------------

const NO_HOOD = "__none__";
// Server-side sorts (Issue #182): key -> [label, default direction]. The database orders; text sorts use its
// plain collation, and missing values always come last.
const ALL_SORTS = {
  newest: ["First seen", "desc"], price: ["Price", "asc"], cost_m2: ["Cost/m²", "asc"], vs_area: ["Cheapest vs area", "asc"],
  m2: ["m²", "desc"], rooms: ["Rooms", "asc"], neighborhood: ["Neighborhood", "asc"], address: ["Address", "asc"],
};
const PAGE_SIZE_KEY = "pw.allPageSize";
function loadPageSize() {
  try {
    const saved = Number(localStorage.getItem(PAGE_SIZE_KEY));
    return PAGE_SIZES.includes(saved) ? saved : DEFAULT_PAGE_SIZE;
  } catch { return DEFAULT_PAGE_SIZE; }
}
function savePageSize(size) {
  try { localStorage.setItem(PAGE_SIZE_KEY, String(size)); } catch { /* storage blocked: stay per-URL */ }
}
let facetsCache = { at: 0, rows: null };
async function listingFacets() {
  if (!facetsCache.rows || Date.now() - facetsCache.at > 60000) {
    facetsCache = { at: Date.now(), rows: await api.listingFacets() };
  }
  return facetsCache.rows;
}

async function renderAll(params) {
  const hood = params.get("hood") || "";
  const site = params.get("site") || "";
  const match = ["yes", "no"].includes(params.get("match")) ? params.get("match") : "";
  const sort = ALL_SORTS[params.get("sort")] ? params.get("sort") : "newest";
  const dir = params.get("dir") === "asc" || params.get("dir") === "desc" ? params.get("dir") : ALL_SORTS[sort][1];
  const size = PAGE_SIZES.includes(Number(params.get("size"))) ? Number(params.get("size")) : loadPageSize();
  const page = Math.max(1, parseInt(params.get("page"), 10) || 1);

  // Only the page asked for crosses the network, plus one small request for the filter lists.
  const [facets, rows, fresh, mine] = await Promise.all([
    listingFacets(),
    api.allListingsPage({ hood, site, match, sort, dir, limit: size, offset: (page - 1) * size }),
    freshnessLine(), api.searches().catch(() => null)]);
  const counts = new Map();
  const sites = new Map();
  let noHood = 0;
  let everything = 0;
  for (const f of facets) {
    const n = Number(f.n);
    everything += n;
    if (f.neighborhood) counts.set(f.neighborhood, (counts.get(f.neighborhood) || 0) + n); else noHood += n;
    sites.set(String(f.site_id), f.site_name || String(f.site_id));
  }
  const total = rows.length ? Number(rows[0].total) : 0;
  const pages = pageCount(total, size);

  // Changing a filter, the sort or the page size goes back to page 1.
  const update = (k, v) => {
    const p = new URLSearchParams(params);
    p.delete("page");
    if (v === null || v === "") p.delete(k); else p.set(k, v);
    setParams(p);
  };
  const goto = (n) => {
    const p = new URLSearchParams(params);
    if (n <= 1) p.delete("page"); else p.set("page", String(n));
    setParams(p);
    window.scrollTo({ top: 0 });
  };
  const select = (label, key, value, options, onchange = (e) => update(key, e.target.value)) =>
    el("label", { class: "inline-field" }, label,
      el("select", { onchange }, options.map(([v, text]) => el("option", { value: v, selected: v === value }, text))));
  const filters = el("div", { class: "filter-bar" },
    select("Neighborhood", "hood", hood, [["", "Any"], [NO_HOOD, `(no neighborhood) · ${noHood}`],
      ...[...counts].sort(([a], [b]) => a.localeCompare(b)).map(([n, c]) => [n, `${n} · ${c}`])]),
    select("Site", "site", site, [["", "Any"], ...[...sites].sort(([, a], [, b]) => a.localeCompare(b))]),
    select("Matches a search", "match", match, [["", "Any"], ["yes", "Yes"], ["no", "No"]]),
    select("Sort", "sort", sort, Object.entries(ALL_SORTS).map(([k, [label]]) => [k, label])),
    select("Direction", "dir", dir, [["asc", "Ascending"], ["desc", "Descending"]]),
    select("Per page", "size", String(size), PAGE_SIZES.map((n) => [String(n), String(n)]), (e) => {
      savePageSize(Number(e.target.value));
      update("size", e.target.value);
    }));

  const body = rows.map((r) => el("tr", {},
    el("td", { "data-label": "Neighborhood" }, r.neighborhood ? r.neighborhood : el("span", { class: "badge badge-muted",
      title: "No neighborhood in the listing data, so it cannot match a neighborhood filter." }, "none")),
    el("td", { "data-label": "Property" }, r.property_type || "—", r.status === "reserved"
      ? el("span", { class: "badge badge-reserved" }, "RESERVED") : null),
    el("td", { "data-label": "Address" }, el("a", { href: `#/listing/${r.id}` }, r.address_block || "(no address)")),
    el("td", { class: "num", "data-label": "Price" }, r.usd_price ? money("USD", r.usd_price) : "—"),
    el("td", { class: "num", "data-label": "Cost/m²" }, r.cost_per_m2 ? `USD ${num(r.cost_per_m2)}/m²` : "—"),
    el("td", { class: "num", "data-label": "m²" }, r.m2 ? dec(r.m2) : "—"),
    el("td", { class: "num", "data-label": "Rooms" }, r.rooms ?? "—"),
    el("td", { "data-label": "Site" }, r.site_name || ""),
    el("td", { "data-label": "First seen" }, ago(r.first_seen)),
    el("td", { "data-label": "Matches" }, r.is_match ? "yes" : el("span", { class: "muted" }, "no"))));
  const table = el("div", { class: "table-wrap" }, el("table", { class: "stack", id: "all-table" },
    el("thead", {}, el("tr", {}, ["Neighborhood", "Property", "Address", "Price (USD)", "Cost/m²", "m²", "Rooms", "Site",
      "First seen", "Matches"].map((h, i) => el("th", { class: [3, 4, 5, 6].includes(i) ? "num" : "" }, h)))),
    el("tbody", {}, body)));

  const first = (page - 1) * size + 1;
  const range = el("p", { class: "muted kind", id: "all-range" }, rows.length
    ? `Showing ${first}–${first + rows.length - 1} of ${total}.` : "");
  const pageButton = (label, n, extra = {}) => el("button", { type: "button", class: "btn btn-small page-btn", ...extra,
    onclick: () => goto(n) }, label);
  const pager = rows.length ? el("nav", { class: "pager", "aria-label": "Pagination", id: "all-pager" },
    pageButton("‹ Previous", page - 1, { disabled: page <= 1 }),
    pageWindow(page, pages).map((n) => n === "…" ? el("span", { class: "pager-gap", "aria-hidden": "true" }, "…")
      : pageButton(String(n), n, n === page ? { "aria-current": "page", class: "btn btn-small page-btn on" } : {})),
    pageButton("Next ›", page + 1, { disabled: page >= pages }),
    el("span", { class: "muted kind pager-count" }, `Page ${page} of ${pages}`)) : null;

  mount(main, el("h1", {}, "All listings"),
    el("p", { class: "sub" }, `${everything} active listing(s), whether or not they match a search. A listing with no neighborhood can never match a neighborhood filter: pick "(no neighborhood)" to review those.`),
    fresh, mine && mine.length === 0 ? noSearchBanner() : null, everything ? filters : null,
    range,
    rows.length ? table : el("p", { class: "empty" }, page > 1 ? "There is nothing on this page." : everything
      ? "No listings with these filters." : "No active listings yet."),
    page > 1 && !rows.length ? el("p", {}, el("button", { class: "btn", type: "button", onclick: () => goto(1) }, "Back to page 1")) : null,
    pager);
}

// ---- listing ----------------------------------------------------------------------

async function renderListing(id) {
  const [m, points] = await Promise.all([api.listing(id), api.pricePoints(id)]);
  if (!m) {
    mount(main, el("p", { class: "crumbs" }, el("a", { href: "#/" }, "← Matches")),
      el("h1", {}, "Listing not found"), el("p", { class: "muted" }, "It may not have been synced yet."));
    return;
  }
  const t = triageOf(m);
  const source = safeUrl(m.canonical_url);
  const pts = points.map((p, i) => ({
    at: new Date(p.at), price: Number(p.price), currency: p.currency,
    deltaPct: i > 0 && Number(points[i - 1].price) ? ((Number(p.price) - Number(points[i - 1].price)) / Number(points[i - 1].price)) * 100 : null,
  }));
  const first = pts[0], last = pts[pts.length - 1];
  const totalPct = pts.length > 1 && first.currency === last.currency ? ((last.price - first.price) / first.price) * 100 : null;
  const days = m.first_seen ? Math.floor((new Date(m.last_seen || Date.now()) - new Date(m.first_seen)) / 86400e3) : null;

  const seen = el("input", { type: "checkbox", checked: t.seen, id: "seen" });
  seen.addEventListener("change", async () => {
    try { await saveTriage(m, { seen: seen.checked }); toast("Saved."); } catch (err) { toast(`Couldn't save: ${err.message}`); }
  });
  const dismissBtn = el("button", { class: "btn", type: "button" }, t.dismissed_at ? "↺ Restore to matches" : "✕ Not interested");
  dismissBtn.addEventListener("click", async () => {
    try {
      await saveTriage(m, { dismissed_at: t.dismissed_at ? null : new Date().toISOString() });
      route();
    } catch (err) { toast(`Couldn't save: ${err.message}`); }
  });
  const note = el("textarea", { id: "note", maxlength: 2000, placeholder: "e.g. called the agent; no balcony; visit Saturday 11:00" });
  note.value = t.note || "";
  const saveNote = el("button", { class: "btn", type: "submit" }, "Save note");

  const chartBox = el("div");
  const card = el("div", { class: "card" }, el("h2", {}, "Price history"), chartBox);
  mount(main, 
    el("p", { class: "crumbs" }, el("a", { href: "#/" }, "← Matches")),
    el("h1", {}, `${m.property_type || "Listing"} · ${m.address_block || "(no address)"}`),
    el("p", { class: "sub" }, [m.neighborhood, m.site && m.site.name].filter(Boolean).join(" · "), " · ",
      source ? el("a", { href: source, target: "_blank", rel: "noopener noreferrer" }, "View on source ↗") : null),
    el("div", { class: "status-line" }, badges(m),
      el("label", { class: "seen-toggle", for: "seen" }, seen, "Seen"), dismissBtn),
    el("div", { class: "stat-row" },
      stat("Current price", money(m.native_currency, m.native_price),
        m.converted ? `≈ USD ${sortNum(m.usd_price)} (converted, approx.)` : null),
      stat("Cost per m²", m.cost_per_m2 ? `USD ${sortNum(m.cost_per_m2)}` : "—",
        m.m2 ? `${dec(m.m2)} m² ${m.surface_kind}${m.rooms ? ` · ${m.rooms} rooms` : ""}` : null, vsArea(m)),
      stat("Change since first seen", totalPct === null ? "—" : pct(totalPct),
        `${Math.max(0, pts.length - 1)} price change(s)`),
      stat("On market", days === null ? "—" : `${days} day${days === 1 ? "" : "s"}`,
        m.first_seen ? `first seen ${fmtDate(m.first_seen)}` : null)),
    card,
    el("form", { class: "card", onsubmit: async (e) => {
      e.preventDefault();
      saveNote.disabled = true;
      try { await saveTriage(m, { note: note.value.trim() }); toast("Note saved."); }
      catch (err) { toast(`Couldn't save: ${err.message}`); }
      finally { saveNote.disabled = false; }
    } },
      el("h2", {}, el("label", { for: "note" }, "Your notes")),
      el("p", { class: "kind" }, "Only you can read your notes. Please keep personal data (phone numbers, ID numbers) out of them."),
      note,
      el("p", {}, saveNote, " ", el("span", { class: "kind" }, "Synced to your laptop on its next run."))));

  if (pts.length) {
    priceChart(chartBox, pts, new Date(m.last_seen || Date.now()));
    add(chartBox, el("div", { class: "table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, "Date"), el("th", { class: "num" }, "Price"), el("th", { class: "num" }, "Change"))),
      el("tbody", {}, [...pts].reverse().map((p) => el("tr", {},
        el("td", {}, fmtDate(p.at)), el("td", { class: "num" }, money(p.currency, p.price)),
        el("td", { class: "num" }, p.deltaPct === null ? el("span", { class: "muted" }, "first seen")
          : el("span", { class: `badge ${p.deltaPct < 0 ? "badge-down" : "badge-up"}` }, pct(p.deltaPct)))))))));
  } else {
    add(chartBox, el("p", { class: "empty" }, "No price history yet."));
  }
}

function stat(label, value, detail, extra) {
  return el("div", { class: "stat" }, el("div", { class: "stat-label" }, label),
    el("div", { class: "stat-value" }, value), detail ? el("div", { class: "kind" }, detail) : null, extra || null);
}

// ---- sites & runs -----------------------------------------------------------------

// "Run now": leaves a request the laptop's poller picks up. The card says whether the laptop is
// alive (it stamps a check-in each poll), the state of the open request and the last result, and
// refreshes itself while a request is open.
const LAPTOP_QUIET_MINUTES = 20;
let runCardTimer = null;

function laptopLine(seen) {
  if (!seen) {
    return { text: "The laptop has never checked in for run requests. Set up the poller (scheduled_poll.bat, see the manual).", warn: true };
  }
  const minutes = (Date.now() - new Date(seen).getTime()) / 60000;
  const text = `Laptop last checked in ${ago(seen)}.`;
  return minutes > LAPTOP_QUIET_MINUTES
    ? { text: `${text} It may be off or asleep: a request waits until it is back.`, warn: true }
    : { text, warn: false };
}

const RUN_GAP_MINUTES = 5;  // the database refuses a new request sooner than this after the last (Issue #165)

// Who asked: "you" or "another admin" (the id of the person is never shown).
function runAsker(req) {
  if (!req || !req.requested_by) return "";
  return req.requested_by === currentUserId() ? " (asked by you)" : " (asked by another admin)";
}

function runStateLine(req) {
  if (!req) return "No run requested yet.";
  if (req.status === "pending") return `Requested${runAsker(req)}. Waiting for the laptop to pick it up…`;
  if (req.status === "running") return `Running on the laptop since ${ago(req.started_at)}${runAsker(req)}…`;
  const when = ago(req.finished_at || req.updated_at);
  return req.status === "done"
    ? `Last run finished ${when}${runAsker(req)}: ${req.result || "done"}`
    : `Last run failed ${when}${runAsker(req)}: ${req.result || "unknown error"}`;
}

// When a new run may be asked for again: RUN_GAP_MINUTES after the last one was asked for or finished.
function nextRunAt(req) {
  if (!req) return null;
  // As in the database: 5 minutes after the later of "asked for" and "finished".
  const last = Math.max(new Date(req.requested_at).getTime(), req.finished_at ? new Date(req.finished_at).getTime() : 0);
  const next = last + RUN_GAP_MINUTES * 60000;
  return next > Date.now() ? new Date(next) : null;
}

async function runNowCard() {
  const [req, seen] = await Promise.all([api.lastRunRequest(), api.laptopLastSeen()]);
  const open = req && (req.status === "pending" || req.status === "running");
  // A cycle can outlast the 5-minute poll, which then skips its check-ins: while a run is in
  // progress the laptop is obviously alive, so don't warn that it went quiet.
  const laptop = req && req.status === "running" ? { text: "The laptop is working on it.", warn: false } : laptopLine(seen);
  const waitUntil = open ? null : nextRunAt(req);
  const button = el("button", { class: "btn btn-primary", type: "button", disabled: Boolean(open || waitUntil), onclick: async () => {
    button.disabled = true;
    try {
      await api.requestRun();
      toast("Requested. Your laptop starts it within a few minutes.");
    } catch (err) {
      toast(err.status === 409 ? "A run is already waiting or running."
        : /less than 5 minutes/.test(err.message) ? "A run was asked for or finished a moment ago: try again in a few minutes."
          : `Couldn't request: ${err.message}`);
    }
    route();
  } }, open ? "Run requested" : "Run now");
  const state = el("p", { class: "run-status", role: "status" }, runStateLine(req));
  const cancel = req && req.status === "pending"
    ? el("button", { class: "btn btn-small", type: "button", onclick: async () => {
      try { await api.cancelRunRequest(req.id); route(); } catch (err) { toast(`Couldn't cancel: ${err.message}`); }
    } }, "Cancel")
    : null;
  clearTimeout(runCardTimer);
  if (open) {
    runCardTimer = setTimeout(() => { if (parseHash().path === "/sites") route(); }, 10000);
  }
  return el("section", { class: "card run-now" },
    el("h2", {}, "Run now"),
    el("p", { class: "muted" }, "Ask your laptop for a full cycle: apply your filter edits, check requested sites, crawl, and publish the results here. A run refreshes everyone's data, so it is limited to admins and runs cannot follow each other within 5 minutes."),
    el("div", { class: `banner ${laptop.warn ? "warn" : "ok"}` }, laptop.text),
    state,
    waitUntil ? el("p", { class: "muted kind", id: "next-run" },
      `The next run can be asked for at ${waitUntil.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.`) : null,
    el("div", { class: "run-actions" }, button, cancel));
}

// A site's name and address as links to the agency's own page (Issue #184). Only http(s) URLs become links.
function siteLinks(site) {
  const href = safeUrl(site.base_url);
  const host = (site.base_url || "").replace(/^https?:\/\//i, "").replace(/\/+$/, "");
  const link = (text) => href
    ? el("a", { href, target: "_blank", rel: "noopener noreferrer", title: `Open ${host} in a new tab` }, text) : text;
  const sameAsName = host.replace(/^www\./, "") === (site.name || "").replace(/^www\./, "");
  return el("div", {}, link(site.name),
    host && !sameAsName ? el("div", { class: "kind" }, link(host)) : null);
}

async function renderSites() {
  // Members see the list of sites and when the laptop last synced; the Run now card, the paused-site
  // banners and the run history are the admin's (Issue #184), and are not even requested for members.
  const admin = await api.isAdmin();
  const [sites, fresh, runs, proposals, runCard] = await Promise.all([
    api.sites(), freshnessLine(),
    admin ? api.runs() : [], admin ? api.proposals() : [], admin ? runNowCard() : null]);
  const paused = sites.filter((s) => s.paused);
  mount(main,
    el("h1", {}, "Sites & runs"), fresh, runCard,
    admin ? paused.map((s) => pausedBanner(s, proposals.find((p) => p.site_id === s.id))) : null,
    el("div", { class: "table-wrap" }, el("table", { class: "stack", id: "sites-table" },
      el("thead", {}, el("tr", {}, ["Site", "Platform", "Status", "Last run", "Last success"].map((h) => el("th", {}, h)))),
      el("tbody", {}, sites.map((s) => el("tr", {},
        el("td", { "data-label": "Site" }, siteLinks(s)),
        el("td", { "data-label": "Platform" }, s.platform || "—"),
        el("td", { "data-label": "Status" }, s.paused ? el("span", { class: "badge badge-bad" }, "paused")
          : s.enabled ? el("span", { class: "badge badge-ok" }, "on") : el("span", { class: "badge badge-muted" }, "off")),
        el("td", { "data-label": "Last run" }, ago(s.last_run_at)),
        el("td", { "data-label": "Last success" }, ago(s.last_success_at))))))),
    admin ? el("h2", {}, "Recent runs") : null,
    admin ? (runs.length ? el("div", { class: "table-wrap" }, el("table", { class: "stack" },
      el("thead", {}, el("tr", {}, ["Started", "Trigger", "Status", "Summary"].map((h) => el("th", {}, h)))),
      el("tbody", {}, runs.map((r) => el("tr", {},
        el("td", { "data-label": "Started" }, `${fmtDate(r.started_at, true)} · ${ago(r.started_at)}`),
        el("td", { "data-label": "Trigger" }, r.trigger),
        el("td", { "data-label": "Status" }, el("span", {
          class: `badge ${r.status === "ok" ? "badge-ok" : r.status === "failed" ? "badge-bad" : "badge-warn"}` }, r.status)),
        el("td", { "data-label": "Summary" }, r.summary)))))) : el("p", { class: "empty" }, "No runs synced yet.")) : null);
}

// A paused site's banner: what the laptop's generated replacement config
// found, with Apply / Dismiss (recorded here, carried out by the laptop).
function pausedBanner(site, p) {
  const banner = el("div", { class: "banner bad" }, el("div", {}, `⚠ ${site.name} is paused (parse anomaly). `, site.note || ""));
  if (!p) {
    banner.append(el("div", { class: "banner-detail" }, "The laptop looks for a replacement scraper config on its next run."));
    return banner;
  }
  const known = p.known ? `, including ${p.found_again} of the ${p.known} already stored` : "";
  banner.append(el("div", { class: "banner-detail" },
    `A replacement scraper config was generated: it finds ${p.listings} listing${p.listings === 1 ? "" : "s"} ` +
    `(${p.with_price} with a price)${known}${p.complete ? "" : "; pagination looked incomplete"}.`));
  const act = (label, decision, cls = "btn btn-small") => el("button", { class: cls, type: "button", onclick: async () => {
    try { await api.decideProposal(p.id, decision); route(); } catch (err) { toast(`Couldn't save: ${err.message}`); }
  } }, label);
  banner.append(p.decision
    ? el("div", { class: "request-decision" },
      el("span", {}, `${p.decision === "apply" ? "Apply" : "Dismiss"}: carried out on the laptop's next run.`),
      act("Undo", null))
    : el("div", { class: "request-decision" },
      act("Apply and resume", "apply", "btn btn-small btn-primary"), act("Dismiss", "dismiss")));
  return banner;
}

// ---- site requests ------------------------------------------------------------------

const REQUEST_BADGE = { pending: "badge-muted", processing: "badge-warn", onboarded: "badge-ok",
  needs_review: "badge-warn", rejected: "badge-muted", error: "badge-bad" };
const REQUEST_LABEL = { pending: "waiting for the laptop", processing: "being checked", onboarded: "now watched",
  needs_review: "needs review", rejected: "can't be watched", error: "error" };

const AGENCY_IMPORT_BATCH_SIZE = 50;
const AGENCY_IMPORT_NOTE = "Imported from King-Zalogon/crumpled_paper_thrower agencies.txt";
const AGENCY_LIST_MAX_CHARS = 1_000_000;

// What the database says when a submission is refused, in plain words (Issue #161).
function requestError(message) {
  if (/duplicate key|site_requests_one_open_per_url/i.test(message)) return "Someone already requested this site and it is still being checked.";
  if (/site_requests_plain_url/i.test(message)) return "Only plain web addresses are accepted: http or https, no login in the address, default port.";
  return message;
}

async function renderRequests(notice = "", noticeKind = "ok") {
  const [rows, sites, admin] = await Promise.all([api.requests(), api.sites(), api.isAdmin()]);
  const url = el("input", { type: "url", id: "req-url", required: true, placeholder: "https://www.agency.com.ar/" });
  const note = el("input", { type: "text", id: "req-note", maxlength: 500, placeholder: "optional, e.g. saw a PH in Coghlan" });
  const submit = el("button", { class: "btn btn-primary", type: "submit" }, "Request");
  const importStatus = el("p", {
    class: `banner ${noticeKind}`,
    role: "status",
    "aria-live": "polite",
    hidden: !notice,
  }, notice);
  const importButton = el("button", {
    class: "btn",
    id: "import-agency-list",
    type: "button",
    onclick: () => importPublicAgencyList(importButton, importStatus),
  }, "Import public agency list");
  const form = el("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    const key = normalizeAgencyUrl(url.value.trim());
    if (!key) return toast("That does not look like a website address (http or https, no login in it).");
    const tracked = sites.find((s) => normalizeAgencyUrl(s.base_url) === key);
    if (tracked) return toast(`Already tracked: ${tracked.name}.`);
    const open = rows.find((r) => ["pending", "processing"].includes(r.status) && normalizeAgencyUrl(r.url) === key);
    if (open) return toast("Already requested; it is waiting to be checked.");
    submit.disabled = true;
    try {
      await api.requestSite(url.value.trim(), note.value.trim());
      toast("Requested. The laptop checks it on its next run.");
      route();
    } catch (err) {
      toast(`Couldn't request: ${requestError(err.message)}`);
      submit.disabled = false;
    }
  } },
    el("h2", {}, "Watch a new agency site"),
    el("p", { class: "muted" }, "On its next run your laptop detects the site's platform (or works out a scraper config for an unknown one), tries a scrape, and enables it if the result passes its quality checks. Anything less certain waits for your review below, together with agencies the laptop's own sweep couldn't decide on."),
    el("label", { class: "field", for: "req-url" }, el("span", {}, "Agency homepage"), url),
    el("label", { class: "field", for: "req-note" }, el("span", {}, "Note"), note),
    submit);
  const importer = el("section", { class: "card" },
    el("h2", {}, "Import public agency list"),
    el("p", { class: "muted" }, "Fetches the latest agencies.txt from your public GitHub repo and queues only URLs the viewer does not already know. The laptop checks queued sites on its next run; this page does not crawl them."),
    importButton,
    importStatus);
  mount(main, el("h1", {}, "Add a site"), form, importer,
    el("h2", {}, "Requests"),
    rows.length ? el("div", { class: "table-wrap" }, el("table", { class: "stack" },
      el("thead", {}, el("tr", {}, ["Site", "Added", "Status", "Result", ""].map((h) => el("th", {}, h)))),
      el("tbody", {}, rows.map((r) => el("tr", {},
        el("td", { "data-label": "Site" }, el("div", {}, r.url, requestOrigin(r))),
        el("td", { "data-label": "Added" }, ago(r.requested_at)),
        el("td", { "data-label": "Status" }, el("span", { class: `badge ${REQUEST_BADGE[r.status] || "badge-muted"}` },
          REQUEST_LABEL[r.status] || r.status)),
        el("td", { "data-label": "Result" }, r.result || "—"),
        el("td", { "data-label": "" }, requestActions(r, admin))))))) : el("p", { class: "empty" }, "No requests yet."));
}

async function importPublicAgencyList(button, status) {
  const label = button.textContent;
  button.disabled = true;
  button.textContent = "Importing…";
  status.hidden = false;
  status.className = "banner";
  status.textContent = "Fetching the latest public agency list…";

  let queued = 0;
  let totalMissing = 0;
  let skipped = 0;
  let invalid = 0;
  let duplicates = 0;

  try {
    const response = await fetch(PUBLIC_AGENCY_LIST_URL, { cache: "no-store" });
    if (!response.ok) throw new Error(`GitHub returned HTTP ${response.status}`);
    const body = await response.text();
    if (body.length > AGENCY_LIST_MAX_CHARS) throw new Error("The public list is larger than the supported 1 MB limit");

    const parsed = parseAgencyList(body);
    invalid = parsed.invalid;
    duplicates = parsed.duplicates;
    if (!parsed.urls.length) {
      const message = parsed.invalid
        ? `No usable URLs found. Ignored ${parsed.invalid} invalid line(s). Check that agencies.txt contains one HTTP(S) property site per line.`
        : "The public agency list is empty; there are no URLs to queue yet.";
      await refreshRequestPage(message, parsed.invalid ? "bad" : "warn", status);
      return;
    }
    const [sites, existingRequestUrls] = await Promise.all([api.sites(), api.allSiteRequestUrls()]);
    const missing = missingAgencyUrls(parsed.urls, sites.map((site) => site.base_url), existingRequestUrls);
    totalMissing = missing.length;
    skipped = parsed.urls.length - totalMissing;

    if (!missing.length) {
      const message = `No new URLs to queue. ${skipped} already exist in the site or request records; ignored ${duplicates} duplicate line(s) and ${invalid} invalid line(s).`;
      await refreshRequestPage(message, "ok", status);
      return;
    }

    for (let offset = 0; offset < missing.length; offset += AGENCY_IMPORT_BATCH_SIZE) {
      const batch = missing.slice(offset, offset + AGENCY_IMPORT_BATCH_SIZE);
      status.textContent = `Queueing new URLs: ${queued} of ${totalMissing}…`;
      await api.requestSites(batch.map((url) => ({ url, note: AGENCY_IMPORT_NOTE })));
      queued += batch.length;
    }

    const message = `Queued ${queued} URL(s). Skipped ${skipped} already known or requested; ignored ${duplicates} duplicate line(s) and ${invalid} invalid line(s). The laptop checks these on its next run.`;
    await refreshRequestPage(message, "ok", status);
  } catch (error) {
    const message = queued
      ? `Queued ${queued} of ${totalMissing} new URL(s) before the import stopped (${error.message}). Retry is safe; existing sites and requests will be skipped.`
      : `Import failed (${error.message}). No new requests were confirmed; you can retry.`;
    await refreshRequestPage(message, "bad", status);
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

async function refreshRequestPage(message, kind, status) {
  try {
    await renderRequests(message, kind);
  } catch {
    status.hidden = false;
    status.className = `banner ${kind}`;
    status.textContent = message;
  }
}

// Web requests show the user's note; the laptop's roster sweep adds the
// agencies it couldn't decide on by itself.
function requestOrigin(r) {
  if (r.source === "roster") return el("div", { class: "kind" }, "Found by the laptop's agency sweep");
  const mine = r.requested_by && r.requested_by === currentUserId();
  return [mine ? el("div", { class: "kind" }, "Requested by you") : null,
    r.note ? el("div", { class: "kind" }, r.note) : null];
}

function requestActions(r, admin) {
  const act = (label, fn, cls = "btn btn-small") => el("button", { class: cls, type: "button", onclick: async () => {
    try { await fn(); route(); } catch (err) { toast(`Couldn't save: ${err.message}`); }
  } }, label);
  if (r.status === "pending") {
    return admin || (r.requested_by && r.requested_by === currentUserId())
      ? act("Withdraw", () => api.withdrawRequest(r.id)) : null;
  }
  if (r.status !== "needs_review") return null;
  if (!admin) return el("span", { class: "kind" }, "Waiting for the owner to review it.");
  if (r.decision) {
    return el("div", { class: "request-decision" },
      el("span", { class: "kind" }, `${r.decision === "approve" ? "Approved" : "Rejected"}: applied on the laptop's next run.`),
      act("Undo", () => api.decideRequest(r.id, null)));
  }
  return el("div", { class: "request-decision" },
    act("✓ Approve", () => api.decideRequest(r.id, "approve"), "btn btn-small btn-primary"),
    act("✕ Reject", () => api.decideRequest(r.id, "reject")));
}

// ---- account (Issue #164) -------------------------------------------------------------

// The person's own settings, kept in user_state.prefs. More sections land here (language, delete my data).
async function renderAccount() {
  const [state, owner] = await Promise.all([api.userState().catch(() => null), api.isOwner().catch(() => false)]);
  const prefs = (state && state.prefs) || {};
  const email = currentEmail() || "";
  const digest = el("input", { type: "checkbox", id: "pref-digest", checked: prefs.digest === true });
  const drops = el("input", { type: "checkbox", id: "pref-drops", checked: prefs.digest_drops !== false });
  const language = el("select", { id: "pref-lang", onchange: async (e) => {
    setLang(e.target.value);
    try {                      // mirror it in the preferences so another browser starts in the same language
      const fresh = await api.userState().catch(() => null);
      await api.saveVisit({ prefs: { ...((fresh && fresh.prefs) || {}), lang: e.target.value } });
    } catch { /* the browser keeps it anyway */ }
    route();
  } }, [["es", "Español"], ["en", "English"]].map(([v, label]) => el("option", { value: v, selected: v === getLang() }, label)));
  const save = el("button", { class: "btn btn-primary", type: "submit" }, t("account.save"));
  const status = el("p", { class: "muted kind", role: "status", id: "account-status" });
  const form = el("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    save.disabled = true;
    try {
      // Keep any other preference already stored: only these two keys change.
      const fresh = await api.userState().catch(() => null);
      const merged = { ...((fresh && fresh.prefs) || {}), digest: digest.checked, digest_drops: drops.checked };
      await api.saveVisit({ prefs: merged });
      status.textContent = digest.checked ? t("account.saved.on") : t("account.saved.off");
    } catch (err) {
      status.textContent = t("account.err", { message: err.message });
    }
    save.disabled = false;
  } },
    el("h2", {}, t("account.digest.title")),
    el("p", { class: "muted" }, t("account.digest.body", { email: email || "—" })),
    el("label", { class: "seen-toggle" }, digest, t("account.digest.on")),
    el("label", { class: "seen-toggle" }, drops, t("account.digest.drops")),
    el("p", {}, save), status);
  mount(main, el("h1", {}, t("account.title")),
    el("p", { class: "muted" }, t("account.signed", { email: email || "—" })),
    el("section", { class: "card" }, el("label", { class: "field", for: "pref-lang" }, el("span", {}, t("account.lang")), language)),
    form,
    deleteMyDataCard(owner),
    el("p", {}, el("a", { href: "#/welcome" }, t("account.howto"))));
}

// "Delete my data" (Issue #166): members only, after typing a confirmation word. The owner's data mirrors the
// laptop, so for them the card only says where to delete it.
function deleteMyDataCard(owner) {
  const title = el("h2", {}, t("account.delete.title"));
  if (owner) return el("section", { class: "card", id: "delete-data" }, title, el("p", { class: "muted" }, t("account.delete.owner")));
  const word = t("account.delete.word");
  const confirmInput = el("input", { type: "text", id: "delete-confirm", autocomplete: "off" });
  const button = el("button", { class: "btn btn-danger", type: "submit", disabled: true }, t("account.delete.button"));
  const status = el("p", { class: "muted kind", role: "status", id: "delete-status" });
  confirmInput.addEventListener("input", () => { button.disabled = confirmInput.value.trim() !== word; });
  return el("form", { class: "card", id: "delete-data", onsubmit: async (e) => {
    e.preventDefault();
    if (confirmInput.value.trim() !== word) return;
    button.disabled = true;
    try {
      const n = (await api.deleteMyData()) || {};
      status.textContent = t("account.delete.done", { searches: n.searches ?? 0, triage: n.triage ?? 0, matches: n.matches ?? 0 });
      confirmInput.value = "";
      renderNewBadge(true);
    } catch (err) {
      status.textContent = t("account.err", { message: err.message });
      button.disabled = false;
    }
  } },
    title,
    el("p", { class: "muted" }, t("account.delete.body")),
    el("label", { class: "field", for: "delete-confirm" }, el("span", {}, t("account.delete.confirm", { word })), confirmInput),
    el("p", {}, button), status);
}

// ---- searches (the filters) -------------------------------------------------------

const OPERATION_OPTIONS = [["sale", "Sale"], ["rent", "Rent"]];
const CURRENCY_OPTIONS = [["USD", "USD"], ["ARS", "ARS"]];

const listText = (values) => (values || []).join(", ");
const listValue = (text) => text.split(",").map((part) => part.trim()).filter(Boolean);

function numberValue(text, label, whole = false) {
  const clean = text.trim().replace(",", ".");
  if (!clean) return null;
  const n = Number(clean);
  if (!Number.isFinite(n) || n < 0 || (whole && !Number.isInteger(n))) {
    throw new Error(`${label} must be a ${whole ? "whole " : ""}number, 0 or more.`);
  }
  return n;
}

function searchCard(search) {
  const key = `s${String(search.id).replace("-", "n")}`;
  const error = el("div", { class: "banner bad", role: "alert", hidden: true });
  const text = (name, label, value, { wide = false, ...attrs } = {}) => {
    const input = el("input", { type: "text", id: `${key}-${name}`, name, value: value ?? "", autocomplete: "off", ...attrs });
    return [el("label", { class: `field ${wide ? "wide" : ""}`.trim(), for: `${key}-${name}` }, el("span", {}, label), input), input];
  };
  const select = (name, label, options, value) => {
    const input = el("select", { id: `${key}-${name}`, name },
      options.map(([v, l]) => el("option", { value: v, selected: v === value }, l)));
    return [el("label", { class: "field", for: `${key}-${name}` }, el("span", {}, label), input), input];
  };
  const number = (name, label, value) => text(name, label, value ?? "", { inputmode: "decimal" });
  const [nameField, name] = text("name", "Name", search.name, { maxlength: 120 });
  const enabled = el("input", { type: "checkbox", id: `${key}-enabled`, name: "enabled", checked: search.enabled });
  const [opField, operation] = select("operation_type", "Operation", OPERATION_OPTIONS, search.operation_type);
  const [curField, currency] = select("price_currency", "Price currency", CURRENCY_OPTIONS, search.price_currency);
  const [pminField, pmin] = number("price_min", "Price min", search.price_min);
  const [pmaxField, pmax] = number("price_max", "Price max", search.price_max);
  const [mminField, mmin] = number("m2_min", "m² min", search.m2_min);
  const [mmaxField, mmax] = number("m2_max", "m² max", search.m2_max);
  const [rminField, rmin] = number("rooms_min", "Rooms min", search.rooms_min);
  const [rmaxField, rmax] = number("rooms_max", "Rooms max", search.rooms_max);
  const [hoodField, hoods] = text("neighborhoods", "Neighborhoods (comma-separated, e.g. Villa Urquiza, Belgrano)",
    listText(search.neighborhoods), { wide: true });
  const [typeField, types] = text("property_types", "Property types (comma-separated; blank for any; a minus excludes, e.g. -Local, -Fondo de comercio)",
    listText(search.property_types), { wide: true });
  const save = el("button", { class: "btn btn-primary", type: "submit" }, "Save");
  const fail = (message) => { error.textContent = message; error.hidden = false; save.disabled = false; };
  return el("form", { class: "card search-form", novalidate: true, onsubmit: async (e) => {
    e.preventDefault();
    error.hidden = true;
    let fields;
    try {
      fields = {
        name: name.value.trim() || "My search", enabled: enabled.checked,
        operation_type: operation.value, price_currency: currency.value,
        price_min: numberValue(pmin.value, "Price min"), price_max: numberValue(pmax.value, "Price max"),
        m2_min: numberValue(mmin.value, "m² min"), m2_max: numberValue(mmax.value, "m² max"),
        rooms_min: numberValue(rmin.value, "Rooms min", true), rooms_max: numberValue(rmax.value, "Rooms max", true),
        neighborhoods: listValue(hoods.value), property_types: listValue(types.value),
      };
    } catch (err) {
      return fail(err.message);
    }
    for (const [lo, hi, label] of [["price_min", "price_max", "Price"], ["m2_min", "m2_max", "m²"], ["rooms_min", "rooms_max", "Rooms"]]) {
      if (fields[lo] !== null && fields[hi] !== null && fields[hi] < fields[lo]) return fail(`${label} max must be at least ${label} min.`);
    }
    save.disabled = true;
    try {
      await api.saveSearch(search.id, fields);
      toast("Saved. Your laptop applies it, and recomputes the matches, on its next sync.");
      route();
    } catch (err) {
      fail(`Couldn't save: ${err.message}`);
    }
  } },
    el("h2", {}, search.name),
    error,
    el("label", { class: "check", for: `${key}-enabled` }, enabled, el("span", {}, "Enabled")),
    el("div", { class: "search-grid" }, nameField, opField, curField, pminField, pmaxField, mminField, mmaxField,
      rminField, rmaxField, hoodField, typeField),
    el("div", { class: "search-actions" }, save,
      el("button", { class: "btn", type: "button", onclick: async () => {
        if (!window.confirm(`Delete the search "${search.name}"?`)) return;
        try { await api.deleteSearch(search.id); toast("Deleted. The laptop removes it on its next sync."); route(); }
        catch (err) { toast(`Couldn't delete: ${err.message}`); }
      } }, "Delete")));
}

const MAX_SEARCHES = 10;  // the database enforces the same cap per person (Issue #158)

async function renderSearches() {
  const searches = await api.searches();
  const full = searches.length >= MAX_SEARCHES;
  const add = el("button", { class: "btn btn-primary", type: "button", disabled: full,
    title: full ? `You have the maximum of ${MAX_SEARCHES} searches. Delete one to add another.` : null,
    onclick: async (e) => {
    e.target.disabled = true;
    try {
      // Like the laptop's own panel, a new search starts off so a half-edited one never changes Matches.
      await api.createSearch({ name: "New search", enabled: false });
      toast("Added (off). Set it up and enable it, then save.");
      route();
    } catch (err) {
      toast(`Couldn't add: ${err.message}`);
      e.target.disabled = false;
    }
  } }, "Add a search");
  const limitNote = full
    ? el("p", { class: "muted", role: "status" }, `You have the maximum of ${MAX_SEARCHES} searches. Delete one to add another.`)
    : null;
  mount(main, el("h1", {}, "Searches"),
    el("p", { class: "muted" }, "A listing is a match if it fits any enabled search. Changes are applied by your laptop on its next sync, which also recomputes the matches."),
    searches.length ? searches.map(searchCard) : welcomeCard(),
    limitNote, add);
}

route();
