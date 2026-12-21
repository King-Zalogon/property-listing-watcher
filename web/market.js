// The Mercado page's table (Issue #234). Pure, no DOM: the laptop computes the weekly index per barrio
// (watcher/market/index.py); this picks each barrio's latest week and its change against `back` weeks
// earlier. A median is null under 10 units, so the change is null too.

// The words for a barrio's median path ("8 weeks, -3.3%"), or null under two medians (Issue #384).
export function trendSummary(values) {
  if (!values || values.length < 2) return null;
  const first = values[0],
    last = values[values.length - 1];
  return { count: values.length, changePct: ((last - first) / first) * 100 };
}

export function marketTable(rows, back = 4, kind = "") {
  const byBarrio = new Map();
  for (const r of rows) {
    if (r.kind !== kind) continue; // "" = every home in the barrio; "rooms:2" = a room band
    if (!byBarrio.has(r.barrio)) byBarrio.set(r.barrio, []);
    byBarrio.get(r.barrio).push(r);
  }
  const out = [];
  for (const [barrio, weeks] of byBarrio) {
    weeks.sort(
      (a, b) => new Date(b.week_end).getTime() - new Date(a.week_end).getTime(),
    );
    const latest = weeks[0];
    const then = weeks.find(
      (w) =>
        new Date(latest.week_end).getTime() - new Date(w.week_end).getTime() >=
        back * 7 * 86400e3 - 3600e3,
    );
    const now = num(latest.usd_m2_median),
      before = then ? num(then.usd_m2_median) : null;
    out.push({
      barrio,
      weekEnd: new Date(latest.week_end),
      active: latest.active,
      median: now,
      p25: num(latest.usd_m2_p25),
      p75: num(latest.usd_m2_p75),
      changePct:
        now !== null && before ? ((now - before) / before) * 100 : null,
      newUnits: latest.new_units,
      removed: latest.removed,
      cutShare: num(latest.cut_share),
      cutMedianPct: num(latest.cut_median_pct),
      domDays: num(latest.dom_median_days),
      // The path of the weekly median, oldest first; weeks without one (under the minimum of units) are skipped.
      trend: weeks
        .map((w) => num(w.usd_m2_median))
        .filter((v) => v !== null)
        .reverse(),
    });
  }
  return out.sort(
    (a, b) => b.active - a.active || a.barrio.localeCompare(b.barrio),
  );
}

const num = (v) =>
  v === null || v === undefined || v === "" ? null : Number(v);

// The listing's "comparables" (Issue #234): live units in the same barrio with the same room count and a surface
// within 20%, each unit once (the lowest USD/m2 among the listings of one Property). `rows` are listings rows with
// cost_per_m2 and property_id; the listing itself is left out. Under MIN_COMPARABLES there is no verdict.
export const MIN_COMPARABLES = 5;

export function comparableStats(listing, rows) {
  const price = Number(listing && listing.cost_per_m2);
  if (!(price > 0)) return null;
  const units = new Map();
  for (const r of rows || []) {
    if (
      r.id === listing.id ||
      (listing.property_id && r.property_id === listing.property_id)
    )
      continue;
    const cost = Number(r.cost_per_m2);
    if (!(cost > 0)) continue;
    const key = r.property_id ? `p${r.property_id}` : `l${r.id}`;
    if (!units.has(key) || cost < units.get(key)) units.set(key, cost);
  }
  const costs = [...units.values()].sort((a, b) => a - b);
  if (costs.length < MIN_COMPARABLES)
    return { count: costs.length, enough: false };
  const mid = costs.length >> 1;
  const median =
    costs.length % 2 ? costs[mid] : (costs[mid - 1] + costs[mid]) / 2;
  return {
    count: costs.length,
    enough: true,
    median,
    cheaperThan: costs.filter((c) => c > price).length,
  };
}
