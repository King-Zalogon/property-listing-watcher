// The Mercado page's table (Issue #234). Pure, no DOM: the laptop computes the weekly index per barrio
// (watcher/market/index.py); this picks each barrio's latest week and its change against `back` weeks
// earlier. A median is null under 10 units, so the change is null too.

export function marketTable(rows, back = 4) {
  const byBarrio = new Map();
  for (const r of rows) {
    if (r.kind) continue;                          // "" = every home in the barrio
    if (!byBarrio.has(r.barrio)) byBarrio.set(r.barrio, []);
    byBarrio.get(r.barrio).push(r);
  }
  const out = [];
  for (const [barrio, weeks] of byBarrio) {
    weeks.sort((a, b) => new Date(b.week_end) - new Date(a.week_end));
    const latest = weeks[0];
    const then = weeks.find((w) => new Date(latest.week_end) - new Date(w.week_end) >= back * 7 * 86400e3 - 3600e3);
    const now = num(latest.usd_m2_median), before = then ? num(then.usd_m2_median) : null;
    out.push({
      barrio, weekEnd: new Date(latest.week_end), active: latest.active,
      median: now, p25: num(latest.usd_m2_p25), p75: num(latest.usd_m2_p75),
      changePct: now !== null && before ? ((now - before) / before) * 100 : null,
      newUnits: latest.new_units, removed: latest.removed,
      cutShare: num(latest.cut_share), domDays: num(latest.dom_median_days),
    });
  }
  return out.sort((a, b) => b.active - a.active || a.barrio.localeCompare(b.barrio));
}

const num = (v) => (v === null || v === undefined || v === "" ? null : Number(v));
