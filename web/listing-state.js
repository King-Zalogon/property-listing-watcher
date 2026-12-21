// ---- matches ----------------------------------------------------------------------

// key -> [label, ascending value fn (null = missing), default direction]. Mirrors
// watcher/services/matching.py SORTS; missing values sort last in both directions.
export const sortText = (v) =>
  (v || "")
    .trim()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase() || null;

export const sortNum = (v) =>
  v === null || v === undefined || v === "" || Number.isNaN(Number(v))
    ? null
    : Number(v);

export const SORTS = {
  cost_m2: ["sort.cost_m2", (m) => sortNum(m.cost_per_m2), "asc"],
  price: ["sort.price", (m) => sortNum(m.usd_price), "asc"],
  newest: [
    "sort.newest",
    (m) => (m.first_seen ? new Date(m.first_seen).getTime() : null),
    "desc",
  ],
  vs_area: ["sort.vs_area", (m) => sortNum(m.vs_area_pct), "asc"],
  m2: ["sort.m2", (m) => sortNum(m.m2), "desc"],
  rooms: ["sort.rooms", (m) => sortNum(m.rooms), "asc"],
  neighborhood: ["sort.neighborhood", (m) => sortText(m.neighborhood), "asc"],
  address: ["sort.address", (m) => sortText(m.address_block), "asc"],
  site: ["sort.site", (m) => sortText(m.site && m.site.name), "asc"],
  // The personal ranking (Issue #238): Matches sets `affinity` on each row when the model is ready.
  affinity: ["sort.affinity", (m) => sortNum(m.affinity), "desc"],
};

// Sorts that exist only in the viewer (no Python twin to keep in parity): "For you" is learned in the browser.
export const VIEWER_ONLY_SORTS = ["affinity"];

export function sortRows(rows, sort, dir) {
  const [, value] = SORTS[sort];
  const sign = dir === "desc" ? -1 : 1;
  const keyed = rows.map((r) => [value(r), r]);
  const present = keyed
    .filter(([v]) => v !== null)
    .sort(
      ([a], [b]) => sign * (typeof a === "string" ? a.localeCompare(b) : a - b),
    );
  return [...present, ...keyed.filter(([v]) => v === null)].map(([, r]) => r);
}

export const HIDE_SEEN_KEY = "pw.hideSeen";

export function loadHideSeen() {
  try {
    return localStorage.getItem(HIDE_SEEN_KEY) === "1";
  } catch {
    return false;
  }
}

export function saveHideSeen(on) {
  try {
    localStorage.setItem(HIDE_SEEN_KEY, on ? "1" : "0");
  } catch {
    /* storage blocked: stay per-URL */
  }
}

// Listings of one Property (the same flat on several sites, Issue #232) become one card. The lead is
// fixed whatever the sort (the cheapest, then the earliest seen) so a card keeps its title and its place
// is the lead's; the others are listed under "Also at".
export const leadOrder = (a, b) =>
  (sortNum(a.usd_price) ?? Infinity) - (sortNum(b.usd_price) ?? Infinity) ||
  new Date(a.first_seen).getTime() - new Date(b.first_seen).getTime() ||
  a.id - b.id;

export function groupByProperty(rows) {
  const groups = [];
  const byProperty = new Map();
  for (const r of rows) {
    const key = r.property_id;
    const known =
      key !== null && key !== undefined ? byProperty.get(key) : undefined;
    if (known) {
      known.push(r);
      continue;
    }
    const members = [r];
    groups.push(members);
    if (key !== null && key !== undefined) byProperty.set(key, members);
  }
  return groups.map((members) => {
    const [lead, ...others] = [...members].sort(leadOrder);
    return { lead, others };
  });
}

export function propertyCards(rows, sort, dir) {
  const groups = new Map(groupByProperty(rows).map((g) => [g.lead, g]));
  return sortRows([...groups.keys()], sort, dir).map((lead) =>
    groups.get(lead),
  );
}
