import { api } from "../api.js";
import { marketTable, trendSummary } from "../market.js";
import { t } from "../i18n.js";
import { el, exploreNav, fmtDate, num, pct } from "../ui.js";
import { routeSeq, paintRoute } from "../runtime.js";
import { freshnessLine, sparklineSvg, splitFreshness } from "../listing-ui.js";

// ---- market (Issue #234) ------------------------------------------------------------

export const ROOM_BANDS = ["", "rooms:1", "rooms:2", "rooms:3", "rooms:4+"];

export async function renderMarket(params = new URLSearchParams()) {
  const seq = routeSeq;
  const kind = ROOM_BANDS.includes(`rooms:${params.get("rooms")}`)
    ? `rooms:${params.get("rooms")}`
    : "";
  const [rows, fresh] = await Promise.all([
    api.marketIndex(kind),
    freshnessLine(),
  ]);
  const table = marketTable(rows, 4, kind);
  const rooms = el(
    "select",
    { id: "market-rooms", "aria-label": t("market.rooms") },
    ROOM_BANDS.map((band) =>
      el(
        "option",
        { value: band.replace("rooms:", ""), selected: band === kind },
        band
          ? t("market.rooms_n", { n: band.replace("rooms:", "") })
          : t("market.rooms_all"),
      ),
    ),
  );
  rooms.addEventListener("change", () => {
    location.hash = rooms.value
      ? `#/market?rooms=${encodeURIComponent(rooms.value)}`
      : "#/market";
  });
  const dash = (v, fmt) =>
    v === null || v === undefined
      ? el("span", { class: "muted" }, "—")
      : fmt(v);
  const body = table.map((r) =>
    el(
      "tr",
      {},
      el("td", { class: "c-title" }, r.barrio),
      el(
        "td",
        { class: "num c-label", "data-label": t("market.active") },
        num(r.active),
      ),
      el(
        "td",
        { class: "num c-value" },
        dash(r.median, (v) => {
          const trend = trendSummary(r.trend);
          // One unit, so the stacked phone layout keeps the value and its line together (Issue #386).
          return el(
            "span",
            { class: "median-cell" },
            `USD ${num(v)}`,
            trend
              ? sparklineSvg(
                  r.trend,
                  trend.changePct,
                  t("market.trend", {
                    count: num(trend.count),
                    change: pct(trend.changePct),
                  }),
                )
              : null,
          );
        }),
      ),
      el(
        "td",
        { class: "num c-hide" },
        dash(r.p25, () => `${num(r.p25)}–${num(r.p75)}`),
      ),
      el(
        "td",
        { class: "num c-label", "data-label": t("market.change") },
        dash(r.changePct, (v) =>
          el(
            "span",
            { class: `badge ${v < 0 ? "badge-down" : "badge-up"}` },
            pct(v),
          ),
        ),
      ),
      el(
        "td",
        { class: "num c-label", "data-label": t("market.new") },
        num(r.newUnits),
      ),
      el(
        "td",
        { class: "num c-label", "data-label": t("market.removed") },
        num(r.removed),
      ),
      el(
        "td",
        { class: "num c-label", "data-label": t("market.cuts") },
        dash(r.cutShare, (v) =>
          r.cutMedianPct === null
            ? `${num(Math.round(v * 100))}%`
            : t("market.cuts_with_size", {
                share: `${num(Math.round(v * 100))}%`,
                size: pct(r.cutMedianPct),
              }),
        ),
      ),
      el(
        "td",
        { class: "num c-label", "data-label": t("market.dom") },
        dash(r.domDays, (v) => t("market.days", { count: num(v) })),
      ),
    ),
  );
  const [stale, synced] = splitFreshness(fresh);
  paintRoute(
    seq,
    el("h1", {}, t("market.title")),
    exploreNav("#/market"),
    stale,
    el(
      "div",
      { class: "filter-bar" },
      el(
        "label",
        { class: "inline-field", for: "market-rooms" },
        t("market.rooms"),
        rooms,
      ),
    ),
    table.length
      ? [
          el(
            "p",
            { class: "muted kind" },
            t("market.week", { date: fmtDate(table[0].weekEnd) }),
          ),
          el(
            "div",
            { class: "table-wrap" },
            el(
              "table",
              { class: "compact", id: "market-table" },
              el(
                "thead",
                {},
                el(
                  "tr",
                  {},
                  [
                    "market.barrio",
                    "market.active",
                    "market.median",
                    "market.range",
                    "market.change",
                    "market.new",
                    "market.removed",
                    "market.cuts",
                    "market.dom",
                  ].map((key, i) =>
                    el("th", { class: i ? "num" : "", scope: "col" }, t(key)),
                  ),
                ),
              ),
              el("tbody", {}, body),
            ),
          ),
          el("p", { class: "kind" }, t("market.sub"), " ", t("market.legend")),
        ]
      : el("p", { class: "empty" }, t("market.empty")),
    synced,
  );
}
