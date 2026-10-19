import { parseLocationHash } from "./navigation-state.js";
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
  }
}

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
