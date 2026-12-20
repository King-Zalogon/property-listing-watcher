// Compare 2-4 listings side by side (Issue #376). The selection rules and the "best in row" rule; pure except the
// two storage helpers, which keep the selection in this browser only.

export const COMPARE_MAX = 4;
const KEY = "pw-compare";

// Listing ids from "2,7,9" (or an array): integers, each once, at most COMPARE_MAX, order kept.
export function parseIds(value) {
  const parts = Array.isArray(value) ? value : String(value || "").split(",");
  const out = [];
  for (const part of parts) {
    const id = Number(String(part).trim());
    if (Number.isInteger(id) && id > 0 && !out.includes(id)) out.push(id);
    if (out.length === COMPARE_MAX) break;
  }
  return out;
}

// Add or remove one id. Adding past the limit changes nothing and says so.
export function toggleId(ids, id) {
  if (ids.includes(id))
    return { ids: ids.filter((x) => x !== id), full: false };
  if (ids.length >= COMPARE_MAX) return { ids, full: true };
  return { ids: [...ids, id], full: false };
}

/**
 * The column that holds the best value of a row, or null when fewer than two values are known or they all tie.
 * @param {(number | null | undefined)[]} values
 * @param {"low" | "high"} better
 */
export function bestIndex(values, better = "low") {
  const known = values
    .map((v, i) => [v === null || v === undefined ? NaN : Number(v), i])
    .filter(([v]) => Number.isFinite(v));
  if (known.length < 2) return null;
  const pick = better === "low" ? Math.min : Math.max;
  const best = pick(...known.map(([v]) => v));
  const winners = known.filter(([v]) => v === best);
  return winners.length === known.length || winners.length > 1
    ? null
    : winners[0][1];
}

export function loadCompare() {
  try {
    return parseIds(JSON.parse(localStorage.getItem(KEY) || "[]"));
  } catch {
    return [];
  }
}

export function saveCompare(ids) {
  try {
    localStorage.setItem(KEY, JSON.stringify(parseIds(ids)));
  } catch {
    // private window or blocked storage: the selection lasts for this page only
  }
}
