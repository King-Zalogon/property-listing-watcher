import { test } from "node:test";
import assert from "node:assert/strict";

import {
  COST_DEFAULTS,
  allInHighUsd,
  closingCosts,
  monthlyOutlayArs,
  mortgage,
} from "../../../web/cost.js";
import { costParams } from "../../../web/cost-prefs.js";

const listing = { usd_price: 100000, expensas_ars: 150000 };

test("monthly outlay is the first instalment in pesos plus expensas, as on the Total cost card", () => {
  const card = mortgage(100000, 1000, {
    ...COST_DEFAULTS,
    expensasArs: 150000,
  });
  assert.equal(monthlyOutlayArs(listing, 1000, null), card.monthlyArs);
  assert.equal(
    monthlyOutlayArs({ usd_price: 100000 }, 1000, null),
    card.paymentArs,
  ); // no expensas: the instalment alone
  assert.equal(monthlyOutlayArs(listing, null, null), null); // no dollar rate: no pesos
  assert.equal(monthlyOutlayArs({ usd_price: null }, 1000, null), null);
});

test("all-in cost is the price plus the high end of the closing costs", () => {
  assert.equal(allInHighUsd(listing, 1000), closingCosts(100000, 1000).high);
  assert.equal(allInHighUsd(listing, 1000), 109190);
  assert.equal(allInHighUsd({ usd_price: 0 }, 1000), null);
});

test("the person's assumptions override the defaults; income is a check, not a parameter", () => {
  const p = costParams({ years: 30, tnaPct: 8, incomeArs: 2000000 });
  assert.equal(p.years, 30);
  assert.equal(p.tnaPct, 8);
  assert.equal(p.loanPct, COST_DEFAULTS.loanPct);
  assert.equal("incomeArs" in p, false);
  assert.ok(
    monthlyOutlayArs(listing, 1000, null, p) !==
      monthlyOutlayArs(listing, 1000, null),
  );
  assert.deepEqual(costParams(undefined), { ...COST_DEFAULTS });
});
