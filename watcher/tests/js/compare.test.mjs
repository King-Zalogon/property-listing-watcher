import { test } from "node:test";
import assert from "node:assert/strict";

import {
  COMPARE_MAX,
  bestIndex,
  parseIds,
  toggleId,
} from "../../../web/compare.js";

test("ids: integers, each once, at most four, order kept", () => {
  assert.deepEqual(parseIds("2, 7,x,7,-1,0,9"), [2, 7, 9]);
  assert.deepEqual(parseIds([5, "6", 6]), [5, 6]);
  assert.deepEqual(parseIds("1,2,3,4,5,6"), [1, 2, 3, 4]);
  assert.deepEqual(parseIds(null), []);
  assert.equal(COMPARE_MAX, 4);
});

test("toggling adds, removes, and refuses a fifth", () => {
  assert.deepEqual(toggleId([2], 7), { ids: [2, 7], full: false });
  assert.deepEqual(toggleId([2, 7], 2), { ids: [7], full: false });
  assert.deepEqual(toggleId([1, 2, 3, 4], 5), {
    ids: [1, 2, 3, 4],
    full: true,
  });
});

test("the best value of a row: lowest or highest, none on a tie or with one value", () => {
  assert.equal(bestIndex([100, 80, 90]), 1);
  assert.equal(bestIndex([40, 55, null], "high"), 1);
  assert.equal(bestIndex([80, 80, 90]), null); // two share the best: no winner
  assert.equal(bestIndex([80, 80]), null);
  assert.equal(bestIndex([80, null, undefined]), null); // only one known
  assert.equal(bestIndex(["120", "95"]), 1); // the cloud sends numerics as strings
});
