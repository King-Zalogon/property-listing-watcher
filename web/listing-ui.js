import { syncAge } from "./health.js";
import { api } from "./api.js";
import { t, tn } from "./i18n.js";
import {
  add,
  ago,
  dec,
  el,
  fmtDate,
  money,
  num,
  pct,
  safeUrl,
  shouldOpenCard,
  toast,
} from "./ui.js";
import { priceTrend, sparkPath } from "./price-trend.js";
import { COMPARE_MAX, loadCompare, saveCompare, toggleId } from "./compare.js";
import { route } from "./runtime.js";
import { triageOf } from "./shell.js";

export async function saveTriage(listing, fields) {
  const merged = { ...triageOf(listing), ...fields };
  const rows = await api.saveTriage(listing.id, {
    seen: merged.seen,
    dismissed_at: merged.dismissed_at,
    note: merged.note || "",
  });
  listing.triage = rows && rows[0] ? rows[0] : merged;
  return listing.triage;
}

export const pct0 = (v) => pct(v, 0);

export function vsArea(listing) {
  if (listing.vs_area_pct === null || listing.vs_area_pct === undefined)
    return null;
  const value = listing.vs_area_pct;
  const cls = value <= -5 ? "below" : value >= 5 ? "above" : "";
  return el(
    "span",
    {
      class: `vs-area ${cls}`,
      title: t("matches.area_title", {
        median: num(listing.area_median),
        count: num(listing.area_count),
        neighborhood: listing.neighborhood,
      }),
    },
    `${pct0(value)} ${t("matches.vs_area")}`,
  );
}

// The valuation model's estimate (Issue #233): only pushed when its backtest passed the gate.
// Asking prices, not closing prices, so the copy says "estimated" and never "worth".
export const kAmount = (v) =>
  v >= 1e6
    ? `${dec(Math.round(v / 1e5) / 10)}M`
    : `${num(Math.round(v / 1000))}k`;

export const usdRange = (listing) =>
  `USD ${kAmount(listing.estimate_low_usd)}–${kAmount(listing.estimate_high_usd)}`;

// Flags only (option B, 2026-10-14): the model's interval is calibrated but its estimate is not
// accurate enough to quote, so the laptop pushes just the floor, and only for listings priced under it.
export const flagOnly = (listing) =>
  listing.estimate_usd == null && listing.estimate_low_usd != null;

export function dealPosition(listing) {
  if (!listing.usd_price) return null;
  if (flagOnly(listing))
    return listing.usd_price < listing.estimate_low_usd ? "flag" : null;
  if (listing.estimate_usd == null) return null;
  if (listing.usd_price < listing.estimate_low_usd) return "below";
  if (listing.usd_price > listing.estimate_high_usd) return "above";
  return "inside";
}

export function dealTag(listing) {
  const where = dealPosition(listing);
  if (!where || where === "inside") return null;
  if (where === "flag")
    return el(
      "span",
      { class: "vs-area deal below", title: t("deal.flag_title") },
      t("deal.flag_short"),
    );
  return el(
    "span",
    {
      class: `vs-area deal ${where}`,
      title: t("deal.range", { range: usdRange(listing) }),
    },
    t(`deal.${where}_short`),
  );
}

export function dealStat(listing) {
  const where = dealPosition(listing);
  if (!where) return null;
  if (where === "flag") {
    return stat(
      t("deal.flag_label"),
      t("deal.flag_value"),
      el(
        "span",
        { class: "vs-area deal below" },
        t("deal.flag", { price: money("USD", Math.round(listing.usd_price)) }),
      ),
      el("div", { class: "kind" }, t("deal.flag_caveat")),
    );
  }
  return stat(
    t("deal.estimate"),
    usdRange(listing),
    el(
      "span",
      { class: `vs-area deal ${where === "inside" ? "" : where}` },
      t(`deal.${where}`, {
        price: money("USD", Math.round(listing.usd_price)),
      }),
    ),
    el("div", { class: "kind" }, t("deal.caveat")),
  );
}

// A dismissed listing comes back once its price drops again after the dismissal (as in the local app).
export function isDismissed(listing, drops) {
  const t = triageOf(listing);
  if (!t.dismissed_at) return false;
  const dropped = drops.get(listing.id);
  return !(dropped && new Date(dropped) > new Date(t.dismissed_at));
}

// The barrio, marked when it was inferred from other listings on the same street block (Issue #224).
export function hoodText(listing) {
  if (!listing.neighborhood) return null;
  return listing.neighborhood_source === "inferred"
    ? t("listing.hood_inferred", { name: listing.neighborhood })
    : listing.neighborhood;
}

// When the unit first appeared on any site (Issue #232): earlier than this listing when it was relisted or
// another agency had it first. Null when it adds nothing to first_seen.
export const MARKET_TOLERANCE_MS = 2 * 86400e3;

export function marketSince(listing) {
  if (!listing.market_since || !listing.first_seen) return null;
  const since = new Date(listing.market_since);
  return new Date(listing.first_seen).getTime() - since.getTime() >
    MARKET_TOLERANCE_MS
    ? since
    : null;
}

export function badges(listing) {
  const out = [];
  if (listing.is_new)
    out.push(el("span", { class: "badge badge-new" }, t("matches.new_badge")));
  if (listing.relisted)
    out.push(
      el(
        "span",
        { class: "badge badge-reserved", title: t("matches.relisted_title") },
        t("matches.relisted_badge"),
      ),
    );
  if (listing.status === "reserved")
    out.push(
      el("span", { class: "badge badge-reserved" }, t("matches.reserved")),
    );
  if (
    listing.price_change_pct !== null &&
    listing.price_change_pct !== undefined
  ) {
    const down = listing.price_change_pct < 0;
    out.push(
      el(
        "span",
        { class: `badge ${down ? "badge-down" : "badge-up"}` },
        `${t(down ? "matches.down" : "matches.up")} ${pct(listing.price_change_pct, 0)}`,
      ),
    );
  }
  const dismissed =
    listing.eff_dismissed !== undefined
      ? listing.eff_dismissed
      : Boolean(triageOf(listing).dismissed_at);
  if (dismissed)
    out.push(
      el("span", { class: "badge badge-muted" }, t("matches.dismissed_badge")),
    );
  else if (listing.restored_by_drop)
    out.push(
      el("span", { class: "badge badge-down" }, t("matches.back_price_drop")),
    );
  return out;
}

export async function freshnessLine() {
  const last = await api.lastPush().catch(() => null);
  const age = syncAge(last);
  if (age && age.stale) {
    // nobody has pushed for a day and a bit: say so on every page that shows data
    return el(
      "div",
      { class: "banner warn", role: "status", id: "stale-sync" },
      age.hours >= 48
        ? tn("freshness.stale_days", Math.floor(age.hours / 24), {
            date: fmtDate(new Date(last)),
          })
        : t("freshness.stale", {
            hours: num(age.hours),
            date: fmtDate(new Date(last)),
          }),
    );
  }
  return el(
    "p",
    { class: "muted kind" },
    last
      ? t("freshness.last", { when: ago(last), date: fmtDate(new Date(last)) })
      : t("freshness.never"),
  );
}

export function matchCard(
  m,
  showSearches,
  onSeenChange = (_delta) => {},
  others = [],
  history = null,
) {
  const triage = triageOf(m);
  const members = [m, ...others]; // seen / dismiss apply to the whole Property
  const source = safeUrl(m.canonical_url);
  const card = el("article", { class: `match${triage.seen ? " seen" : ""}` });
  // The whole card opens the listing; clicking the title link does the same through its own href.
  card.addEventListener("click", (e) => {
    if (!shouldOpenCard(e, String(window.getSelection() || ""))) return;
    /** @type {HTMLElement | null} */ (
      card.querySelector(".match-title a")
    )?.click();
  });
  const seen = el("input", {
    type: "checkbox",
    checked: triage.seen,
    "aria-label": t("matches.mark_seen", {
      listing: m.address_block || m.property_type,
    }),
  });
  seen.addEventListener("change", async () => {
    seen.disabled = true;
    try {
      await Promise.all(
        members.map((x) => saveTriage(x, { seen: seen.checked })),
      );
      card.classList.toggle("seen", seen.checked);
      onSeenChange(seen.checked ? 1 : -1);
    } catch (err) {
      seen.checked = !seen.checked;
      toast(t("matches.could_not_save", { message: err.message }));
    } finally {
      seen.disabled = false;
    }
  });
  const dismissed =
    m.eff_dismissed !== undefined
      ? m.eff_dismissed
      : Boolean(triage.dismissed_at);
  const dismissBtn = el(
    "button",
    {
      class: "btn btn-small",
      type: "button",
      title: t(dismissed ? "matches.restore" : "matches.dismiss"),
      // Every card has the same button: the name says which listing it acts on (visible text stays first).
      "aria-label": `${t(dismissed ? "matches.restore_button" : "matches.dismiss_button")}: ${m.address_block || m.property_type}`,
    },
    dismissed ? t("matches.restore_button") : t("matches.dismiss_button"),
  );
  dismissBtn.addEventListener("click", async () => {
    dismissBtn.disabled = true;
    try {
      // Undo puts back each member's own previous value (not "now"), so the price-drop revival
      // comparison against dismissed_at is unchanged.
      const before = members.map((x) => triageOf(x).dismissed_at || null);
      const at = dismissed ? null : new Date().toISOString();
      await Promise.all(
        members.map((x) => saveTriage(x, { dismissed_at: at })),
      );
      toast(t(dismissed ? "matches.restored" : "matches.dismissed_toast"), {
        label: t("matches.undo"),
        run: async () => {
          try {
            await Promise.all(
              members.map((x, i) => saveTriage(x, { dismissed_at: before[i] })),
            );
          } catch (err) {
            toast(t("matches.could_not_save", { message: err.message }));
          }
          route();
        },
      });
      route();
    } catch (err) {
      toast(t("matches.could_not_save", { message: err.message }));
      dismissBtn.disabled = false;
    }
  });
  add(
    card,
    el("div", { class: "match-badges" }, badges(m)),
    el(
      "div",
      { class: "match-price" },
      money("USD", m.usd_price),
      m.cost_per_m2
        ? el("span", { class: "kind" }, `USD ${num(m.cost_per_m2)}/m²`)
        : null,
      priceSparkline(history),
    ),
    vsArea(m) || dealTag(m)
      ? el("div", { class: "price-context" }, vsArea(m), dealTag(m))
      : null,
    el(
      "div",
      { class: "match-title" },
      el(
        "a",
        { href: `#/listing/${m.id}` },
        `${m.property_type || t("listing.title_fallback")} · ${m.address_block || t("common.no_address")}`,
      ),
    ),
    el(
      "div",
      { class: "match-meta" },
      [
        hoodText(m),
        m.m2
          ? `${dec(m.m2)} m² ${t(`listing.surface.${m.surface_kind}`)}`
          : null,
        m.rooms ? t("matches.rooms", { count: num(m.rooms) }) : null,
      ]
        .filter(Boolean)
        .join(" · "),
    ),
    cardFactSummary(m),
    el(
      "div",
      { class: "match-meta" },
      [
        m.site ? m.site.name : "",
        t("matches.first_seen", { when: ago(m.first_seen) }),
        marketSince(m)
          ? t("matches.on_market", { when: ago(marketSince(m)) })
          : null,
      ]
        .filter(Boolean)
        .join(" · "),
    ),
    others.length ? alsoAt(others) : null,
    m.converted ? el("div", { class: "kind" }, t("matches.converted")) : null,
    showSearches && m.searches && m.searches.length
      ? el("div", { class: "kind" }, `🔎 ${m.searches.join(", ")}`)
      : null,
    triage.note
      ? el("div", { class: "note-snippet" }, `📝 ${triage.note}`)
      : null,
    el(
      "div",
      { class: "match-actions" },
      el("label", { class: "seen-toggle" }, seen, t("matches.seen")),
      dismissBtn,
      compareButton(m),
      source
        ? el(
            "a",
            { href: source, target: "_blank", rel: "noopener noreferrer" },
            t("matches.source"),
          )
        : null,
    ),
  );
  return card;
}

// Pick a card for the Compare page (Issue #376): at most COMPARE_MAX, kept in this browser. The Matches page
// listens for "pw-compare" to update its bar.
export function compareButton(m) {
  const label = (on) => t(on ? "compare.picked" : "compare.pick");
  const on = loadCompare().includes(m.id);
  const btn = el(
    "button",
    {
      type: "button",
      class: `btn btn-small compare-pick${on ? " on" : ""}`,
      "aria-pressed": String(on),
      "aria-label": `${label(on)}: ${m.address_block || m.property_type || ""}`,
    },
    label(on),
  );
  btn.addEventListener("click", () => {
    const { ids, full } = toggleId(loadCompare(), m.id);
    if (full) {
      toast(t("compare.full", { max: COMPARE_MAX }));
      return;
    }
    saveCompare(ids);
    const now = ids.includes(m.id);
    btn.classList.toggle("on", now);
    btn.setAttribute("aria-pressed", String(now));
    btn.setAttribute(
      "aria-label",
      `${label(now)}: ${m.address_block || m.property_type || ""}`,
    );
    btn.textContent = label(now);
    document.dispatchEvent(new CustomEvent("pw-compare", { detail: ids }));
  });
  return btn;
}

// The card's price history at a glance (Issue #373): a small line, its words for screen readers and on hover.
export function priceSparkline(points) {
  const trend = priceTrend(points);
  if (!trend) return null;
  return sparklineSvg(
    trend.values,
    trend.changePct,
    t("matches.trend", {
      count: num(trend.count),
      change: pct(trend.changePct),
    }),
  );
}

// A small line through `values` (oldest first), coloured by its direction, with `label` for screen readers and hover.
export function sparklineSvg(values, changePct, label) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", `spark ${changePct < 0 ? "down" : "up"}`);
  svg.setAttribute("viewBox", "0 0 64 18");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", label);
  const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
  title.textContent = label;
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", sparkPath(values));
  svg.append(title, path);
  return svg;
}

export function alsoAt(others) {
  return el(
    "div",
    { class: "also-at", title: t("matches.also_at_title") },
    `${t("matches.also_at")}: `,
    others.flatMap((o, i) => {
      const href = safeUrl(o.canonical_url);
      const label = `${o.site ? o.site.name : ""} · ${money("USD", o.usd_price)}`;
      return [
        i ? " · " : null,
        href
          ? el(
              "a",
              { href, target: "_blank", rel: "noopener noreferrer" },
              `${label} ↗`,
            )
          : label,
      ];
    }),
  );
}

export function listingFacts(m) {
  const facts = [];
  const addFact = (key, value, sourceKey = key) => {
    if (value !== null && value !== undefined && value !== "") {
      facts.push({
        key,
        value,
        source: m.attribute_sources?.[sourceKey] || null,
      });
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
  addFact(
    "amenities",
    Array.isArray(m.amenities) && m.amenities.length
      ? m.amenities
      : Array.isArray(m.amenities)
        ? []
        : null,
  );
  addFact("bathrooms", m.bathrooms);
  addFact("covered", m.covered_m2);
  addFact("total", m.total_m2);
  return facts;
}

export function factValue(fact) {
  const { key, value } = fact;
  if (key === "expensas") return `ARS ${dec(value)}`;
  if (key === "age")
    return t(`listing.fact.age_${value === 1 ? "one" : "many"}`, {
      count: num(value),
    });
  if (
    key === "new" ||
    key === "garage" ||
    key === "balcony" ||
    key === "terrace" ||
    key === "credit"
  ) {
    if (key === "new")
      return t(value ? "listing.fact.new_yes" : "listing.fact.new_no");
    if (key === "garage")
      return t(value ? "listing.fact.garage_yes" : "listing.fact.garage_no");
    if (key === "balcony")
      return t(value ? "listing.fact.balcony_yes" : "listing.fact.balcony_no");
    if (key === "terrace")
      return t(value ? "listing.fact.terrace_yes" : "listing.fact.terrace_no");
    return t(value ? "listing.fact.credit_yes" : "listing.fact.credit_no");
  }
  if (key === "disposition") return t(`listing.fact.disposition.${value}`);
  if (key === "orientation")
    return t("listing.fact.orientation_value", { value });
  if (key === "amenities")
    return value.length
      ? value.map((amenity) => t(`listing.fact.amenity.${amenity}`)).join(", ")
      : t("listing.fact.no_amenities");
  if (key === "bathrooms")
    return t(`listing.fact.bathrooms_${value === 1 ? "one" : "many"}`, {
      count: num(value),
    });
  if (key === "covered" || key === "total") return `${dec(value)} m²`;
  return String(value);
}

export function cardFactSummary(m) {
  const facts = listingFacts(m).filter((fact) =>
    ["expensas", "garage", "balcony", "bathrooms"].includes(fact.key),
  );
  if (!facts.length) return null;
  return el(
    "div",
    { class: "match-meta match-facts" },
    facts
      .map((fact) => `${t(`listing.fact.${fact.key}`)}: ${factValue(fact)}`)
      .join(" · "),
  );
}

export function listingFactsSection(m) {
  const facts = listingFacts(m);
  if (!facts.length) return null;
  const groups = [
    {
      key: "costs",
      facts: facts.filter((fact) =>
        ["expensas", "covered", "total"].includes(fact.key),
      ),
    },
    {
      key: "property",
      facts: facts.filter((fact) =>
        ["age", "new", "floor", "disposition", "orientation"].includes(
          fact.key,
        ),
      ),
    },
    {
      key: "amenities",
      facts: facts.filter((fact) =>
        [
          "garage",
          "balcony",
          "terrace",
          "credit",
          "amenities",
          "bathrooms",
        ].includes(fact.key),
      ),
    },
  ].filter((group) => group.facts.length);
  const sourceLabels = {
    structured: t("listing.fact.source.structured"),
    description: t("listing.fact.source.description"),
  };
  const knownSources = facts.filter((fact) => sourceLabels[fact.source]);
  return el(
    "section",
    { class: "card listing-facts", "aria-labelledby": "listing-facts-title" },
    el("h2", { id: "listing-facts-title" }, t("listing.fact.title")),
    groups.map((group) =>
      el(
        "section",
        {
          class: "fact-group",
          "aria-labelledby": `listing-facts-${group.key}`,
        },
        el(
          "h3",
          { id: `listing-facts-${group.key}` },
          t(`listing.fact.group.${group.key}`),
        ),
        el(
          "dl",
          { class: "fact-grid" },
          group.facts.map((fact) =>
            el(
              "div",
              { class: "fact-item" },
              el("dt", {}, t(`listing.fact.${fact.key}`)),
              el("dd", {}, factValue(fact)),
            ),
          ),
        ),
      ),
    ),
    knownSources.length
      ? el(
          "details",
          { class: "fact-provenance" },
          el("summary", {}, t("listing.fact.provenance")),
          el(
            "ul",
            {},
            knownSources.map((fact) =>
              el(
                "li",
                {},
                `${t(`listing.fact.${fact.key}`)}: ${sourceLabels[fact.source]}`,
              ),
            ),
          ),
        )
      : null,
  );
}

export function stat(label, value, detail, extra) {
  return el(
    "div",
    { class: "stat" },
    el("div", { class: "stat-label" }, label),
    el("div", { class: "stat-value" }, value),
    detail ? el("div", { class: "kind" }, detail) : null,
    extra || null,
  );
}
