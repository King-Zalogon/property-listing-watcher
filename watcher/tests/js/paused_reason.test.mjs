import { test } from "node:test";
import assert from "node:assert/strict";
import { canAutoRepair, parsePausedReason } from "../../../web/paused-reason.js";

const QUALITY =
  "quality metrics: 5/8 valid, duplicates=0, coverage price/area/location/type=100%/0%/100%/100%, HTTP errors=0%, retries=0%, duration=1.0s | quality failed: 3/8 listings violate the normalized item contract (limit 10%); sample publication IDs: 2525 (missing property_type), 2526 (missing property_type)";

test("invalid listings: counts and unique fields", () => {
  assert.deepEqual(parsePausedReason(QUALITY), {
    kind: "invalid",
    bad: 3,
    total: 8,
    fields: ["property_type"],
  });
});

test("http error rate", () => {
  const r = parsePausedReason("quality failed: HTTP error rate 40% exceeds 20%");
  assert.deepEqual(r, { kind: "http", pct: 40 });
});

test("empty catalog", () => {
  assert.equal(parsePausedReason("quality failed: catalog is empty; refusing to publish or delist").kind, "empty");
});

test("robots and generic, plus repair flag", () => {
  const robots = parsePausedReason("blocked: RobotsDisallowed");
  assert.equal(robots.kind, "robots");
  assert.equal(canAutoRepair(robots), false);
  const g = parsePausedReason("0 of 24 cards had a price");
  assert.equal(g.kind, "generic");
  assert.equal(canAutoRepair(g), true);
  assert.equal(parsePausedReason(null).kind, "generic");
});
