// Negotiation facts from a listing's published price history (Issues #235, #244). Pure, no DOM.
// Only what the history says: how many cuts and raises, how much the price moved since it was
// first seen, and how long ago it last dropped. Points in another currency than the current price
// are left out (a switch from ARS to USD is no cut).

const DAY = 86400e3;

// points: [{ at: Date, price: number, currency: string }] in date order (as /price_points returns them).
export function priceSignals(points, now = new Date()) {
  const valid = points.filter((p) => p && p.at instanceof Date && Number(p.price) > 0);
  if (!valid.length) return null;
  const currency = valid[valid.length - 1].currency;
  const same = valid.filter((p) => p.currency === currency);
  let cuts = 0, raises = 0, lastCutAt = null, firstCutAt = null;
  for (let i = 1; i < same.length; i += 1) {
    if (same[i].price < same[i - 1].price) {
      cuts += 1;
      lastCutAt = same[i].at;
      if (!firstCutAt) firstCutAt = same[i].at;
    } else if (same[i].price > same[i - 1].price) {
      raises += 1;
    }
  }
  const first = same[0], last = same[same.length - 1];
  return {
    currency,
    cuts,
    raises,
    firstPrice: first.price,
    currentPrice: last.price,
    totalPct: same.length > 1 ? ((last.price - first.price) / first.price) * 100 : 0,
    daysSinceLastCut: lastCutAt ? Math.max(0, Math.floor((now - lastCutAt) / DAY)) : null,
    daysToFirstCut: firstCutAt ? Math.max(0, Math.floor((firstCutAt - first.at) / DAY)) : null,
  };
}
