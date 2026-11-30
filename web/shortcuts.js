// Keyboard shortcuts: "?" opens the help dialog, "g" then a letter jumps to a page. Never active while
// typing in a form control or with a modifier held (WCAG 2.1.4), and the dialog lists every shortcut.
import { t } from "./i18n.js";
import { el } from "./ui.js";

// "g" then the key -> route hash; the label key is `shortcuts.go_<name>`.
export const GO_KEYS = {
  m: { hash: "#/", name: "matches" },
  a: { hash: "#/all", name: "all" },
  k: { hash: "#/market", name: "market" },
  s: { hash: "#/searches", name: "searches" },
  r: { hash: "#/sites", name: "sites" },
  c: { hash: "#/account", name: "account" },
};

export const GO_TIMEOUT_MS = 1500;

const TYPING_TAGS = new Set(["INPUT", "TEXTAREA", "SELECT"]);

// True when the key press happened somewhere the person is typing or operating a control.
export function isTypingTarget(target) {
  if (!target) return false;
  return (
    TYPING_TAGS.has(String(target.tagName || "").toUpperCase()) ||
    Boolean(target.isContentEditable)
  );
}

/**
 * Pure decision: what a key press means given whether "g" is pending.
 * @param {{key: string, ctrlKey?: boolean, metaKey?: boolean, altKey?: boolean, repeat?: boolean, target?: any}} ev
 * @param {boolean} pendingG
 * @returns {{action: "none"|"pending"|"help"|"go", hash?: string, pendingG: boolean}}
 */
export function decideShortcut(ev, pendingG) {
  /** @type {{action: "none", pendingG: false}} */
  const ignored = { action: "none", pendingG: false };
  if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.repeat) return ignored;
  if (isTypingTarget(ev.target)) return ignored;
  if (pendingG) {
    const go = GO_KEYS[String(ev.key).toLowerCase()];
    return go ? { action: "go", hash: go.hash, pendingG: false } : ignored;
  }
  if (ev.key === "?") return { action: "help", pendingG: false };
  if (ev.key === "g") return { action: "pending", pendingG: true };
  return ignored;
}

export function shortcutsDialog() {
  const rows = [
    ["?", t("shortcuts.help")],
    ...Object.entries(GO_KEYS).map(([key, { name }]) => [
      `g ${key}`,
      t(`shortcuts.go_${name}`),
    ]),
  ];
  const dialog = /** @type {HTMLDialogElement} */ (
    el(
      "dialog",
      { class: "shortcuts-dialog", "aria-labelledby": "shortcuts-title" },
      el("h2", { id: "shortcuts-title" }, t("shortcuts.title")),
      el(
        "dl",
        { class: "shortcuts-list" },
        rows.flatMap(([keys, label]) => [
          el("dt", {}, el("kbd", {}, keys)),
          el("dd", {}, label),
        ]),
      ),
      el(
        "form",
        { method: "dialog" },
        el("button", { class: "btn", type: "submit" }, t("shortcuts.close")),
      ),
    )
  );
  dialog.addEventListener("close", () => dialog.remove());
  return dialog;
}

export function openShortcuts() {
  if (document.querySelector("dialog[open]")) return;
  const dialog = shortcutsDialog();
  document.body.append(dialog);
  dialog.showModal();
}

export function installShortcuts() {
  let pendingG = false;
  let timer;
  document.addEventListener("keydown", (e) => {
    if (document.querySelector("dialog[open]")) return; // the dialog handles Escape itself
    if (document.querySelector(".topbar[hidden]")) return; // signed out: nothing to jump to
    const result = decideShortcut(e, pendingG);
    pendingG = result.pendingG;
    clearTimeout(timer);
    if (result.pendingG)
      timer = setTimeout(() => {
        pendingG = false;
      }, GO_TIMEOUT_MS);
    if (result.action === "help") {
      e.preventDefault();
      openShortcuts();
    } else if (result.action === "go") {
      e.preventDefault();
      location.hash = /** @type {string} */ (result.hash);
    }
  });
}
