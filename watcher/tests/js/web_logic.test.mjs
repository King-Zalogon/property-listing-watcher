// Unit tests for the viewer's pure logic (Issue #226): `npm test`. No DOM or network.
// watcher/tests/test_web_logic.py runs this file as part of pytest, and also checks these rules
// against their Python twins.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

import {
  missingAgencyUrls,
  normalizeAgencyUrl,
  parseAgencyList,
} from "../../../web/agency-list.js";
import { niceTicks } from "../../../web/chart.js";
import {
  COST_DEFAULTS,
  closingCosts,
  frenchPayment,
  frenchSchedule,
  mortgage,
  stampTax,
} from "../../../web/cost.js";
import { DICT, LANGS, loadLang, t } from "../../../web/i18n.js";

await Promise.all(LANGS.map(loadLang));
import { comparableStats, marketTable } from "../../../web/market.js";
import {
  healthLabel,
  siteHealth,
  sparkline,
  syncAge,
} from "../../../web/health.js";
import {
  boundsOf,
  locatedRows,
  verdictCounts,
  verdictOf,
} from "../../../web/map.js";
import {
  agencyFacts,
  marketPosition,
  priceSignals,
} from "../../../web/negotiation.js";
import { distanceText, nearbyPlaces } from "../../../web/places.js";
import { pageCount, pageWindow } from "../../../web/pager.js";
import { ago, safeUrl } from "../../../web/ui.js";

const WEB = fileURLToPath(new URL("../../../web/", import.meta.url));

test("page count: at least one page, rounded up", () => {
  assert.equal(pageCount(0, 50), 1);
  assert.equal(pageCount(50, 50), 1);
  assert.equal(pageCount(51, 50), 2);
  assert.equal(pageCount(-3, 25), 1);
});

test("page window: first, last and a few around the current page, gaps marked", () => {
  assert.deepEqual(pageWindow(6, 120), [1, "…", 4, 5, 6, 7, 8, "…", 120]);
  assert.deepEqual(pageWindow(1, 1), [1]);
  assert.deepEqual(pageWindow(1, 4), [1, 2, 3, 4]);
  assert.deepEqual(pageWindow(4, 5), [1, 2, 3, 4, 5]);
  assert.deepEqual(pageWindow(1, 10), [1, 2, 3, "…", 10]);
});

test("nice ticks cover the range with round steps", () => {
  assert.deepEqual(
    niceTicks(60000, 80000),
    [60000, 65000, 70000, 75000, 80000],
  );
  const flat = niceTicks(100000, 100000); // one price: padded, never a zero range
  assert.ok(flat[0] < 100000 && flat.at(-1) > 100000);
  for (const [lo, hi] of [
    [1, 7],
    [92000, 135500],
    [0.5, 0.9],
    [123456, 987654],
  ]) {
    const ticks = niceTicks(lo, hi);
    assert.ok(ticks[0] <= lo && ticks.at(-1) >= hi, `${lo}..${hi}`);
  }
});

test("agency URLs normalize to one https form and refuse anything else", () => {
  assert.equal(
    normalizeAgencyUrl("http://www.Hakimprop.com.ar/"),
    "https://hakimprop.com.ar",
  );
  assert.equal(
    normalizeAgencyUrl("hakimprop.com.ar/venta/"),
    "https://hakimprop.com.ar/venta",
  );
  for (const bad of [
    "",
    "  ",
    "javascript:alert(1)",
    "ftp://x.com",
    "has space.com",
    "https://u:p@x.com",
    42,
  ]) {
    assert.equal(normalizeAgencyUrl(bad), "", String(bad));
  }
  const parsed = parseAgencyList(
    "﻿# list\nhakim.com.ar\nwww.hakim.com.ar/\n\nbad url\nmandia.com.ar\n",
  );
  assert.deepEqual(parsed, {
    urls: ["https://hakim.com.ar", "https://mandia.com.ar"],
    invalid: 1,
    duplicates: 1,
  });
  assert.deepEqual(
    missingAgencyUrls(parsed.urls, ["http://www.hakim.com.ar"], []),
    ["https://mandia.com.ar"],
  );
});

test("only http(s) links from listing data", () => {
  assert.equal(safeUrl("https://a.example/p?id=1"), "https://a.example/p?id=1");
  for (const bad of [
    "javascript:alert(1)",
    "data:text/html,x",
    "vbscript:x",
    "/relative",
    "",
    null,
  ]) {
    assert.equal(safeUrl(bad), null, String(bad));
  }
});

test("relative times step from now to minutes, hours and days", () => {
  const now = new Date("2026-10-14T12:00:00Z");
  const before = (secs) => new Date(now.getTime() - secs * 1000);
  assert.equal(ago(null, now), t("time.never"));
  assert.equal(ago(before(30), now), t("time.now"));
  assert.equal(ago(before(5 * 60), now), t("time.minutes", { count: "5" }));
  assert.equal(ago(before(3 * 3600), now), t("time.hours", { count: "3" }));
  assert.equal(ago(before(86400), now), t("time.days_one", { count: "1" }));
  assert.equal(
    ago(before(3 * 86400), now),
    t("time.days_many", { count: "3" }),
  );
});

test("every language has every key, with the same placeholders", () => {
  const holes = (s) =>
    [...s.matchAll(/\{(\w+)\}/g)]
      .map((m) => m[1])
      .sort()
      .join(",");
  const keys = Object.keys(DICT[LANGS[0]]).sort();
  for (const lang of LANGS) {
    assert.deepEqual(Object.keys(DICT[lang]).sort(), keys, `${lang} keys`);
    for (const key of keys)
      assert.equal(
        holes(DICT[lang][key]),
        holes(DICT[LANGS[0]][key]),
        `${lang} ${key}`,
      );
  }
});

test("every literal t('key') in the viewer exists (a missing one shows the raw key)", () => {
  const missing = [];
  for (const file of readdirSync(WEB).filter((f) => f.endsWith(".js"))) {
    for (const m of readFileSync(WEB + file, "utf8").matchAll(
      /\bt\(\s*"([a-z0-9_.]+)"/gi,
    )) {
      if (!m[1].endsWith(".") && !(m[1] in DICT.en))
        missing.push(`${file}: ${m[1]}`);
    }
  }
  assert.deepEqual(missing, []);
});

test("negotiation facts: cuts, raises, total move and time since the last cut", () => {
  const d = (s) => new Date(`${s}T12:00:00Z`);
  const now = d("2026-10-14");
  assert.equal(priceSignals([], now), null);
  const flat = priceSignals(
    [{ at: d("2026-09-01"), price: 100000, currency: "USD" }],
    now,
  );
  assert.deepEqual(
    [flat.cuts, flat.raises, flat.totalPct, flat.daysSinceLastCut],
    [0, 0, 0, null],
  );

  const two = priceSignals(
    [
      { at: d("2026-09-01"), price: 100000, currency: "USD" },
      { at: d("2026-09-21"), price: 95000, currency: "USD" },
      { at: d("2026-10-04"), price: 97000, currency: "USD" }, // a raise
      { at: d("2026-10-09"), price: 90000, currency: "USD" },
    ],
    now,
  );
  assert.deepEqual(
    [
      two.cuts,
      two.raises,
      Math.round(two.totalPct),
      two.daysSinceLastCut,
      two.daysToFirstCut,
    ],
    [2, 1, -10, 5, 20],
  );

  // A switch from ARS to USD is no cut: only the current currency's points count.
  const fx = priceSignals(
    [
      { at: d("2026-08-01"), price: 150000000, currency: "ARS" },
      { at: d("2026-09-01"), price: 110000, currency: "USD" },
      { at: d("2026-10-01"), price: 105000, currency: "USD" },
    ],
    now,
  );
  assert.deepEqual([fx.cuts, fx.firstPrice, fx.currency], [1, 110000, "USD"]);
});

test("market table: each barrio's latest week and its change against four weeks earlier", () => {
  const w = (d, barrio, median, extra = {}) => ({
    week_end: `2026-${d}T03:00:00Z`,
    barrio,
    kind: "",
    active: 20,
    usd_m2_median: median,
    usd_m2_p25: null,
    usd_m2_p75: null,
    new_units: 1,
    removed: 0,
    cut_share: "0.25",
    dom_median_days: null,
    ...extra,
  });
  const rows = [
    w("09-14", "Villa Urquiza", "2500"),
    w("09-21", "Villa Urquiza", "2550"),
    w("10-12", "Villa Urquiza", "2600", { active: 40 }),
    { ...w("10-12", "Villa Urquiza", "2000"), kind: "ph" }, // a kind row: not in the barrio table
    w("10-12", "Coghlan", null, { active: 6 }), // under 10 units: no median, no change
  ];
  const [vu, cog] = marketTable(rows);
  assert.equal(vu.barrio, "Villa Urquiza");
  assert.equal(vu.median, 2600);
  assert.equal(vu.active, 40);
  assert.ok(Math.abs(vu.changePct - ((2600 - 2500) / 2500) * 100) < 1e-9); // vs 09-14, the newest week >= 4 weeks back
  assert.equal(vu.cutShare, 0.25);
  assert.deepEqual(
    [cog.barrio, cog.median, cog.changePct],
    ["Coghlan", null, null],
  );
});

test("places: distances read as meters under a kilometre and as km above, with Spanish decimals", () => {
  assert.equal(distanceText(93), "90 m");
  assert.equal(distanceText(4), "10 m");
  assert.equal(distanceText(999), "1000 m");
  assert.equal(distanceText(1234, "es"), "1,2 km");
  assert.equal(distanceText(1234, "en"), "1.2 km");
  assert.equal(distanceText(null), "");
  assert.equal(distanceText(-5), "");
});

test("places: only the modes a listing has, nearest first", () => {
  const listing = {
    subte_m: 93,
    subte_name: "Plaza Italia (D)",
    tren_m: null,
    tren_name: "",
    metrobus_m: 40,
    park_m: 13,
    park_name: "Hudson",
    park_ha: "1.0",
  };
  assert.deepEqual(
    nearbyPlaces(listing).map((p) => [p.mode, p.meters]),
    [
      ["park", 13],
      ["metrobus", 40],
      ["subte", 93],
    ],
  );
  assert.equal(nearbyPlaces(listing)[0].ha, 1);
  assert.equal(nearbyPlaces(listing)[2].name, "Plaza Italia (D)");
  assert.deepEqual(nearbyPlaces({}), []);
  assert.deepEqual(nearbyPlaces(null), []);
});

test("agency facts: rounds what the cloud sends as strings and tolerates missing medians", () => {
  const row = {
    agency: "Hakim",
    listings: 24,
    cut_share: "0.375",
    first_cut_days_median: "20.6",
    total_move_pct_median: "-6.5",
  };
  assert.deepEqual(agencyFacts(row), {
    agency: "Hakim",
    listings: 24,
    cutPct: 38,
    firstCutDays: 21,
    movePct: -6.5,
  });
  const noMedians = agencyFacts({
    ...row,
    first_cut_days_median: null,
    total_move_pct_median: null,
  });
  assert.equal(noMedians.firstCutDays, null);
  assert.equal(noMedians.movePct, null);
  assert.equal(agencyFacts(null), null);
  assert.equal(agencyFacts({ agency: "x", listings: 0, cut_share: 0 }), null);
});

test("market position: where an asking USD/m2 sits among the barrio's quartiles", () => {
  const row = {
    barrio: "Palermo",
    active: "46",
    usd_m2_p25: "2400",
    usd_m2_median: "2700",
    usd_m2_p75: "3000",
  };
  const band = (price) => marketPosition({ cost_per_m2: price }, row).band;
  assert.equal(band(2300), "below_q1");
  assert.equal(band(2400), "q1_median");
  assert.equal(band(2699), "q1_median");
  assert.equal(band(2700), "median_q3");
  assert.equal(band(3000), "median_q3");
  assert.equal(band(3100), "above_q3");
  assert.deepEqual(marketPosition({ cost_per_m2: 2500 }, row), {
    band: "q1_median",
    barrio: "Palermo",
    units: 46,
    median: 2700,
  });
  assert.equal(marketPosition({ cost_per_m2: null }, row), null);
  assert.equal(
    marketPosition({ cost_per_m2: 2500 }, { ...row, usd_m2_median: null }),
    null,
  ); // under 10 units: no quartiles
  assert.equal(marketPosition({ cost_per_m2: 2500 }, null), null);
});

test("comparables: each unit once, the listing and its own twins left out, no verdict under five", () => {
  const me = { id: 1, property_id: 7, cost_per_m2: 2500 };
  const row = (id, cost, property_id = null) => ({
    id,
    cost_per_m2: cost,
    property_id,
  });
  assert.deepEqual(comparableStats(me, [row(2, 2000), row(3, 3000)]), {
    count: 2,
    enough: false,
  });
  const rows = [
    row(1, 2500, 7),
    row(9, 2400, 7),
    row(2, 2000),
    row(3, 2200),
    row(4, 2600),
    row(5, 3000),
    row(6, 2300, 11),
    row(8, 2100, 11),
    row(10, null),
    row(12, 0),
  ];
  const stats = comparableStats(me, rows); // 2000, 2200, 2600, 3000 and Property 11 once at 2100
  assert.equal(stats.count, 5);
  assert.equal(stats.enough, true);
  assert.equal(stats.median, 2200);
  assert.equal(stats.cheaperThan, 2); // 2600 and 3000 cost more per m2 than 2500
  assert.equal(comparableStats({ id: 1, cost_per_m2: null }, rows), null);
  assert.equal(comparableStats(me, null).enough, false);
});

test("market table: a room band is its own segment and cut sizes ride along", () => {
  const rows = [
    {
      week_end: "2026-10-12T00:00:00Z",
      barrio: "Palermo",
      kind: "",
      active: 30,
      usd_m2_median: "3000",
      cut_median_pct: "-5",
    },
    {
      week_end: "2026-10-12T00:00:00Z",
      barrio: "Palermo",
      kind: "rooms:2",
      active: 12,
      usd_m2_median: "3100",
      cut_median_pct: null,
    },
  ];
  assert.equal(marketTable(rows)[0].active, 30);
  assert.equal(marketTable(rows)[0].cutMedianPct, -5);
  assert.equal(marketTable(rows, 4, "rooms:2")[0].active, 12);
  assert.equal(marketTable(rows, 4, "rooms:2")[0].cutMedianPct, null);
  assert.equal(marketTable(rows, 4, "rooms:3").length, 0);
});

test("map: only rows with a usable point are drawn, with numbers coerced", () => {
  const rows = [
    { id: 1, lat: "-34.6", lon: "-58.4" },
    { id: 2, lat: null, lon: -58 },
    { id: 3, lat: 0, lon: 0 },
    { id: 4, lat: 95, lon: -58 },
    { id: 5, lat: "abc", lon: -58 },
    { id: 6, lat: -34.5, lon: -58.5 },
    { id: 7 },
  ];
  assert.deepEqual(
    locatedRows(rows).map((r) => [r.id, typeof r.lat]),
    [
      [1, "number"],
      [6, "number"],
    ],
  );
  assert.deepEqual(locatedRows(null), []);
});

test("map: the verdict follows the card rule, including flags-only listings", () => {
  const range = {
    estimate_usd: 100,
    estimate_low_usd: 90,
    estimate_high_usd: 110,
  };
  assert.equal(verdictOf({ usd_price: 80, ...range }), "below");
  assert.equal(verdictOf({ usd_price: 100, ...range }), "inside");
  assert.equal(verdictOf({ usd_price: 120, ...range }), "above");
  assert.equal(
    verdictOf({ usd_price: 80, estimate_usd: null, estimate_low_usd: 90 }),
    "below",
  ); // flag only
  assert.equal(
    verdictOf({ usd_price: 95, estimate_usd: null, estimate_low_usd: 90 }),
    "none",
  );
  assert.equal(verdictOf({ usd_price: 80 }), "none");
  assert.equal(verdictOf({ usd_price: null, ...range }), "none");
  assert.deepEqual(
    verdictCounts([
      { usd_price: 80, ...range },
      { usd_price: 100, ...range },
      { usd_price: 70, ...range },
      {},
    ]),
    { below: 2, above: 0, inside: 1, none: 1 },
  );
});

test("map: bounds around the points, null with none", () => {
  assert.deepEqual(
    boundsOf([
      { lat: -34.6, lon: -58.5 },
      { lat: -34.5, lon: -58.3 },
      { lat: -34.55, lon: -58.4 },
    ]),
    [
      [-34.6, -58.5],
      [-34.5, -58.3],
    ],
  );
  assert.equal(boundsOf([]), null);
});

test("health: how old the last sync is and when that is stale", () => {
  const now = new Date("2026-10-18T12:00:00Z");
  assert.deepEqual(syncAge("2026-10-18T09:30:00Z", now), {
    hours: 2,
    stale: false,
  });
  assert.deepEqual(syncAge("2026-10-17T07:00:00Z", now), {
    hours: 29,
    stale: false,
  });
  assert.deepEqual(syncAge("2026-10-17T06:00:00Z", now), {
    hours: 30,
    stale: true,
  });
  assert.deepEqual(syncAge("2026-10-10T12:00:00Z", now), {
    hours: 192,
    stale: true,
  });
  assert.equal(syncAge(null, now), null);
  assert.equal(syncAge("2026-10-19T00:00:00Z", now).hours, 0); // a clock a little ahead is not negative
});

test("health: sparkline scales the values and needs two points", () => {
  assert.equal(sparkline([1, 2, 3, 4, 5, 6, 7, 8]), "▁▂▃▄▅▆▇█");
  assert.equal(sparkline([40, 40, 40]), "▄▄▄");
  assert.equal(sparkline([10, null, 30, undefined, 20]), "▁█▅");
  assert.equal(sparkline([5]), "");
  assert.equal(sparkline([]), "");
});

test("health: per site the latest verdict and the recent listing counts and price coverage, oldest first", () => {
  const row = (id, site, at, seen, price, verdict = "ok") => ({
    id,
    site_name: site,
    at,
    seen,
    price_cov: price,
    verdict,
    outcome: "ok",
    duration_s: "12.5",
  });
  const rows = [
    row(3, "A", "2026-10-03T00:00:00Z", 40, "0.9"),
    row(1, "A", "2026-10-01T00:00:00Z", 38, "0.95"),
    row(2, "A", "2026-10-02T00:00:00Z", 12, null, "failed"),
    row(4, "B", "2026-10-03T00:00:00Z", 7, "1"),
  ];
  const health = siteHealth(rows);
  assert.deepEqual([...health.keys()].sort(), ["A", "B"]);
  assert.deepEqual(health.get("A").seen, [38, 12, 40]);
  assert.deepEqual(health.get("A").price, [0.95, null, 0.9]);
  assert.equal(health.get("A").last.verdict, "ok");
  assert.equal(health.get("A").last.durationS, 12.5);
  assert.equal(health.get("A").runs, 3);
  assert.deepEqual(siteHealth(rows, 2).get("A").seen, [12, 40]); // the window keeps the latest
  assert.equal(siteHealth(null).size, 0);
});

test("health: the outcome weighs as much as the verdict when labelling a run", () => {
  const label = (outcome, verdict = "ok") => healthLabel({ outcome, verdict });
  assert.deepEqual(label("ok"), { tone: "ok", key: "health.verdict.ok" });
  assert.deepEqual(label("ok", "suspect"), {
    tone: "warn",
    key: "health.verdict.suspect",
  });
  assert.deepEqual(label("ok", "failed"), {
    tone: "bad",
    key: "health.verdict.failed",
  });
  assert.deepEqual(label("anomaly"), {
    tone: "bad",
    key: "health.outcome.anomaly",
  }); // verdict still "ok" by default
  assert.deepEqual(label("failed"), {
    tone: "bad",
    key: "health.verdict.failed",
  });
  assert.deepEqual(label("timed_out"), {
    tone: "warn",
    key: "health.outcome.timed_out",
  });
  assert.deepEqual(label("incomplete"), {
    tone: "warn",
    key: "health.outcome.incomplete",
  });
});

test("French system: the published worked examples, to the cent", () => {
  // calcularsueldo.com.ar: 45,652.13 UVA, TNA 8.5%, 360 instalments -> 351.03 UVA.
  assert.equal(frenchPayment(45652.13, 8.5, 360).toFixed(2), "351.03");
  // Banco Nación via Mudafy: USD 45,000 (75% of 60,000), TNA 4.5%, 20 years -> ARS 284,692 at 1,000 per dollar,
  // with a minimum income of ARS 1,138,768 (instalment at most 25% of it).
  const sim = mortgage(60000, 1000, { loanPct: 75, years: 20, tnaPct: 4.5 });
  assert.equal(sim.loanUsd, 45000);
  assert.equal(sim.paymentArs, 284692);
  assert.equal(sim.minIncomeArs, 1138768);
  assert.equal(frenchPayment(1200, 0, 12), 100); // no interest: capital over months
  assert.equal(frenchPayment(0, 5, 12), null);
});

test("French schedule: constant instalment, interest falls, the balance reaches zero", () => {
  const rows = frenchSchedule(100000, 12, 12);
  assert.equal(rows.length, 12);
  assert.equal(rows[0].interest.toFixed(2), "1000.00");
  assert.equal(rows[0].payment.toFixed(2), "8884.88");
  assert.ok(rows[11].interest < rows[0].interest);
  assert.ok(Math.abs(rows[11].balance) < 1e-6);
});

test("stamp tax: the buyer's half, the higher rate above the threshold, a single home pays only on the excess", () => {
  assert.equal(stampTax(100000, 1000), 1350); // ARS 100M: 2.7% / 2
  assert.equal(stampTax(300000, 1000), 5250); // ARS 300M: 3.5% / 2
  const single = { ...stampDefaults(), singleHome: true };
  assert.equal(stampTax(100000, 1000, single), 0);
  assert.equal(stampTax(300000, 1000, single), 1293.25); // 3.5% of the ARS 73.9M over, halved
  assert.equal(stampTax(100000, null), null);
});

test("closing costs: a range over the price; without a rate the stamp tax spans exempt..highest", () => {
  const c = closingCosts(100000, 1000);
  const by = Object.fromEntries(
    c.items.map((it) => [it.key, [it.low, it.high]]),
  );
  assert.deepEqual(by.stamp, [1350, 1350]);
  assert.deepEqual(by.commission, [3630, 4840]);
  assert.deepEqual(by.notary, [1500, 3000]);
  assert.deepEqual([c.low, c.high], [106480, 109190]);
  assert.deepEqual(closingCosts(100000, null).items[0], {
    key: "stamp",
    low: 0,
    high: 1750,
  });
  assert.equal(closingCosts(0, 1000), null);
});

test("mortgage: cash up front, the monthly outlay with expensas, and the income check", () => {
  const sim = mortgage(100000, 1000, {
    expensasArs: 150000,
    incomeArs: 2000000,
  });
  assert.equal(sim.cashLowUsd, 25000 + 6480);
  assert.equal(sim.monthlyArs, sim.paymentArs + 150000);
  assert.equal(sim.affordable, sim.paymentArs <= 500000);
  assert.ok(Math.abs(sim.incomeShare - sim.paymentArs / 2000000) < 1e-12);
  const noRate = mortgage(100000, null, { incomeArs: 2000000 });
  assert.equal(noRate.paymentArs, null);
  assert.equal(noRate.affordable, null);
  assert.ok(noRate.paymentUsd > 0);
});

function stampDefaults() {
  return { ...COST_DEFAULTS };
}

test("mortgage in UVA: the loan and a fixed instalment counted in UVA, only with a dollar rate and a UVA value", () => {
  // calcularsueldo.com.ar again: 45,652.13 UVA at TNA 8.5% over 30 years -> 351.03 UVA a month.
  const sim = mortgage(45652.13, 1000, {
    loanPct: 100,
    years: 30,
    tnaPct: 8.5,
    uvaArs: 1000,
  });
  assert.equal(sim.loanUva, 45652);
  assert.equal(sim.paymentUva, 351.03);
  assert.equal(mortgage(45652.13, null, { uvaArs: 1000 }).loanUva, null);
  assert.equal(mortgage(45652.13, 1000, {}).paymentUva, null);
});

test("stored run summaries are localized without a doubled 'hace'", async () => {
  const { localizeStored } = await import("../../../web/i18n.js");
  assert.equal(
    localizeStored(
      "Hakim: 40 listings checked, 2 new, 1 price changes (incomplete)",
      "es",
    ),
    "Hakim: 40 publicaciones revisadas, 2 nuevas, 1 cambio de precio (incompleto)",
  );
  assert.match(
    localizeStored(
      "0 of 24 cards had a price — selector drift? Paused until reviewed.",
      "es",
    ),
    /^0 de 24 tarjetas sin precio/,
  );
  assert.equal(localizeStored("Something else", "es"), "Something else");
  assert.equal(localizeStored("Run failed: x", "en"), "Run failed: x");
  for (const k of ["run.last_seen", "run.running", "run.done", "run.failed"]) {
    assert.ok(
      !/hace hace|hace \{when\}.*hace/.test(t(k, { when: "hace 1 min" }, "es")),
    );
    assert.ok(!/hace \{when\}/.test(t(k, {}, "es")), k);
  }
});

test("plural helper picks singular only for exactly 1 (0, 1, 2) in ES and EN", async () => {
  const { tn } = await import("../../../web/i18n.js");
  for (const [lang, one, many] of [
    ["es", "1 nueva desde tu última visita", "nuevas desde tu última visita"],
    ["en", "1 new since your last visit", "new since your last visit"],
  ]) {
    assert.equal(tn("matches.new_since_visit", 1, {}, lang), one);
    assert.equal(tn("matches.new_since_visit", 0, {}, lang), `0 ${many}`);
    assert.equal(tn("matches.new_since_visit", 2, {}, lang), `2 ${many}`);
  }
  assert.equal(tn("listing.price_change", 1, {}, "es"), "1 cambio de precio");
  assert.equal(tn("listing.price_change", 0, {}, "es"), "0 cambios de precio");
  assert.equal(tn("listing.price_change", 2, {}, "en"), "2 price changes");
  assert.equal(tn("listing.price_change", 1, {}, "en"), "1 price change");
});

test("stored run summary uses singular forms for 1 in ES and EN", async () => {
  const { localizeStored } = await import("../../../web/i18n.js");
  const line = (a, b, c) =>
    `Hakim: ${a} listings checked, ${b} new, ${c} price changes`;
  assert.equal(
    localizeStored(line(1, 1, 1), "es"),
    "Hakim: 1 publicación revisada, 1 nueva, 1 cambio de precio",
  );
  assert.equal(
    localizeStored(line(0, 0, 0), "es"),
    "Hakim: 0 publicaciones revisadas, 0 nuevas, 0 cambios de precio",
  );
  assert.equal(localizeStored(line(2, 2, 2), "en"), line(2, 2, 2));
  assert.equal(
    localizeStored(line(1, 1, 1), "en"),
    "Hakim: 1 listing checked, 1 new, 1 price change",
  );
  assert.equal(
    localizeStored(line(0, 0, 0) + " (incomplete)", "en"),
    line(0, 0, 0) + " (incomplete)",
  );
});

test("stale-sync banner and robots-blocked notice have day and robots texts in ES and EN", async () => {
  const { tn } = await import("../../../web/i18n.js");
  assert.match(
    tn("freshness.stale_days", 46, { date: "15/10" }, "es"),
    /desde hace 46 días \(última vez: 15\/10\)/,
  );
  assert.match(
    tn("freshness.stale_days", 1, { date: "x" }, "es"),
    /hace 1 día \(/,
  );
  assert.match(
    tn("freshness.stale_days", 46, { date: "x" }, "en"),
    /for 46 days \(/,
  );
  assert.match(
    tn("freshness.stale_days", 1, { date: "x" }, "en"),
    /for 1 day \(/,
  );
  for (const lang of ["es", "en"]) {
    const txt = t("sites.robots_blocked", {}, lang);
    assert.match(txt, /robots\.txt/);
    assert.ok(!/reemplazo|replacement/.test(txt));
  }
  // an "ago" phrase already carries the word, so no template may add its own
  for (const k of ["run.last_seen", "matches.first_seen", "freshness.last"]) {
    assert.ok(!/hace \{when\}/.test(t(k, {}, "es")), k);
    assert.ok(!/ago/.test(t(k, {}, "en")), k);
  }
});

test("market trend: each barrio's weekly medians oldest first, weeks without one skipped (#384)", async () => {
  const { marketTable, trendSummary } = await import("../../../web/market.js");
  const week = (d, median) => ({
    week_end: `2026-11-${String(d).padStart(2, "0")}`,
    barrio: "Coghlan",
    kind: "",
    active: 18,
    usd_m2_median: median,
  });
  const [row] = marketTable(
    [week(22, 3040), week(1, 2950), week(15, null), week(8, 2960)],
    4,
    "",
  );
  assert.deepEqual(row.trend, [2950, 2960, 3040]);
  const s = trendSummary(row.trend);
  assert.equal(s.count, 3);
  assert.equal(s.changePct.toFixed(1), "3.1");
  assert.equal(trendSummary([2950]), null);
  assert.equal(trendSummary([]), null);
});
