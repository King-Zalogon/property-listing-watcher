/** Parse a hash without reading global browser state (also used by Node tests). */
export function parseLocationHash(hash = "") {
  const raw = hash.replace(/^#/, "") || "/";
  const [path, query = ""] = raw.split("?");
  return { path, params: new URLSearchParams(query) };
}

export const VISIT_GAP_MS = 30 * 60 * 1000;
export const VISIT_WRITE_EVERY_MS = 60 * 1000;
/**
 * @param {{last_visit_at?: string, previous_visit_at?: string} | null} state
 * @param {number} now
 * @returns {{baseline: Date | null, patch: {last_visit_at: string, previous_visit_at?: string | null} | null}}
 */
export function visitTransition(state, now) {
  const last = state?.last_visit_at
    ? new Date(state.last_visit_at).getTime()
    : null;
  let baseline = state?.previous_visit_at
    ? new Date(state.previous_visit_at).getTime()
    : null;
  let patch = null;
  if (last === null || now - last > VISIT_GAP_MS) {
    baseline = last;
    patch = {
      previous_visit_at: last === null ? null : new Date(last).toISOString(),
      last_visit_at: new Date(now).toISOString(),
    };
  } else if (now - last > VISIT_WRITE_EVERY_MS) {
    patch = { last_visit_at: new Date(now).toISOString() };
  }
  return { baseline: baseline === null ? null : new Date(baseline), patch };
}

// A listing page offers "back to the list" with the filters, sort and scroll the reader left.
// Only the two list routes are remembered, so a stale or forged value cannot point elsewhere.
const LIST_PATHS = new Set(["/", "/all", "/map"]);
export function rememberableList(hash = "") {
  const { path } = parseLocationHash(hash);
  return LIST_PATHS.has(path) ? `#${hash.replace(/^#/, "") || "/"}` : null;
}

/** Listing ids (in on-screen order, no repeats) from the hrefs of listing links on a list page. */
export function listingIdsFromHrefs(hrefs) {
  const ids = [];
  for (const href of hrefs) {
    const m = /^#\/listing\/([^/?#]+)/.exec(href || "");
    if (m && !ids.includes(m[1])) ids.push(m[1]);
  }
  return ids;
}

/** Previous/next listing around `id` in the list it was opened from (null at the ends or when unknown). */
export function listingNeighbors(ids, id) {
  const i = Array.isArray(ids) ? ids.indexOf(String(id)) : -1;
  if (i < 0) return null;
  return {
    prev: i > 0 ? ids[i - 1] : null,
    next: i < ids.length - 1 ? ids[i + 1] : null,
    index: i + 1,
    total: ids.length,
  };
}
