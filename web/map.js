// The Map page's pure parts (Issue #227). No DOM, no Leaflet: which listings can be drawn, what colour band each
// falls in, and the box that fits them. The valuation verdict follows the rule the cards use (app.js dealPosition):
// under the model's interval is "below", over it "above"; flags-only listings are "below" when under the floor.

// The colours are paired with words in the popup and the legend: the map never relies on colour alone.
export const VERDICT_COLORS = {
  below: "#2e7d32",
  above: "#c62828",
  inside: "#546e7a",
  none: "#78909c",
};
/** @type {[number, number]} */
export const BUENOS_AIRES = [-34.6037, -58.3816];

const valid = (lat, lon) =>
  Number.isFinite(lat) &&
  Number.isFinite(lon) &&
  lat >= -90 &&
  lat <= 90 &&
  lon >= -180 &&
  lon <= 180 &&
  !(lat === 0 && lon === 0);

// Rows with a usable point, numbers coerced (PostgREST sends floats, but be strict about strings).
export function locatedRows(rows) {
  const out = [];
  for (const r of rows || []) {
    const lat = Number(r.lat),
      lon = Number(r.lon);
    if (
      r.lat === null ||
      r.lon === null ||
      r.lat === undefined ||
      r.lon === undefined ||
      !valid(lat, lon)
    )
      continue;
    out.push({ ...r, lat, lon });
  }
  return out;
}

export function verdictOf(row) {
  const price = Number(row.usd_price);
  if (!(price > 0)) return "none";
  const low = row.estimate_low_usd,
    high = row.estimate_high_usd;
  if (row.estimate_usd == null && low != null)
    return price < Number(low) ? "below" : "none"; // flags only
  if (row.estimate_usd == null) return "none";
  if (price < Number(low)) return "below";
  if (price > Number(high)) return "above";
  return "inside";
}

// [[south, west], [north, east]] around the points, or null with none.
/** @returns {[[number, number], [number, number]] | null} */
export function boundsOf(rows) {
  if (!rows.length) return null;
  let s = Infinity,
    w = Infinity,
    n = -Infinity,
    e = -Infinity;
  for (const r of rows) {
    s = Math.min(s, r.lat);
    n = Math.max(n, r.lat);
    w = Math.min(w, r.lon);
    e = Math.max(e, r.lon);
  }
  return [
    [s, w],
    [n, e],
  ];
}

// How many rows fall in each verdict band, for the legend.
export function verdictCounts(rows) {
  const counts = { below: 0, above: 0, inside: 0, none: 0 };
  for (const r of rows) counts[verdictOf(r)] += 1;
  return counts;
}
