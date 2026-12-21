import { api } from "../api.js";
import { allInHighUsd, closingCosts, monthlyOutlayArs } from "../cost.js";
import { costParams, loadCostAssumptions } from "../cost-prefs.js";
import { bestIndex, loadCompare, parseIds, saveCompare } from "../compare.js";
import { getLang, t } from "../i18n.js";
import {
  dealTag,
  hoodText,
  marketSince,
  priceSparkline,
  vsArea,
} from "../listing-ui.js";
import { distanceText } from "../places.js";
import { priceTrend } from "../price-trend.js";
import { routeSeq, paintRoute, route } from "../runtime.js";
import { dec, el, money, num, pct, safeUrl } from "../ui.js";

// ---- compare (Issue #376) ----------------------------------------------------------------
// One column per listing, one row per fact; in a row where lower (or higher) is better, the best value is marked,
// in words too. The selection comes from the URL (shareable) or, without one, from this browser.

export async function renderCompare(params) {
  const seq = routeSeq;
  const ids = params.has("ids") ? parseIds(params.get("ids")) : loadCompare();
  const [found, history, fx] = ids.length
    ? await Promise.all([
        api.listingsByIds(ids),
        api.pricePointsFor(ids).catch(() => new Map()),
        api.fxLatest().catch(() => /** @type {Record<string, any>} */ ({})),
      ])
    : [[], new Map(), /** @type {Record<string, any>} */ ({})];
  const byId = new Map(found.map((m) => [m.id, m]));
  const listings = ids.map((id) => byId.get(id)).filter(Boolean);
  const head = [
    el(
      "p",
      { class: "crumbs" },
      el("a", { href: "#/" }, t("listing.back_matches")),
    ),
    el("h1", {}, t("compare.title")),
  ];
  if (listings.length < 2) {
    paintRoute(
      seq,
      ...head,
      el(
        "p",
        { class: "empty", id: "compare-empty" },
        t(listings.length ? "compare.need_two" : "compare.none"),
      ),
    );
    return;
  }
  const rate = fx.mep ? (Number(fx.mep.buy) + Number(fx.mep.sell)) / 2 : null;
  const uvaArs = fx.uva ? Number(fx.uva.sell) : null;
  const p = costParams(loadCostAssumptions());
  const lang = getLang();
  const days = (m) => {
    const since =
      marketSince(m) || (m.first_seen ? new Date(m.first_seen) : null);
    return since
      ? Math.floor(
          (new Date(m.last_seen || Date.now()).getTime() - since.getTime()) /
            86400e3,
        )
      : null;
  };
  const usd = (v) => (v === null || v === undefined ? "—" : `USD ${num(v)}`);
  const ars = (v) => (v === null || v === undefined ? "—" : `ARS ${num(v)}`);
  /** @type {[string, (m: any) => any, ((m: any) => (number | null)) | null, ("low" | "high")?][]} */
  const rows = [
    [
      "compare.price",
      (m) => {
        const trend = priceTrend(history.get(m.id));
        return [
          money("USD", m.usd_price),
          priceSparkline(history.get(m.id)),
          trend
            ? el(
                "div",
                { class: "kind" },
                t("compare.trend", {
                  count: num(trend.count),
                  change: pct(trend.changePct),
                }),
              )
            : null,
        ];
      },
      (m) => m.usd_price,
    ],
    [
      "compare.cost_m2",
      (m) => (m.cost_per_m2 ? `USD ${num(m.cost_per_m2)}` : "—"),
      (m) => m.cost_per_m2,
    ],
    [
      "compare.surface",
      (m) =>
        m.m2
          ? `${dec(m.m2)} m² ${t(`listing.surface.${m.surface_kind}`)}`
          : "—",
      (m) => m.m2,
      "high",
    ],
    ["compare.rooms", (m) => (m.rooms ? num(m.rooms) : "—"), null],
    ["compare.barrio", (m) => hoodText(m) || "—", null],
    ["compare.vs_area", (m) => vsArea(m) || "—", (m) => m.vs_area_pct],
    ["compare.deal", (m) => dealTag(m) || "—", null],
    [
      "compare.all_in",
      (m) => {
        const c = closingCosts(m.usd_price, rate, p);
        return c ? `${usd(c.low)} – ${usd(c.high)}` : "—";
      },
      (m) => allInHighUsd(m, rate, p),
    ],
    [
      "compare.monthly",
      (m) => (rate ? ars(monthlyOutlayArs(m, rate, uvaArs, p)) : "—"),
      rate ? (m) => monthlyOutlayArs(m, rate, uvaArs, p) : null,
    ],
    [
      "compare.expensas",
      (m) => (m.expensas_ars ? ars(m.expensas_ars) : "—"),
      (m) => m.expensas_ars,
    ],
    [
      "compare.on_market",
      (m) => {
        const d = days(m);
        return d === null
          ? "—"
          : t(d === 1 ? "listing.days_one" : "listing.days_many", {
              count: num(d),
            });
      },
      null,
    ],
    [
      "compare.subte",
      (m) =>
        m.subte_m === null || m.subte_m === undefined
          ? "—"
          : `${distanceText(m.subte_m, lang)}${m.subte_name ? ` (${m.subte_name})` : ""}`,
      (m) => m.subte_m,
    ],
    [
      "compare.park",
      (m) =>
        m.park_m === null || m.park_m === undefined
          ? "—"
          : `${distanceText(m.park_m, lang)}${m.park_name ? ` (${m.park_name})` : ""}`,
      (m) => m.park_m,
    ],
  ];
  const remove = (id) => {
    const next = listings.map((m) => m.id).filter((x) => x !== id);
    saveCompare(next);
    location.hash = `#/compare?ids=${next.join(",")}`;
    route();
  };
  const table = el(
    "table",
    { class: "compare-table" },
    el(
      "thead",
      {},
      el(
        "tr",
        {},
        el(
          "th",
          { scope: "col" },
          el("span", { class: "sr-only" }, t("compare.fact")),
        ),
        listings.map((m) => {
          const source = safeUrl(m.canonical_url);
          return el(
            "th",
            { scope: "col" },
            el(
              "a",
              { href: `#/listing/${m.id}` },
              `${m.property_type || t("listing.title_fallback")} · ${m.address_block || t("common.no_address")}`,
            ),
            el(
              "div",
              { class: "kind" },
              m.site ? m.site.name : "",
              source
                ? [
                    " · ",
                    el(
                      "a",
                      {
                        href: source,
                        target: "_blank",
                        rel: "noopener noreferrer",
                      },
                      t("matches.source"),
                    ),
                  ]
                : null,
            ),
            el(
              "button",
              {
                type: "button",
                class: "btn btn-small",
                "aria-label": t("compare.remove_named", {
                  listing: m.address_block || m.property_type || "",
                }),
                onclick: () => remove(m.id),
              },
              t("compare.remove"),
            ),
          );
        }),
      ),
    ),
    el(
      "tbody",
      {},
      rows.map(([key, show, value, better = "low"]) => {
        const best = value ? bestIndex(listings.map(value), better) : null;
        return el(
          "tr",
          {},
          el("th", { scope: "row" }, t(key)),
          listings.map((m, i) =>
            el(
              "td",
              { class: i === best ? "best" : "" },
              show(m),
              i === best
                ? el("span", { class: "best-note" }, ` ${t("compare.best")}`)
                : null,
            ),
          ),
        );
      }),
    ),
  );
  paintRoute(
    seq,
    ...head,
    el(
      "p",
      { class: "sub" },
      t("compare.sub", { count: num(listings.length) }),
    ),
    el("div", { class: "table-wrap compare-wrap" }, table),
    el(
      "p",
      { class: "kind" },
      rate ? t("compare.caveat") : t("compare.caveat_no_rate"),
    ),
  );
}
