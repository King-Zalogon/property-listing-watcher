import { test } from "node:test";
import assert from "node:assert/strict";

import {
  GO_KEYS,
  decideShortcut,
  isTypingTarget,
} from "../../../web/shortcuts.js";
import { DICT, LANGS, loadLang } from "../../../web/i18n.js";

await Promise.all(LANGS.map(loadLang));

const key = (k, extra = {}) => ({
  key: k,
  target: { tagName: "BODY" },
  ...extra,
});

test("? opens the help and g arms the go-to prefix", () => {
  assert.equal(decideShortcut(key("?"), false).action, "help");
  assert.deepEqual(decideShortcut(key("g"), false), {
    action: "pending",
    pendingG: true,
  });
});

test("g then a known letter navigates, an unknown one cancels", () => {
  assert.deepEqual(decideShortcut(key("r"), true), {
    action: "go",
    hash: "#/sites",
    pendingG: false,
  });
  assert.deepEqual(decideShortcut(key("z"), true), {
    action: "none",
    pendingG: false,
  });
  assert.equal(decideShortcut(key("r"), false).action, "none");
});

test("nothing fires while typing or with a modifier", () => {
  for (const tagName of ["INPUT", "TEXTAREA", "SELECT"])
    assert.equal(
      decideShortcut({ key: "?", target: { tagName } }, false).action,
      "none",
    );
  assert.equal(
    decideShortcut(
      { key: "g", target: { tagName: "DIV", isContentEditable: true } },
      false,
    ).action,
    "none",
  );
  for (const mod of ["ctrlKey", "metaKey", "altKey"])
    assert.equal(
      decideShortcut(key("g", { [mod]: true }), false).action,
      "none",
    );
  assert.equal(
    decideShortcut(key("g", { repeat: true }), false).action,
    "none",
  );
  assert.equal(isTypingTarget(null), false);
});

test("every shortcut has a label in both languages", () => {
  for (const lang of ["es", "en"]) {
    for (const { name } of Object.values(GO_KEYS))
      assert.ok(DICT[lang][`shortcuts.go_${name}`], `${lang} ${name}`);
    assert.ok(DICT[lang]["shortcuts.title"]);
  }
});
