import { test } from "node:test";
import assert from "node:assert/strict";

import {
  isOpenRun,
  nextRunAt,
  runBlock,
  runErrorMessage,
} from "../../../web/run-request.js";
import { DICT, LANGS, loadLang } from "../../../web/i18n.js";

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
