import { test } from "node:test";
import assert from "node:assert/strict";

import {
  MIN_LABELS,
  auc,
  buildRanking,
  fit,
  labelOf,
  reasons,
  score,
} from "../../../web/ranking.js";

test("a decision is a label: dismissed = not for me; a note, or seen and kept = for me", () => {
  assert.equal(
    labelOf({ dismissed_at: "2026-12-01", seen: true, note: "x" }),
    0,
  );
  assert.equal(labelOf({ seen: true }), 1);
  assert.equal(labelOf({ note: "llamar" }), 1);
  assert.equal(labelOf({ note: "  " }), null);
  assert.equal(labelOf({}), null);
  assert.equal(labelOf(null), null);
});

test("AUC: 1 when every 'for me' outranks every 'not for me', 0.5 for ties, null without both", () => {
  assert.equal(auc([0.9, 0.8, 0.1], [1, 1, 0]), 1);
  assert.equal(auc([0.5, 0.5], [1, 0]), 0.5);
  assert.equal(auc([0.2, 0.9], [1, 0]), 0);
  assert.equal(auc([0.3], [1]), null);
});

// A person who keeps the ones with a balcony that are cheap for their barrio and dismisses the rest.
function world(n) {
  const rows = [];
  for (let i = 0; i < n; i++) {
    const balcony = i % 2 === 0;
    const cheap = i % 3 !== 0;
    rows.push({
      id: i,
      neighborhood: i % 4 === 0 ? "Coghlan" : "Villa Urquiza",
      vs_area_pct: cheap ? -10 - (i % 5) : 8 + (i % 5),
      usd_price: 70000 + (i % 7) * 3000,
      m2: 45 + (i % 9),
      balcony,
      triage: {
        updated_at: new Date(Date.UTC(2026, 10, 1) + i * 3600e3).toISOString(),
        ...(balcony && cheap
          ? { seen: true }
          : { dismissed_at: "2026-12-01T00:00:00Z" }),
      },
    });
  }
  return rows;
}

test("the model learns the person's taste and explains a score with the facts that raised it", () => {
  const rows = world(80);
  const model = fit(
    rows,
    rows.map((r) => labelOf(r.triage)),
  );
  const liked = {
    neighborhood: "Villa Urquiza",
    vs_area_pct: -14,
    usd_price: 76000,
    m2: 50,
    balcony: true,
  };
  const not = {
    neighborhood: "Villa Urquiza",
    vs_area_pct: 12,
    usd_price: 76000,
    m2: 50,
    balcony: false,
  };
  assert.ok(score(model, liked) > 0.7 && score(model, not) < 0.3);
  const why = reasons(model, liked).map((r) => `${r.key}.${r.direction}`);
  assert.ok(
    why.includes("vs_area.low") && why.includes("balcony.high"),
    why.join(","),
  );
  assert.ok(reasons(model, liked).length <= 3);
});

test("the ranking waits for enough decisions of both kinds, then reports a time-split AUC", () => {
  const few = world(MIN_LABELS - 1);
  const notYet = buildRanking(few, (m) => m.triage);
  assert.equal(notYet.ready, false);
  assert.equal(notYet.need, 1);
  const oneSided = world(60).map((r) => ({ ...r, triage: { seen: true } }));
  assert.equal(buildRanking(oneSided, (m) => m.triage).need, 10); // no "not for me" yet
  const ready = buildRanking(world(80), (m) => m.triage);
  assert.equal(ready.ready, true);
  assert.equal(ready.labels, 80);
  assert.ok(ready.auc > 0.9, String(ready.auc));
  assert.equal(typeof ready.score({}), "number"); // a listing without facts still gets a score
});

test("undecided listings are scored, not learned from", () => {
  const rows = [
    ...world(60),
    { id: 999, vs_area_pct: -12, balcony: true, triage: null },
  ];
  const ranking = buildRanking(rows, (m) => m.triage);
  assert.equal(ranking.labels, 60);
  assert.ok(ranking.score(rows[60]) > 0.5);
});
