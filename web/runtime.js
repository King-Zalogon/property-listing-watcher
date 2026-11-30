import {
  listingIdsFromHrefs,
  listingNeighbors,
  parseLocationHash,
  rememberableList,
} from "./navigation-state.js";
import { mount } from "./ui.js";

export const main = document.getElementById("main");

export const topbar = /** @type {HTMLElement} */ (
  document.querySelector(".topbar")
);

// ---- routing ----------------------------------------------------------------

export function parseHash() {
  return parseLocationHash(location.hash);
}

export function setParams(params) {
  const { path } = parseHash();
  const q = params.toString();
  history.replaceState(null, "", `#${path}${q ? `?${q}` : ""}`);
  route();
}

// Every navigation bumps this. A render that awaited data checks it before drawing, so a slower,
// older render (e.g. the previous page size still loading) can't paint over a newer one (Issue #202).
export let routeSeq = 0;

export function paintRoute(seq, ...kids) {
  if (seq === routeSeq) {
    mount(main, ...kids);
    document.body.removeAttribute("data-loading");
    if (!restoreScroll() && parseHash().path !== paintedPath)
      window.scrollTo(0, 0); // a new page starts at the top; a re-render of the same page keeps its place
    paintedPath = parseHash().path;
  }
}
let paintedPath = null;

// Resolves once the first page content has been painted (body loses data-loading), or after 5 s as a
// fallback. Work that isn't needed to show that content (shortcuts, the admin check) waits for it so
// its requests don't compete with the page's own data.
export const afterFirstPaint = new Promise((resolve) => {
  const done = () => requestAnimationFrame(() => setTimeout(resolve, 0));
  if (!document.body.hasAttribute("data-loading")) return done();
  const fallback = setTimeout(done, 5000);
  const observer = new MutationObserver(() => {
    if (document.body.hasAttribute("data-loading")) return;
    observer.disconnect();
    clearTimeout(fallback);
    done();
  });
  observer.observe(document.body, {
    attributes: true,
    attributeFilter: ["data-loading"],
  });
});

// ---- list context ---------------------------------------------------------------
// Opening a listing remembers the list hash and scroll position (per tab), so the listing's
// back link returns to the same filtered, sorted, scrolled list instead of a fresh "#/".
const LIST_KEY = "pw_list_context";
function readContext() {
  try {
    return JSON.parse(sessionStorage.getItem(LIST_KEY) || "null");
  } catch {
    return null;
  }
}
export function listBackHref() {
  return readContext()?.hash || "#/";
}
/** Previous/next listing in the list the open listing came from (null when opened from elsewhere). */
export function listNeighbors(id) {
  return listingNeighbors(readContext()?.ids, id);
}
function restoreScroll() {
  const ctx = readContext();
  if (!ctx || ctx.hash !== (location.hash || "#/") || !ctx.pending)
    return false;
  sessionStorage.setItem(LIST_KEY, JSON.stringify({ ...ctx, pending: false }));
  window.scrollTo(0, Number(ctx.scroll) || 0);
  return true;
}
document.addEventListener(
  "click",
  (e) => {
    const a = /** @type {HTMLElement} */ (e.target)?.closest?.(
      'a[href^="#/listing/"]',
    );
    if (!a) return;
    if (a.matches("a[rel=prev], a[rel=next]")) return; // listing to listing: keep the list as it is
    const hash = rememberableList(location.hash || "#/");
    try {
      // Opened from a non-list route (dashboard, changes, ...): forget any older list so the
      // back link does not point at an unrelated one.
      if (hash)
        sessionStorage.setItem(
          LIST_KEY,
          JSON.stringify({
            hash,
            scroll: window.scrollY,
            pending: false,
            ids: listingIdsFromHrefs(
              [...main.querySelectorAll('a[href^="#/listing/"]')].map((x) =>
                x.getAttribute("href"),
              ),
            ),
          }),
        );
      else sessionStorage.removeItem(LIST_KEY);
    } catch {
      /* storage unavailable: the back link falls back to "#/" */
    }
  },
  true,
);
// Returning to the remembered list (back link or browser back) scrolls once to where it was left.
window.addEventListener("hashchange", () => {
  const ctx = readContext();
  if (ctx && ctx.hash === (location.hash || "#/") && !ctx.pending)
    sessionStorage.setItem(LIST_KEY, JSON.stringify({ ...ctx, pending: true }));
});

let handler;
export function installRouter(render) {
  handler = render;
}
export function route() {
  return handler();
}
export function beginRoute() {
  return ++routeSeq;
}
