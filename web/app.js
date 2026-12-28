import { ApiError, isConfigured, isSignedIn } from "./api.js";
import { getLang, setLang, t } from "./i18n.js";
import { el } from "./ui.js";
import {
  main,
  topbar,
  parseHash,
  routeSeq,
  paintRoute,
  route,
  installRouter,
  afterFirstPaint,
  beginRoute,
} from "./runtime.js";
import {
  closeMenu,
  renderNewBadge,
  renderRunButton,
  renderVersion,
  renderUnconfigured,
  renderLogin,
} from "./shell.js";
import { renderMatches } from "./views/matches.js";

export const langToggle = document.getElementById("lang-toggle");

if (langToggle) {
  langToggle.addEventListener("click", async () => {
    await setLang(getLang() === "es" ? "en" : "es");
    route();
  });
}

// An import may finish after a newer navigation; never let it claim that newer sequence.
async function loadView(load, name, argument, seq) {
  const module = await load();
  if (seq === routeSeq) await module[name](argument);
}

// Pages that are a view of another entry of the navigation (Issue #426).
const SECTION_OF = {
  "/compare": "matches",
  "/map": "all",
  "/market": "all",
  "/requests": "sites",
};

async function renderRoute() {
  const seq = beginRoute();
  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("[data-i18n]")
  ).forEach((node) => {
    node.textContent = t(node.dataset.i18n);
  });
  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("[data-i18n-aria]")
  ).forEach((node) => {
    node.setAttribute("aria-label", t(node.dataset.i18nAria));
  });
  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("[data-i18n-title]")
  ).forEach((node) => {
    node.title = t(node.dataset.i18nTitle);
  });
  if (langToggle) {
    const es = getLang() === "es";
    langToggle.textContent = es ? "English" : "Español"; // the language you would switch to
    langToggle.lang = es ? "en" : "es";
  }
  document.documentElement.lang = getLang();
  renderVersion();
  renderNewBadge();
  renderRunButton();
  if (!isConfigured()) return renderUnconfigured();
  if (!isSignedIn()) return renderLogin();
  topbar.hidden = false;
  const { path, params } = parseHash();
  const section = path.startsWith("/listing/")
    ? "matches"
    : SECTION_OF[path] || path.slice(1) || "matches";
  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("[data-nav]")
  ).forEach((a) => {
    const on = a.dataset.nav === section;
    a.classList.toggle("active", on);
    if (on) {
      a.setAttribute("aria-current", "page");
      if (a.parentElement.scrollWidth > a.parentElement.clientWidth) {
        a.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    } else a.removeAttribute("aria-current");
  });
  // The menu button is lit while one of its pages is open.
  document
    .getElementById("menu-btn")
    .classList.toggle(
      "active",
      ["sites", "account", "feedback"].includes(section),
    );
  try {
    if (path.startsWith("/listing/"))
      await loadView(
        () => import("./views/listing.js"),
        "renderListing",
        path.split("/")[2],
        seq,
      );
    else if (path === "/compare")
      await loadView(
        () => import("./views/compare.js"),
        "renderCompare",
        params,
        seq,
      );
    else if (path === "/all")
      await loadView(() => import("./views/all.js"), "renderAll", params, seq);
    else if (path === "/market")
      await loadView(
        () => import("./views/market.js"),
        "renderMarket",
        params,
        seq,
      );
    else if (path === "/map")
      await loadView(() => import("./views/map.js"), "renderMap", params, seq);
    else if (path === "/feedback") {
      const { renderFeedback } = await import("./feedback.js");
      if (seq === routeSeq) await renderFeedback(main, () => seq === routeSeq);
    } else if (path === "/account")
      await loadView(
        () => import("./views/account.js"),
        "renderAccount",
        undefined,
        seq,
      );
    else if (path === "/start")
      await (
        await import("./onboarding.js")
      ).renderStart(main, () => seq === routeSeq);
    else if (path === "/welcome")
      (await import("./onboarding.js")).renderWelcomePage(main);
    else if (path === "/searches")
      await loadView(
        () => import("./views/searches.js"),
        "renderSearches",
        undefined,
        seq,
      );
    else if (path === "/sites")
      await loadView(
        () => import("./views/sites.js"),
        "renderSites",
        undefined,
        seq,
      );
    else if (path === "/requests")
      await loadView(
        () => import("./views/requests.js"),
        "renderRequests",
        undefined,
        seq,
      );
    else await renderMatches(params);
  } catch (err) {
    if (seq !== routeSeq) return; // obsolete responses cannot replace the current route
    if (err instanceof ApiError && err.status === 401)
      return renderLogin(t("app.session_ended"));
    paintRoute(
      seq,
      el("h1", {}, t("app.error")),
      el(
        "div",
        { class: "banner bad", role: "alert" },
        err.message || String(err),
      ),
      el(
        "button",
        { class: "btn", type: "button", onclick: route },
        t("app.retry"),
      ),
    );
  }
}

window.addEventListener("hashchange", route);

installRouter(renderRoute);
route();

// Keyboard shortcuts aren't needed to show the page: load them after its first content is painted.
afterFirstPaint.then(() =>
  import("./shortcuts.js").then((m) => m.installShortcuts()),
);
// The same help for people who can't or don't want to press "?": an entry of the menu. The focus goes back to the
// menu button first, so closing the dialog returns there and not to a hidden item.
document.getElementById("open-shortcuts")?.addEventListener("click", () => {
  closeMenu(true);
  import("./shortcuts.js").then((m) => m.openShortcuts());
});
