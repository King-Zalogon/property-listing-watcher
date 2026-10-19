// Operations helpers for the admin Sites page and the stale-sync banner (Issue #225). Pure, no DOM.

const BLOCKS = "▁▂▃▄▅▆▇█";
const HOUR = 3600e3;
export const STALE_AFTER_HOURS = 30; // the laptop pushes about daily: past this the data may be old

// Hours since the last push and whether that is stale; null when it never pushed.
export function syncAge(lastPush, now = new Date()) {
  if (!lastPush) return null;
  const hours = Math.max(
    0,
    Math.floor((now.getTime() - new Date(lastPush).getTime()) / HOUR),
  );
  return { hours, stale: hours >= STALE_AFTER_HOURS };
}

// A text sparkline ("▂▅▇") of the values, oldest first; null values are skipped. "" with fewer than two points.
export function sparkline(values) {
  const points = values
    .filter((v) => v !== null && v !== undefined && Number.isFinite(Number(v)))
    .map(Number);
  if (points.length < 2) return "";
  const lo = Math.min(...points),
    hi = Math.max(...points);
  return points
    .map(
      (v) =>
        BLOCKS[
          hi === lo
            ? 3
            : Math.round(((v - lo) / (hi - lo)) * (BLOCKS.length - 1))
        ],
    )
    .join("");
}

// How to label a run: the badge tone and the i18n key. The outcome weighs as much as the quality verdict: a run that
// hit a parse anomaly or failed is bad whatever its (default) verdict says.
export function healthLabel(last) {
  if (last.outcome === "anomaly")
    return { tone: "bad", key: "health.outcome.anomaly" };
  if (last.outcome === "failed" || last.verdict === "failed")
    return { tone: "bad", key: "health.verdict.failed" };
  if (last.outcome === "timed_out")
    return { tone: "warn", key: "health.outcome.timed_out" };
  if (last.outcome === "incomplete")
    return { tone: "warn", key: "health.outcome.incomplete" };
  if (last.verdict === "suspect")
    return { tone: "warn", key: "health.verdict.suspect" };
  return { tone: "ok", key: "health.verdict.ok" };
}

const num = (v) =>
  v === null || v === undefined || v === "" ? null : Number(v);

// Per site name: { last, seen, price, runs } from site_run_metrics rows (any order): the latest run's verdict and
// outcome, and the last `window` runs' listing counts and price coverage, oldest first.
export function siteHealth(rows, window = 20) {
  const bySite = new Map();
  for (const r of rows || []) {
    if (!bySite.has(r.site_name)) bySite.set(r.site_name, []);
    bySite.get(r.site_name).push(r);
  }
  const out = new Map();
  for (const [name, list] of bySite) {
    list.sort(
      (a, b) =>
        new Date(a.at).getTime() - new Date(b.at).getTime() || a.id - b.id,
    );
    const recent = list.slice(-window);
    const last = recent[recent.length - 1];
    out.set(name, {
      last: {
        verdict: last.verdict,
        outcome: last.outcome,
        at: last.at,
        seen: num(last.seen),
        durationS: num(last.duration_s),
      },
      seen: recent.map((r) => num(r.seen)),
      price: recent.map((r) => num(r.price_cov)),
      runs: recent.length,
    });
  }
  return out;
}
