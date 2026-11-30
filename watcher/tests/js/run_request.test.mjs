import { test } from "node:test";
import assert from "node:assert/strict";

import {
  isOpenRun,
  laptopState,
  nextRunAt,
  runBlock,
  runErrorMessage,
} from "../../../web/run-request.js";
import { DICT, LANGS, loadLang, localizeStored } from "../../../web/i18n.js";

await Promise.all(LANGS.map(loadLang));

const NOW = Date.parse("2026-01-01T12:00:00Z");
const minutesAgo = (m) => new Date(NOW - m * 60000).toISOString();

test("an open request blocks a new one", () => {
  for (const status of ["pending", "running"]) {
    assert.equal(isOpenRun({ status }), true);
    assert.equal(
      runBlock({ status, requested_at: minutesAgo(60) }, null, NOW),
      "open",
    );
  }
  assert.equal(isOpenRun(null), false);
});

test("a run asked for or finished less than 5 minutes ago blocks, an older one does not", () => {
  const done = (requested, finished) => ({
    status: "done",
    requested_at: minutesAgo(requested),
    finished_at: minutesAgo(finished),
  });
  assert.equal(runBlock(done(30, 2), null, NOW), "too_soon");
  assert.equal(runBlock(done(30, 6), null, NOW), null);
  assert.equal(runBlock(null, null, NOW), null);
});

test("a cancelled request still counts towards the gap", () => {
  const old = {
    status: "done",
    requested_at: minutesAgo(60),
    finished_at: minutesAgo(50),
  };
  assert.equal(runBlock(old, minutesAgo(1), NOW), "too_soon");
  assert.equal(nextRunAt(old, minutesAgo(1), NOW).getTime(), NOW + 4 * 60000);
});

test("refusals map to the right message", () => {
  assert.deepEqual(runErrorMessage({ status: 409, message: "x" }), [
    "run.already_open",
    {},
  ]);
  assert.deepEqual(
    runErrorMessage({ message: "run requested less than 5 minutes ago" }),
    ["run.too_soon", {}],
  );
  assert.equal(
    runErrorMessage({ message: "boom" })[0],
    "run.could_not_request",
  );
  for (const key of [
    "run.already_open",
    "run.too_soon",
    "run.could_not_request",
    "run.request",
  ])
    assert.ok(DICT.es[key] && DICT.en[key], key);
});

test("laptop state: a quiet poll with a recent push means the poll task is down (Issue #362)", () => {
  assert.equal(laptopState(null, minutesAgo(1), NOW), "never");
  assert.equal(laptopState(minutesAgo(5), minutesAgo(1), NOW), "ok");
  assert.equal(laptopState(minutesAgo(20), null, NOW), "ok");
  // 47 days without a check-in, a push a minute ago: the screenshot the owner sent.
  assert.equal(
    laptopState(minutesAgo(47 * 1440), minutesAgo(1), NOW),
    "poller_down",
  );
  // Quiet poll and quiet push: the laptop is off or asleep.
  assert.equal(
    laptopState(minutesAgo(3 * 1440), minutesAgo(2 * 1440), NOW),
    "asleep",
  );
  assert.equal(laptopState(minutesAgo(60), null, NOW), "asleep");
  // The push came with the last check-in (a run the poller started): not evidence of a dead poll task.
  assert.equal(laptopState(minutesAgo(60), minutesAgo(50), NOW), "asleep");
});

test("a request covered by a scheduled run reads in both languages", () => {
  const stored =
    "Covered by a scheduled run. | Hakim: 40 listings checked, 2 new, 1 price changes";
  assert.match(
    localizeStored(stored, "es"),
    /^Hecha por una corrida programada\. \| Hakim: 40/,
  );
  assert.match(
    localizeStored(stored, "en"),
    /^Covered by a scheduled run\. \| Hakim: 40/,
  );
});
