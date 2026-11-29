import { test } from "node:test";
import assert from "node:assert/strict";

import { shouldOpenCard } from "../../../web/card-click.js";

// a stand-in for an element: closest() answers true when the selector list names its tag
const node = (tag) => ({
  closest: (selector) =>
    selector.split(",").some((s) => s.trim() === tag) ? {} : null,
});

test("a plain click on card text opens the listing", () => {
  assert.equal(shouldOpenCard({ target: node("div") }), true);
});

test("links, buttons and form controls keep their own behaviour", () => {
  for (const tag of ["a", "button", "input", "label", "summary", "select"])
    assert.equal(shouldOpenCard({ target: node(tag) }), false, tag);
});

test("a text selection, a modified or non-primary click does not navigate", () => {
  assert.equal(shouldOpenCard({ target: node("div") }, "some text"), false);
  assert.equal(shouldOpenCard({ target: node("div"), ctrlKey: true }), false);
  assert.equal(shouldOpenCard({ target: node("div"), metaKey: true }), false);
  assert.equal(shouldOpenCard({ target: node("div"), button: 1 }), false);
  assert.equal(
    shouldOpenCard({ target: node("div"), defaultPrevented: true }),
    false,
  );
  assert.equal(shouldOpenCard({}), false);
});
