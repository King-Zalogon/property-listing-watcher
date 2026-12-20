import { test } from "node:test";
import assert from "node:assert/strict";

import {
  pointsByListing,
  priceTrend,
  sparkPath,
} from "../../../web/price-trend.js";

const p = (day, price, currency = "USD") => ({
  at: `2026-11-${String(day).padStart(2, "0")}T10:00:00Z`,
  price,
  currency,
});

test("a trend needs two prices; one price is no trend", () => {
  assert.equal(priceTrend([]), null);
  assert.equal(priceTrend([p(1, 100000)]), null);
  const trend = priceTrend([p(9, 78500), p(1, 84000), p(5, 82000)]); // unsorted in, oldest first out
  assert.deepEqual(trend.values, [84000, 82000, 78500]);
  assert.equal(trend.count, 3);
  assert.equal(trend.changePct.toFixed(1), "-6.5");
});

test("only the trailing run in the latest currency counts", () => {
  const trend = priceTrend([
    p(1, 150000000, "ARS"),
    p(3, 110000),
    p(8, 105000),
  ]);
  assert.deepEqual(trend.values, [110000, 105000]);
  assert.equal(trend.currency, "USD");
  assert.equal(priceTrend([p(1, 150000000, "ARS"), p(3, 110000)]), null);
  assert.equal(priceTrend([p(1, 0), p(2, "x"), p(3, 90000)]), null); // unusable prices are skipped
});

test("the sparkline path spans the box, highest price at the top", () => {
  assert.equal(sparkPath([100, 90, 80], 64, 18, 2), "M2 2 L32 9 L62 16");
  assert.equal(sparkPath([5, 5]), "M2 9 L62 9"); // flat: the middle line
  assert.equal(sparkPath([1]), "");
});

test("price points are grouped per listing, order kept", () => {
  const rows = [
    { listing_id: 2, at: "a", price: 1 },
    { listing_id: 3, at: "a", price: 5 },
    { listing_id: 2, at: "b", price: 2 },
  ];
  const by = pointsByListing(rows);
  assert.deepEqual(
    by.get(2).map((r) => r.at),
    ["a", "b"],
  );
  assert.equal(by.get(3).length, 1);
  assert.equal(pointsByListing(null).size, 0);
});
