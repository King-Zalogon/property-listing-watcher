// Property Watcher web viewer: hash-routed single page over the cloud copy.
//   #/                 matches (filters in the hash query: show, sort, search, hide_seen, deal=below)
//   #/listing/<id>     one listing: price history, triage, note
//   #/all              every active listing, matching or not (filter: no neighborhood)
//   #/searches         the search criteria (filters): edit, add, delete; the laptop applies them
//   #/sites            site health + recent runs + the Run now button
//   #/requests         ask the laptop to start watching a new site
import { api, ApiError, currentEmail, currentUserId, isConfigured, isSignedIn, signIn, signOut } from "./api.js";
import { missingAgencyUrls, normalizeAgencyUrl, parseAgencyList, PUBLIC_AGENCY_LIST_URL } from "./agency-list.js";
import { renderFeedback } from "./feedback.js";
import { priceChart } from "./chart.js";
import { healthLabel, siteHealth, sparkline, syncAge } from "./health.js";
import { comparableStats, marketTable } from "./market.js";
import { BUENOS_AIRES, VERDICT_COLORS, boundsOf, locatedRows, verdictCounts, verdictOf } from "./map.js";
import { agencyFacts, marketPosition, priceSignals } from "./negotiation.js";
import { distanceText, nearbyPlaces } from "./places.js";
import { getLang, getLocale, hasChosenLang, setLang, t } from "./i18n.js";
import { noSearchBanner, renderStart, renderWelcomePage, welcomeCard } from "./onboarding.js";
import { DEFAULT_PAGE_SIZE, PAGE_SIZES, pageCount, pageWindow } from "./pager.js";
import { add, ago, dec, el, fmtDate, money, mount, num, pct, safeUrl, toast } from "./ui.js";

const main = document.getElementById("main");
const topbar = document.querySelector(".topbar");
const ZALONLINE_WORKSPACE_URL = "https://zalonline.vercel.app/";

function workspaceLink() {
  return el("div", { class: "workspace-return" },
    el("a", { class: "btn", href: ZALONLINE_WORKSPACE_URL }, t("nav.back")));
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

// Every navigation bumps this. A render that awaited data checks it before drawing, so a slower,
// older render (e.g. the previous page size still loading) can't paint over a newer one (Issue #202).
let routeSeq = 0;
function paintRoute(seq, ...kids) {
  if (seq === routeSeq) mount(main, ...kids);
}

async function route() {
  const seq = ++routeSeq;
  document.querySelectorAll("[data-i18n]").forEach((node) => { node.textContent = t(node.dataset.i18n); });
  document.querySelectorAll("[data-i18n-aria]").forEach((node) => { node.setAttribute("aria-label", t(node.dataset.i18nAria)); });
  document.querySelectorAll("[data-i18n-title]").forEach((node) => { node.title = t(node.dataset.i18nTitle); });
  if (langToggle) {
    langToggle.textContent = getLang() === "es" ? "EN" : "ES";   // the language you would switch to
    langToggle.setAttribute("aria-label", `${langToggle.textContent} — ${t("nav.lang_title")}`);
  }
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
    if (on) {
      a.setAttribute("aria-current", "page");
      if (a.parentElement.scrollWidth > a.parentElement.clientWidth) {
        a.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    }
    else a.removeAttribute("aria-current");
  });
  try {
    if (path.startsWith("/listing/")) await renderListing(path.split("/")[2]);
    else if (path === "/all") await renderAll(params);
    else if (path === "/market") await renderMarket(params);
    else if (path === "/map") await renderMap(params);
    else if (path === "/feedback") await renderFeedback(main, () => seq === routeSeq);
    else if (path === "/account") await renderAccount();
    else if (path === "/start") await renderStart(main, () => seq === routeSeq);
    else if (path === "/welcome") renderWelcomePage(main);
    else if (path === "/searches") await renderSearches();
    else if (path === "/sites") await renderSites();
    else if (path === "/requests") await renderRequests();
    else await renderMatches(params);
  } catch (err) {
    if (seq !== routeSeq) return; // an obsolete request cannot replace the current page/session
    if (err instanceof ApiError && err.status === 401) return renderLogin(t("app.session_ended"));
    paintRoute(seq, el("h1", {}, t("app.error")),
      el("div", { class: "banner bad", role: "alert" }, err.message || String(err)),
      el("button", { class: "btn", type: "button", onclick: route }, t("app.retry")));
  }
}

window.addEventListener("hashchange", route);

// ---- new matches badge (Issue #164) ---------------------------------------------------------

const EMPTY_BADGE = { at: 0, count: 0, user: null };
let newBadgeCache = EMPTY_BADGE;
let newBadgeSeq = 0;
// The number of new matches since the previous visit, on the Matches tab. Cheap (one count in the database) and
// cached for 30 s per signed-in person; `force` after the Matches page has just moved the baseline. Only the latest
// request may write the badge, so a slower one computed from the old baseline can't win (Issue #210).
async function renderNewBadge(force = false) {
  const slot = document.getElementById("nav-new");
  if (!slot) return;
  if (!isSignedIn()) { slot.hidden = true; return; }
  const user = currentUserId();
  if (force || newBadgeCache.user !== user || Date.now() - newBadgeCache.at > 30000) {
    const seq = ++newBadgeSeq;
    let count = 0;
    try {
      const state = await api.userState();
      const baseline = state && state.previous_visit_at ? new Date(state.previous_visit_at) : null;
      count = await api.newMatchesSince(baseline);
    } catch { count = 0; }
    if (seq !== newBadgeSeq) return;                 // a newer request owns the badge
    newBadgeCache = { at: Date.now(), count, user };
  }
  const n = newBadgeCache.count;
  slot.hidden = n <= 0;
  slot.textContent = n > 0 ? String(n) : "";
  slot.title = n > 0 ? t("matches.new_since_visit", { count: num(n) }) : "";
}

// ---- version ------------------------------------------------------------------------

const versionText = (v) => v ? `v${v.version}${v.commit ? ` (${v.commit}${v.branch && v.branch !== "main" ? `, ${v.branch}` : ""})` : ""}` : t("version.unknown");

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
  const parts = [`${t("version.viewer")} ${versionText(mine)}`];
  if (laptop) parts.push(`${t(laptop.where === "hosted" ? "version.hosted" : "version.laptop")} ${versionText(laptop)}`);
  const differ = mine && laptop && (mine.version !== laptop.version || (mine.commit && laptop.commit && mine.commit !== laptop.commit));
  slot.textContent = parts.join(" · ") + (differ ? ` · ⚠ ${t("version.differs")}` : "");
  slot.classList.toggle("warn", Boolean(differ));
}

// ---- sign in ------------------------------------------------------------------

function renderUnconfigured() {
  topbar.hidden = true;
  mount(main, el("div", { class: "login card" },
    el("h1", {}, t("app.not_configured")),
    el("p", { class: "muted" }, t("app.config_help")),
    workspaceLink()));
}

function renderLogin(message) {
  topbar.hidden = true;
  const error = el("div", { class: "banner bad", role: "alert", hidden: !message }, message || "");
  const email = el("input", { type: "email", name: "email", autocomplete: "username", required: true, id: "email" });
  const password = el("input", { type: "password", name: "password", autocomplete: "current-password", required: true, id: "password" });
  const submit = el("button", { class: "btn btn-primary", type: "submit" }, t("app.sign_in"));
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
    el("p", { class: "muted" }, t("app.sign_in_help")),
    error,
    el("label", { class: "field", for: "email" }, el("span", {}, t("app.email")), email),
    el("label", { class: "field", for: "password" }, el("span", {}, t("app.password")), password),
    submit,
    workspaceLink());
  mount(main, form);
  email.focus();
}

document.getElementById("sign-out").addEventListener("click", async () => {
  await signOut();
  newBadgeCache = EMPTY_BADGE;                        // never show the next person this one's count (Issue #210)
  newBadgeSeq += 1;
  // replaceState emits no hashchange: exactly one render owns the new login form.
  history.replaceState(null, "", "#/");
  route();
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
    title: t("matches.area_title", { median: num(listing.area_median), count: num(listing.area_count), neighborhood: listing.neighborhood }) },
    `${pct0(value)} ${t("matches.vs_area")}`);
}

// The valuation model's estimate (Issue #233): only pushed when its backtest passed the gate.
// Asking prices, not closing prices, so the copy says "estimated" and never "worth".
const kAmount = (v) => v >= 1e6 ? `${dec(Math.round(v / 1e5) / 10)}M` : `${num(Math.round(v / 1000))}k`;
const usdRange = (listing) => `USD ${kAmount(listing.estimate_low_usd)}–${kAmount(listing.estimate_high_usd)}`;

// Flags only (option B, 2026-10-14): the model's interval is calibrated but its estimate is not
// accurate enough to quote, so the laptop pushes just the floor, and only for listings priced under it.
const flagOnly = (listing) => listing.estimate_usd == null && listing.estimate_low_usd != null;

function dealPosition(listing) {
  if (!listing.usd_price) return null;
  if (flagOnly(listing)) return listing.usd_price < listing.estimate_low_usd ? "flag" : null;
  if (listing.estimate_usd == null) return null;
  if (listing.usd_price < listing.estimate_low_usd) return "below";
  if (listing.usd_price > listing.estimate_high_usd) return "above";
  return "inside";
}

function dealTag(listing) {
  const where = dealPosition(listing);
  if (!where || where === "inside") return null;
  if (where === "flag") return el("span", { class: "vs-area deal below", title: t("deal.flag_title") }, t("deal.flag_short"));
  return el("span", { class: `vs-area deal ${where}`,
    title: t("deal.range", { range: usdRange(listing) }) },
    t(`deal.${where}_short`));
}

function dealStat(listing) {
  const where = dealPosition(listing);
  if (!where) return null;
  if (where === "flag") {
    return stat(t("deal.flag_label"), t("deal.flag_value"),
      el("span", { class: "vs-area deal below" }, t("deal.flag", { price: money("USD", Math.round(listing.usd_price)) })),
      el("div", { class: "kind" }, t("deal.flag_caveat")));
  }
  return stat(t("deal.estimate"), usdRange(listing),
    el("span", { class: `vs-area deal ${where === "inside" ? "" : where}` },
      t(`deal.${where}`, { price: money("USD", Math.round(listing.usd_price)) })),
    el("div", { class: "kind" }, t("deal.caveat")));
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

// The barrio, marked when it was inferred from other listings on the same street block (Issue #224).
function hoodText(listing) {
  if (!listing.neighborhood) return null;
  return listing.neighborhood_source === "inferred" ? t("listing.hood_inferred", { name: listing.neighborhood }) : listing.neighborhood;
}

// When the unit first appeared on any site (Issue #232): earlier than this listing when it was relisted or
// another agency had it first. Null when it adds nothing to first_seen.
const MARKET_TOLERANCE_MS = 2 * 86400e3;
function marketSince(listing) {
  if (!listing.market_since || !listing.first_seen) return null;
  const since = new Date(listing.market_since);
  return new Date(listing.first_seen) - since > MARKET_TOLERANCE_MS ? since : null;
}

function badges(listing) {
  const out = [];
  if (listing.is_new) out.push(el("span", { class: "badge badge-new" }, t("matches.new_badge")));
  if (listing.relisted) out.push(el("span", { class: "badge badge-reserved", title: t("matches.relisted_title") }, t("matches.relisted_badge")));
  if (listing.status === "reserved") out.push(el("span", { class: "badge badge-reserved" }, t("matches.reserved")));
  if (listing.price_change_pct !== null && listing.price_change_pct !== undefined) {
    const down = listing.price_change_pct < 0;
    out.push(el("span", { class: `badge ${down ? "badge-down" : "badge-up"}` },
      `${t(down ? "matches.down" : "matches.up")} ${pct(listing.price_change_pct, 0)}`));
  }
  const dismissed = listing.eff_dismissed !== undefined ? listing.eff_dismissed : Boolean(triageOf(listing).dismissed_at);
  if (dismissed) out.push(el("span", { class: "badge badge-muted" }, t("matches.dismissed_badge")));
  else if (listing.restored_by_drop) out.push(el("span", { class: "badge badge-down" }, t("matches.back_price_drop")));
  return out;
}

async function freshnessLine() {
  const last = await api.lastPush().catch(() => null);
  const age = syncAge(last);
  if (age && age.stale) {                     // nobody has pushed for a day and a bit: say so on every page that shows data
    return el("div", { class: "banner warn", role: "status", id: "stale-sync" },
      t("freshness.stale", { hours: num(age.hours), date: fmtDate(new Date(last)) }));
  }
  return el("p", { class: "muted kind" },
    last ? t("freshness.last", { when: ago(last), date: fmtDate(new Date(last)) }) : t("freshness.never"));
}

// ---- matches ----------------------------------------------------------------------

// key -> [label, ascending value fn (null = missing), default direction]. Mirrors
// watcher/services/matching.py SORTS; missing values sort last in both directions.
const sortText = (v) => ((v || "").trim().normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase() || null);
const sortNum = (v) => (v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? null : Number(v));
const SORTS = {
  cost_m2: ["sort.cost_m2", (m) => sortNum(m.cost_per_m2), "asc"],
  price: ["sort.price", (m) => sortNum(m.usd_price), "asc"],
  newest: ["sort.newest", (m) => (m.first_seen ? new Date(m.first_seen).getTime() : null), "desc"],
  vs_area: ["sort.vs_area", (m) => sortNum(m.vs_area_pct), "asc"],
  m2: ["sort.m2", (m) => sortNum(m.m2), "desc"],
  rooms: ["sort.rooms", (m) => sortNum(m.rooms), "asc"],
  neighborhood: ["sort.neighborhood", (m) => sortText(m.neighborhood), "asc"],
  address: ["sort.address", (m) => sortText(m.address_block), "asc"],
  site: ["sort.site", (m) => sortText(m.site && m.site.name), "asc"],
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

// Listings of one Property (the same flat on several sites, Issue #232) become one card. The lead is
// fixed whatever the sort (the cheapest, then the earliest seen) so a card keeps its title and its place
// is the lead's; the others are listed under "Also at".
const leadOrder = (a, b) => (sortNum(a.usd_price) ?? Infinity) - (sortNum(b.usd_price) ?? Infinity)
  || new Date(a.first_seen) - new Date(b.first_seen) || a.id - b.id;

function groupByProperty(rows) {
  const groups = [];
  const byProperty = new Map();
  for (const r of rows) {
    const key = r.property_id;
    const known = key !== null && key !== undefined ? byProperty.get(key) : undefined;
    if (known) { known.push(r); continue; }
    const members = [r];
    groups.push(members);
    if (key !== null && key !== undefined) byProperty.set(key, members);
  }
  return groups.map((members) => {
    const [lead, ...others] = [...members].sort(leadOrder);
    return { lead, others };
  });
}

function propertyCards(rows, sort, dir) {
  const groups = new Map(groupByProperty(rows).map((g) => [g.lead, g]));
  return sortRows([...groups.keys()], sort, dir).map((lead) => groups.get(lead));
}

async function renderMatches(params) {
  const seq = routeSeq;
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
  // Below what the valuation expects (#233): an estimate's range or, with option B, just the flag.
  const isBelow = (r) => ["below", "flag"].includes(dealPosition(r));
  const belowCards = groupByProperty(visible.filter(isBelow)).length;
  const belowOnly = params.get("deal") === "below";
  if (belowOnly) visible = visible.filter(isBelow);
  const dir = params.get("dir") === "asc" || params.get("dir") === "desc" ? params.get("dir") : SORTS[sort][2];
  // What the toggle would hide: cards whose lead is seen (ticking a card marks all its listings).
  const seenCount = groupByProperty(visible).filter((g) => triageOf(g.lead).seen).length;
  const cards = propertyCards(hideSeen ? visible.filter((r) => !triageOf(r).seen) : visible, sort, dir);
  const openCards = groupByProperty(scoped.filter((r) => !r.eff_dismissed)).length;
  const dismissedCards = groupByProperty(dismissed).length;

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
    "aria-label": t("matches.sort") }, Object.entries(SORTS).map(([k, [label]]) => el("option", { value: k, selected: k === sort }, t(label))));
  const dirButton = el("button", { type: "button", class: "btn sort-dir", "data-dir": dir,
    "aria-label": `${t("matches.sort_direction")}: ${t(dir === "asc" ? "matches.ascending" : "matches.descending")}. ${t("matches.reverse_hint")}`,
    title: t(dir === "asc" ? "matches.reverse_ascending" : "matches.reverse_descending"),
    onclick: () => update("dir", dir === "asc" ? "desc" : "asc") }, dir === "asc" ? "▲" : "▼");
  let seenN = seenCount;  // ticking a card's box updates the count in place (no re-render)
  const hideSeenBtn = el("button", { type: "button", id: "hide-seen", class: hideSeen ? "on" : "",
    "aria-pressed": String(hideSeen),
    title: hideSeen ? t("matches.show_seen_title") : t("matches.hide_seen_title"),
    onclick: () => { saveHideSeen(!hideSeen); update("hide_seen", hideSeen ? "0" : "1"); } },
  t("matches.hide_seen", { count: num(seenN) }));
  const onSeenChange = (delta) => { seenN += delta; hideSeenBtn.textContent = t("matches.hide_seen", { count: num(seenN) }); };
  const filters = el("div", { class: "filter-bar" },
    el("div", { class: "segmented", role: "group", "aria-label": t("matches.show") },
      seg("open", t("matches.open", { count: num(openCards) })),
      seg("dismissed", t("matches.dismissed", { count: num(dismissedCards) }))),
    searches.length > 1 ? el("label", { class: "inline-field" }, t("matches.search"),
      el("select", { onchange: (e) => update("search", e.target.value) },
        el("option", { value: "" }, t("matches.all_searches")),
        searches.map((s) => el("option", { value: s, selected: s === search }, s)))) : null,
    el("label", { class: "inline-field" }, t("matches.sort"), sortSelect), dirButton,
    el("div", { class: "segmented", role: "group", "aria-label": t("matches.seen_group") }, hideSeenBtn,
      belowCards || belowOnly ? el("button", { type: "button", id: "below-only", class: belowOnly ? "on" : "",
        "aria-pressed": String(belowOnly), title: t("matches.below_only_title"),
        onclick: () => update("deal", belowOnly ? null : "below") }, t("matches.below_only", { count: num(belowCards) })) : null));

  renderNewBadge(true);
  const strip = baseline && (sinceNew.length || sinceDrops.length)
    ? el("div", { class: "since-strip", id: "since-strip", role: "status" },
      el("span", {}, `${t("matches.since")} `, el("span", { class: "muted", title: fmtDate(baseline, true) }, `(${ago(baseline)})`), ": "),
      sinceNew.length ? el("strong", {}, `${num(sinceNew.length)} ${t("matches.new")}`) : null,
      sinceNew.length && sinceDrops.length ? " · " : null,
      sinceDrops.length ? el("strong", {}, `${num(sinceDrops.length)} ${t(sinceDrops.length === 1 ? "matches.price_drop_one" : "matches.price_drop_many")}`) : null,
      changedOnly ? el("a", { href: "#/", onclick: (e) => { e.preventDefault(); update("changed", null); } }, t("matches.show_all"))
        : el("a", { href: "#/", onclick: (e) => { e.preventDefault(); update("changed", "1"); } }, t("matches.show_changed")))
    : (baseline ? el("p", { class: "muted kind", id: "since-strip" }, t("matches.nothing_new", { when: ago(baseline) })) : null);

  const noSearches = !rows.length && (await api.searches().catch(() => [null])).length === 0;
  const list = cards.length
    ? el("div", { class: "matches" }, cards.map((g) => matchCard(g.lead, searches.length > 1, onSeenChange, g.others)))
    : noSearches ? welcomeCard()
      : el("p", { class: "empty" }, t(rows.length ? "matches.no_listings" : "matches.none_yet"));

  paintRoute(seq, 
    el("h1", {}, t("matches.title")),
    el("p", { class: "sub" }, t(rows.length === 1 ? "matches.summary_one" : "matches.summary_many", {
      count: num(rows.length), listing: t(rows.length === 1 ? "matches.listing_one" : "matches.listing_many"),
      dismissed: dismissed.length ? t(dismissed.length === 1 ? "matches.dismissed_count_one" : "matches.dismissed_count_many", { count: num(dismissed.length) }) : "",
    })),
    fresh, strip, rows.length ? filters : null, list);
}

function matchCard(m, showSearches, onSeenChange = () => {}, others = []) {
  const triage = triageOf(m);
  const members = [m, ...others];   // seen / dismiss apply to the whole Property
  const source = safeUrl(m.canonical_url);
  const card = el("article", { class: `match${triage.seen ? " seen" : ""}` });
  const seen = el("input", { type: "checkbox", checked: triage.seen,
    "aria-label": t("matches.mark_seen", { listing: m.address_block || m.property_type }) });
  seen.addEventListener("change", async () => {
    seen.disabled = true;
    try {
      await Promise.all(members.map((x) => saveTriage(x, { seen: seen.checked })));
      card.classList.toggle("seen", seen.checked);
      onSeenChange(seen.checked ? 1 : -1);
    } catch (err) {
      seen.checked = !seen.checked;
      toast(t("matches.could_not_save", { message: err.message }));
    } finally {
      seen.disabled = false;
    }
  });
  const dismissed = m.eff_dismissed !== undefined ? m.eff_dismissed : Boolean(triage.dismissed_at);
  const dismissBtn = el("button", { class: "btn btn-small", type: "button",
    title: t(dismissed ? "matches.restore" : "matches.dismiss") },
    dismissed ? t("matches.restore_button") : t("matches.dismiss_button"));
  dismissBtn.addEventListener("click", async () => {
    dismissBtn.disabled = true;
    try {
      const at = dismissed ? null : new Date().toISOString();
      await Promise.all(members.map((x) => saveTriage(x, { dismissed_at: at })));
      toast(t(dismissed ? "matches.restored" : "matches.dismissed_toast"));
      route();
    } catch (err) {
      toast(t("matches.could_not_save", { message: err.message }));
      dismissBtn.disabled = false;
    }
  });
  add(card,
    el("div", { class: "match-badges" }, badges(m)),
    el("div", { class: "match-price" }, money("USD", m.usd_price),
      m.cost_per_m2 ? el("span", { class: "kind" }, `USD ${num(m.cost_per_m2)}/m²`) : null),
    (vsArea(m) || dealTag(m)) ? el("div", { class: "price-context" }, vsArea(m), dealTag(m)) : null,
    el("div", { class: "match-title" },
      el("a", { href: `#/listing/${m.id}` }, `${m.property_type || t("listing.title_fallback")} · ${m.address_block || t("common.no_address")}`)),
    el("div", { class: "match-meta" },
      [hoodText(m), m.m2 ? `${dec(m.m2)} m² ${t(`listing.surface.${m.surface_kind}`)}` : null, m.rooms ? t("matches.rooms", { count: num(m.rooms) }) : null]
        .filter(Boolean).join(" · ")),
    cardFactSummary(m),
    el("div", { class: "match-meta" }, [m.site ? m.site.name : "", t("matches.first_seen", { when: ago(m.first_seen) }),
      marketSince(m) ? t("matches.on_market", { when: ago(marketSince(m)) }) : null].filter(Boolean).join(" · ")),
    others.length ? alsoAt(others) : null,
    m.converted ? el("div", { class: "kind" }, t("matches.converted")) : null,
    showSearches && m.searches && m.searches.length ? el("div", { class: "kind" }, `🔎 ${m.searches.join(", ")}`) : null,
    triage.note ? el("div", { class: "note-snippet" }, `📝 ${triage.note}`) : null,
    el("div", { class: "match-actions" },
      el("label", { class: "seen-toggle" }, seen, t("matches.seen")), dismissBtn,
      source ? el("a", { href: source, target: "_blank", rel: "noopener noreferrer" }, t("matches.source")) : null));
  return card;
}

function alsoAt(others) {
  return el("div", { class: "also-at", title: t("matches.also_at_title") }, `${t("matches.also_at")}: `,
    others.flatMap((o, i) => {
      const href = safeUrl(o.canonical_url);
      const label = `${o.site ? o.site.name : ""} · ${money("USD", o.usd_price)}`;
      return [i ? " · " : null, href ? el("a", { href, target: "_blank", rel: "noopener noreferrer" }, `${label} ↗`) : label];
    }));
}

function listingFacts(m) {
  const facts = [];
  const addFact = (key, value, sourceKey = key) => {
    if (value !== null && value !== undefined && value !== "") {
      facts.push({ key, value, source: m.attribute_sources?.[sourceKey] || null });
    }
  };
  addFact("expensas", m.expensas_ars);
  addFact("age", m.age_years);
  addFact("new", m.a_estrenar);
  addFact("garage", m.garage);
  addFact("balcony", m.balcony);
  addFact("terrace", m.terrace);
  addFact("floor", m.floor);
  addFact("disposition", m.disposition);
  addFact("orientation", m.orientation);
  addFact("credit", m.apto_credito);
  addFact("amenities", Array.isArray(m.amenities) && m.amenities.length ? m.amenities :
    Array.isArray(m.amenities) ? [] : null);
  addFact("bathrooms", m.bathrooms);
  addFact("covered", m.covered_m2);
  addFact("total", m.total_m2);
  return facts;
}

function factValue(fact) {
  const { key, value } = fact;
  if (key === "expensas") return `ARS ${dec(value)}`;
  if (key === "age") return t(`listing.fact.age_${value === 1 ? "one" : "many"}`, { count: num(value) });
  if (key === "new" || key === "garage" || key === "balcony" || key === "terrace" || key === "credit") {
    if (key === "new") return t(value ? "listing.fact.new_yes" : "listing.fact.new_no");
    if (key === "garage") return t(value ? "listing.fact.garage_yes" : "listing.fact.garage_no");
    if (key === "balcony") return t(value ? "listing.fact.balcony_yes" : "listing.fact.balcony_no");
    if (key === "terrace") return t(value ? "listing.fact.terrace_yes" : "listing.fact.terrace_no");
    return t(value ? "listing.fact.credit_yes" : "listing.fact.credit_no");
  }
  if (key === "disposition") return t(`listing.fact.disposition.${value}`);
  if (key === "orientation") return t("listing.fact.orientation_value", { value });
  if (key === "amenities") return value.length
    ? value.map((amenity) => t(`listing.fact.amenity.${amenity}`)).join(", ")
    : t("listing.fact.no_amenities");
  if (key === "bathrooms") return t(`listing.fact.bathrooms_${value === 1 ? "one" : "many"}`, { count: num(value) });
  if (key === "covered" || key === "total") return `${dec(value)} m²`;
  return String(value);
}

function cardFactSummary(m) {
  const facts = listingFacts(m).filter((fact) =>
    ["expensas", "garage", "balcony", "bathrooms"].includes(fact.key));
  if (!facts.length) return null;
  return el("div", { class: "match-meta match-facts" }, facts.map((fact) =>
    `${t(`listing.fact.${fact.key}`)}: ${factValue(fact)}`).join(" · "));
}

function listingFactsSection(m) {
  const facts = listingFacts(m);
  if (!facts.length) return null;
  const groups = [
    { key: "costs", facts: facts.filter((fact) => ["expensas", "covered", "total"].includes(fact.key)) },
    { key: "property", facts: facts.filter((fact) => ["age", "new", "floor", "disposition", "orientation"].includes(fact.key)) },
    { key: "amenities", facts: facts.filter((fact) => ["garage", "balcony", "terrace", "credit", "amenities", "bathrooms"].includes(fact.key)) },
  ].filter((group) => group.facts.length);
  const sourceLabels = { structured: t("listing.fact.source.structured"), description: t("listing.fact.source.description") };
  const knownSources = facts.filter((fact) => sourceLabels[fact.source]);
  return el("section", { class: "card listing-facts", "aria-labelledby": "listing-facts-title" },
    el("h2", { id: "listing-facts-title" }, t("listing.fact.title")),
    groups.map((group) => el("section", { class: "fact-group", "aria-labelledby": `listing-facts-${group.key}` },
      el("h3", { id: `listing-facts-${group.key}` }, t(`listing.fact.group.${group.key}`)),
      el("dl", { class: "fact-grid" }, group.facts.map((fact) =>
        el("div", { class: "fact-item" }, el("dt", {}, t(`listing.fact.${fact.key}`)),
          el("dd", {}, factValue(fact))))))),
    knownSources.length ? el("details", { class: "fact-provenance" },
      el("summary", {}, t("listing.fact.provenance")),
      el("ul", {}, knownSources.map((fact) => el("li", {},
        `${t(`listing.fact.${fact.key}`)}: ${sourceLabels[fact.source]}`)))) : null);
}

// ---- all listings -------------------------------------------------------------------

const NO_HOOD = "__none__";
// Server-side sorts (Issue #182): key -> [label, default direction]. The database orders; text sorts use its
// plain collation, and missing values always come last.
const ALL_SORTS = {
  newest: ["sort.newest", "desc"], price: ["sort.price", "asc"], cost_m2: ["sort.cost_m2", "asc"], vs_area: ["sort.vs_area", "asc"],
  m2: ["sort.m2", "desc"], rooms: ["sort.rooms", "asc"], neighborhood: ["sort.neighborhood", "asc"], address: ["sort.address", "asc"],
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

// ---- map (Issue #227) ------------------------------------------------------------------------------------------

let activeMap = null;

async function renderMap(params = new URLSearchParams()) {
  const seq = routeSeq;
  if (activeMap) { activeMap.remove(); activeMap = null; }
  const mineOnly = params.get("mine") === "1";
  const [rows, ids, fresh] = await Promise.all([
    api.mapListings(), mineOnly ? api.matchIds() : null, freshnessLine()]);
  const mine = ids ? new Set(ids) : null;
  const points = locatedRows(rows).filter((r) => !mine || mine.has(r.id));
  const counts = verdictCounts(points);

  const toggle = el("input", { type: "checkbox", id: "map-mine", checked: mineOnly });
  toggle.addEventListener("change", () => { location.hash = toggle.checked ? "#/map?mine=1" : "#/map"; });
  const box = el("div", { id: "map", class: "map", role: "region", "aria-label": t("map.title") });
  const legend = el("ul", { class: "map-legend" }, [
    ["below", "map.below"], ["inside", "map.inside"], ["above", "map.above"], ["none", "map.none"]].map(([band, key]) =>
    el("li", {}, el("span", { class: `swatch ${band}`, "aria-hidden": "true" }),
      t(key, { count: num(counts[band]) }))));
  paintRoute(seq,
    el("p", { class: "crumbs" }, el("a", { href: "#/all" }, t("map.back"))),
    el("h1", {}, t("map.title")), fresh,
    el("label", { class: "check" }, toggle, el("span", {}, t("map.mine"))),
    el("p", { class: "muted", id: "map-count" }, points.length ? t("map.count", { count: num(points.length) }) : t("map.empty")),
    box, legend,
    el("p", { class: "kind" }, t("map.caveat")));
  if (!points.length) return;
  if (typeof L === "undefined") { box.replaceWith(el("p", { class: "banner bad", role: "alert" }, t("map.unavailable"))); return; }
  const map = L.map(box, { zoomControl: true, attributionControl: true });
  activeMap = map;
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, referrerPolicy: "strict-origin-when-cross-origin",
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>' }).addTo(map);
  for (const r of points) {
    const verdict = verdictOf(r);
    const marker = L.circleMarker([r.lat, r.lon], { radius: 8, weight: 2, color: "#ffffff",
      fillColor: VERDICT_COLORS[verdict], fillOpacity: 0.9 }).addTo(map);
    marker.bindPopup(mapPopup(r, verdict));
  }
  const bounds = boundsOf(points);
  if (points.length === 1) map.setView(bounds[0], 16);
  else if (bounds) map.fitBounds(bounds, { padding: [24, 24], maxZoom: 16 });
  else map.setView(BUENOS_AIRES, 12);
}

function mapPopup(r, verdict) {
  const price = r.usd_price ? `USD ${num(Math.round(Number(r.usd_price)))}` : "—";
  const cost = r.cost_per_m2 ? ` · USD ${num(Math.round(Number(r.cost_per_m2)))}/m²` : "";
  return el("div", { class: "map-popup" },
    el("strong", {}, r.address_block || r.neighborhood || `#${r.id}`),
    el("div", { class: "muted" }, [r.neighborhood, r.property_type].filter(Boolean).join(" · ")),
    el("div", {}, `${price}${cost}`),
    el("div", {}, t(`map.verdict.${verdict}`)),
    el("a", { href: `#/listing/${r.id}` }, t("map.open")));
}

async function renderAll(params) {
  const seq = routeSeq;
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
  const select = (labelKey, key, value, options, onchange = (e) => update(key, e.target.value)) =>
    el("label", { class: "inline-field" }, t(labelKey),
      el("select", { onchange }, options.map(([v, text]) => el("option", { value: v, selected: v === value }, text))));
  const filters = el("div", { class: "filter-bar" },
    select("all.neighborhood", "hood", hood, [["", t("all.any")], [NO_HOOD, t("all.no_neighborhood", { count: num(noHood) })],
      ...[...counts].sort(([a], [b]) => a.localeCompare(b)).map(([n, c]) => [n, `${n} · ${c}`])]),
    select("all.site", "site", site, [["", t("all.any")], ...[...sites].sort(([, a], [, b]) => a.localeCompare(b))]),
    select("all.matches_search", "match", match, [["", t("all.any")], ["yes", t("all.yes")], ["no", t("all.no")]]),
    select("matches.sort", "sort", sort, Object.entries(ALL_SORTS).map(([k, [label]]) => [k, t(label)])),
    select("all.direction", "dir", dir, [["asc", t("matches.ascending")], ["desc", t("matches.descending")]]),
    select("all.per_page", "size", String(size), PAGE_SIZES.map((n) => [String(n), String(n)]), (e) => {
      savePageSize(Number(e.target.value));
      update("size", e.target.value);
    }));

  const body = rows.map((r) => el("tr", {},
    el("td", { "data-label": t("all.neighborhood") }, r.neighborhood ? r.neighborhood : el("span", { class: "badge badge-muted",
      title: t("all.no_neighborhood_title") }, t("all.none"))),
    el("td", { "data-label": t("all.property") }, r.property_type || "—", r.status === "reserved"
      ? el("span", { class: "badge badge-reserved" }, t("all.reserved")) : null),
    el("td", { "data-label": t("all.address") }, el("a", { href: `#/listing/${r.id}` }, r.address_block || t("common.no_address"))),
    el("td", { class: "num", "data-label": t("all.price") }, r.usd_price ? money("USD", r.usd_price) : "—"),
    el("td", { class: "num", "data-label": t("all.cost_m2") }, r.cost_per_m2 ? `USD ${num(r.cost_per_m2)}/m²` : "—"),
    el("td", { class: "num", "data-label": "m²" }, r.m2 ? dec(r.m2) : "—"),
    el("td", { class: "num", "data-label": t("all.rooms") }, r.rooms === null ? "—" : num(r.rooms)),
    el("td", { "data-label": t("all.site") }, r.site_name || ""),
    el("td", { "data-label": t("all.first_seen") }, ago(r.first_seen)),
    el("td", { "data-label": t("all.matches") }, r.is_match ? t("all.yes") : el("span", { class: "muted" }, t("all.no")))));
  const table = el("div", { class: "table-wrap" }, el("table", { class: "stack", id: "all-table" },
    el("thead", {}, el("tr", {}, ["all.neighborhood", "all.property", "all.address", "all.price", "all.cost_m2", "all.m2", "all.rooms", "all.site",
      "all.first_seen", "all.matches"].map((key, i) => el("th", { class: [3, 4, 5, 6].includes(i) ? "num" : "" }, t(key))))),
    el("tbody", {}, body)));

  const first = (page - 1) * size + 1;
  const range = el("p", { class: "muted kind", id: "all-range" }, rows.length
    ? t("all.range", { first: num(first), last: num(first + rows.length - 1), total: num(total) }) : "");
  const pageButton = (label, n, extra = {}) => el("button", { type: "button", class: "btn btn-small page-btn", ...extra,
    onclick: () => goto(n) }, label);
  const pager = rows.length ? el("nav", { class: "pager", "aria-label": t("all.pagination"), id: "all-pager" },
    pageButton(t("all.previous"), page - 1, { disabled: page <= 1 }),
    pageWindow(page, pages).map((n) => n === "…" ? el("span", { class: "pager-gap", "aria-hidden": "true" }, "…")
      : pageButton(String(n), n, n === page ? { "aria-current": "page", class: "btn btn-small page-btn on" } : {})),
    pageButton(t("all.next"), page + 1, { disabled: page >= pages }),
    el("span", { class: "muted kind pager-count" }, t("all.page", { page: num(page), pages: num(pages) }))) : null;

  paintRoute(seq, el("h1", {}, t("all.title")),
    el("p", {}, el("a", { class: "btn", href: "#/map", id: "all-map-link" }, t("map.open_map"))),
    el("p", { class: "sub" }, t(everything === 1 ? "all.summary_one" : "all.summary_many", { count: num(everything) })),
    fresh, mine && mine.length === 0 ? noSearchBanner() : null, everything ? filters : null,
    range,
    rows.length ? table : el("p", { class: "empty" }, t(page > 1 ? "all.no_page" : everything
      ? "all.no_filter_results" : "all.empty")),
    page > 1 && !rows.length ? el("p", {}, el("button", { class: "btn", type: "button", onclick: () => goto(1) }, t("all.back_first"))) : null,
    pager);
}

// ---- listing ----------------------------------------------------------------------

async function renderListing(id) {
  const seq = routeSeq;
  const [m, points] = await Promise.all([api.listing(id), api.pricePoints(id)]);
  const [agency, marketRow, comparables] = m ? await Promise.all([
    m.source_agency ? api.agencyBehavior(m.source_agency) : null,
    m.neighborhood && m.cost_per_m2 ? api.marketBarrio(m.neighborhood) : null,
    m.neighborhood && m.rooms && m.m2 && m.cost_per_m2 ? api.comparables(m) : null]) : [null, null, null];
  if (!m) {
    paintRoute(seq, el("p", { class: "crumbs" }, el("a", { href: "#/" }, t("listing.back_matches"))),
      el("h1", {}, t("listing.not_found")), el("p", { class: "muted" }, t("listing.not_synced")));
    return;
  }
  const triage = triageOf(m);
  const source = safeUrl(m.canonical_url);
  const pts = points.map((p, i) => ({
    at: new Date(p.at), price: Number(p.price), currency: p.currency,
    deltaPct: i > 0 && Number(points[i - 1].price) ? ((Number(p.price) - Number(points[i - 1].price)) / Number(points[i - 1].price)) * 100 : null,
  }));
  const first = pts[0], last = pts[pts.length - 1];
  const totalPct = pts.length > 1 && first.currency === last.currency ? ((last.price - first.price) / first.price) * 100 : null;
  const start = marketSince(m) || (m.first_seen ? new Date(m.first_seen) : null);   // true days on market (#232)
  const days = start ? Math.floor((new Date(m.last_seen || Date.now()) - start) / 86400e3) : null;

  const seen = el("input", { type: "checkbox", checked: triage.seen, id: "seen" });
  seen.addEventListener("change", async () => {
    try { await saveTriage(m, { seen: seen.checked }); toast(t("matches.saved")); } catch (err) { toast(t("matches.could_not_save", { message: err.message })); }
  });
  const dismissBtn = el("button", { class: "btn", type: "button" }, triage.dismissed_at ? t("matches.restore_button") : t("matches.dismiss_button"));
  dismissBtn.addEventListener("click", async () => {
    try {
      await saveTriage(m, { dismissed_at: triage.dismissed_at ? null : new Date().toISOString() });
      route();
    } catch (err) { toast(t("matches.could_not_save", { message: err.message })); }
  });
  const note = el("textarea", { id: "note", maxlength: 2000, placeholder: t("listing.note_placeholder") });
  note.value = triage.note || "";
  const saveNote = el("button", { class: "btn", type: "submit" }, t("listing.save_note"));

  const chartBox = el("div");
  const card = el("div", { class: "card" }, el("h2", {}, t("listing.price_history")), chartBox);
  paintRoute(seq, 
    el("p", { class: "crumbs" }, el("a", { href: "#/" }, t("listing.back_matches"))),
    el("h1", {}, `${m.property_type || t("listing.title_fallback")} · ${m.address_block || t("common.no_address")}`),
    el("p", { class: "sub" }, [hoodText(m), m.site && m.site.name].filter(Boolean).join(" · "), " · ",
      source ? el("a", { href: source, target: "_blank", rel: "noopener noreferrer" }, t("listing.view_source")) : null),
    el("div", { class: "status-line" }, badges(m),
      el("label", { class: "seen-toggle", for: "seen" }, seen, t("matches.seen")), dismissBtn),
    el("div", { class: "stat-row" },
      stat(t("listing.current_price"), money(m.native_currency, m.native_price),
        m.converted ? t("listing.converted", { price: num(m.usd_price) }) : null),
      stat(t("listing.cost_m2"), m.cost_per_m2 ? `USD ${num(m.cost_per_m2)}` : "—",
        m.m2 ? t("listing.surface_rooms", { m2: dec(m.m2), surface: t(`listing.surface.${m.surface_kind}`),
          rooms: m.rooms ? t("listing.rooms_suffix", { count: num(m.rooms) }) : "" }) : null, vsArea(m)),
      stat(t("listing.change"), totalPct === null ? "—" : pct(totalPct),
        t(pts.length === 2 ? "listing.price_change_one" : "listing.price_change_many", { count: num(Math.max(0, pts.length - 1)) })),
      stat(t("listing.on_market"), days === null ? "—" : t(days === 1 ? "listing.days_one" : "listing.days_many", { count: num(days) }),
        marketSince(m) ? t("listing.market_since", { date: fmtDate(marketSince(m)) })
          : m.first_seen ? t("listing.first_seen", { date: fmtDate(m.first_seen) }) : null),
      dealStat(m)),
    listingFactsSection(m),
    negotiationCard(m, pts, agency, marketRow),
    comparablesCard(m, comparables),
    placesCard(m),
    card,
    el("form", { class: "card", onsubmit: async (e) => {
      e.preventDefault();
      saveNote.disabled = true;
      try { await saveTriage(m, { note: note.value.trim() }); toast(t("listing.note_saved")); }
      catch (err) { toast(t("matches.could_not_save", { message: err.message })); }
      finally { saveNote.disabled = false; }
    } },
      el("h2", {}, el("label", { for: "note" }, t("listing.notes"))),
      el("p", { class: "kind" }, t("listing.notes_privacy")),
      note,
      el("p", {}, saveNote, " ", el("span", { class: "kind" }, t("listing.note_sync")))));

  if (pts.length) {
    priceChart(chartBox, pts, new Date(m.last_seen || Date.now()));
    add(chartBox, el("div", { class: "table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, t("listing.date")), el("th", { class: "num" }, t("listing.price")), el("th", { class: "num" }, t("listing.change_short")))),
      el("tbody", {}, [...pts].reverse().map((p) => el("tr", {},
        el("td", {}, fmtDate(p.at)), el("td", { class: "num" }, money(p.currency, p.price)),
        el("td", { class: "num" }, p.deltaPct === null ? el("span", { class: "muted" }, t("listing.first_point"))
          : el("span", { class: `badge ${p.deltaPct < 0 ? "badge-down" : "badge-up"}` }, pct(p.deltaPct)))))))));
  } else {
    add(chartBox, el("p", { class: "empty" }, t("listing.no_history")));
  }
}

// Flats like this one (Issue #234): same barrio, same rooms, surface within 20%, each unit once.
function comparablesCard(m, rows) {
  const stats = rows ? comparableStats(m, rows) : null;
  if (!stats) return null;
  const head = t("comparables.scope", {
    barrio: m.neighborhood, rooms: num(m.rooms), lo: num(Math.round(m.m2 * 0.8)), hi: num(Math.round(m.m2 * 1.2)) });
  const lines = stats.enough
    ? [t("comparables.median", { count: num(stats.count), median: num(Math.round(stats.median)) }),
      t(stats.cheaperThan === stats.count ? "comparables.cheapest" : "comparables.cheaper",
        { n: num(stats.cheaperThan), count: num(stats.count) })]
    : [t(stats.count === 1 ? "comparables.few_one" : "comparables.few", { count: num(stats.count) })];
  return el("section", { class: "card comparables", "aria-labelledby": "comparables-title" },
    el("h2", { id: "comparables-title" }, t("comparables.title")),
    el("p", { class: "muted" }, head),
    el("ul", {}, lines.map((line) => el("li", {}, line))),
    el("p", { class: "kind" }, t("comparables.caveat")));
}

// What is near (Issue #236): the nearest subte, train, metrobús and park, in straight-line distance.
function placesCard(m) {
  const places = nearbyPlaces(m);
  if (!places.length) return null;
  const lang = getLang();
  const line = (p) => {
    const dist = distanceText(p.meters, lang);
    if (p.mode === "park") return t(p.ha ? "places.park" : "places.park_plain", { name: p.name, dist, ha: p.ha ? dec(p.ha) : "" });
    return t(p.name ? `places.${p.mode}` : `places.${p.mode}_plain`, { name: p.name, dist });
  };
  return el("section", { class: "card places", "aria-labelledby": "places-title" },
    el("h2", { id: "places-title" }, t("places.title")),
    el("ul", {}, places.map((p) => el("li", {}, line(p)))),
    el("p", { class: "kind" }, t("places.caveat")));
}

// What the price history says for a negotiation (Issues #235, #244): facts only, with the caveat.
function negotiationCard(m, pts, agencyRow, marketRow) {
  const s = priceSignals(pts);
  const agency = agencyFacts(agencyRow), position = marketPosition(m, marketRow);
  if (!s && !agency && !position) return null;
  const lines = s ? [s.cuts === 0 ? t("negotiation.cuts_none")
    : t(s.cuts === 1 ? "negotiation.cuts_one" : "negotiation.cuts_many", { count: num(s.cuts), pct: pct(s.totalPct) })] : [];
  const context = [];                                    // after the listing's own history: the market, then the agency
  if (position) {
    context.push(t(`negotiation.market_${position.band}`, { barrio: position.barrio, units: num(position.units) }));
  }
  if (agency) {
    context.push(t("negotiation.agency", { agency: agency.agency, share: `${agency.cutPct}%`, count: num(agency.listings) }));
    if (agency.firstCutDays !== null && agency.movePct !== null) {
      context.push(t("negotiation.agency_cuts", { days: num(agency.firstCutDays), pct: pct(agency.movePct) }));
    }
  }
  if (!s) return negotiationShell(context);
  if (s.daysSinceLastCut !== null) {
    lines.push(s.daysSinceLastCut === 0 ? t("negotiation.last_cut_today")
      : t(s.daysSinceLastCut === 1 ? "negotiation.last_cut_one" : "negotiation.last_cut_many", { count: num(s.daysSinceLastCut) }));
  }
  if (s.daysToFirstCut) lines.push(t("negotiation.first_cut", { count: num(s.daysToFirstCut) }));
  if (s.raises) lines.push(t(s.raises === 1 ? "negotiation.raises_one" : "negotiation.raises_many", { count: num(s.raises) }));
  if (m.relisted) lines.push(t("negotiation.relisted"));
  return negotiationShell([...lines, ...context]);
}

function negotiationShell(lines) {
  return el("section", { class: "card negotiation", "aria-labelledby": "negotiation-title" },
    el("h2", { id: "negotiation-title" }, t("negotiation.title")),
    el("ul", {}, lines.map((line) => el("li", {}, line))),
    el("p", { class: "kind" }, t("negotiation.caveat")));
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
    return { text: t("run.never_seen"), warn: true };
  }
  const minutes = (Date.now() - new Date(seen).getTime()) / 60000;
  const text = t("run.last_seen", { when: ago(seen) });
  return minutes > LAPTOP_QUIET_MINUTES
    ? { text: `${text} ${t("run.asleep")}`, warn: true }
    : { text, warn: false };
}

const RUN_GAP_MINUTES = 5;  // the database refuses a new request sooner than this after the last (Issue #165)

// Who asked: "you" or "another admin" (the id of the person is never shown).
function runAsker(req) {
  if (!req || !req.requested_by) return "";
  return t(req.requested_by === currentUserId() ? "run.requested_by_you" : "run.requested_by_admin");
}

function runStateLine(req) {
  if (!req) return t("run.none");
  if (req.status === "pending") return t("run.pending", { asker: runAsker(req) });
  if (req.status === "running") return t("run.running", { when: ago(req.started_at), asker: runAsker(req) });
  const when = ago(req.finished_at || req.updated_at);
  return req.status === "done"
    ? t("run.done", { when, asker: runAsker(req), result: req.result || t("run.done_default") })
    : t("run.failed", { when, asker: runAsker(req), result: req.result || t("run.failed_default") });
}

// When a new run may be asked for again: RUN_GAP_MINUTES after the last one was asked for or finished, or after
// the last cancelled request was asked for (a cancel doesn't reset the gap, Issue #213). As in the database.
function nextRunAt(req, cancelledAt = null) {
  const times = [cancelledAt ? new Date(cancelledAt).getTime() : 0];
  if (req) times.push(new Date(req.requested_at).getTime(), req.finished_at ? new Date(req.finished_at).getTime() : 0);
  const next = Math.max(...times) + RUN_GAP_MINUTES * 60000;
  return Math.max(...times) > 0 && next > Date.now() ? new Date(next) : null;
}

async function runNowCard() {
  const [req, seen, cancelledAt] = await Promise.all([api.lastRunRequest(), api.laptopLastSeen(),
    api.lastCancelledRunAt().catch(() => null)]);
  const open = req && (req.status === "pending" || req.status === "running");
  // A cycle can outlast the 5-minute poll, which then skips its check-ins: while a run is in
  // progress the laptop is obviously alive, so don't warn that it went quiet.
  const laptop = req && req.status === "running" ? { text: t("run.working"), warn: false } : laptopLine(seen);
  const waitUntil = open ? null : nextRunAt(req, cancelledAt);
  const button = el("button", { class: "btn btn-primary", type: "button", disabled: Boolean(open || waitUntil), onclick: async () => {
    button.disabled = true;
    try {
      await api.requestRun();
      toast(t("run.request_success"));
    } catch (err) {
      toast(err.status === 409 ? t("run.already_open")
        : /less than 5 minutes/.test(err.message) ? t("run.too_soon")
          : t("run.could_not_request", { message: err.message }));
    }
    route();
    } }, t(open ? "run.requested" : "run.request"));
  const state = el("p", { class: "run-status", role: "status" }, runStateLine(req));
  const cancel = req && req.status === "pending"
    ? el("button", { class: "btn btn-small", type: "button", onclick: async () => {
      try { await api.cancelRunRequest(req.id); route(); } catch (err) { toast(t("run.could_not_cancel", { message: err.message })); }
    } }, t("run.cancel"))
    : null;
  clearTimeout(runCardTimer);
  if (open) {
    runCardTimer = setTimeout(() => { if (parseHash().path === "/sites") route(); }, 10000);
  } else if (waitUntil) {             // re-enable the button by itself when the gap ends (Issue #213)
    runCardTimer = setTimeout(() => { if (parseHash().path === "/sites") route(); }, waitUntil.getTime() - Date.now() + 1000);
  }
  return el("section", { class: "card run-now" },
    el("h2", {}, t("run.title")),
    el("p", { class: "muted" }, t("run.explanation")),
    el("div", { class: `banner ${laptop.warn ? "warn" : "ok"}` }, laptop.text),
    state,
    waitUntil ? el("p", { class: "muted kind", id: "next-run" },
      t("run.next_at", { time: waitUntil.toLocaleTimeString(getLocale(), { hour: "2-digit", minute: "2-digit" }) })) : null,
    el("div", { class: "run-actions" }, button, cancel));
}

// A site's name and address as links to the agency's own page (Issue #184). Only http(s) URLs become links.
function siteLinks(site) {
  const href = safeUrl(site.base_url);
  const host = (site.base_url || "").replace(/^https?:\/\//i, "").replace(/\/+$/, "");
  const link = (text) => href
    ? el("a", { href, target: "_blank", rel: "noopener noreferrer", title: t("sites.open_host", { host }) }, text) : text;
  const sameAsName = host.replace(/^www\./, "") === (site.name || "").replace(/^www\./, "");
  return el("div", {}, link(site.name),
    host && !sameAsName ? el("div", { class: "kind" }, link(host)) : null);
}

// ---- market (Issue #234) ------------------------------------------------------------

const ROOM_BANDS = ["", "rooms:1", "rooms:2", "rooms:3", "rooms:4+"];

async function renderMarket(params = new URLSearchParams()) {
  const seq = routeSeq;
  const kind = ROOM_BANDS.includes(`rooms:${params.get("rooms")}`) ? `rooms:${params.get("rooms")}` : "";
  const [rows, fresh] = await Promise.all([api.marketIndex(kind), freshnessLine()]);
  const table = marketTable(rows, 4, kind);
  const rooms = el("select", { id: "market-rooms", "aria-label": t("market.rooms") }, ROOM_BANDS.map((band) =>
    el("option", { value: band.replace("rooms:", ""), selected: band === kind },
      band ? t("market.rooms_n", { n: band.replace("rooms:", "") }) : t("market.rooms_all"))));
  rooms.addEventListener("change", () => {
    location.hash = rooms.value ? `#/market?rooms=${encodeURIComponent(rooms.value)}` : "#/market";
  });
  const dash = (v, fmt) => (v === null || v === undefined ? el("span", { class: "muted" }, "—") : fmt(v));
  const body = table.map((r) => el("tr", {},
    el("td", { class: "stack-head", "data-label": "" }, r.barrio),
    el("td", { class: "num", "data-label": t("market.active") }, num(r.active)),
    el("td", { class: "num", "data-label": t("market.median") }, dash(r.median, (v) => `USD ${num(v)}`)),
    el("td", { class: "num", "data-label": t("market.range") }, dash(r.p25, () => `${num(r.p25)}–${num(r.p75)}`)),
    el("td", { class: "num", "data-label": t("market.change") }, dash(r.changePct, (v) =>
      el("span", { class: `badge ${v < 0 ? "badge-down" : "badge-up"}` }, pct(v)))),
    el("td", { class: "num", "data-label": t("market.new") }, num(r.newUnits)),
    el("td", { class: "num", "data-label": t("market.removed") }, num(r.removed)),
    el("td", { class: "num", "data-label": t("market.cuts") }, dash(r.cutShare, (v) => r.cutMedianPct === null
      ? `${num(Math.round(v * 100))}%`
      : t("market.cuts_with_size", { share: `${num(Math.round(v * 100))}%`, size: pct(r.cutMedianPct) }))),
    el("td", { class: "num", "data-label": t("market.dom") }, dash(r.domDays, (v) => t("market.days", { count: num(v) })))));
  paintRoute(seq,
    el("h1", {}, t("market.title")),
    el("p", { class: "sub" }, t("market.sub")),
    fresh,
    el("label", { class: "field inline", for: "market-rooms" }, el("span", {}, t("market.rooms")), rooms),
    table.length
      ? [el("p", { class: "muted kind" }, t("market.week", { date: fmtDate(table[0].weekEnd) })),
        el("div", { class: "table-wrap" }, el("table", { class: "stack", id: "market-table" },
          el("thead", {}, el("tr", {}, ["market.barrio", "market.active", "market.median", "market.range", "market.change",
            "market.new", "market.removed", "market.cuts", "market.dom"].map((key, i) =>
            el("th", { class: i ? "num" : "", scope: "col" }, t(key))))),
          el("tbody", {}, body))),
        el("p", { class: "kind" }, t("market.legend"))]
      : el("p", { class: "empty" }, t("market.empty")));
}

async function renderSites() {
  const seq = routeSeq;
  // Members see the list of sites and when the laptop last synced; the Run now card, the paused-site
  // banners and the run history are the admin's (Issue #184), and are not even requested for members.
  const admin = await api.isAdmin();
  const [sites, fresh, runs, proposals, runCard, metrics] = await Promise.all([
    api.sites(), freshnessLine(),
    admin ? api.runs() : [], admin ? api.proposals() : [], admin ? runNowCard() : null,
    admin ? api.siteRunMetrics() : []]);
  const paused = sites.filter((s) => s.paused);
  const health = siteHealth(metrics);
  const healthCell = (s) => {
    const h = health.get(s.name);
    if (!h) return el("span", { class: "muted" }, "—");
    const chart = sparkline(h.seen);
    const price = h.price.filter((v) => v !== null).slice(-1)[0];
    const label = healthLabel(h.last);
    return el("div", { class: "site-health" },
      el("span", { class: `badge ${label.tone === "ok" ? "badge-ok" : label.tone === "warn" ? "badge-warn" : "badge-bad"}` },
        t(label.key)),
      chart ? el("span", { class: "spark", role: "img", "aria-label": t("health.spark", { n: num(h.runs), last: num(h.last.seen) }) }, chart) : null,
      price !== undefined ? el("span", { class: "muted kind" }, t("health.price", { pct: `${num(Math.round(price * 100))}%` })) : null);
  };
  paintRoute(seq,
    el("h1", {}, t("sites.title")), fresh, runCard,
    admin ? paused.map((s) => pausedBanner(s, proposals.find((p) => p.site_id === s.id))) : null,
    el("div", { class: "table-wrap" }, el("table", { class: "stack", id: "sites-table" },
      el("thead", {}, el("tr", {}, ["sites.site", "sites.platform", "sites.status", "sites.last_run", "sites.last_success",
        ...(admin ? ["health.column"] : [])].map((k) => el("th", {}, t(k))))),
      el("tbody", {}, sites.map((s) => el("tr", {},
        el("td", { "data-label": t("sites.site") }, siteLinks(s)),
        el("td", { "data-label": t("sites.platform") }, s.platform || "—"),
        el("td", { "data-label": t("sites.status") }, s.paused ? el("span", { class: "badge badge-bad" }, t("sites.paused"))
          : s.enabled ? el("span", { class: "badge badge-ok" }, t("sites.on")) : el("span", { class: "badge badge-muted" }, t("sites.off"))),
        el("td", { "data-label": t("sites.last_run") }, ago(s.last_run_at)),
        el("td", { "data-label": t("sites.last_success") }, ago(s.last_success_at)),
        admin ? el("td", { "data-label": t("health.column") }, healthCell(s)) : null))))),
    admin ? el("h2", {}, t("sites.recent_runs")) : null,
    admin ? (runs.length ? el("div", { class: "table-wrap" }, el("table", { class: "stack" },
      el("thead", {}, el("tr", {}, ["sites.started", "sites.trigger", "sites.status", "sites.summary"].map((k) => el("th", {}, t(k))))),
      el("tbody", {}, runs.map((r) => el("tr", {},
        el("td", { "data-label": t("sites.started") }, `${fmtDate(r.started_at, true)} · ${ago(r.started_at)}`),
        el("td", { "data-label": t("sites.trigger") }, t(`sites.trigger.${r.trigger}`)),
        el("td", { "data-label": t("sites.status") }, el("span", {
          class: `badge ${r.status === "ok" ? "badge-ok" : r.status === "failed" ? "badge-bad" : "badge-warn"}` }, t(`sites.run_status.${r.status}`))),
        el("td", { "data-label": t("sites.summary") }, r.summary)))))) : el("p", { class: "empty" }, t("sites.no_runs"))) : null);
}

// A paused site's banner: what the laptop's generated replacement config
// found, with Apply / Dismiss (recorded here, carried out by the laptop).
function pausedBanner(site, p) {
  const banner = el("div", { class: "banner bad" }, el("div", {}, t("sites.paused_notice", { site: site.name, note: site.note || "" })));
  if (!p) {
    banner.append(el("div", { class: "banner-detail" }, t("sites.replacement_wait")));
    return banner;
  }
  const known = p.known ? t("sites.including_known", { found: num(p.found_again), known: num(p.known) }) : "";
  const incomplete = p.complete ? "" : t("sites.incomplete");
  banner.append(el("div", { class: "banner-detail" },
    t(p.listings === 1 ? "sites.replacement_found_one" : "sites.replacement_found_many", { listings: num(p.listings), priced: num(p.with_price), known, incomplete })));
  const act = (label, decision, cls = "btn btn-small") => el("button", { class: cls, type: "button", onclick: async () => {
      try { await api.decideProposal(p.id, decision); route(); } catch (err) { toast(t("matches.could_not_save", { message: err.message })); }
  } }, label);
  banner.append(p.decision
    ? el("div", { class: "request-decision" },
      el("span", {}, t("sites.decision_done", { decision: t(p.decision === "apply" ? "sites.apply" : "sites.dismiss") })),
      act(t("sites.undo"), null))
    : el("div", { class: "request-decision" },
      act(t("sites.apply"), "apply", "btn btn-small btn-primary"), act(t("sites.dismiss"), "dismiss")));
  return banner;
}

// ---- site requests ------------------------------------------------------------------

const REQUEST_BADGE = { pending: "badge-muted", processing: "badge-warn", onboarded: "badge-ok",
  needs_review: "badge-warn", rejected: "badge-muted", error: "badge-bad" };

const AGENCY_IMPORT_BATCH_SIZE = 50;
const AGENCY_IMPORT_NOTE = "Imported from King-Zalogon/crumpled_paper_thrower agencies.txt";
const AGENCY_LIST_MAX_CHARS = 1_000_000;

// What the database says when a submission is refused, in plain words (Issue #161).
function requestError(message) {
  if (/duplicate key|site_requests_one_open_per_url/i.test(message)) return t("requests.duplicate");
  if (/site_requests_plain_url/i.test(message)) return t("requests.plain_url");
  return message;
}

async function renderRequests(notice = "", noticeKind = "ok") {
  const seq = routeSeq;
  const [rows, sites, admin] = await Promise.all([api.requests(), api.sites(), api.isAdmin()]);
  const url = el("input", { type: "url", id: "req-url", required: true, placeholder: "https://www.agency.com.ar/" });
  const note = el("input", { type: "text", id: "req-note", maxlength: 500, placeholder: t("requests.note_placeholder") });
  const submit = el("button", { class: "btn btn-primary", type: "submit" }, t("requests.request"));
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
  }, t("requests.import_button"));
  const form = el("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    const key = normalizeAgencyUrl(url.value.trim());
    if (!key) return toast(t("requests.invalid_url"));
    const tracked = sites.find((s) => normalizeAgencyUrl(s.base_url) === key);
    if (tracked) return toast(t("requests.already_tracked", { site: tracked.name }));
    const open = rows.find((r) => ["pending", "processing"].includes(r.status) && normalizeAgencyUrl(r.url) === key);
    if (open) return toast(t("requests.already_requested"));
    submit.disabled = true;
    try {
      await api.requestSite(url.value.trim(), note.value.trim());
      toast(t("requests.submitted"));
      route();
    } catch (err) {
      toast(t("requests.could_not_request", { message: requestError(err.message) }));
      submit.disabled = false;
    }
  } },
    el("h2", {}, t("requests.watch_title")),
    el("p", { class: "muted" }, t("requests.watch_help")),
    el("label", { class: "field", for: "req-url" }, el("span", {}, t("requests.homepage")), url),
    el("label", { class: "field", for: "req-note" }, el("span", {}, t("requests.note")), note),
    submit);
  const importer = el("section", { class: "card" },
    el("h2", {}, t("requests.import_title")),
    el("p", { class: "muted" }, t("requests.import_help")),
    importButton,
    importStatus);
  paintRoute(seq, el("h1", {}, t("requests.title")), form, importer,
    el("h2", {}, t("requests.list_title")),
    rows.length ? el("div", { class: "table-wrap" }, el("table", { class: "stack" },
      el("thead", {}, el("tr", {}, ["requests.site", "requests.added", "requests.status", "requests.result", "requests.actions"].map((k) => el("th", {}, t(k))))),
      el("tbody", {}, rows.map((r) => el("tr", {},
        el("td", { "data-label": t("requests.site") }, el("div", {}, r.url, requestOrigin(r))),
        el("td", { "data-label": t("requests.added") }, ago(r.requested_at)),
        el("td", { "data-label": t("requests.status") }, el("span", { class: `badge ${REQUEST_BADGE[r.status] || "badge-muted"}` },
          t(`requests.status.${r.status}`))),
        el("td", { "data-label": t("requests.result") }, r.result || "—"),
        el("td", { "data-label": t("requests.actions") }, requestActions(r, admin))))))) : el("p", { class: "empty" }, t("requests.empty")));
}

async function importPublicAgencyList(button, status) {
  const label = button.textContent;
  button.disabled = true;
  button.textContent = t("requests.importing");
  status.hidden = false;
  status.className = "banner";
  status.textContent = t("requests.fetching");

  let queued = 0;
  let totalMissing = 0;
  let skipped = 0;
  let invalid = 0;
  let duplicates = 0;

  try {
    const response = await fetch(PUBLIC_AGENCY_LIST_URL, { cache: "no-store" });
    if (!response.ok) throw new Error(t("requests.http_error", { status: response.status }));
    const body = await response.text();
    if (body.length > AGENCY_LIST_MAX_CHARS) throw new Error(t("requests.list_too_large"));

    const parsed = parseAgencyList(body);
    invalid = parsed.invalid;
    duplicates = parsed.duplicates;
    if (!parsed.urls.length) {
      const message = parsed.invalid
        ? t("requests.no_usable", { count: num(parsed.invalid), line: t(parsed.invalid === 1 ? "requests.line_one" : "requests.line_many") })
        : t("requests.list_empty");
      await refreshRequestPage(message, parsed.invalid ? "bad" : "warn", status);
      return;
    }
    const [sites, existingRequestUrls] = await Promise.all([api.sites(), api.allSiteRequestUrls()]);
    const missing = missingAgencyUrls(parsed.urls, sites.map((site) => site.base_url), existingRequestUrls);
    totalMissing = missing.length;
    skipped = parsed.urls.length - totalMissing;

    if (!missing.length) {
      const message = t("requests.no_new", { skipped: num(skipped), duplicates: num(duplicates), invalid: num(invalid),
        duplicate_line: t(duplicates === 1 ? "requests.line_one" : "requests.line_many"), invalid_line: t(invalid === 1 ? "requests.line_one" : "requests.line_many") });
      await refreshRequestPage(message, "ok", status);
      return;
    }

    for (let offset = 0; offset < missing.length; offset += AGENCY_IMPORT_BATCH_SIZE) {
      const batch = missing.slice(offset, offset + AGENCY_IMPORT_BATCH_SIZE);
      status.textContent = t("requests.queueing", { queued: num(queued), total: num(totalMissing) });
      await api.requestSites(batch.map((url) => ({ url, note: AGENCY_IMPORT_NOTE })));
      queued += batch.length;
    }

    const message = t("requests.queued", { queued: num(queued), skipped: num(skipped), duplicates: num(duplicates), invalid: num(invalid),
      duplicate_line: t(duplicates === 1 ? "requests.line_one" : "requests.line_many"), invalid_line: t(invalid === 1 ? "requests.line_one" : "requests.line_many") });
    await refreshRequestPage(message, "ok", status);
  } catch (error) {
    const message = queued
      ? t("requests.partial", { queued: num(queued), total: num(totalMissing), message: error.message })
      : t("requests.import_failed", { message: error.message });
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
  if (r.source === "roster") return el("div", { class: "kind" }, t("requests.found_roster"));
  const mine = r.requested_by && r.requested_by === currentUserId();
  return [mine ? el("div", { class: "kind" }, t("requests.by_you")) : null,
    r.note ? el("div", { class: "kind" }, r.note) : null];
}

function requestActions(r, admin) {
  const act = (label, fn, cls = "btn btn-small") => el("button", { class: cls, type: "button", onclick: async () => {
    try { await fn(); route(); } catch (err) { toast(t("requests.could_not_save", { message: err.message })); }
  } }, label);
  if (r.status === "pending") {
    return admin || (r.requested_by && r.requested_by === currentUserId())
      ? act(t("requests.withdraw"), () => api.withdrawRequest(r.id)) : null;
  }
  if (r.status !== "needs_review") return null;
  if (!admin) return el("span", { class: "kind" }, t("requests.waiting_owner"));
  if (r.decision) {
    return el("div", { class: "request-decision" },
      el("span", { class: "kind" }, t(r.decision === "approve" ? "requests.approved_next" : "requests.rejected_next")),
      act(t("requests.undo"), () => api.decideRequest(r.id, null)));
  }
  return el("div", { class: "request-decision" },
    act(t("requests.approve"), () => api.decideRequest(r.id, "approve"), "btn btn-small btn-primary"),
    act(t("requests.reject"), () => api.decideRequest(r.id, "reject")));
}

// ---- account (Issue #164) -------------------------------------------------------------

// The person's own settings, kept in user_state.prefs. More sections land here (language, delete my data).
async function renderAccount() {
  const seq = routeSeq;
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
  paintRoute(seq, el("h1", {}, t("account.title")),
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

const OPERATION_OPTIONS = [["sale", "searches.sale"], ["rent", "searches.rent"]];
const CURRENCY_OPTIONS = [["USD", "USD"], ["ARS", "ARS"]];

const listText = (values) => (values || []).join(", ");
const listValue = (text) => text.split(",").map((part) => part.trim()).filter(Boolean);

function numberValue(text, label, whole = false) {
  const clean = text.trim().replace(",", ".");
  if (!clean) return null;
  const n = Number(clean);
  if (!Number.isFinite(n) || n < 0 || (whole && !Number.isInteger(n))) {
    throw new Error(t("searches.number_error", { label, whole: whole ? t("searches.whole") : "" }));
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
  const [nameField, name] = text("name", t("searches.name"), search.name, { maxlength: 120 });
  const enabled = el("input", { type: "checkbox", id: `${key}-enabled`, name: "enabled", checked: search.enabled });
  const [opField, operation] = select("operation_type", t("searches.operation"), OPERATION_OPTIONS.map(([v, key]) => [v, t(key)]), search.operation_type);
  const [curField, currency] = select("price_currency", t("searches.currency"), CURRENCY_OPTIONS, search.price_currency);
  const [pminField, pmin] = number("price_min", t("searches.price_min"), search.price_min);
  const [pmaxField, pmax] = number("price_max", t("searches.price_max"), search.price_max);
  const [mminField, mmin] = number("m2_min", t("searches.m2_min"), search.m2_min);
  const [mmaxField, mmax] = number("m2_max", t("searches.m2_max"), search.m2_max);
  const [rminField, rmin] = number("rooms_min", t("searches.rooms_min"), search.rooms_min);
  const [rmaxField, rmax] = number("rooms_max", t("searches.rooms_max"), search.rooms_max);
  const [hoodField, hoods] = text("neighborhoods", t("searches.neighborhoods"),
    listText(search.neighborhoods), { wide: true });
  const [typeField, types] = text("property_types", t("searches.types"),
    listText(search.property_types), { wide: true });
  const save = el("button", { class: "btn btn-primary", type: "submit" }, t("searches.save"));
  const fail = (message) => { error.textContent = message; error.hidden = false; save.disabled = false; };
  return el("form", { class: "card search-form", novalidate: true, onsubmit: async (e) => {
    e.preventDefault();
    error.hidden = true;
    let fields;
    try {
      fields = {
        name: name.value.trim() || t("searches.default_name"), enabled: enabled.checked,
        operation_type: operation.value, price_currency: currency.value,
        price_min: numberValue(pmin.value, t("searches.price_min")), price_max: numberValue(pmax.value, t("searches.price_max")),
        m2_min: numberValue(mmin.value, t("searches.m2_min")), m2_max: numberValue(mmax.value, t("searches.m2_max")),
        rooms_min: numberValue(rmin.value, t("searches.rooms_min"), true), rooms_max: numberValue(rmax.value, t("searches.rooms_max"), true),
        neighborhoods: listValue(hoods.value), property_types: listValue(types.value),
      };
    } catch (err) {
      return fail(err.message);
    }
    for (const [lo, hi, label] of [["price_min", "price_max", t("searches.price_group")], ["m2_min", "m2_max", "m²"], ["rooms_min", "rooms_max", t("searches.rooms_group")]]) {
      if (fields[lo] !== null && fields[hi] !== null && fields[hi] < fields[lo]) return fail(t("searches.price_error", { label }));
    }
    save.disabled = true;
    try {
      await api.saveSearch(search.id, fields);
      toast(t("searches.saved"));
      route();
    } catch (err) {
      fail(t("searches.save_error", { message: err.message }));
    }
  } },
    el("h2", {}, search.name),
    error,
    el("label", { class: "check", for: `${key}-enabled` }, enabled, el("span", {}, t("searches.enabled"))),
    el("div", { class: "search-grid" }, nameField, opField, curField, pminField, pmaxField, mminField, mmaxField,
      rminField, rmaxField, hoodField, typeField),
    el("div", { class: "search-actions" }, save,
      el("button", { class: "btn", type: "button", onclick: async () => {
        if (!window.confirm(t("searches.delete_confirm", { name: search.name }))) return;
        try { await api.deleteSearch(search.id); toast(t("searches.deleted")); route(); }
        catch (err) { toast(t("searches.delete_error", { message: err.message })); }
      } }, t("searches.delete"))));
}

const MAX_SEARCHES = 10;  // the database enforces the same cap per person (Issue #158)

async function renderSearches() {
  const seq = routeSeq;
  const searches = await api.searches();
  const full = searches.length >= MAX_SEARCHES;
  const add = el("button", { class: "btn btn-primary", type: "button", disabled: full,
    title: full ? t("searches.maximum", { count: num(MAX_SEARCHES) }) : null,
    onclick: async (e) => {
    e.target.disabled = true;
    try {
      // Like the laptop's own panel, a new search starts off so a half-edited one never changes Matches.
      await api.createSearch({ name: t("searches.new_name"), enabled: false });
      toast(t("searches.added"));
      route();
    } catch (err) {
      toast(t("searches.add_error", { message: err.message }));
      e.target.disabled = false;
    }
  } }, t("searches.add"));
  const limitNote = full
    ? el("p", { class: "muted", role: "status" }, t("searches.maximum", { count: num(MAX_SEARCHES) }))
    : null;
  paintRoute(seq, el("h1", {}, t("searches.title")),
    el("p", { class: "muted" }, t("searches.description")),
    searches.length ? searches.map(searchCard) : welcomeCard(),
    limitNote, add);
}

route();
