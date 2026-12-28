import { api } from "../api.js";
import { priceChart } from "../chart.js";
import { COST_DEFAULTS, closingCosts, mortgage } from "../cost.js";
import {
  costParams,
  loadCostAssumptions,
  saveCostAssumptions,
} from "../cost-prefs.js";
import { loadCompare } from "../compare.js";
import { comparableStats } from "../market.js";
import { agencyFacts, marketPosition, priceSignals } from "../negotiation.js";
import { distanceText, nearbyPlaces } from "../places.js";
import { getLang, t } from "../i18n.js";
import {
  add,
  dec,
  el,
  fmtDate,
  fold,
  money,
  num,
  pct,
  safeUrl,
  toast,
} from "../ui.js";
import {
  routeSeq,
  paintRoute,
  route,
  listBackHref,
  listNeighbors,
} from "../runtime.js";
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
  compareButton,
} from "../listing-ui.js";

function listingNav(around) {
  const link = (target, key) =>
    target
      ? el("a", { href: `#/listing/${target}`, rel: key }, t(`listing.${key}`))
      : el(
          "span",
          { class: "muted", "aria-disabled": "true" },
          t(`listing.${key}`),
        );
  return el(
    "span",
    {
      class: "listing-nav",
      role: "group",
      "aria-label": t("listing.list_nav"),
    },
    link(around.prev, "prev"),
    el(
      "span",
      { class: "muted" },
      t("listing.position", { n: num(around.index), total: num(around.total) }),
    ),
    link(around.next, "next"),
  );
}

// ---- listing ----------------------------------------------------------------------

export async function renderListing(id) {
  const seq = routeSeq;
  const [m, points] = await Promise.all([api.listing(id), api.pricePoints(id)]);
  const [agency, marketRow, comparables, fx] = m
    ? await Promise.all([
        m.source_agency ? api.agencyBehavior(m.source_agency) : null,
        m.neighborhood && m.cost_per_m2
          ? api.marketBarrio(m.neighborhood)
          : null,
        m.neighborhood && m.rooms && m.m2 && m.cost_per_m2
          ? api.comparables(m)
          : null,
        m.operation_type === "sale" && m.usd_price ? api.fxLatest() : null,
      ])
    : [null, null, null, null];
  if (!m) {
    paintRoute(
      seq,
      el(
        "p",
        { class: "crumbs" },
        el("a", { href: listBackHref() }, t("listing.back_matches")),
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

  const around = listNeighbors(id);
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
    { class: "btn btn-small", type: "button" },
    triage.dismissed_at
      ? t("matches.restore_button")
      : t("matches.dismiss_button"),
  );
  dismissBtn.addEventListener("click", async () => {
    try {
      const before = triage.dismissed_at || null;
      await saveTriage(m, {
        dismissed_at: before ? null : new Date().toISOString(),
      });
      if (before || !around?.next) return route();
      // Triage flow: dismissing moves on to the next listing of the list, with Undo.
      toast(t("matches.dismissed_toast"), {
        label: t("matches.undo"),
        run: async () => {
          try {
            await saveTriage(m, { dismissed_at: null });
          } catch (err) {
            toast(t("matches.could_not_save", { message: err.message }));
          }
          location.hash = `#/listing/${encodeURIComponent(id)}`;
          route();
        },
      });
      location.hash = `#/listing/${around.next}`;
    } catch (err) {
      toast(t("matches.could_not_save", { message: err.message }));
    }
  });
  const note = el("textarea", {
    id: "note",
    "aria-label": t("listing.notes"),
    maxlength: 2000,
    placeholder: t("listing.note_placeholder"),
  });
  note.value = triage.note || "";
  const saveNote = el(
    "button",
    { class: "btn", type: "submit" },
    t("listing.save_note"),
  );

  // Compare from here too (Issue #385): the link shows once two or more listings are picked.
  const compareLink = el("a", { class: "btn btn-small", id: "compare-open" });
  const paintCompareLink = (ids) => {
    compareLink.hidden = ids.length < 2;
    compareLink.setAttribute("href", `#/compare?ids=${ids.join(",")}`);
    compareLink.textContent = t("compare.open_n", { count: num(ids.length) });
  };
  paintCompareLink(loadCompare());
  const onCompare = (e) =>
    document.body.contains(compareLink)
      ? paintCompareLink(e.detail)
      : document.removeEventListener("pw-compare", onCompare);
  document.addEventListener("pw-compare", onCompare);

  const noteForm = el(
    "form",
    {
      class: "note-form",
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
    el("p", { class: "kind" }, t("listing.notes_privacy")),
    note,
    el(
      "p",
      {},
      saveNote,
      " ",
      el("span", { class: "kind" }, t("listing.note_sync")),
    ),
  );
  const chartBox = el("div");
  paintRoute(
    seq,
    el(
      "p",
      { class: "crumbs" },
      el("a", { href: listBackHref() }, t("listing.back_matches")),
      around ? listingNav(around) : null,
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
      compareButton(m),
      compareLink,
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
        totalPct === null || !totalPct
          ? null
          : el(
              "span",
              { class: `vs-area ${totalPct < 0 ? "below" : "above"}` },
              t("listing.since_first", { pct: pct(totalPct) }),
            ),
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
    el(
      "div",
      { class: "folds card" },
      fold(
        {
          key: "prices",
          title: t("listing.prices_title"),
          answer: [
            totalPct ? pct(totalPct) : null,
            t(
              pts.length === 2
                ? "listing.price_change_one"
                : "listing.price_change_many",
              { count: num(Math.max(0, pts.length - 1)) },
            ),
          ]
            .filter(Boolean)
            .join(" · "),
        },
        negotiationCard(m, pts, agency, marketRow),
        chartBox,
      ),
      costCard(m, fx),
      comparablesCard(m, comparables),
      placesCard(m),
      fold(
        {
          key: "notes",
          title: t("listing.notes"),
          answer: triage.note || null,
          open: triage.note ? true : undefined,
        },
        noteForm,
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
  return fold(
    {
      key: "comparables",
      title: t("comparables.title"),
      answer: stats.enough
        ? t("comparables.answer", { median: num(Math.round(stats.median)) })
        : t("comparables.answer_few"),
    },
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
  return fold(
    {
      key: "places",
      title: t("places.title"),
      answer: line(places[0]).replace(/\.$/, ""),
    },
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
    { class: "negotiation", "aria-label": t("negotiation.title") },
    el(
      "ul",
      {},
      lines.map((line) => el("li", {}, line)),
    ),
    el("p", { class: "kind" }, t("negotiation.caveat")),
  );
}

// What it really costs (Issue #237): price plus the buyer's closing costs, and a UVA mortgage's first instalment.
// The assumptions are editable on the card and kept per viewer (this browser only, web/cost-prefs.js).
export function costCard(m, fx) {
  if (m.operation_type !== "sale" || !(Number(m.usd_price) > 0)) return null;
  const mepRow = fx && fx.mep,
    uvaRow = fx && fx.uva;
  const rate = mepRow ? (Number(mepRow.buy) + Number(mepRow.sell)) / 2 : null;
  const uvaArs = uvaRow ? Number(uvaRow.sell) : null;
  const day = (row) => fmtDate(`${row.day}T12:00:00`); // a calendar day, not UTC midnight
  const body = el("div");
  const answer = el("span"); // follows the assumptions, like the body
  const opts = { ...loadCostAssumptions() };
  const field = (key, label, attrs) => {
    const input = el("input", {
      id: `cost-${key}`,
      type: "number",
      inputmode: "decimal",
      ...attrs,
    });
    input.value = opts[key] ?? COST_DEFAULTS[key] ?? "";
    input.addEventListener("input", () => {
      const v = input.value === "" ? undefined : Number(input.value);
      if (v === undefined || Number.isFinite(v)) {
        opts[key] = v;
        saveCostAssumptions(opts);
        paint();
      }
    });
    return el(
      "label",
      { class: "field", for: `cost-${key}` },
      el("span", {}, label),
      input,
    );
  };
  const single = el("input", {
    type: "checkbox",
    id: "cost-singleHome",
    checked: Boolean(opts.singleHome),
  });
  single.addEventListener("change", () => {
    opts.singleHome = single.checked;
    saveCostAssumptions(opts);
    paint();
  });
  const usd = (v) => `USD ${num(v)}`;
  const ars = (v) => `ARS ${num(v)}`;
  function paint() {
    const p = costParams(opts);
    const costs = closingCosts(m.usd_price, rate, p);
    const loan = mortgage(m.usd_price, rate, {
      ...p,
      uvaArs,
      incomeArs: opts.incomeArs,
      expensasArs: m.expensas_ars,
    });
    const range = (lo, hi) => (lo === hi ? usd(lo) : `${usd(lo)} – ${usd(hi)}`);
    answer.textContent = range(costs.low, costs.high);
    const lines = [
      el(
        "p",
        { class: "cost-total" },
        t("cost.total", { range: range(costs.low, costs.high) }),
      ),
      el(
        "ul",
        {},
        costs.items.map((it) =>
          el("li", {}, t(`cost.${it.key}`, { range: range(it.low, it.high) })),
        ),
      ),
      el("h3", {}, t("cost.loan_title")),
      el(
        "ul",
        {},
        el(
          "li",
          {},
          t(loan.loanUva === null ? "cost.loan" : "cost.loan_uva", {
            uva: num(loan.loanUva),
            loan: usd(loan.loanUsd),
            pct: num(p.loanPct),
            years: num(p.years),
            tna: dec(p.tnaPct),
          }),
        ),
        el(
          "li",
          {},
          loan.paymentArs === null
            ? t("cost.payment_usd", { usd: usd(loan.paymentUsd) })
            : t(
                loan.paymentUva === null ? "cost.payment" : "cost.payment_uva",
                {
                  usd: usd(loan.paymentUsd),
                  ars: ars(loan.paymentArs),
                  uva: dec(loan.paymentUva),
                },
              ),
        ),
        m.expensas_ars && loan.monthlyArs !== null
          ? el("li", {}, t("cost.monthly", { ars: ars(loan.monthlyArs) }))
          : null,
        el(
          "li",
          {},
          t("cost.cash", { range: range(loan.cashLowUsd, loan.cashHighUsd) }),
        ),
        loan.minIncomeArs === null
          ? null
          : el(
              "li",
              {},
              t("cost.min_income", {
                ars: ars(loan.minIncomeArs),
                ratio: num(p.incomeRatioPct),
              }),
            ),
        loan.affordable === null
          ? null
          : el(
              "li",
              { class: loan.affordable ? "ok" : "warn" },
              t(loan.affordable ? "cost.income_ok" : "cost.income_over", {
                share: num(loan.incomeShare * 100),
              }),
            ),
        m.apto_credito === true || m.apto_credito === false
          ? el(
              "li",
              {},
              t(m.apto_credito ? "cost.credit_yes" : "cost.credit_no"),
            )
          : null,
      ),
    ];
    body.replaceChildren(...lines.filter(Boolean));
  }
  paint();
  return fold(
    { key: "cost", title: t("cost.title"), answer },
    body,
    el(
      "details",
      { class: "cost-assumptions" },
      el("summary", {}, t("cost.assumptions")),
      el(
        "div",
        { class: "search-grid cost-fields" },
        field("loanPct", t("cost.field.loan_pct"), {
          min: 0,
          max: 100,
          step: 1,
        }),
        field("years", t("cost.field.years"), { min: 1, max: 40, step: 1 }),
        field("tnaPct", t("cost.field.tna"), { min: 0, max: 100, step: 0.1 }),
        field("incomeArs", t("cost.field.income"), { min: 0, step: 1000 }),
        el(
          "label",
          { class: "check", for: "cost-singleHome" },
          single,
          t("cost.field.single_home"),
        ),
      ),
    ),
    el(
      "p",
      { class: "kind" },
      rate
        ? t("cost.caveat_rate", { rate: num(rate), date: day(mepRow) })
        : t("cost.caveat_no_rate"),
      rate && uvaArs
        ? ` ${t("cost.caveat_uva", { uva: dec(uvaArs), date: day(uvaRow) })}`
        : null,
    ),
  );
}
