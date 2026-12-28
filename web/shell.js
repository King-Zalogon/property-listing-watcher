import { api, currentUserId, isSignedIn, signIn, signOut } from "./api.js";
import { t, tn } from "./i18n.js";
import { el, mount, num, toast } from "./ui.js";
import { afterFirstPaint, main, topbar, route } from "./runtime.js";

export const ZALONLINE_WORKSPACE_URL = "https://zalonline.vercel.app/";

export function workspaceLink() {
  return el(
    "div",
    { class: "workspace-return" },
    el("a", { class: "btn", href: ZALONLINE_WORKSPACE_URL }, t("nav.back")),
  );
}

// ---- new matches badge (Issue #164) ---------------------------------------------------------

export const EMPTY_BADGE = { at: 0, count: 0, user: null };

export let newBadgeCache = EMPTY_BADGE;

export let newBadgeSeq = 0;

// The number of new matches since the previous visit, on the Matches tab. Cheap (one count in the database) and
// cached for 30 s per signed-in person; `force` after the Matches page has just moved the baseline. Only the latest
// request may write the badge, so a slower one computed from the old baseline can't win (Issue #210).
export async function renderNewBadge(force = false) {
  const slot = document.getElementById("nav-new");
  if (!slot) return;
  if (!isSignedIn()) {
    slot.hidden = true;
    return;
  }
  const user = currentUserId();
  if (
    force ||
    newBadgeCache.user !== user ||
    Date.now() - newBadgeCache.at > 30000
  ) {
    const seq = ++newBadgeSeq;
    /** @type {number} */
    let count;
    try {
      const state = await api.userState();
      const baseline =
        state && state.previous_visit_at
          ? new Date(state.previous_visit_at)
          : null;
      count = await api.newMatchesSince(baseline);
    } catch {
      count = 0;
    }
    if (seq !== newBadgeSeq) return; // a newer request owns the badge
    newBadgeCache = { at: Date.now(), count, user };
  }
  const n = newBadgeCache.count;
  slot.hidden = n <= 0;
  slot.textContent = n > 0 ? String(n) : "";
  slot.title = n > 0 ? tn("matches.new_since_visit", n, { count: num(n) }) : "";
}

// ---- run request (menu item, admins only) -------------------------------------------------

/** @type {{user: string | null, admin: boolean}} */
let adminCache = { user: null, admin: false };

// Show the menu's "run now" item to admins only (the database enforces it; this hides the control).
export async function renderRunButton() {
  const button = document.getElementById("run-request");
  if (!button) return;
  if (!isSignedIn()) {
    button.hidden = true;
    return;
  }
  const user = currentUserId();
  if (adminCache.user !== user) {
    await afterFirstPaint; // not needed to show the page: don't compete with its data requests
    const admin = await api.isAdmin().catch(() => false);
    if (user !== currentUserId()) return; // signed out or switched while asking
    adminCache = { user, admin };
  }
  button.hidden = !adminCache.admin;
}

const runButton = document.getElementById("run-request");
if (runButton)
  runButton.addEventListener("click", async () => {
    runButton.toggleAttribute("disabled", true);
    // The run rules are only needed once someone clicks, so they stay off the first page load.
    const rules = import("./run-request.js");
    try {
      const { runBlock } = await rules;
      const [req, cancelledAt] = await Promise.all([
        api.lastRunRequest(),
        api.lastCancelledRunAt().catch(() => null),
      ]);
      const block = runBlock(req, cancelledAt);
      if (block) {
        toast(t(block === "open" ? "run.already_open" : "run.too_soon"));
      } else {
        await api.requestRun();
        toast(t("run.request_success"));
      }
    } catch (err) {
      const { runErrorMessage } = await rules;
      const [key, values] = runErrorMessage(err);
      toast(t(key, values));
    } finally {
      runButton.removeAttribute("disabled");
    }
    if (location.hash === "#/sites") route(); // the card shows the new request
  });

// ---- version ------------------------------------------------------------------------

export const versionText = (v) =>
  v
    ? `v${v.version}${v.commit ? ` (${v.commit}${v.branch && v.branch !== "main" ? `, ${v.branch}` : ""})` : ""}`
    : t("version.unknown");

// "Viewer v0.5.0 (64ad320) · laptop v0.5.0 (64ad320)", with a warning when the two differ (Issue #180).
export let syncVersionCache = { at: 0, value: null };

export async function renderVersion() {
  const slot = document.getElementById("app-version");
  if (!slot) return;
  const viewer = api.buildVersion();
  let laptop = null;
  if (isSignedIn()) {
    if (Date.now() - syncVersionCache.at > 30000) {
      // not on every navigation
      syncVersionCache = {
        at: Date.now(),
        value: await api.syncVersion().catch(() => null),
      };
    }
    laptop = syncVersionCache.value;
  }
  const mine = viewer && viewer.version ? viewer : null;
  const parts = [`${t("version.viewer")} ${versionText(mine)}`];
  if (laptop)
    parts.push(
      `${t(laptop.where === "hosted" ? "version.hosted" : "version.laptop")} ${versionText(laptop)}`,
    );
  const differ =
    mine &&
    laptop &&
    (mine.version !== laptop.version ||
      (mine.commit && laptop.commit && mine.commit !== laptop.commit));
  slot.textContent =
    parts.join(" · ") + (differ ? ` · ⚠ ${t("version.differs")}` : "");
  slot.classList.toggle("warn", Boolean(differ));
}

// ---- sign in ------------------------------------------------------------------

export function renderUnconfigured() {
  topbar.hidden = true;
  document.body.removeAttribute("data-loading");
  mount(
    main,
    el(
      "div",
      { class: "login card" },
      el("h1", {}, t("app.not_configured")),
      el("p", { class: "muted" }, t("app.config_help")),
      workspaceLink(),
    ),
  );
}

export function renderLogin(message) {
  topbar.hidden = true;
  document.body.removeAttribute("data-loading");
  const error = el(
    "div",
    { class: "banner bad", role: "alert", hidden: !message },
    message || "",
  );
  const email = el("input", {
    type: "email",
    name: "email",
    autocomplete: "username",
    required: true,
    id: "email",
  });
  const password = el("input", {
    type: "password",
    name: "password",
    autocomplete: "current-password",
    required: true,
    id: "password",
  });
  const submit = el(
    "button",
    { class: "btn btn-primary", type: "submit" },
    t("app.sign_in"),
  );
  const form = el(
    "form",
    {
      class: "login card",
      onsubmit: async (e) => {
        e.preventDefault();
        submit.disabled = true;
        error.hidden = true;
        try {
          await signIn(email.value.trim(), password.value);
          route();
        } catch (err) {
          error.textContent = err.message;
          error.hidden = false;
          submit.disabled = false;
        }
      },
    },
    el("h1", {}, "🏠 Property Watcher"),
    el("p", { class: "muted" }, t("app.sign_in_help")),
    error,
    el(
      "label",
      { class: "field", for: "email" },
      el("span", {}, t("app.email")),
      email,
    ),
    el(
      "label",
      { class: "field", for: "password" },
      el("span", {}, t("app.password")),
      password,
    ),
    submit,
    workspaceLink(),
  );
  mount(main, form);
  email.focus();
}

document.getElementById("sign-out").addEventListener("click", async () => {
  await signOut();
  newBadgeCache = EMPTY_BADGE; // never show the next person this one's count (Issue #210)
  newBadgeSeq += 1;
  adminCache = { user: null, admin: false };
  renderRunButton();
  history.replaceState(null, "", "#/");
  route();
});

// ---- header menu: what is not used every day (WAI-ARIA menu button pattern) ------------------------------

const menuButton = document.getElementById("menu-btn");
const menuList = document.getElementById("menu-list");

function menuItems() {
  return /** @type {HTMLElement[]} */ ([
    ...menuList.querySelectorAll('[role="menuitem"]:not([hidden])'),
  ]);
}

export function closeMenu(returnFocus = false) {
  if (menuList.hidden) return;
  menuList.hidden = true;
  menuButton.setAttribute("aria-expanded", "false");
  if (returnFocus) menuButton.focus();
}

function openMenu(focusIndex = 0) {
  menuList.hidden = false;
  menuButton.setAttribute("aria-expanded", "true");
  const items = menuItems();
  items[(focusIndex + items.length) % items.length].focus();
}

menuButton.addEventListener("click", () => {
  if (menuList.hidden) openMenu();
  else closeMenu(true);
});

menuButton.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") openMenu(0);
  else if (e.key === "ArrowUp") openMenu(-1);
  else return;
  e.preventDefault();
});

menuList.addEventListener("keydown", (e) => {
  const items = menuItems();
  const at = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
  if (e.key === "Escape") closeMenu(true);
  else if (e.key === "Tab") closeMenu();
  else if (e.key === "ArrowDown") items[(at + 1) % items.length].focus();
  else if (e.key === "ArrowUp")
    items[(at - 1 + items.length) % items.length].focus();
  else if (e.key === "Home") items[0].focus();
  else if (e.key === "End") items[items.length - 1].focus();
  else return;
  if (e.key !== "Tab") e.preventDefault();
});

// Choosing an item navigates (hash link) and closes the menu; a click anywhere else closes it too.
menuList.addEventListener("click", () => closeMenu());
document.addEventListener("click", (e) => {
  if (
    !document
      .getElementById("user-menu")
      .contains(/** @type {Node} */ (e.target))
  )
    closeMenu();
});

document.getElementById("theme-toggle").addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme") || "dark";
  const next = cur === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  try {
    localStorage.setItem("pw-theme", next);
  } catch {
    /* ignore */
  }
});

// ---- shared bits ----------------------------------------------------------------

export function triageOf(listing) {
  return listing.triage || { seen: false, dismissed_at: null, note: "" };
}

export const listText = (values) => (values || []).join(", ");

export const listValue = (text) =>
  text
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);
