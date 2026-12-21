import { api } from "../api.js";
import { t } from "../i18n.js";
import { ago, el, fmtDate, num } from "../ui.js";
import { setParams, routeSeq, paintRoute, route } from "../runtime.js";
import { loadCompare, saveCompare } from "../compare.js";
import { renderNewBadge, triageOf } from "../shell.js";
import {
  dealPosition,
  isDismissed,
  freshnessLine,
  matchCard,
} from "../listing-ui.js";
import { trackVisit } from "../visits.js";
import { buildRanking } from "../ranking.js";
import { allInHighUsd, monthlyOutlayArs } from "../cost.js";
import { costParams, loadCostAssumptions } from "../cost-prefs.js";
import {
  SORTS,
  loadHideSeen,
  saveHideSeen,
  groupByProperty,
  propertyCards,
} from "../listing-state.js";

export async function renderMatches(params) {
  const seq = routeSeq;
  const [rows, fresh, drops, baseline, fx] = await Promise.all([
    api.matches(),
    freshnessLine(),
    api.priceDrops(),
    trackVisit(),
    api.fxLatest().catch(() => /** @type {Record<string, any>} */ ({})),
  ]);
  for (const r of rows) {
    r.eff_dismissed = isDismissed(r, drops);
    r.restored_by_drop = Boolean(triageOf(r).dismissed_at) && !r.eff_dismissed;
  }
  const show = params.get("show") || "open";
  const sort = SORTS[params.get("sort")] ? params.get("sort") : "cost_m2";
  // "Hide seen" is remembered per browser (Issue #46): an explicit 0/1 in the hash wins,
  // otherwise the last choice from localStorage (default off).
  const hideSeen = params.has("hide_seen")
    ? params.get("hide_seen") === "1"
    : loadHideSeen();
  const search = params.get("search") || "";
  const searches = [...new Set(rows.flatMap((r) => r.searches || []))].sort();

  const scoped = rows.filter(
    (r) => !search || (r.searches || []).includes(search),
  );
  const dismissed = scoped.filter((r) => r.eff_dismissed);
  let visible =
    show === "dismissed" ? dismissed : scoped.filter((r) => !r.eff_dismissed);
  // New / price-dropped since the previous visit (open listings only), for the strip and "show only these".
  const sinceNew = baseline
    ? scoped.filter(
        (r) => !r.eff_dismissed && new Date(r.first_seen) > baseline,
      )
    : [];
  const sinceDrops = baseline
    ? scoped.filter(
        (r) =>
          !r.eff_dismissed &&
          !sinceNew.includes(r) &&
          drops.get(r.id) &&
          new Date(drops.get(r.id)) > baseline,
      )
    : [];
  const changedOnly = params.get("changed") === "1";
  if (changedOnly)
    visible = visible.filter(
      (r) => sinceNew.includes(r) || sinceDrops.includes(r),
    );
  // Below what the valuation expects (#233): an estimate's range or, with option B, just the flag.
  const isBelow = (r) => ["below", "flag"].includes(dealPosition(r));
  const belowCards = groupByProperty(visible.filter(isBelow)).length;
  const belowOnly = params.get("deal") === "below";
  if (belowOnly) visible = visible.filter(isBelow);
  // Price dropped / new (Issue #373): what the laptop marked on the listing, and the person's own drop dates.
  const dropped = (r) =>
    (r.price_change_pct !== null && Number(r.price_change_pct) < 0) ||
    drops.has(r.id);
  const isNew = (r) => Boolean(r.is_new);
  const dropCards = groupByProperty(visible.filter(dropped)).length;
  const newCards = groupByProperty(visible.filter(isNew)).length;
  const dropsOnly = params.get("drops") === "1";
  const newOnly = params.get("new") === "1";
  if (dropsOnly) visible = visible.filter(dropped);
  if (newOnly) visible = visible.filter(isNew);
  // What it costs (Issue #375): the same formulas and per-browser assumptions as the Total cost card.
  const rate = fx.mep ? (Number(fx.mep.buy) + Number(fx.mep.sell)) / 2 : null;
  const uvaArs = fx.uva ? Number(fx.uva.sell) : null;
  const costP = costParams(loadCostAssumptions());
  const amount = (key) => {
    const v = Number(params.get(key));
    return Number.isFinite(v) && v > 0 ? v : null;
  };
  const maxMonthly = rate ? amount("max_monthly") : null;
  const maxTotal = amount("max_total");
  const monthly = new Map();
  if (maxMonthly !== null) {
    for (const r of visible)
      monthly.set(r.id, monthlyOutlayArs(r, rate, uvaArs, costP));
    visible = visible.filter((r) => {
      const v = monthly.get(r.id);
      return v !== null && v <= maxMonthly;
    });
  }
  if (maxTotal !== null)
    visible = visible.filter((r) => {
      const v = allInHighUsd(r, rate, costP);
      return v !== null && v <= maxTotal;
    });
  // "For you" (Issue #238): learned in this browser from the person's own decisions; until there are enough, the
  // page says how many are missing and keeps the usual order.
  const ranking = sort === "affinity" ? buildRanking(rows, triageOf) : null;
  if (ranking && ranking.ready)
    for (const r of rows) r.affinity = ranking.score(r);
  const order = ranking && !ranking.ready ? "cost_m2" : sort;
  const dir =
    params.get("dir") === "asc" || params.get("dir") === "desc"
      ? params.get("dir")
      : SORTS[order][2];
  // What the toggle would hide: cards whose lead is seen (ticking a card marks all its listings).
  const seenCount = groupByProperty(visible).filter(
    (g) => triageOf(g.lead).seen,
  ).length;
  const cards = propertyCards(
    hideSeen ? visible.filter((r) => !triageOf(r).seen) : visible,
    order,
    dir,
  );
  const rankingNote = ranking
    ? el(
        "p",
        { class: "muted kind", id: "affinity-note", role: "status" },
        ranking.ready
          ? ranking.auc === null
            ? t("rank.ready_no_auc", { count: num(ranking.labels) })
            : t("rank.ready", {
                count: num(ranking.labels),
                auc: `${num(Math.round(ranking.auc * 100))}%`,
              })
          : t("rank.not_ready", {
              need: num(ranking.need),
              count: num(ranking.labels),
            }),
      )
    : null;
  const reasonText = (r) =>
    r.key === "barrio"
      ? t(`rank.reason.barrio.${r.direction}`, { barrio: r.barrio })
      : t(`rank.reason.${r.key}.${r.direction}`);
  const openCards = groupByProperty(
    scoped.filter((r) => !r.eff_dismissed),
  ).length;
  const dismissedCards = groupByProperty(dismissed).length;

  const update = (k, v) => {
    const p = new URLSearchParams(params);
    if (v === null || v === "" || v === false) p.delete(k);
    else p.set(k, v);
    setParams(p);
  };
  const seg = (value, label) =>
    el(
      "button",
      {
        type: "button",
        class: show === value ? "on" : "",
        "aria-pressed": String(show === value),
        onclick: () => update("show", value === "open" ? null : value),
      },
      label,
    );
  const setSort = (k) => {
    // choosing a key resets to that key's default direction
    const p = new URLSearchParams(params);
    p.delete("dir");
    if (k === "cost_m2") p.delete("sort");
    else p.set("sort", k);
    setParams(p);
  };
  const sortSelect = el(
    "select",
    {
      onchange: (e) => setSort(e.target.value),
      "aria-label": t("matches.sort"),
    },
    Object.entries(SORTS).map(([k, [label]]) =>
      el("option", { value: k, selected: k === sort }, t(label)),
    ),
  );
  const dirButton = el(
    "button",
    {
      type: "button",
      class: "btn sort-dir",
      "data-dir": dir,
      "aria-label": `${t("matches.sort_direction")}: ${t(dir === "asc" ? "matches.ascending" : "matches.descending")}. ${t("matches.reverse_hint")}`,
      title: t(
        dir === "asc"
          ? "matches.reverse_ascending"
          : "matches.reverse_descending",
      ),
      onclick: () => update("dir", dir === "asc" ? "desc" : "asc"),
    },
    dir === "asc" ? "▲" : "▼",
  );
  let seenN = seenCount; // ticking a card's box updates the count in place (no re-render)
  const hideSeenBtn = el(
    "button",
    {
      type: "button",
      id: "hide-seen",
      class: hideSeen ? "on" : "",
      "aria-pressed": String(hideSeen),
      title: hideSeen
        ? t("matches.show_seen_title")
        : t("matches.hide_seen_title"),
      onclick: () => {
        saveHideSeen(!hideSeen);
        update("hide_seen", hideSeen ? "0" : "1");
      },
    },
    t("matches.hide_seen", { count: num(seenN) }),
  );
  // A filter chip that shows itself while it has something to narrow to, or while it is on.
  const toggle = (id, on, count, key, label) =>
    count || on
      ? el(
          "button",
          {
            type: "button",
            id,
            class: on ? "on" : "",
            "aria-pressed": String(on),
            title: t(`${label}_title`),
            onclick: () => update(key, on ? null : "1"),
          },
          t(label, { count: num(count) }),
        )
      : null;
  // A cost ceiling: applied on change (Enter or leaving the field), empty clears it.
  const ceiling = (id, key, label, value, attrs = {}) => {
    const input = el("input", {
      id,
      type: "number",
      inputmode: "numeric",
      min: 0,
      step: 1000,
      placeholder: t("matches.no_limit"),
      ...attrs,
    });
    input.value = value === null ? "" : String(value);
    input.addEventListener("change", () =>
      update(key, input.value && Number(input.value) > 0 ? input.value : null),
    );
    return el("label", { class: "inline-field", for: id }, t(label), input);
  };
  const costFilters = el(
    "div",
    { class: "cost-filters" },
    ceiling(
      "max-monthly",
      "max_monthly",
      "matches.max_monthly",
      maxMonthly,
      rate ? {} : { disabled: true, title: t("matches.max_monthly_no_rate") },
    ),
    ceiling("max-total", "max_total", "matches.max_total", maxTotal),
  );
  const onSeenChange = (delta) => {
    seenN += delta;
    hideSeenBtn.textContent = t("matches.hide_seen", { count: num(seenN) });
  };
  const filters = el(
    "div",
    { class: "filter-bar" },
    el(
      "div",
      { class: "segmented", role: "group", "aria-label": t("matches.show") },
      seg("open", t("matches.open", { count: num(openCards) })),
      seg("dismissed", t("matches.dismissed", { count: num(dismissedCards) })),
    ),
    searches.length > 1
      ? el(
          "label",
          { class: "inline-field" },
          t("matches.search"),
          el(
            "select",
            { onchange: (e) => update("search", e.target.value) },
            el("option", { value: "" }, t("matches.all_searches")),
            searches.map((s) =>
              el("option", { value: s, selected: s === search }, s),
            ),
          ),
        )
      : null,
    el("label", { class: "inline-field" }, t("matches.sort"), sortSelect),
    dirButton,
    el(
      "div",
      {
        class: "segmented chips",
        role: "group",
        "aria-label": t("matches.seen_group"),
      },
      hideSeenBtn,
      belowCards || belowOnly
        ? el(
            "button",
            {
              type: "button",
              id: "below-only",
              class: belowOnly ? "on" : "",
              "aria-pressed": String(belowOnly),
              title: t("matches.below_only_title"),
              onclick: () => update("deal", belowOnly ? null : "below"),
            },
            t("matches.below_only", { count: num(belowCards) }),
          )
        : null,
      toggle("drops-only", dropsOnly, dropCards, "drops", "matches.drops_only"),
      toggle("new-only", newOnly, newCards, "new", "matches.new_only"),
    ),
    costFilters,
  );

  renderNewBadge(true);
  const strip =
    baseline && (sinceNew.length || sinceDrops.length)
      ? el(
          "div",
          { class: "since-strip", id: "since-strip", role: "status" },
          el(
            "span",
            {},
            `${t("matches.since")} `,
            el(
              "span",
              { class: "muted", title: fmtDate(baseline, true) },
              `(${ago(baseline)})`,
            ),
            ": ",
          ),
          sinceNew.length
            ? el(
                "strong",
                {},
                `${num(sinceNew.length)} ${t(sinceNew.length === 1 ? "matches.new_one" : "matches.new_many")}`,
              )
            : null,
          sinceNew.length && sinceDrops.length ? " · " : null,
          sinceDrops.length
            ? el(
                "strong",
                {},
                `${num(sinceDrops.length)} ${t(sinceDrops.length === 1 ? "matches.price_drop_one" : "matches.price_drop_many")}`,
              )
            : null,
          changedOnly
            ? el(
                "a",
                {
                  href: "#/",
                  onclick: (e) => {
                    e.preventDefault();
                    update("changed", null);
                  },
                },
                t("matches.show_all"),
              )
            : el(
                "a",
                {
                  href: "#/",
                  onclick: (e) => {
                    e.preventDefault();
                    update("changed", "1");
                  },
                },
                t("matches.show_changed"),
              ),
        )
      : baseline
        ? el(
            "p",
            { class: "muted kind", id: "since-strip" },
            t("matches.nothing_new", { when: ago(baseline) }),
          )
        : null;

  // One request for the whole page's price history; a failure only costs the sparklines.
  const history = cards.length
    ? await api
        .pricePointsFor(cards.map((g) => g.lead.id))
        .catch(() => new Map())
    : new Map();
  const noSearches =
    !rows.length && (await api.searches().catch(() => [null])).length === 0;
  const list = cards.length
    ? el(
        "div",
        { class: "matches" },
        cards.map((g) => {
          const card = matchCard(
            g.lead,
            searches.length > 1,
            onSeenChange,
            g.others,
            history.get(g.lead.id),
          );
          // Ranked for the person: the facts that put this card up the list.
          const why = ranking && ranking.ready ? ranking.reasons(g.lead) : [];
          if (why.length)
            card
              .querySelector(".match-title")
              ?.after(
                el(
                  "div",
                  { class: "kind affinity-reasons" },
                  t("rank.reasons", { list: why.map(reasonText).join(" · ") }),
                ),
              );
          // While the monthly ceiling is on, each card says what it is measured by.
          const outlay = monthly.get(g.lead.id);
          if (outlay !== undefined && outlay !== null)
            card
              .querySelector(".match-price")
              ?.append(
                el(
                  "span",
                  { class: "kind monthly-outlay" },
                  t("matches.monthly_outlay", { ars: num(outlay) }),
                ),
              );
          return card;
        }),
      )
    : noSearches
      ? (await import("../onboarding.js")).welcomeCard() // first-run only: kept off the usual load
      : el(
          "p",
          { class: "empty" },
          t(rows.length ? "matches.no_listings" : "matches.none_yet"),
        );

  // The Compare bar (Issue #376): shows while 1+ cards are picked; 2+ open the page.
  const compareBar = el("div", {
    class: "compare-bar",
    id: "compare-bar",
    role: "status",
  });
  const paintCompareBar = (ids) => {
    compareBar.replaceChildren(
      ...(ids.length
        ? [
            el(
              "span",
              {},
              t(ids.length === 1 ? "compare.bar_one" : "compare.bar_many", {
                count: num(ids.length),
              }),
            ),
            ids.length >= 2
              ? el(
                  "a",
                  {
                    class: "btn btn-primary",
                    href: `#/compare?ids=${ids.join(",")}`,
                  },
                  t("compare.open"),
                )
              : null,
            el(
              "button",
              {
                type: "button",
                class: "btn btn-small",
                onclick: () => {
                  saveCompare([]);
                  route();
                },
              },
              t("compare.clear"),
            ),
          ]
        : []),
    );
    compareBar.hidden = !ids.length;
  };
  paintCompareBar(loadCompare());
  const onCompare = (e) =>
    document.body.contains(compareBar)
      ? paintCompareBar(e.detail)
      : document.removeEventListener("pw-compare", onCompare);
  document.addEventListener("pw-compare", onCompare);

  paintRoute(
    seq,
    el("h1", {}, t("matches.title")),
    el(
      "p",
      { class: "sub" },
      t(rows.length === 1 ? "matches.summary_one" : "matches.summary_many", {
        count: num(rows.length),
        listing: t(
          rows.length === 1 ? "matches.listing_one" : "matches.listing_many",
        ),
        dismissed: dismissed.length
          ? t(
              dismissed.length === 1
                ? "matches.dismissed_count_one"
                : "matches.dismissed_count_many",
              { count: num(dismissed.length) },
            )
          : "",
      }),
    ),
    fresh,
    strip,
    rows.length ? filters : null,
    rankingNote,
    list,
    compareBar,
  );
}
