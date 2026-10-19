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
