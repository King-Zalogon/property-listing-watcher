// A personal ranking learned from the person's own decisions on Matches (Issue #238). Pure, no DOM, all in the
// browser: nothing is stored or sent. A dismissed listing is "not for me"; one with a note, or seen and kept, is
// "for me". A small L2-regularised logistic regression over the listing's facts, so every score comes with the
// facts that pushed it up. It only switches on with enough decisions of both kinds; before that, nothing changes.

export const MIN_LABELS = 50;
export const MIN_PER_CLASS = 10;
const ITERATIONS = 400;
const RATE = 0.2;
const L2 = 0.5;
const TEST_SHARE = 0.2;

const num = (v) =>
  v === null || v === undefined || v === "" || !Number.isFinite(Number(v))
    ? null
    : Number(v);
const flag = (v) => (v === true ? 1 : v === false ? 0 : null);

// The facts the model may use. Each key has two i18n reasons: rank.reason.<key>.high / .low.
export const FEATURES = [
  ["vs_area", (m) => num(m.vs_area_pct)],
  ["price", (m) => num(m.usd_price)],
  ["cost_m2", (m) => num(m.cost_per_m2)],
  ["m2", (m) => num(m.m2)],
  ["rooms", (m) => num(m.rooms)],
  ["subte", (m) => num(m.subte_m)],
  ["park", (m) => num(m.park_m)],
  ["expensas", (m) => num(m.expensas_ars)],
  ["age", (m) => num(m.age_years)],
  ["balcony", (m) => flag(m.balcony)],
  ["garage", (m) => flag(m.garage)],
  ["terrace", (m) => flag(m.terrace)],
];

/** 1 = for me, 0 = not for me, null = no decision yet. `triage` is the person's own row. */
export function labelOf(triage) {
  if (!triage) return null;
  if (triage.dismissed_at) return 0;
  if ((triage.note || "").trim() || triage.seen) return 1;
  return null;
}

// Feature columns for a set of listings: the fixed facts plus one column per barrio with 3+ decisions.
function columns(rows) {
  const counts = new Map();
  for (const m of rows)
    if (m.neighborhood)
      counts.set(m.neighborhood, (counts.get(m.neighborhood) || 0) + 1);
  const barrios = [...counts]
    .filter(([, n]) => n >= 3)
    .map(([b]) => b)
    .sort();
  return [
    ...FEATURES.map(([key, get]) => ({ key, get })),
    ...barrios.map((b) => ({
      key: "barrio",
      barrio: b,
      get: (m) => (m.neighborhood ? (m.neighborhood === b ? 1 : 0) : null),
    })),
  ];
}

// Standardise each column over the training rows; a missing value is the mean (contributes nothing).
function scaler(rows, cols) {
  return cols.map((c) => {
    const values = rows.map(c.get).filter((v) => v !== null);
    const mean = values.length
      ? values.reduce((a, b) => a + b, 0) / values.length
      : 0;
    const variance = values.length
      ? values.reduce((a, v) => a + (v - mean) ** 2, 0) / values.length
      : 0;
    return { mean, sd: Math.sqrt(variance) || 1 };
  });
}

const vector = (m, cols, scale) =>
  cols.map((c, i) => {
    const v = c.get(m);
    return v === null ? 0 : (v - scale[i].mean) / scale[i].sd;
  });

const sigmoid = (z) => 1 / (1 + Math.exp(-z));

/** Fit a logistic regression on `rows` with `labels` (0/1). Deterministic: zero start, full-batch steps. */
export function fit(rows, labels) {
  const cols = columns(rows);
  const scale = scaler(rows, cols);
  const X = rows.map((m) => vector(m, cols, scale));
  const w = new Array(cols.length).fill(0);
  let b = 0;
  const n = rows.length;
  for (let it = 0; it < ITERATIONS; it++) {
    const gw = new Array(cols.length).fill(0);
    let gb = 0;
    for (let i = 0; i < n; i++) {
      const p = sigmoid(b + X[i].reduce((s, x, j) => s + x * w[j], 0));
      const err = p - labels[i];
      gb += err;
      for (let j = 0; j < w.length; j++) gw[j] += err * X[i][j];
    }
    b -= (RATE * gb) / n;
    for (let j = 0; j < w.length; j++)
      w[j] -= RATE * (gw[j] / n + (L2 * w[j]) / n);
  }
  return { cols, scale, w, b };
}

export function score(model, m) {
  const x = vector(m, model.cols, model.scale);
  return sigmoid(model.b + x.reduce((s, v, j) => s + v * model.w[j], 0));
}

/** The facts that raised this listing's score most: up to `limit` of { key, direction, barrio }. */
export function reasons(model, m, limit = 3) {
  const x = vector(m, model.cols, model.scale);
  return model.cols
    .map((c, j) => ({ c, x: x[j], contribution: x[j] * model.w[j] }))
    .filter((r) => r.contribution > 0.05 && r.x !== 0)
    .sort((a, b) => b.contribution - a.contribution)
    .slice(0, limit)
    .map(({ c, x }) =>
      c.key === "barrio"
        ? { key: "barrio", direction: x > 0 ? "high" : "low", barrio: c.barrio }
        : { key: c.key, direction: x > 0 ? "high" : "low" },
    );
}

/** Area under the ROC curve: how often a "for me" listing outranks a "not for me" one. null without both. */
export function auc(scores, labels) {
  const pos = scores.filter((_, i) => labels[i] === 1);
  const neg = scores.filter((_, i) => labels[i] === 0);
  if (!pos.length || !neg.length) return null;
  let wins = 0;
  for (const p of pos)
    for (const q of neg) wins += p > q ? 1 : p === q ? 0.5 : 0;
  return wins / (pos.length * neg.length);
}

/**
 * Everything the Matches page needs. `rows` are the person's matches (dismissed ones too); `triageOf` reads the
 * person's own decision. Not ready: { ready: false, labels, need }. Ready: { ready: true, labels, auc, score(m),
 * reasons(m) }, the model trained on every decision; the AUC comes from training on the older 80% (by the time of
 * the decision) and testing on the newest 20%.
 */
export function buildRanking(rows, triageOf) {
  const labeled = rows
    .map((m) => ({
      m,
      label: labelOf(triageOf(m)),
      at: triageOf(m)?.updated_at,
    }))
    .filter((r) => r.label !== null);
  const pos = labeled.filter((r) => r.label === 1).length;
  const negs = labeled.length - pos;
  const need = Math.max(
    MIN_LABELS - labeled.length,
    MIN_PER_CLASS - pos,
    MIN_PER_CLASS - negs,
    0,
  );
  if (need > 0) return { ready: false, labels: labeled.length, need };
  labeled.sort(
    (a, b) => new Date(a.at || 0).getTime() - new Date(b.at || 0).getTime(),
  );
  const cut = Math.floor(labeled.length * (1 - TEST_SHARE));
  const train = labeled.slice(0, cut),
    test = labeled.slice(cut);
  const trial = fit(
    train.map((r) => r.m),
    train.map((r) => r.label),
  );
  const holdout = auc(
    test.map((r) => score(trial, r.m)),
    test.map((r) => r.label),
  );
  const model = fit(
    labeled.map((r) => r.m),
    labeled.map((r) => r.label),
  );
  return {
    ready: true,
    labels: labeled.length,
    auc: holdout,
    score: (m) => score(model, m),
    reasons: (m) => reasons(model, m),
  };
}
