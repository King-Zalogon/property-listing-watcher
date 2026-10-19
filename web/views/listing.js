import { api } from "../api.js";
import { priceChart } from "../chart.js";
import { comparableStats } from "../market.js";
import { agencyFacts, marketPosition, priceSignals } from "../negotiation.js";
import { distanceText, nearbyPlaces } from "../places.js";
import { getLang, t } from "../i18n.js";
import {
  add,
  dec,
  el,
  fmtDate,
  money,
  num,
  pct,
  safeUrl,
  toast,
} from "../ui.js";
import { routeSeq, paintRoute, route } from "../runtime.js";
import { triageOf } from "../shell.js";
import {
  saveTriage,
  vsArea,
  dealStat,
  hoodText,
  marketSince,
  badges,
  listingFactsSection,
  stat,
} from "../listing-ui.js";

// ---- listing ----------------------------------------------------------------------

export async function renderListing(id) {
  const seq = routeSeq;
  const [m, points] = await Promise.all([api.listing(id), api.pricePoints(id)]);
  const [agency, marketRow, comparables] = m
    ? await Promise.all([
        m.source_agency ? api.agencyBehavior(m.source_agency) : null,
        m.neighborhood && m.cost_per_m2
          ? api.marketBarrio(m.neighborhood)
          : null,
        m.neighborhood && m.rooms && m.m2 && m.cost_per_m2
          ? api.comparables(m)
          : null,
      ])
    : [null, null, null];
  if (!m) {
    paintRoute(
      seq,
      el(
        "p",
        { class: "crumbs" },
        el("a", { href: "#/" }, t("listing.back_matches")),
      ),
      el("h1", {}, t("listing.not_found")),
      el("p", { class: "muted" }, t("listing.not_synced")),
    );
    return;
  }
  const triage = triageOf(m);
  const source = safeUrl(m.canonical_url);
  const pts = points.map((p, i) => ({
    at: new Date(p.at),
    price: Number(p.price),
    currency: p.currency,
    deltaPct:
      i > 0 && Number(points[i - 1].price)
        ? ((Number(p.price) - Number(points[i - 1].price)) /
            Number(points[i - 1].price)) *
          100
        : null,
  }));
  const first = pts[0],
    last = pts[pts.length - 1];
  const totalPct =
    pts.length > 1 && first.currency === last.currency
      ? ((last.price - first.price) / first.price) * 100
      : null;
  const start =
    marketSince(m) || (m.first_seen ? new Date(m.first_seen) : null); // true days on market (#232)
  const days = start
    ? Math.floor(
        (new Date(m.last_seen || Date.now()).getTime() - start.getTime()) /
          86400e3,
      )
    : null;

  const seen = el("input", {
    type: "checkbox",
    checked: triage.seen,
    id: "seen",
  });
  seen.addEventListener("change", async () => {
    try {
      await saveTriage(m, { seen: seen.checked });
      toast(t("matches.saved"));
    } catch (err) {
      toast(t("matches.could_not_save", { message: err.message }));
    }
  });
  const dismissBtn = el(
    "button",
    { class: "btn", type: "button" },
    triage.dismissed_at
      ? t("matches.restore_button")
      : t("matches.dismiss_button"),
  );
  dismissBtn.addEventListener("click", async () => {
    try {
      await saveTriage(m, {
        dismissed_at: triage.dismissed_at ? null : new Date().toISOString(),
      });
      route();
    } catch (err) {
      toast(t("matches.could_not_save", { message: err.message }));
    }
  });
  const note = el("textarea", {
    id: "note",
    maxlength: 2000,
    placeholder: t("listing.note_placeholder"),
  });
  note.value = triage.note || "";
  const saveNote = el(
    "button",
    { class: "btn", type: "submit" },
    t("listing.save_note"),
  );

  const chartBox = el("div");
  const card = el(
    "div",
    { class: "card" },
    el("h2", {}, t("listing.price_history")),
    chartBox,
  );
  paintRoute(
    seq,
    el(
      "p",
      { class: "crumbs" },
      el("a", { href: "#/" }, t("listing.back_matches")),
    ),
    el(
      "h1",
      {},
      `${m.property_type || t("listing.title_fallback")} · ${m.address_block || t("common.no_address")}`,
    ),
    el(
      "p",
      { class: "sub" },
      [hoodText(m), m.site && m.site.name].filter(Boolean).join(" · "),
      " · ",
      source
        ? el(
            "a",
            { href: source, target: "_blank", rel: "noopener noreferrer" },
            t("listing.view_source"),
          )
        : null,
    ),
    el(
      "div",
      { class: "status-line" },
      badges(m),
      el(
        "label",
        { class: "seen-toggle", for: "seen" },
        seen,
        t("matches.seen"),
      ),
      dismissBtn,
    ),
    el(
      "div",
      { class: "stat-row" },
      stat(
        t("listing.current_price"),
        money(m.native_currency, m.native_price),
        m.converted
          ? t("listing.converted", { price: num(m.usd_price) })
          : null,
      ),
      stat(
        t("listing.cost_m2"),
        m.cost_per_m2 ? `USD ${num(m.cost_per_m2)}` : "—",
        m.m2
          ? t("listing.surface_rooms", {
              m2: dec(m.m2),
              surface: t(`listing.surface.${m.surface_kind}`),
              rooms: m.rooms
                ? t("listing.rooms_suffix", { count: num(m.rooms) })
                : "",
            })
          : null,
        vsArea(m),
      ),
      stat(
        t("listing.change"),
        totalPct === null ? "—" : pct(totalPct),
        t(
          pts.length === 2
            ? "listing.price_change_one"
            : "listing.price_change_many",
          { count: num(Math.max(0, pts.length - 1)) },
        ),
      ),
      stat(
        t("listing.on_market"),
        days === null
          ? "—"
          : t(days === 1 ? "listing.days_one" : "listing.days_many", {
              count: num(days),
            }),
        marketSince(m)
          ? t("listing.market_since", { date: fmtDate(marketSince(m)) })
          : m.first_seen
            ? t("listing.first_seen", { date: fmtDate(m.first_seen) })
            : null,
      ),
      dealStat(m),
    ),
    listingFactsSection(m),
    negotiationCard(m, pts, agency, marketRow),
    comparablesCard(m, comparables),
    placesCard(m),
    card,
    el(
      "form",
      {
        class: "card",
        onsubmit: async (e) => {
          e.preventDefault();
          saveNote.disabled = true;
          try {
            await saveTriage(m, { note: note.value.trim() });
            toast(t("listing.note_saved"));
          } catch (err) {
            toast(t("matches.could_not_save", { message: err.message }));
          } finally {
            saveNote.disabled = false;
          }
        },
      },
      el("h2", {}, el("label", { for: "note" }, t("listing.notes"))),
      el("p", { class: "kind" }, t("listing.notes_privacy")),
      note,
      el(
        "p",
        {},
        saveNote,
        " ",
        el("span", { class: "kind" }, t("listing.note_sync")),
      ),
    ),
  );

  if (pts.length) {
    priceChart(chartBox, pts, new Date(m.last_seen || Date.now()));
    add(
      chartBox,
      el(
        "div",
        { class: "table-wrap" },
        el(
          "table",
          {},
          el(
            "thead",
            {},
            el(
              "tr",
              {},
              el("th", {}, t("listing.date")),
              el("th", { class: "num" }, t("listing.price")),
              el("th", { class: "num" }, t("listing.change_short")),
            ),
          ),
          el(
            "tbody",
            {},
            [...pts].reverse().map((p) =>
              el(
                "tr",
                {},
                el("td", {}, fmtDate(p.at)),
                el("td", { class: "num" }, money(p.currency, p.price)),
                el(
                  "td",
                  { class: "num" },
                  p.deltaPct === null
                    ? el("span", { class: "muted" }, t("listing.first_point"))
                    : el(
                        "span",
                        {
                          class: `badge ${p.deltaPct < 0 ? "badge-down" : "badge-up"}`,
                        },
                        pct(p.deltaPct),
                      ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  } else {
    add(chartBox, el("p", { class: "empty" }, t("listing.no_history")));
  }
}

// Flats like this one (Issue #234): same barrio, same rooms, surface within 20%, each unit once.
export function comparablesCard(m, rows) {
  const stats = rows ? comparableStats(m, rows) : null;
  if (!stats) return null;
  const head = t("comparables.scope", {
    barrio: m.neighborhood,
    rooms: num(m.rooms),
    lo: num(Math.round(m.m2 * 0.8)),
    hi: num(Math.round(m.m2 * 1.2)),
  });
  const lines = stats.enough
    ? [
        t("comparables.median", {
          count: num(stats.count),
          median: num(Math.round(stats.median)),
        }),
        t(
          stats.cheaperThan === stats.count
            ? "comparables.cheapest"
            : "comparables.cheaper",
          { n: num(stats.cheaperThan), count: num(stats.count) },
        ),
      ]
    : [
        t(stats.count === 1 ? "comparables.few_one" : "comparables.few", {
          count: num(stats.count),
        }),
      ];
  return el(
    "section",
    { class: "card comparables", "aria-labelledby": "comparables-title" },
    el("h2", { id: "comparables-title" }, t("comparables.title")),
    el("p", { class: "muted" }, head),
    el(
      "ul",
      {},
      lines.map((line) => el("li", {}, line)),
    ),
    el("p", { class: "kind" }, t("comparables.caveat")),
  );
}

// What is near (Issue #236): the nearest subte, train, metrobús and park, in straight-line distance.
export function placesCard(m) {
  const places = nearbyPlaces(m);
  if (!places.length) return null;
  const lang = getLang();
  const line = (p) => {
    const dist = distanceText(p.meters, lang);
    if (p.mode === "park")
      return t(p.ha ? "places.park" : "places.park_plain", {
        name: p.name,
        dist,
        ha: p.ha ? dec(p.ha) : "",
      });
    return t(p.name ? `places.${p.mode}` : `places.${p.mode}_plain`, {
      name: p.name,
      dist,
    });
  };
  return el(
    "section",
    { class: "card places", "aria-labelledby": "places-title" },
    el("h2", { id: "places-title" }, t("places.title")),
    el(
      "ul",
      {},
      places.map((p) => el("li", {}, line(p))),
    ),
    el("p", { class: "kind" }, t("places.caveat")),
  );
}

// What the price history says for a negotiation (Issues #235, #244): facts only, with the caveat.
export function negotiationCard(m, pts, agencyRow, marketRow) {
  const s = priceSignals(pts);
  const agency = agencyFacts(agencyRow),
    position = marketPosition(m, marketRow);
  if (!s && !agency && !position) return null;
  const lines = s
    ? [
        s.cuts === 0
          ? t("negotiation.cuts_none")
          : t(s.cuts === 1 ? "negotiation.cuts_one" : "negotiation.cuts_many", {
              count: num(s.cuts),
              pct: pct(s.totalPct),
            }),
      ]
    : [];
  const context = []; // after the listing's own history: the market, then the agency
  if (position) {
    context.push(
      t(`negotiation.market_${position.band}`, {
        barrio: position.barrio,
        units: num(position.units),
      }),
    );
  }
  if (agency) {
    context.push(
      t("negotiation.agency", {
        agency: agency.agency,
        share: `${agency.cutPct}%`,
        count: num(agency.listings),
      }),
    );
    if (agency.firstCutDays !== null && agency.movePct !== null) {
      context.push(
        t("negotiation.agency_cuts", {
          days: num(agency.firstCutDays),
          pct: pct(agency.movePct),
        }),
      );
    }
  }
  if (!s) return negotiationShell(context);
  if (s.daysSinceLastCut !== null) {
    lines.push(
      s.daysSinceLastCut === 0
        ? t("negotiation.last_cut_today")
        : t(
            s.daysSinceLastCut === 1
              ? "negotiation.last_cut_one"
              : "negotiation.last_cut_many",
            { count: num(s.daysSinceLastCut) },
          ),
    );
  }
  if (s.daysToFirstCut)
    lines.push(t("negotiation.first_cut", { count: num(s.daysToFirstCut) }));
  if (s.raises)
    lines.push(
      t(s.raises === 1 ? "negotiation.raises_one" : "negotiation.raises_many", {
        count: num(s.raises),
      }),
    );
  if (m.relisted) lines.push(t("negotiation.relisted"));
  return negotiationShell([...lines, ...context]);
}

export function negotiationShell(lines) {
  return el(
    "section",
    { class: "card negotiation", "aria-labelledby": "negotiation-title" },
    el("h2", { id: "negotiation-title" }, t("negotiation.title")),
    el(
      "ul",
      {},
      lines.map((line) => el("li", {}, line)),
    ),
    el("p", { class: "kind" }, t("negotiation.caveat")),
  );
}
