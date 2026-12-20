// A listing's price history as a card sparkline (Issue #373). Pure, no DOM.

/**
 * The trend of a listing's asking price, oldest first: only the trailing run in its latest currency (a switch from
 * ARS to USD is not a move). null with fewer than two points, so a card without changes shows nothing.
 * @param {{ at: string | Date, price: number | string, currency: string }[]} points
 */
export function priceTrend(points) {
  const rows = (points || [])
    .map((p) => ({
      at: new Date(p.at).getTime(),
      price: Number(p.price),
      currency: p.currency || "",
    }))
    .filter((p) => Number.isFinite(p.at) && p.price > 0)
    .sort((a, b) => a.at - b.at);
  if (!rows.length) return null;
  const currency = rows[rows.length - 1].currency;
  let start = rows.length - 1;
  while (start > 0 && rows[start - 1].currency === currency) start--;
  const values = rows.slice(start).map((p) => p.price);
  if (values.length < 2) return null;
  const first = values[0],
    last = values[values.length - 1];
  return {
    values,
    currency,
    count: values.length,
    changePct: ((last - first) / first) * 100,
  };
}

/**
 * An SVG path through ``values`` in a ``width`` x ``height`` box with ``pad`` inside, oldest on the left, highest
 * price at the top. Evenly spaced points: a card has no room for a time axis, the listing page has one.
 * @param {number[]} values
 */
export function sparkPath(values, width = 64, height = 18, pad = 2) {
  if (!values || values.length < 2) return "";
  const lo = Math.min(...values),
    hi = Math.max(...values);
  const x = (i) => pad + (i * (width - 2 * pad)) / (values.length - 1);
  const y = (v) =>
    hi === lo ? height / 2 : pad + ((hi - v) * (height - 2 * pad)) / (hi - lo);
  const r = (n) => Math.round(n * 10) / 10;
  return values
    .map((v, i) => `${i ? "L" : "M"}${r(x(i))} ${r(y(v))}`)
    .join(" ");
}

// Group price-point rows by listing id, for one request covering a page of cards.
export function pointsByListing(rows) {
  const out = new Map();
  for (const p of rows || []) {
    if (!out.has(p.listing_id)) out.set(p.listing_id, []);
    out.get(p.listing_id).push(p);
  }
  return out;
}
