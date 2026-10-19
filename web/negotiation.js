// Negotiation facts from a listing's published price history (Issues #235, #244). Pure, no DOM.
// Only what the history says: how many cuts and raises, how much the price moved since it was
// first seen, and how long ago it last dropped. Points in another currency than the current price
// are left out (a switch from ARS to USD is no cut).

const DAY = 86400e3;

// points: [{ at: Date, price: number, currency: string }] in date order (as /price_points returns them).
export function priceSignals(points, now = new Date()) {
  const valid = points.filter(
    (p) => p && p.at instanceof Date && Number(p.price) > 0,
  );
  if (!valid.length) return null;
  const currency = valid[valid.length - 1].currency;
  const same = valid.filter((p) => p.currency === currency);
  let cuts = 0,
    raises = 0,
    lastCutAt = null,
    firstCutAt = null;
  for (let i = 1; i < same.length; i += 1) {
    if (same[i].price < same[i - 1].price) {
      cuts += 1;
      lastCutAt = same[i].at;
      if (!firstCutAt) firstCutAt = same[i].at;
    } else if (same[i].price > same[i - 1].price) {
      raises += 1;
    }
  }
  const first = same[0],
    last = same[same.length - 1];
  return {
    currency,
    cuts,
    raises,
    firstPrice: first.price,
    currentPrice: last.price,
    totalPct:
      same.length > 1 ? ((last.price - first.price) / first.price) * 100 : 0,
    daysSinceLastCut: lastCutAt
      ? Math.max(0, Math.floor((now.getTime() - lastCutAt.getTime()) / DAY))
      : null,
    daysToFirstCut: firstCutAt
      ? Math.max(
          0,
          Math.floor((firstCutAt.getTime() - first.at.getTime()) / DAY),
        )
      : null,
  };
}

// How this listing's agency usually behaves on price (Issue #235). `row` is its agency_behavior row from the cloud
// (the laptop only computes it for agencies with at least 10 listings up for two weeks). Numbers come back as
// strings from PostgREST; the medians are null under 5 cut listings.
export function agencyFacts(row) {
  if (!row) return null;
  const num = (v) =>
    v === null || v === undefined || v === "" ? null : Number(v);
  const listings = num(row.listings),
    share = num(row.cut_share);
  if (!listings || share === null) return null;
  return {
    agency: row.agency,
    listings,
    cutPct: Math.round(share * 100),
    firstCutDays:
      num(row.first_cut_days_median) === null
        ? null
        : Math.round(num(row.first_cut_days_median)),
    movePct: num(row.total_move_pct_median),
  };
}

// Where the asking USD/m2 sits among the barrio's units this week: `row` is the barrio's latest market_index row
// (kind ""), whose quartiles exist only with at least 10 units. Asking prices, not closing prices.
export function marketPosition(listing, row) {
  const price = Number(listing && listing.cost_per_m2);
  const q1 = row ? Number(row.usd_m2_p25) : NaN,
    med = row ? Number(row.usd_m2_median) : NaN;
  const q3 = row ? Number(row.usd_m2_p75) : NaN;
  if (!(price > 0) || ![q1, med, q3].every((v) => Number.isFinite(v) && v > 0))
    return null;
  const band =
    price < q1
      ? "below_q1"
      : price < med
        ? "q1_median"
        : price <= q3
          ? "median_q3"
          : "above_q3";
  return { band, barrio: row.barrio, units: Number(row.active), median: med };
}
